"""CI voice end-to-end (T-10, spec/voice/1.0.0 AC-10).

The AC-10 slice: canned user WAV audio streams through a real WebRTC loopback
(same uvicorn + aiortc + host-ICE pattern as ``test_voice_webrtc.py``), and the
full acceptance chain must run on fakes only:

- the committed fixture WAV (``fixtures/canned_caller.wav``) crosses the peer
  connection, Silero VAD opens and closes a user turn over it, and the fake STT
  receives the *real decoded bytes* on the server side (proof the media path
  works end to end, not just signalling);
- the fake STT's canned transcript drives the real engine (stub LLM:
  ``ovas_core.testing.FakeLlm`` driven through ``EngineLLMService``, the same
  rig as T-4), which changes graph nodes (edge condition);
- the pronunciation dictionary rewrites the reply right before synthesis (T-9),
  and a chirping TTS emits audio that reaches the client peer over WebRTC;
- the session's event timeline — user/assistant messages, node changes, edges,
  speaking state and the T-6 ``turn_latency`` breakdown — lands in the stubbed
  API event sink; hang-up stores the end payload and the T-7 recording.

AC-10's "no real provider network calls in CI" is enforced, not assumed: every
API call is monkeypatched to an in-process recorder and DNS is guarded to
loopback, so any attempt to reach a real provider fails the test loudly.
"""

import asyncio
import contextlib
import socket
import time
import uuid
from array import array
from fractions import Fraction
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from aiortc import AudioStreamTrack, RTCPeerConnection, RTCSessionDescription
from av import AudioFrame
from pipecat.frames.frames import TranscriptionFrame
from pipecat.utils.time import time_now_iso8601

from ovas_core.engine import TextSession
from ovas_core.spec import (
    AgentSettings,
    AgentSpec,
    AgentStepData,
    AgentStepNode,
    Edge,
    EndNode,
    Graph,
    LlmCondition,
    Position,
    PronunciationEntry,
    StartData,
    StartNode,
    TurnSettings,
)
from ovas_core.testing import FakeLlm
from ovas_core.tokens import sign_session
from ovas_runtime import main
from ovas_runtime.api_client import ApiClient
from ovas_runtime.config import get_settings
from ovas_runtime.pipeline.session import VoiceServices
from ovas_runtime.pipeline.testing import ChirpTTS, FakeSTT

POS = Position(x=0, y=0)

FIXTURE = Path(__file__).parent / "fixtures" / "canned_caller.wav"

# What the fake STT returns for the canned caller audio; the edge condition
# below keys on this text so the transcript provably drives the node change.
CANNED_TRANSCRIPT = "I want a human please."

# The reply is scripted to contain the pronunciation-dictionary term; the TTS
# spy asserts the *rewritten* form is what reaches synthesis (T-9, FR-5).
REPLY_TERM = "transfer"
REPLY_SAY = "trans-fer"


def make_spec() -> AgentSpec:
    return AgentSpec(
        settings=AgentSettings(
            prompt="You are a test agent.",
            first_message="Hello there.",
            # High sensitivity: short, quiet canned audio must open the turn
            # reliably in CI (sensitivity is a real agent setting, FR-3).
            turn=TurnSettings(sensitivity="high"),
        ),
        pronunciation=[PronunciationEntry(term=REPLY_TERM, say=REPLY_SAY)],
        graph=Graph(
            nodes=[
                StartNode(id="start", position=POS, data=StartData(first_message="Hello there.")),
                AgentStepNode(id="a1", position=POS, data=AgentStepData(label="A", prompt="hi")),
                AgentStepNode(
                    id="a2", position=POS, data=AgentStepData(label="Warm", prompt="transfer")
                ),
                EndNode(id="end", position=POS),
            ],
            edges=[
                Edge(id="e1", source="start", target="a1"),
                Edge(
                    id="e2",
                    source="a1",
                    target="a2",
                    condition=LlmCondition(text="the caller wants a human"),
                ),
            ],
        ),
    )


def session_payload() -> dict[str, Any]:
    return {
        "ended": False,
        "spec": make_spec().model_dump(mode="json"),
        # Never called: the engine is injected with FakeLlm (stub LLM, AC-10).
        "llm": {"base_url": "http://llm.invalid/v1", "model": "fake"},
        "tools": {},
        "variables": {},
    }


