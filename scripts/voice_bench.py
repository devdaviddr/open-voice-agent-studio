#!/usr/bin/env python3
"""Voice bench: measured NFR-1 / NFR-2 evidence for voice/1.0.0 (T-10, #104).

Two NFR-1 modes:

- sequential (default): replays the canned caller WAV against the local
  compose provider stack and prints per-provider durations plus the sum of the
  chain (speech-end -> STT -> LLM -> TTS first audio). An upper bound: it
  ignores streaming overlap but needs no runtime.
- streamed (``--streamed``): the REAL production interval. Serves the actual
  runtime ASGI app locally, streams the canned WAV through a real WebRTC
  session, and reads the T-6 ``turn_latency`` events (UserStoppedSpeakingFrame
  -> first agent audio) straight from the session's event stream. Providers are
  real (whisper/kokoro adapters + an OpenAI-compatible LLM); only the API
  control plane is stubbed in-process. This is the ground-truth number for
  NFR-1.

NFR-1 (voice/1.0.0, adopted from product OQ-1): p50 speech-end -> first audio
<= 1500 ms on the local-provider reference machine.

NFR-2 evidence (sequential mode): the default install completes offline with
no API keys (FR-10 / product NFR-2) — the compose stack's default URLs and the
runtime's own defaults are loopback / compose-internal only — and the
concurrency leg runs ``--concurrency`` full chains in parallel and reports the
p50 under load (spec NFR-2 provisional: >= 5 concurrent).

Provider overrides (both modes): --stt-url / --tts-url; streamed mode also
takes --llm-base-url / --llm-model (any OpenAI-compatible server), so the LLM
leg can be pointed at another machine — label such runs honestly (e.g.
"GPU LLM + CPU STT/TTS hybrid"), they are not the reference-machine number.

NEVER runs in CI (AC-10): pytest only imports this module and asserts the CI
guard (see services/runtime/tests/test_voice_t10_ci_e2e.py); ``main`` refuses
to measure when the CI environment variable is set. Run it locally:

    uv run python scripts/voice_bench.py [--json] [--iterations 5]
    uv run python scripts/voice_bench.py --streamed [--json] [--iterations 5]

Numbers land in the PR body, and misses are reported as misses (plan §6:
measured, not tuned around).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
import wave
from array import array
from pathlib import Path
from typing import Any

import httpx

REPO = Path(__file__).resolve().parent.parent
DEFAULT_AUDIO = REPO / "services" / "runtime" / "tests" / "fixtures" / "canned_caller.wav"
DEFAULT_TEXT = "I will transfer you to a human now. Anything else I can help with?"

# NFR-1 (voice/1.0.0, adopted from product OQ-1): p50 speech-end -> first audio.
NFR1_TARGET_MS = 1500.0
# NFR-2 (provisional, OQ-2): >= 5 concurrent sessions on one runtime process.
NFR2_CONCURRENCY = 5

DEFAULT_STT_URL = "http://localhost:8003"
DEFAULT_TTS_URL = "http://localhost:8002"
DEFAULT_LLM_URL = "http://localhost:11434"

# Streamed mode: the LLM goes through the production OpenAI-compatible client,
# so its base URL is the API root (note the /v1 on both defaults).
DEFAULT_LLM_BASE_URL = "http://localhost:11434/v1"
DEFAULT_LLM_MODEL = "qwen3.5:9b"


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolated percentile (inclusive), matching the usual p50/p95."""
    if not values:
        raise ValueError("percentile of an empty list")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q / 100.0
    lo, frac = int(pos), pos - int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * frac


def stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    return {
        "n": len(values),  # type: ignore[dict-item]
        "p50_ms": round(percentile(values, 50), 1),
        "p95_ms": round(percentile(values, 95), 1),
        "min_ms": round(min(values), 1),
        "max_ms": round(max(values), 1),
    }


