"""Voice WebRTC path tests (T-2, spec/voice/1.0.0 FR-2/DD-3).

Two layers:
1. Route auth/errors through the ASGI app directly (no sockets).
2. A real WebRTC handshake: an aiortc peer connection talks to the runtime served by
   uvicorn on loopback, host ICE only — the CI twin of the voice-mic.html manual check.
   STT/LLM/TTS are the fakes from ``ovas_runtime.pipeline.testing`` (AC-10 rule: CI
   never touches real providers).
"""

import asyncio
import uuid
from typing import Any

import httpx
import pytest
import uvicorn
from aiortc import RTCPeerConnection, RTCSessionDescription

from ovas_core.spec import (
    AgentSettings,
    AgentSpec,
    AgentStepData,
    AgentStepNode,
    Edge,
    EndNode,
    Graph,
    Position,
    StartData,
    StartNode,
)
from ovas_core.tokens import sign_session
from ovas_runtime import main
from ovas_runtime.api_client import ApiClient
from ovas_runtime.config import get_settings
from ovas_runtime.pipeline import session as session_mod
from ovas_runtime.pipeline.testing import FakeLLM, FakeSTT, FakeTTS

POS = Position(x=0, y=0)


def make_spec() -> AgentSpec:
    return AgentSpec(
        settings=AgentSettings(prompt="You are a test agent.", first_message="Hello there."),
        graph=Graph(
            nodes=[
                StartNode(id="start", position=POS, data=StartData(first_message="Hello there.")),
                AgentStepNode(id="a1", position=POS, data=AgentStepData(label="A", prompt="hi")),
                EndNode(id="end", position=POS),
            ],
            edges=[
                Edge(id="e1", source="start", target="a1"),
                Edge(id="e2", source="a1", target="end"),
            ],
        ),
    )


def session_payload() -> dict[str, Any]:
    return {
        "ended": False,
        "spec": make_spec().model_dump(mode="json"),
        "llm": {"base_url": "http://llm.invalid/v1", "model": "fake"},
        "tools": {},
        "variables": {},
    }


# --- layer 1: routes, no sockets -------------------------------------------------------


async def asgi_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://r")


async def test_offer_rejects_bad_token() -> None:
    async with await asgi_client() as c:
        r = await c.post(f"/v1/voice/sessions/{uuid.uuid4()}/offer", json={"token": "nope"})
        assert r.status_code == 401


async def test_offer_unknown_session_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(self: ApiClient, session_id: str) -> dict[str, Any]:
        raise RuntimeError("404 from api")

    monkeypatch.setattr(ApiClient, "session", boom)
    sid = str(uuid.uuid4())
    token = sign_session(sid, get_settings().internal_key)
    async with await asgi_client() as c:
        r = await c.post(
            f"/v1/voice/sessions/{sid}/offer", json={"token": token, "sdp": "x", "type": "offer"}
        )
        assert r.status_code == 404


async def test_ice_unknown_pc_id_is_404() -> None:
    async with await asgi_client() as c:
        r = await c.patch("/v1/voice/ice", json={"pc_id": "nope", "candidates": []})
        assert r.status_code == 404


# --- layer 2: real ICE handshake over loopback -----------------------------------------


async def test_webrtc_call_completes_over_loopback_ice(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_session(self: ApiClient, session_id: str) -> dict[str, Any]:
        return session_payload()

    monkeypatch.setattr(ApiClient, "session", fake_session)
    monkeypatch.setattr(
        session_mod, "production_services", lambda llm_cfg: (FakeSTT(), FakeLLM(), FakeTTS())
    )

    config = uvicorn.Config(
        main.app, host="127.0.0.1", port=0, log_level="warning", timeout_graceful_shutdown=3
    )
    server = uvicorn.Server(config)
    serve = asyncio.create_task(server.serve())
    pc: RTCPeerConnection | None = None
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"

        sid = str(uuid.uuid4())
        token = sign_session(sid, get_settings().internal_key)

        pc = RTCPeerConnection()
        pc.addTransceiver("audio", direction="sendrecv")
        connected = asyncio.Event()
        states: list[str] = []

        @pc.on("connectionstatechange")
        async def _state() -> None:
            states.append(pc.connectionState)
            if pc.connectionState in ("connected", "failed", "closed"):
                connected.set()

        pending: list[dict[str, Any]] = []
        answer: dict[str, str] = {}

        async with httpx.AsyncClient(timeout=20.0) as c:
            # Candidates start gathering at setLocalDescription: the handler must be
            # registered first, queueing until pc_id (from the answer) is known.

            @pc.on("icecandidate")
            async def _ice(e: Any) -> None:
                if not e.candidate:
                    return
                cand = {
                    "candidate": e.candidate.candidate,
                    "sdp_mid": e.candidate.sdpMid,
                    "sdp_mline_index": e.candidate.sdpMLineIndex,
                }
                if answer.get("pc_id"):
                    await c.patch(
                        f"{base}/v1/voice/ice",
                        json={"pc_id": answer["pc_id"], "candidates": [cand]},
                    )  # noqa: E501
                else:
                    pending.append(cand)

            await pc.setLocalDescription(await pc.createOffer())
            r = await c.post(
                f"{base}/v1/voice/sessions/{sid}/offer",
                json={
                    "token": token,
                    "sdp": pc.localDescription.sdp,
                    "type": pc.localDescription.type,
                },
            )
            if r.status_code != 200:  # surface the runtime's error before the assert dies
                print("OFFER FAILED", r.status_code, r.text)
            assert r.status_code == 200, r.text
            answer.update(r.json())
            assert answer["type"] == "answer" and answer["pc_id"]

            await pc.setRemoteDescription(
                RTCSessionDescription(sdp=answer["sdp"], type=answer["type"])
            )
            assert main.voice.active() == [answer["pc_id"]], main.voice.active()
            for cand in pending:
                await c.patch(
                    f"{base}/v1/voice/ice", json={"pc_id": answer["pc_id"], "candidates": [cand]}
                )

            try:
                await asyncio.wait_for(connected.wait(), timeout=15.0)
            finally:
                print("peer states:", states)
            assert pc.connectionState == "connected", states
    finally:
        if pc is not None:
            await pc.close()
        await main.voice.close_all()
        server.should_exit = True
        await serve

    # The session map must drain via the disconnect handlers (or close_all).
    for _ in range(50):
        if not main.voice.active():
            break
        await asyncio.sleep(0.1)
    assert main.voice.active() == []