class ScriptedSTT(FakeSTT):
    """Fake STT that answers with a canned transcript *when real audio arrives*.

    The base STTService only calls ``run_stt`` once VAD has opened and closed a
    user turn over audio that actually reached the server — so yielding from
    here proves the fixture WAV crossed the peer connection, not just the offer.
    """

    def __init__(self, transcript: str) -> None:
        super().__init__()
        self.transcript = transcript
        self.audio_bytes = 0
        self._answered = False

    async def run_stt(self, audio: bytes):  # type: ignore[no-untyped-def]
        self.audio_bytes += len(audio)
        if not self._answered and audio:
            self._answered = True
            yield TranscriptionFrame(
                text=self.transcript, user_id="caller", timestamp=time_now_iso8601()
            )


class SpyingChirpTTS(ChirpTTS):
    """ChirpTTS (one 20 ms audio chunk per synthesis) that records its inputs."""

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []

    async def run_tts(self, text: str, context_id: str):  # type: ignore[no-untyped-def]
        self.texts.append(text)
        async for frame in super().run_tts(text, context_id):
            yield frame


def _read_wav_pcm16(path: Path) -> tuple[bytes, int]:
    import wave

    with wave.open(str(path), "rb") as reader:
        assert reader.getnchannels() == 1 and reader.getsampwidth() == 2, "fixture must be mono s16"
        return reader.readframes(reader.getnframes()), reader.getframerate()


def _resample_pcm16(pcm: bytes, src: int, dst: int) -> bytes:
    """Linear-interpolated mono PCM16 resample (stdlib-only; CI audio is tiny)."""
    if src == dst:
        return pcm
    samples = array("h")
    samples.frombytes(pcm)
    out = array("h", bytes(2 * int(len(samples) * dst / src)))
    for i in range(len(out)):
        pos = i * src / dst
        j = min(int(pos), len(samples) - 1)
        frac = pos - int(pos)
        out[i] = int(samples[j] + (samples[min(j + 1, len(samples) - 1)] - samples[j]) * frac)
    return out.tobytes()


class CannedTrack(AudioStreamTrack):
    """Streams the canned WAV (with a silent pre-roll) at real time, then silence.

    The silent pre-roll lets the opening greeting drain before the caller
    "speaks"; trailing silence closes the VAD turn like a real pause would.
    """

    _start: float
    _timestamp: int

    def __init__(self, pcm48: bytes, pre_roll_secs: float = 1.0) -> None:
        super().__init__()
        rate = 48_000
        chunk = int(rate * 0.02) * 2  # 20 ms of s16 mono
        self._silence = b"\x00" * chunk
        self._chunks: list[bytes] = [self._silence] * int(pre_roll_secs / 0.02)
        self._chunks += [pcm48[i : i + chunk] for i in range(0, len(pcm48), chunk)]

    async def recv(self) -> AudioFrame:
        rate, samples = 48_000, 960
        if hasattr(self, "_timestamp"):
            self._timestamp += samples
            wait = self._start + (self._timestamp / rate) - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
        else:
            self._start = time.monotonic()
            self._timestamp = 0
        i = getattr(self, "_i", 0)
        self._i = i + 1
        data = self._chunks[i] if i < len(self._chunks) else self._silence
        frame = AudioFrame(format="s16", layout="mono", samples=samples)
        frame.planes[0].update(data + b"\x00" * (frame.planes[0].buffer_size - len(data)))
        frame.pts = self._timestamp
        frame.sample_rate = rate
        frame.time_base = Fraction(1, rate)
        return frame


