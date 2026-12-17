"""Evals T-6 (#147): a voice scenario plays synthetic caller audio into the real voice pipeline.

Same fakes as the CI voice e2e (T-10): a real in-process WebRTC peer, fake STT and TTS, the stub
LLM and no provider network. Only the Kokoro synthesis of the caller line is replaced by the
committed fixture WAV.
"""

import socket
from typing import Any

import httpx
import pytest

from ovas_core.engine import TextSession
from ovas_core.spec import AgentSpec
from ovas_core.testing import FakeLlm
from ovas_runtime import eval_voice, main
from ovas_runtime.api_client import ApiClient
from ovas_runtime.config import get_settings
from ovas_runtime.pipeline.session import VoiceServices
from ovas_runtime.pipeline.testing import FakeSTT

from .test_voice_t10_ci_e2e import (
    CANNED_TRANSCRIPT,
    FIXTURE,
    ScriptedSTT,
    Sink,
    SpyingChirpTTS,
    _read_wav_pcm16,
    _resample_pcm16,
    make_spec,
    session_payload,
)

KEY = {"x-internal-key": get_settings().internal_key}


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch):
    """The voice stack on fakes; returns (sink, services setter). `use` can swap in another spec."""
    sink = Sink()
    current: dict[str, Any] = {"spec": make_spec()}

    async def fake_session(self: ApiClient, session_id: str) -> dict[str, Any]:
        return {**session_payload(), "spec": current["spec"].model_dump(mode="json")}

    async def fake_events(self: ApiClient, session_id: str, events: list[dict[str, Any]]) -> None:
        sink.events.extend(events)

    async def fake_end(self: ApiClient, session_id: str, body: dict[str, Any]) -> None:
        sink.end_calls.append(body)

    async def fake_upload(self: ApiClient, session_id: str, wav: bytes) -> None:
        sink.recordings.append(len(wav))

    monkeypatch.setattr(ApiClient, "session", fake_session)
    monkeypatch.setattr(ApiClient, "events", fake_events)
    monkeypatch.setattr(ApiClient, "end", fake_end)
    monkeypatch.setattr(ApiClient, "upload_recording", fake_upload)

    real_getaddrinfo = socket.getaddrinfo

    def guarded(host: Any, *args: Any, **kwargs: Any) -> Any:
        if str(host) not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"external network lookup attempted for {host!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", guarded)

    # The caller's Kokoro synthesis is the committed fixture WAV, at 48 kHz.
    pcm, rate = _read_wav_pcm16(FIXTURE)
    pcm48 = _resample_pcm16(pcm, rate, 48_000)

    async def fake_make_synth(agent_voice: str, requested: str | None):
        # the caller's voice is chosen against the agent's
        assert agent_voice == current["spec"].settings.voice.voice_id

        async def synth(text: str) -> bytes:
            return pcm48

        return synth

    monkeypatch.setattr(eval_voice, "make_synth", fake_make_synth)

    def use(stt: Any, llm: FakeLlm, spec: AgentSpec | None = None) -> SpyingChirpTTS:
        tts = SpyingChirpTTS()
        current["spec"] = spec or make_spec()

        async def noop(_k: str, _p: dict[str, Any]) -> None:
            return None

        engine = TextSession(spec=current["spec"], llm=llm, emit=noop, default_model="m")
        injected = VoiceServices(stt=stt, tts=tts, engine=engine)
        orig = main.voice.handle_offer

        async def offer(session_id, data, sdp, sdp_type, *, api, listener=None, **_kw):
            return await orig(
                session_id,
                data,
                sdp,
                sdp_type,
                api=api,
                services=injected,
                user_turn_stop_timeout=0.6,
                listener=listener,
            )

        monkeypatch.setattr(main.voice, "handle_offer", offer)
        return tts

    return sink, use


async def run_voice(body: dict[str, Any]) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://t", timeout=90
    ) as client:
        return await client.post("/v1/eval/sessions/s1/run", json=body, headers=KEY)


async def test_voice_scenario_stores_scripted_text_next_to_the_transcript(rig):
    # evals FR-10, FR-12, AC-7
    sink, use = rig
    use(ScriptedSTT(CANNED_TRANSCRIPT), FakeLlm(replies=["Putting you through."], choices=[1]))
    body = {
        "turns": ["I want to speak to a human, please."],
        "voice": {"preset": "clean", "caller_voice": None},
    }
    res = await run_voice(body)
    data = res.json()
    assert res.status_code == 200 and data["error"] is None, data
    [line] = data["heard"]
    assert line["line"] == "I want to speak to a human, please."  # what was scripted
    assert line["heard"] == CANNED_TRANSCRIPT  # what the speech-to-text produced
    assert isinstance(line["latency_ms"], (int, float)) and line["latency_ms"] >= 0
    kinds = sink.kinds()
    assert "user_message" in kinds and "assistant_message" in kinds and "turn_latency" in kinds
    assert sink.end_calls, "the voice session is ended and stored like any call"


async def test_a_line_nobody_hears_is_an_errored_repeat(rig, monkeypatch):  # evals FR-9, FR-12
    _, use = rig
    monkeypatch.setattr(eval_voice, "HEARD_SLACK_S", 1.5)
    use(FakeSTT(), FakeLlm(replies=["Hello."], choices=[0]))  # never produces a transcript
    res = await run_voice({"turns": ["Hello?"], "voice": {"preset": "clean"}})
    data = res.json()
    assert data["error"] == "The agent did not hear line 1."
    assert data["heard"] == [{"line": "Hello?", "heard": None, "latency_ms": None}]


async def test_a_phone_band_voice_scenario_runs_end_to_end(rig):  # evals FR-11, AC-7
    sink, use = rig
    use(ScriptedSTT(CANNED_TRANSCRIPT), FakeLlm(replies=["Putting you through."], choices=[1]))
    body = {"turns": ["I want a human please."], "voice": {"preset": "phone_band"}}
    data = (await run_voice(body)).json()
    assert data["error"] is None, data
    assert data["heard"][0]["heard"] == CANNED_TRANSCRIPT  # scripted text next to the transcript
    assert "turn_latency" in sink.kinds() and sink.end_calls


async def test_an_unknown_preset_is_an_errored_repeat(rig):  # evals FR-11
    _, use = rig
    use(ScriptedSTT(CANNED_TRANSCRIPT), FakeLlm(replies=["Hi."], choices=[0]))
    res = await run_voice({"turns": ["Hi"], "voice": {"preset": "underwater"}})
    assert res.json()["error"] == "The underwater audio preset is not supported."