async def stt_call(client: httpx.AsyncClient, url: str, wav: bytes) -> tuple[float, str]:
    """Whisper STT (POST /stt, WAV body): (duration_ms, transcript)."""
    t0 = time.perf_counter()
    r = await client.post(
        f"{url}/stt", params={"language": "en"}, content=wav, headers={"content-type": "audio/wav"}
    )
    r.raise_for_status()
    dur = (time.perf_counter() - t0) * 1000.0
    return dur, str(r.json().get("text", "")).strip()


async def llm_call(client: httpx.AsyncClient, url: str, user_text: str) -> float:
    """Ollama chat (non-streaming, one agent turn): duration_ms.

    ``think: false`` + a short max output: a voice turn is one spoken sentence,
    and qwen3.5's thinking trace would otherwise dwarf the whole voice chain
    (a cold thinking call measured 249 s on this box — see the T-10 PR body).
    """
    t0 = time.perf_counter()
    r = await client.post(
        f"{url}/api/chat",
        json={
            "model": os.environ.get("OVAS_DEFAULT_LLM_MODEL", "qwen3.5:9b"),
            "think": False,
            "options": {"num_predict": 160},
            "messages": [
                {
                    "role": "system",
                    "content": "You are a voice agent. Answer in one short sentence.",
                },
                {"role": "user", "content": user_text or "I want a human please."},
            ],
            "stream": False,
        },
    )
    r.raise_for_status()
    return (time.perf_counter() - t0) * 1000.0


async def tts_call(client: httpx.AsyncClient, url: str, text: str) -> tuple[float, int]:
    """Kokoro TTS (POST /tts): (duration_ms, wav bytes) — first audio is available
    when the response body arrives (the provider computes the whole clip first)."""
    t0 = time.perf_counter()
    r = await client.post(
        f"{url}/tts", json={"text": text, "voice": "af_heart", "speed": 1.0, "lang": "en-us"}
    )
    r.raise_for_status()
    dur = (time.perf_counter() - t0) * 1000.0
    return dur, len(r.content)


async def measure_chain(
    stt_url: str, tts_url: str, llm_url: str | None, wav: bytes
) -> dict[str, float]:
    """One NFR-1 chain: speech-end (t0) -> STT -> LLM -> TTS first audio."""
    async with httpx.AsyncClient(timeout=300.0) as client:
        t0 = time.perf_counter()
        stt_ms, transcript = await stt_call(client, stt_url, wav)
        llm_ms = 0.0
        if llm_url:
            llm_ms = await llm_call(client, llm_url, transcript)
        tts_ms, _ = await tts_call(client, tts_url, DEFAULT_TEXT)
        e2e_ms = (time.perf_counter() - t0) * 1000.0
    return {"stt_ms": stt_ms, "llm_ms": llm_ms, "tts_ms": tts_ms, "e2e_ms": e2e_ms}