class Sink:
    """Records everything the session would send the API (AC-10: no API network)."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.end_calls: list[dict[str, Any]] = []
        self.recordings: list[int] = []

    def kinds(self) -> list[str]:
        return [e["type"] for e in self.events]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [e["payload"] for e in self.events if e["type"] == kind]


async def wait_until(pred: Any, why: str, deadline_secs: float = 30.0) -> None:
    async def _poll() -> None:
        while not pred():  # noqa: ASYNC110 — polling probe: frames arrive on other tasks
            await asyncio.sleep(0.05)

    try:
        await asyncio.wait_for(_poll(), timeout=deadline_secs)
    except TimeoutError:  # pragma: no cover — failure path only
        pytest.fail(f"timeout waiting for: {why}")


async def test_t10_canned_audio_voice_session_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-10: canned WAV + fakes + stub LLM -> node change + stored timeline."""
    # --- stubbed providers, engine with the stub LLM (never real network) -------------
    stt = ScriptedSTT(CANNED_TRANSCRIPT)
    tts = SpyingChirpTTS()
    spec = make_spec()
    llm = FakeLlm(replies=[f"I will {REPLY_TERM} you now."], choices=[1])

    async def noop_emit(_kind: str, _payload: dict[str, Any]) -> None:
        return None

    engine = TextSession(spec=spec, llm=llm, emit=noop_emit, default_model="test-model")
    injected = VoiceServices(stt=stt, tts=tts, engine=engine)

    sink = Sink()

    async def fake_session(self: ApiClient, session_id: str) -> dict[str, Any]:
        return session_payload()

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

    # AC-10 guard: any DNS beyond loopback means a real provider was reached.
    real_getaddrinfo = socket.getaddrinfo

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if str(host) not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"AC-10: external network lookup attempted for {host!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)

    # Inject the fakes through the test seam handle_offer already exposes.
    orig_offer = main.voice.handle_offer

    async def offer_with_services(
        session_id: str,
        data: dict[str, Any],
        sdp: str,
        sdp_type: str,
        *,
        api: ApiClient,
        services: VoiceServices | None = None,
        user_turn_stop_timeout: float | None = None,
    ) -> dict[str, str]:
        return await orig_offer(
            session_id,
            data,
            sdp,
            sdp_type,
            api=api,
            # The route passes no services: inject the fakes + stub-LLM engine.
            services=injected,
            user_turn_stop_timeout=0.6,
        )

    monkeypatch.setattr(main.voice, "handle_offer", offer_with_services)

    # --- serve the runtime on loopback, drive a real peer connection ------------------
    config = uvicorn.Config(
        main.app, host="127.0.0.1", port=0, log_level="warning", timeout_graceful_shutdown=3
    )
    server = uvicorn.Server(config)
    serve = asyncio.create_task(server.serve())
    pc: RTCPeerConnection | None = None
    received_audio: list[Any] = []
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"

        sid = str(uuid.uuid4())
        token = sign_session(sid, get_settings().internal_key)

        pcm, rate = _read_wav_pcm16(FIXTURE)
        track = CannedTrack(_resample_pcm16(pcm, rate, 48_000))

        pc = RTCPeerConnection()
        pc.addTrack(track)

        @pc.on("track")
        async def _got_track(recv_track: Any) -> None:
            if recv_track.kind == "audio":
                with contextlib.suppress(Exception):
                    while True:
                        received_audio.append(await recv_track.recv())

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
                    )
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
            if r.status_code != 200:
                print("OFFER FAILED", r.status_code, r.text)
            assert r.status_code == 200, r.text
            answer.update(r.json())
            await pc.setRemoteDescription(
                RTCSessionDescription(sdp=answer["sdp"], type=answer["type"])
            )
            for cand in pending:
                await c.patch(
                    f"{base}/v1/voice/ice", json={"pc_id": answer["pc_id"], "candidates": [cand]}
                )

            try:
                await asyncio.wait_for(connected.wait(), timeout=15.0)
            finally:
                print("peer states:", states)
            assert pc.connectionState == "connected", states

            # --- the acceptance chain -------------------------------------------------
            # 1. canned audio crossed the peer connection and hit the STT service.
            await wait_until(
                lambda: stt.audio_bytes > 20_000,
                "canned WAV bytes reaching the server-side STT service",
            )
            # 2. its transcript drove the engine through the stub LLM.
            await wait_until(
                lambda: any(
                    CANNED_TRANSCRIPT in str(p.get("text", "")) for p in sink.of("user_message")
                ),
                f"transcript {CANNED_TRANSCRIPT!r} stored as user_message",
            )
            # 3. the engine changed graph nodes on the transcript's edge condition.
            await wait_until(
                lambda: (
                    any(e["edge_id"] == "e2" for e in sink.of("edge"))
                    and sink.of("node_enter")[-1]["node_id"] == "a2"
                ),
                "node change to a2 via edge e2",
            )
            # 4. the reply was rewritten by the pronunciation dictionary before
            #    synthesis, and its audio reached the client peer over WebRTC.
            await wait_until(
                lambda: any(REPLY_SAY in t for t in tts.texts),
                f"pronunciation rewrite ({REPLY_TERM!r} -> {REPLY_SAY!r}) at the TTS input",
            )
            assert all(REPLY_TERM not in t for t in tts.texts if REPLY_SAY in t)
            await wait_until(lambda: len(received_audio) >= 1, "agent audio at the client peer")
            # 5. the T-6 latency/speaking-state events closed the turn in the sink.
            await wait_until(
                lambda: sink.of("turn_latency"), "turn_latency stored on the event sink"
            )
    finally:
        if pc is not None:
            await pc.close()
        await main.voice.close_all()
        server.should_exit = True
        await serve

    # --- the stored event timeline (AC-10) ---------------------------------------------
    kinds = sink.kinds()
    assert "user_message" in kinds and "assistant_message" in kinds
    assert "edge" in kinds and "node_enter" in kinds

    lat = sink.of("turn_latency")[-1]
    assert lat["speech_end_ts"] <= lat["first_audio_ts"]
    assert 0.0 <= lat["e2e_ms"] < 15_000.0
    assert lat["llm_ms"] is not None and lat["llm_ms"] >= 0.0
    assert lat["tts_ms"] is not None and lat["tts_ms"] >= 0.0

    user_states = [p["state"] for p in sink.of("user_speaking")]
    assert user_states[:2] == ["started", "stopped"]  # VAD saw the canned speech
    started, stopped = sink.of("speaking_started"), sink.of("speaking_stopped")
    # The stub LLM streams word-by-word, so synthesis boundaries are per chunk;
    # the real invariant is bracketing: speaking never stops before it starts,
    # and the canned turn produced a greeting + reply worth of speech.
    assert len(started) >= 2 and len(stopped) >= 1
    depth = 0
    for k in kinds:
        if k == "speaking_started":
            depth += 1
        elif k == "speaking_stopped":
            depth -= 1
        assert depth >= 0, "speaking_stopped without a speaking_started"
    i = kinds.index("turn_latency")
    assert kinds[i - 1] == "speaking_stopped"  # the turn closed on its TTS stop

    # assistant messages carry the engine text; the TTS spy saw the rewritten form.
    assert any(REPLY_TERM in str(p.get("text", "")) for p in sink.of("assistant_message")), (
        "stored timeline keeps the original text"
    )
    assert any("Hello there." in t for t in tts.texts)

    # Hang-up closed the OVAS session and stored the T-7 recording.
    assert "ended" in kinds
    assert len(sink.end_calls) == 1 and sink.end_calls[0]["outcome"]
    assert len(sink.recordings) == 1 and sink.recordings[0] > 44  # WAV header + audio

    for _ in range(50):
        if not main.voice.active():
            break
        await asyncio.sleep(0.1)
    assert main.voice.active() == []


def test_t10_bench_script_is_importable_and_ci_guarded() -> None:
    """CI may only import/parse ``scripts/voice_bench.py`` (never run it)."""
    import importlib.util

    path = Path(__file__).resolve().parents[3] / "scripts" / "voice_bench.py"
    assert path.exists(), f"missing bench script at {path}"
    spec_ = importlib.util.spec_from_file_location("voice_bench", path)
    assert spec_ is not None and spec_.loader is not None
    mod = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(mod)  # import must have no side effects
    for fn in (
        "main",
        "percentile",
        "measure_chain",
        "offline_default_install",
        "bench_spec",
        "run_streamed",
    ):
        assert callable(getattr(mod, fn)), f"voice_bench.{fn} missing"
    assert mod.percentile([100.0, 200.0, 300.0], 50) == 200.0
    # The streamed mode's spec payload must validate as an AgentSpec.
    AgentSpec.model_validate(mod.bench_spec())
