"""Voice signaling proxy tests (voice/1.0.0 T-2, DD-3).

The browser must only ever talk to the API origin: the API checks session ownership,
signs the runtime session token, and relays offer/ICE to the runtime. A throwaway fake
runtime on loopback proves the exact wire contract (token present and verifying, body
passed through, status passed through).
"""

import asyncio
import uuid

import pytest
import uvicorn
from fastapi import FastAPI, Request

from ovas_api.config import get_settings
from ovas_core.tokens import verify_session


@pytest.fixture
async def fake_runtime(monkeypatch):
    """Minimal runtime twin; records what the API forwarded and patches runtime_url."""
    seen: list[tuple] = []
    app = FastAPI()

    @app.post("/v1/voice/sessions/{sid}/offer")
    async def offer(sid: str, req: Request):
        seen.append(("offer", sid, await req.json()))
        return {"sdp": "answer-sdp", "type": "answer", "pc_id": "pc-1"}

    @app.patch("/v1/voice/ice")
    async def ice(req: Request):
        seen.append(("ice", await req.json()))
        return {"ok": True}

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        monkeypatch.setattr(get_settings(), "runtime_url", f"http://127.0.0.1:{port}")
        yield seen
    finally:
        server.should_exit = True
        await task


async def new_agent(c) -> str:
    return (await c.post("/v1/agents", json={"name": "Ava", "template": "receptionist"})).json()[
        "id"
    ]


async def start_voice_session(c, agent_id: str) -> str:
    res = await c.post("/v1/sessions", json={"agent_id": agent_id, "mode": "voice"})
    assert res.status_code == 201, res.text
    return res.json()["session_id"]


async def test_offer_proxy_signs_token_and_relays(owner, fake_runtime):
    sid = await start_voice_session(owner, await new_agent(owner))
    res = await owner.post(
        f"/v1/sessions/{sid}/voice/offer", json={"sdp": "offer-sdp", "type": "offer"}
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"sdp": "answer-sdp", "type": "answer", "pc_id": "pc-1"}

    kind, forwarded_sid, body = fake_runtime[0]
    assert kind == "offer" and forwarded_sid == sid
    assert body["sdp"] == "offer-sdp" and body["type"] == "offer"
    assert verify_session(body["token"], get_settings().internal_key) == sid


async def test_ice_proxy_relays_by_pc_id(owner, fake_runtime):
    sid = await start_voice_session(owner, await new_agent(owner))
    res = await owner.patch(
        f"/v1/sessions/{sid}/voice/ice",
        json={
            "pc_id": "pc-1",
            "candidates": [{"candidate": "candidate:1 1 UDP 2130706431 10.0.0.1 9 port"}],
        },  # noqa: E501
    )
    assert res.status_code == 200 and res.json() == {"ok": True}
    kind, body = fake_runtime[0]
    assert kind == "ice" and body["pc_id"] == "pc-1"


async def test_voice_offer_requires_session_visibility(owner, fake_runtime, make_client, signup):
    # Authorization is workspace-scoped (like every session route): same-workspace
    # members may signal each other's sessions; unknown ids 404; anonymous is refused.
    sid = await start_voice_session(owner, await new_agent(owner))
    async with make_client() as stranger:
        await signup(stranger, "member@example.com")  # open_signup joins the same workspace
        res = await stranger.post(
            f"/v1/sessions/{sid}/voice/offer", json={"sdp": "x", "type": "offer"}
        )
        assert res.status_code == 200
    res = await owner.post(
        f"/v1/sessions/{uuid.uuid4()}/voice/offer", json={"sdp": "x", "type": "offer"}
    )
    assert res.status_code == 404
    async with make_client() as anon:
        res = await anon.post(f"/v1/sessions/{sid}/voice/offer", json={"sdp": "x", "type": "offer"})
        assert res.status_code in (401, 403)


async def test_voice_offer_on_ended_session_is_404(owner, fake_runtime):
    # Ended sessions are invisible to the proxy, like everywhere else in the API:
    # _get 404s them, so the offer can never reach the runtime.
    sid = await start_voice_session(owner, await new_agent(owner))
    assert (await owner.delete(f"/v1/sessions/{sid}")).status_code == 204
    res = await owner.post(f"/v1/sessions/{sid}/voice/offer", json={"sdp": "x", "type": "offer"})
    assert res.status_code == 404


async def test_voice_offer_runtime_down_is_502(owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "runtime_url", "http://127.0.0.1:1")  # nothing there
    sid = await start_voice_session(owner, await new_agent(owner))
    res = await owner.post(f"/v1/sessions/{sid}/voice/offer", json={"sdp": "x", "type": "offer"})
    assert res.status_code == 502