async def llm_is_up(llm_url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            r = await client.get(f"{llm_url}/api/tags")
            return r.status_code == 200
    except httpx.HTTPError:
        return False


def offline_default_install() -> dict[str, Any]:
    """FR-10/NFR-2: the default install needs no external network and no API keys.

    Classifies every URL the shipped defaults reference (docker-compose.yml
    env defaults + the runtime Settings defaults) as local or external. Local =
    loopback, host.docker.internal, or a service defined in the same compose
    file. Any external host or required external API key fails the verdict.
    """
    compose = (REPO / "docker-compose.yml").read_text()
    local_services = set(re.findall(r"^  ([a-z][a-z0-9-]*):\n", compose, re.MULTILINE))
    urls = set(re.findall(r"https?://[A-Za-z0-9._-]+(?::\d+)?", compose))
    # runtime/pydantic defaults that production configs inherit when unset
    runtime_src = REPO / "services" / "runtime" / "src" / "ovas_runtime" / "config.py"
    urls.update(re.findall(r"https?://[A-Za-z0-9._-]+(?::\d+)?", runtime_src.read_text()))

    def host_of(u: str) -> str:
        return re.sub(r"^https?://", "", u).split(":")[0]

    allowed = {"localhost", "host.docker.internal"} | local_services
    external = sorted(
        u for u in urls if host_of(u) not in allowed and not host_of(u).startswith("127.")
    )
    keys_required = re.findall(
        r"^\s*(?:[-\s]*)?([A-Z][A-Z0-9_]*API_KEY[A-Z0-9_]*):\s*(?!\$\{[A-Z_]+:-)[^\s]}",
        compose,
        re.MULTILINE,
    )
    return {
        "default_urls": sorted(urls),
        "external_hosts": external,
        "external_hosts_ok": not external,
        "required_external_api_keys": keys_required,
        "no_required_api_keys_ok": not keys_required,
    }


# --- streamed mode: NFR-1 ground truth through live runtime sessions --------------------


AGENT_PROMPT = "You are a voice agent. Answer in one short sentence."
AGENT_GREETING = "Hello! How can I help you today?"


def bench_spec() -> dict[str, Any]:
    """Minimal one-agent-step graph, as the runtime receives it in a session payload.

    Plain dicts (no pydantic at import time — this module must stay cheap to
    import in CI): the runtime validates them as an AgentSpec per offer. High
    turn sensitivity so the short canned WAV reliably opens a user turn; a
    greeting on the start node so each session mirrors a real call opening.
    """
    pos = {"x": 0.0, "y": 0.0}
    return {
        "settings": {
            "prompt": AGENT_PROMPT,
            "first_message": AGENT_GREETING,
            "turn": {"sensitivity": "high"},
        },
        "pronunciation": [],
        "graph": {
            "nodes": [
                {
                    "id": "start",
                    "type": "start",
                    "position": pos,
                    "data": {"first_message": AGENT_GREETING},
                },
                {
                    "id": "agent",
                    "type": "agent_step",
                    "position": pos,
                    "data": {
                        "label": "Agent",
                        "prompt": "Answer the caller in one short sentence.",
                    },
                },
            ],
            "edges": [{"id": "e1", "source": "start", "target": "agent"}],
        },
    }


def _read_wav_pcm16(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as reader:
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
            raise SystemExit("bench audio must be mono s16 PCM")
        return reader.readframes(reader.getnframes()), reader.getframerate()


def _resample_pcm16(pcm: bytes, src: int, dst: int) -> bytes:
    """Linear-interpolated mono PCM16 resample (stdlib-only; bench audio is tiny)."""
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


class SessionSink:
    """Records the event stream one live session pushes to the API (stubbed)."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.end_calls: list[dict[str, Any]] = []
        self.recordings: list[int] = []

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [e["payload"] for e in self.events if e["type"] == kind]

    def kinds(self) -> list[str]:
        return [e["type"] for e in self.events]


async def streamed_providers_up(args: argparse.Namespace) -> list[str]:
    """Streamed mode needs ALL providers up (no auto-skip): returns problems."""
    problems: list[str] = []
    async with httpx.AsyncClient(timeout=6.0) as client:
        for url, name in ((args.stt_url, "whisper STT"), (args.tts_url, "kokoro TTS")):
            try:
                r = await client.get(f"{url}/health")
                if r.status_code != 200:
                    problems.append(f"{name} at {url}: HTTP {r.status_code}")
            except httpx.HTTPError as e:
                problems.append(f"{name} at {url}: {e}")
        headers = {"authorization": f"Bearer {args.llm_api_key}"} if args.llm_api_key else {}
        try:
            r = await client.get(f"{args.llm_base_url}/models", headers=headers)
            # Ollama/Strata answer 200 here; anything else (incl. 401) is a problem.
            if r.status_code != 200:
                problems.append(
                    f"LLM {args.llm_model} at {args.llm_base_url}: HTTP {r.status_code}"
                    " (check --llm-api-key)"
                )
        except httpx.HTTPError as e:
            problems.append(f"LLM at {args.llm_base_url}: {e}")
    return problems


async def run_streamed(args: argparse.Namespace) -> int:
    """Measure the real NFR-1 interval through live runtime voice sessions.

    Serves the production runtime ASGI app on a loopback port (no second
    container), drives real aiortc peer connections streaming the canned WAV,
    and reads the T-6 ``turn_latency`` payload (speech_end_ts -> first_audio_ts
    and the stt/llm/tts breakdown) off each session's event stream. The media
    path is 100% production code: whisper/kokoro adapters from OVAS_STT_URL /
    OVAS_TTS_URL and the engine's OpenAI-compatible LLM from the session
    payload; only the API control plane (session fetch, events, end, recording
    upload) is stubbed in-process — the bench needs no control plane, just a
    measurement surface.
    """
    if problems := await streamed_providers_up(args):
        for p in problems:
            print(f"voice_bench streamed: {p}", file=sys.stderr)
        return 1

    # Set before any ovas_runtime import: get_settings() is cached once read.
    os.environ["OVAS_STT_URL"] = args.stt_url
    os.environ["OVAS_TTS_URL"] = args.tts_url

    import contextlib
    import uuid
    from fractions import Fraction

    import uvicorn
    from aiortc import AudioStreamTrack, RTCPeerConnection, RTCSessionDescription
    from av import AudioFrame

    from ovas_core.spec import AgentSpec
    from ovas_core.tokens import sign_session
    from ovas_runtime import main as runtime
    from ovas_runtime.api_client import ApiClient
    from ovas_runtime.config import get_settings

    AgentSpec.model_validate(bench_spec())  # fail fast, before any session

    if args.stt_segmented_shim:
        # Known gap on develop: WhisperSTTAdapter inherits pipecat's streaming
        # STTService, so whisper is called once per 20 ms audio chunk and no
        # turn-scoped transcript ever lands (measured: 1,321 POSTs in one call).
        # The bench-side rebase below puts the same run_stt behind pipecat 1.18's
        # SegmentedSTTService (the batch-provider pattern) so turns can close.
        # Nothing in the shipped runtime is modified.
        from pipecat.services.stt_service import SegmentedSTTService

        from ovas_runtime.pipeline import session as runtime_session
        from ovas_runtime.pipeline.adapters import WhisperSTTAdapter

        class SegmentedWhisperAdapter(SegmentedSTTService, WhisperSTTAdapter):
            """Whisper run_stt re-based on the batch-STT base (raw PCM segments)."""

            @property
            def wants_wav_segments(self) -> bool:
                return False  # run_stt wraps WAV itself; avoid double-wrap

        real_services = runtime_session.production_services

        def shim_services() -> tuple[Any, Any]:
            _, tts = real_services()
            return SegmentedWhisperAdapter(base_url=get_settings().stt_url), tts

        runtime_session.production_services = shim_services

    llm_payload: dict[str, Any] = {"base_url": args.llm_base_url, "model": args.llm_model}
    if args.llm_api_key:
        llm_payload["api_key"] = args.llm_api_key
    if args.llm_reasoning_effort:
        llm_payload["reasoning_effort"] = args.llm_reasoning_effort

    def session_payload() -> dict[str, Any]:
        return {
            "ended": False,
            "spec": bench_spec(),
            "llm": llm_payload,
            "tools": {},
            "variables": {},
        }

    class CannedTrack(AudioStreamTrack):
        """Streams the canned WAV (silent pre-roll, then trailing silence).

        Same rig as the CI e2e: the pre-roll lets the greeting drain before the
        caller speaks; the trailing silence closes the VAD turn like a pause.
        """

        _start: float
        _timestamp: int

        def __init__(self, pcm48: bytes, pre_roll_secs: float) -> None:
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

    sinks: dict[str, SessionSink] = {}

    async def api_session(self: ApiClient, session_id: str) -> dict[str, Any]:
        return session_payload()

    async def api_events(self: ApiClient, session_id: str, events: list[dict[str, Any]]) -> None:
        sinks.setdefault(session_id, SessionSink()).events.extend(events)

    async def api_end(self: ApiClient, session_id: str, body: dict[str, Any]) -> None:
        sinks.setdefault(session_id, SessionSink()).end_calls.append(body)

    async def api_upload(self: ApiClient, session_id: str, rec: bytes) -> None:
        sinks.setdefault(session_id, SessionSink()).recordings.append(len(rec))

    originals = {
        name: getattr(ApiClient, name) for name in ("session", "events", "end", "upload_recording")
    }
    for name, fn in (
        ("session", api_session),
        ("events", api_events),
        ("end", api_end),
        ("upload_recording", api_upload),
    ):
        setattr(ApiClient, name, fn)

    pcm, rate = _read_wav_pcm16(Path(args.audio))
    pcm48 = _resample_pcm16(pcm, rate, 48_000)

    config = uvicorn.Config(
        runtime.app, host="127.0.0.1", port=0, log_level="warning", timeout_graceful_shutdown=3
    )
    server = uvicorn.Server(config)
    serve = asyncio.create_task(server.serve())
    turns: list[dict[str, Any]] = []
    failures: list[str] = []
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"

        async def one_session(sid: str, deadline: float) -> dict[str, Any] | None:
            """One full live call; returns the turn_latency payload or None."""
            token = sign_session(sid, get_settings().internal_key)
            pc = RTCPeerConnection()
            pc.addTrack(CannedTrack(pcm48, args.pre_roll))

            @pc.on("track")
            async def _got_track(recv_track: Any) -> None:
                if recv_track.kind == "audio":
                    with contextlib.suppress(Exception):
                        while True:
                            await recv_track.recv()

            connected = asyncio.Event()
            states: list[str] = []

            @pc.on("connectionstatechange")
            async def _state() -> None:
                states.append(pc.connectionState)
                if pc.connectionState in ("connected", "failed", "closed"):
                    connected.set()

            pending: list[dict[str, Any]] = []
            answer: dict[str, str] = {}
            try:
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
                        raise RuntimeError(f"offer rejected {r.status_code}: {r.text[:300]}")
                    answer.update(r.json())
                    await pc.setRemoteDescription(
                        RTCSessionDescription(sdp=answer["sdp"], type=answer["type"])
                    )
                    for cand in pending:
                        await c.patch(
                            f"{base}/v1/voice/ice",
                            json={"pc_id": answer["pc_id"], "candidates": [cand]},
                        )

                    try:
                        await asyncio.wait_for(connected.wait(), timeout=20.0)
                    except TimeoutError:
                        raise RuntimeError(f"peer never connected: {states}") from None
                    if pc.connectionState != "connected":
                        raise RuntimeError(f"peer failed: {states}")

                    async def _poll() -> dict[str, Any] | None:
                        while True:
                            lat = sinks.get(sid, SessionSink()).of("turn_latency")
                            if lat:
                                return lat[-1]
                            await asyncio.sleep(0.1)

                    try:
                        lat = await asyncio.wait_for(_poll(), timeout=deadline)
                    except TimeoutError:
                        return None
                    user_msgs = sinks[sid].of("user_message")
                    if lat is not None and user_msgs:
                        lat["transcript"] = str(user_msgs[-1].get("text", ""))[:120]
                    return lat
            finally:
                with contextlib.suppress(Exception):
                    await pc.close()
                # Let the server tear this session down before the next one.
                for _ in range(100):
                    if not runtime.voice.active():
                        break
                    await asyncio.sleep(0.1)

        # Warmup (provider + model caches), then the measured sessions.
        warm_sid = str(uuid.uuid4())
        warm = await one_session(warm_sid, args.warmup_deadline)
        if warm is None:
            kinds = sinks.get(warm_sid, SessionSink()).kinds()
            print(
                f"voice_bench streamed: warmup session produced no turn_latency (events: {kinds})",
                file=sys.stderr,
            )
            return 1
        for i in range(args.iterations):
            sid = str(uuid.uuid4())
            try:
                lat = await one_session(sid, args.turn_deadline)
            except RuntimeError as e:
                failures.append(f"session {i + 1}: {e}")
                continue
            if lat is None:
                kinds = sinks.get(sid, SessionSink()).kinds()
                failures.append(f"session {i + 1}: no turn_latency (events: {kinds})")
                continue
            turns.append(lat)
    finally:
        with contextlib.suppress(Exception):
            await runtime.voice.close_all()
        server.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(serve, timeout=10.0)
        for name, fn in originals.items():
            setattr(ApiClient, name, fn)

    report: dict[str, Any] = {
        "mode": "streamed",
        "providers": {
            "stt": args.stt_url,
            "tts": args.tts_url,
            "stt_mode": "segmented-shim" if args.stt_segmented_shim else "shipped",
            # api_key never lands in a report artifact.
            "llm": {k: "[REDACTED]" if k == "api_key" else v for k, v in llm_payload.items()},
        },
        "audio": str(args.audio),
        "sessions_requested": args.iterations,
        "warmup_sessions": 1,
        "turn_sensitivity": "high",
        "turns": turns,
        "failures": failures,
    }
    legs: dict[str, list[float]] = {}
    for key in ("stt_ms", "llm_ms", "tts_ms", "e2e_ms"):
        vals = [float(t[key]) for t in turns if t.get(key) is not None]
        if vals:
            legs[key[:-3]] = vals
    nfr1: dict[str, Any] = {k: stats(v) for k, v in legs.items()}
    if "e2e" in legs:
        nfr1["target_ms"] = NFR1_TARGET_MS
        nfr1["met"] = stats(legs["e2e"])["p50_ms"] <= NFR1_TARGET_MS
    else:
        nfr1["met"] = False
    report["nfr1_streamed"] = nfr1
    if args.note:
        report["note"] = args.note

    if args.json:
        print(json.dumps(report, indent=2))
        return 0 if turns else 1

    print(
        f"streamed: {len(turns)}/{args.iterations} live sessions (+1 warmup), turn sensitivity=high"
    )
    llm_desc = f"{llm_payload['model']} @ {llm_payload['base_url']}"
    if args.llm_reasoning_effort:
        llm_desc += f" (reasoning_effort={args.llm_reasoning_effort})"
    print(f"providers: stt {args.stt_url}  tts {args.tts_url}  llm {llm_desc}")
    print()
    w = 26
    print(f"{'stage':<{w}}{'n':>4}{'p50 ms':>10}{'p95 ms':>10}{'min':>10}{'max':>10}")
    labels = {
        "stt_ms": "whisper STT leg (T-6)",
        "llm_ms": "engine LLM leg (T-6)",
        "tts_ms": "kokoro TTS leg (T-6)",
        "e2e_ms": "turn e2e (NFR-1)",
    }
    for key in ("stt_ms", "llm_ms", "tts_ms", "e2e_ms"):
        s = nfr1.get(key[:-3])
        if not s:
            print(f"{labels[key]:<{w}}   (no values)")
            continue
        print(
            f"{labels[key]:<{w}}{s['n']:>4}{s['p50_ms']:>10.1f}{s['p95_ms']:>10.1f}"
            f"{s['min_ms']:>10.1f}{s['max_ms']:>10.1f}"
        )
    print()
    for t in turns:
        print(f"  turn: e2e {t['e2e_ms']:8.1f} ms  transcript: {t.get('transcript', '?')!r}")
    if failures:
        print()
        for f in failures:
            print(f"  FAILED {f}")
    if "e2e" in legs:
        p50 = stats(legs["e2e"])["p50_ms"]
        verdict = "MET" if p50 <= NFR1_TARGET_MS else "MISS"
        print(
            f"\nNFR-1 streamed: speech-end -> first agent audio p50 {p50:.0f} ms "
            f"(target <= {NFR1_TARGET_MS:.0f} ms): {verdict}"
        )
    else:
        print("\nNFR-1 streamed: NO turn_latency measured (see failures)")
    if args.note:
        print(f"note: {args.note}")
    return 0 if turns else 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Voice bench: measured NFR-1/NFR-2 evidence (T-10)")
    p.add_argument(
        "--iterations", type=int, default=5, help="measured NFR-1 chains (after 1 warmup)"
    )
    p.add_argument(
        "--concurrency", type=int, default=NFR2_CONCURRENCY, help="NFR-2 parallel chains"
    )
    p.add_argument("--stt-url", default=DEFAULT_STT_URL)
    p.add_argument("--tts-url", default=DEFAULT_TTS_URL)
    p.add_argument("--llm-url", default=DEFAULT_LLM_URL, help="Ollama root; auto-skipped when down")
    p.add_argument("--no-llm", action="store_true", help="skip the LLM leg even when Ollama is up")
    p.add_argument(
        "--audio", default=str(DEFAULT_AUDIO), help="canned caller WAV (end-of-speech = t0)"
    )
    p.add_argument("--skip-concurrency", action="store_true")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    # --- streamed mode (real NFR-1 interval via live runtime sessions) ---
    p.add_argument(
        "--streamed",
        action="store_true",
        help="measure NFR-1 through live runtime WebRTC sessions with real providers",
    )
    p.add_argument(
        "--llm-base-url",
        default=DEFAULT_LLM_BASE_URL,
        help="OpenAI-compatible API root for streamed mode (note the /v1)",
    )
    p.add_argument("--llm-model", default=DEFAULT_LLM_MODEL, help="model for streamed mode")
    p.add_argument(
        "--stt-segmented-shim",
        action="store_true",
        help="run whisper through pipecat's SegmentedSTTService (bench-side rebase; "
        "the shipped adapter requests per audio chunk and never closes a turn)",
    )
    p.add_argument(
        "--llm-reasoning-effort",
        default="none",
        help="reasoning_effort sent to the LLM ('' omits; 'none' disables thinking)",
    )
    p.add_argument(
        "--llm-api-key",
        default=os.environ.get("OVAS_BENCH_LLM_API_KEY"),
        help="bearer token for --llm-base-url (e.g. a Strata key)",
    )
    p.add_argument(
        "--pre-roll",
        type=float,
        default=2.5,
        help="silent seconds before the canned caller speaks (greeting drain)",
    )
    p.add_argument(
        "--warmup-deadline",
        type=float,
        default=240.0,
    )
    p.add_argument("--turn-deadline", type=float, default=120.0)
    p.add_argument(
        "--note", default=None, help="caveat printed with the table (e.g. hybrid-tier labels)"
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)

    # AC-10 guard: this bench measures real providers, so CI must never run it.
    if os.environ.get("CI"):
        print("voice_bench: refusing to run in CI (T-10 guard; run locally)", file=sys.stderr)
        return 0

    if args.streamed:
        return asyncio.run(run_streamed(args))

    wav = Path(args.audio).read_bytes()
    report: dict[str, Any] = {
        "targets": {"nfr1_p50_target_ms": NFR1_TARGET_MS, "nfr2_concurrency": NFR2_CONCURRENCY},
        "providers": {"stt": args.stt_url, "tts": args.tts_url, "llm": None},
    }

    llm_url: str | None = None if args.no_llm else args.llm_url
    if llm_url and not asyncio.run(llm_is_up(llm_url)):
        print(
            f"voice_bench: LLM at {llm_url} not up — measuring STT+TTS, LLM leg skipped",
            file=sys.stderr,
        )
        report["providers"]["llm"] = None
        llm_url = None
    else:
        report["providers"]["llm"] = llm_url

    for url, name in ((args.stt_url, "whisper STT"), (args.tts_url, "kokoro TTS")):
        try:
            r = httpx.get(f"{url}/health", timeout=4.0)
            assert r.status_code == 200
        except Exception as e:
            print(f"voice_bench: {name} at {url} unreachable: {e}", file=sys.stderr)
            return 1

    # Warmup (provider caches), then the measured NFR-1 chains.
    asyncio.run(measure_chain(args.stt_url, args.tts_url, llm_url, wav))
    chains = [
        asyncio.run(measure_chain(args.stt_url, args.tts_url, llm_url, wav))
        for _ in range(args.iterations)
    ]

    legs: dict[str, list[float]] = {"stt": [], "llm": [], "tts": [], "e2e": []}
    for c in chains:
        for k, v in c.items():
            legs[k[:-3]].append(v)  # stt_ms -> stt
    nfr1: dict[str, Any] = {k: stats(v) for k, v in legs.items() if v}
    e2e_p50 = nfr1["e2e"]["p50_ms"]
    nfr1["target_ms"] = NFR1_TARGET_MS
    nfr1["met"] = e2e_p50 <= NFR1_TARGET_MS
    report["nfr1"] = nfr1

    # NFR-2: full chains in parallel on the one local stack, p50 under load.
    if not args.skip_concurrency:

        async def _parallel() -> list[dict[str, float]]:
            async with asyncio.TaskGroup() as tg:
                tasks = [
                    tg.create_task(measure_chain(args.stt_url, args.tts_url, llm_url, wav))
                    for _ in range(args.concurrency)
                ]
            return [t.result() for t in tasks]

        loaded = asyncio.run(_parallel())
        report["nfr2_concurrency"] = {
            "concurrency": args.concurrency,
            "e2e": stats([c["e2e_ms"] for c in loaded]),
        }
    report["nfr2_offline"] = offline_default_install()

    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    w = 26
    print(f"{'stage':<{w}}{'n':>4}{'p50 ms':>10}{'p95 ms':>10}{'min':>10}{'max':>10}")
    labels = {
        "stt": "whisper STT (base)",
        "llm": "ollama LLM (turn)",
        "tts": "kokoro TTS",
        "e2e": "chain e2e (NFR-1)",
    }
    for k in ("stt", "llm", "tts", "e2e"):
        s = report["nfr1"].get(k)
        if not s:
            print(f"{labels[k]:<{w}}   (skipped: LLM not up)" if k == "llm" else "")
            continue
        print(
            f"{labels[k]:<{w}}{s['n']:>4}{s['p50_ms']:>10.1f}{s['p95_ms']:>10.1f}"
            f"{s['min_ms']:>10.1f}{s['max_ms']:>10.1f}"
        )
    verdict = "MET" if report["nfr1"]["met"] else "MISS"
    print(
        f"\nNFR-1: speech-end -> first audio p50 {e2e_p50:.0f} ms "
        f"(target <= {NFR1_TARGET_MS:.0f} ms): {verdict}"
    )
    if "nfr2_concurrency" in report:
        c = report["nfr2_concurrency"]
        print(
            f"NFR-2: {c['concurrency']} concurrent chains e2e p50 "
            f"{c['e2e']['p50_ms']:.0f} ms (provisional >= {NFR2_CONCURRENCY} sessions)"
        )
    off = report["nfr2_offline"]
    print(
        f"NFR-2 offline: default URLs all local: {off['external_hosts_ok']}; "
        f"no required API keys: {off['no_required_api_keys_ok']}"
    )
    if not off["external_hosts_ok"]:
        print(f"  external hosts: {off['external_hosts']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
