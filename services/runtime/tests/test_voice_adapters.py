"""T-3 (voice/1.0.0 FR-4): whisper/kokoro pipecat adapters over their HTTP APIs.

Hermetic: every provider call is answered by an httpx.MockTransport standing in for
stt-whisper / tts-kokoro — CI never touches the provider network (AC-10 rule).
"""

import asyncio
import contextlib
import io
import json
import wave

import httpx
from pipecat.frames.frames import (
    ErrorFrame,
    Frame,
    InputAudioRawFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.workers.runner import WorkerRunner

from ovas_runtime.pipeline.adapters import (
    DEFAULT_PCM_SAMPLE_RATE,
    KokoroTTSAdapter,
    WhisperSTTAdapter,
)

# pipecat's default wire format: PCM16 mono at 16 kHz.
PCM_16K = bytes(3200)  # 100 ms of silence


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _wav(pcm: bytes, sample_rate: int, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


async def _drain(gen) -> list[object]:
    return [frame async for frame in gen]


async def test_stt_passes_language_and_wraps_audio_as_wav() -> None:  # voice AC-9
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["language"] = request.url.params.get("language")
        seen["body"] = request.content
        return httpx.Response(
            200, json={"text": "hola mundo", "language": "es", "duration_ms": 400}
        )

    stt = WhisperSTTAdapter(
        base_url="http://stt-whisper:8003",
        client=_client(handler),
        settings=STTSettings(model="base", language="es"),
    )
    frames = await _drain(stt.run_stt(PCM_16K))

    assert seen["path"] == "/stt"
    assert seen["language"] == "es"  # AC-9: agent language reaches the STT request
    with wave.open(io.BytesIO(seen["body"]), "rb") as w:  # type: ignore[arg-type]
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (
            DEFAULT_PCM_SAMPLE_RATE,
            1,
            2,
        )
        assert w.readframes(w.getnframes()) == PCM_16K
    assert len(frames) == 1
    assert isinstance(frames[0], TranscriptionFrame)
    assert frames[0].text == "hola mundo"


async def test_stt_omits_language_param_when_unset() -> None:  # FR-4: auto-detect
    seen: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["language"] = request.url.params.get("language")
        return httpx.Response(200, json={"text": "hi", "language": "en", "duration_ms": 100})

    stt = WhisperSTTAdapter(client=_client(handler))
    frames = await _drain(stt.run_stt(PCM_16K))
    assert seen["language"] is None
    assert len(frames) == 1


async def test_stt_empty_transcript_yields_no_frames() -> None:  # FR-4
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "", "language": "en", "duration_ms": 50})

    stt = WhisperSTTAdapter(client=_client(handler), settings=STTSettings(language="en"))
    assert await _drain(stt.run_stt(PCM_16K)) == []


async def test_tts_payload_carries_voice_speed_language() -> None:  # voice FR-4, AC-9
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            content=_wav(PCM_16K, 24_000),
            headers={"content-type": "audio/wav"},
        )

    tts = KokoroTTSAdapter(
        base_url="http://tts-kokoro:8002",
        client=_client(handler),
        settings=TTSSettings(model="kokoro", voice="af_bella", language="es", extra={"speed": 1.5}),
    )
    frames = await _drain(tts.run_tts("hola", context_id="ctx-1"))

    payload = seen["payload"]
    assert seen["path"] == "/tts"
    assert isinstance(payload, dict)
    assert payload["text"] == "hola"
    assert payload["voice"] == "af_bella"  # AC-9 / FR-4: voice id flows through
    assert payload["speed"] == 1.5  # FR-4: speed flows through
    assert payload["lang"] == "es"  # AC-9: agent language reaches the TTS request
    assert len(frames) == 1
    audio = frames[0]
    assert isinstance(audio, TTSAudioRawFrame)
    assert audio.audio == PCM_16K
    assert audio.sample_rate == 24_000  # kokoro's wire rate, from the WAV header
    assert audio.num_channels == 1
    assert audio.context_id == "ctx-1"


async def test_tts_english_maps_to_espeak_locale() -> None:  # FR-4
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["lang"] = json.loads(request.content)["lang"]
        return httpx.Response(
            200, content=_wav(b"\x00\x00", 24_000), headers={"content-type": "audio/wav"}
        )

    tts = KokoroTTSAdapter(client=_client(handler), settings=TTSSettings(language="en"))
    await _drain(tts.run_tts("hello", context_id="ctx-2"))
    assert seen["lang"] == "en-us"  # AgentSpec default 'en' -> kokoro espeak locale


async def test_tts_provider_error_logs_error_frame_and_survives() -> None:  # plan §6
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "Kokoro model files are missing"})

    tts = KokoroTTSAdapter(client=_client(handler))
    frames = await _drain(tts.run_tts("hello", context_id="ctx-3"))  # must not raise
    assert len(frames) == 1
    assert isinstance(frames[0], ErrorFrame)
    assert frames[0].fatal is False


async def test_stt_provider_error_logs_error_frame_and_survives() -> None:  # plan §6
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "The audio could not be decoded"})

    stt = WhisperSTTAdapter(client=_client(handler), settings=STTSettings(language="es"))
    frames = await _drain(stt.run_stt(PCM_16K))  # must not raise
    assert len(frames) == 1
    assert isinstance(frames[0], ErrorFrame)
    assert frames[0].fatal is False


async def test_mid_session_language_and_speed_updates_apply() -> None:
    """FR-4 node-override groundwork: settings re-read per call, not frozen at ctor."""
    seen: list[dict[str, object]] = []

    def tts_handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            content=_wav(b"\x01\x02", 24_000),
            headers={"content-type": "audio/wav"},
        )

    tts = KokoroTTSAdapter(
        client=_client(tts_handler),
        settings=TTSSettings(voice="af_heart", language="en", extra={"speed": 1.0}),
    )
    await _drain(tts.run_tts("hello", context_id="c1"))
    await tts._update_settings(TTSSettings(language="es", extra={"speed": 0.8}))
    await _drain(tts.run_tts("hola", context_id="c2"))
    assert seen[0]["lang"] == "en-us" and seen[0]["speed"] == 1.0
    assert seen[1]["lang"] == "es" and seen[1]["speed"] == 0.8

    stt_seen: list[str | None] = []

    def stt_handler(request: httpx.Request) -> httpx.Response:
        stt_seen.append(request.url.params.get("language"))
        return httpx.Response(200, json={"text": "x", "language": "en", "duration_ms": 1})

    stt = WhisperSTTAdapter(client=_client(stt_handler), settings=STTSettings(language="en"))
    await _drain(stt.run_stt(PCM_16K))
    await stt._update_settings(STTSettings(language="es"))
    await _drain(stt.run_stt(PCM_16K))
    assert stt_seen == ["en", "es"]


def test_adapters_default_to_compose_provider_urls() -> None:
    """OVAS_STT_URL / OVAS_TTS_URL defaults point at the compose services (AC-4)."""
    from ovas_runtime.config import get_settings

    settings = get_settings()
    assert settings.stt_url == "http://stt-whisper:8003"  # OVAS_STT_URL
    assert settings.tts_url == "http://tts-kokoro:8002"  # OVAS_TTS_URL
    assert WhisperSTTAdapter()._base_url == settings.stt_url
    assert KokoroTTSAdapter()._base_url == settings.tts_url


class _Sink(FrameProcessor):
    """Records every frame that reaches the end of a two-processor pipeline."""

    def __init__(self) -> None:
        super().__init__()
        self.frames: list[Frame] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        self.frames.append(frame)
        # Must forward: the worker only considers the pipeline started once the
        # StartFrame reaches the very end of it.
        await self.push_frame(frame, direction)


async def test_stt_transcribes_one_whole_vad_segment_not_per_chunk() -> None:
    """#117 regression: the live-call frame path, not a direct ``run_stt`` call.

    20 ms chunks between VAD started/stopped frames must produce exactly ONE
    whisper POST carrying the whole utterance (plus the base class's trailing
    silence), and one ``TranscriptionFrame``. With the old streaming
    ``STTService`` base every chunk hit ``run_stt`` (1,321 POSTs in a real
    session), no transcript ever arrived, and the turn never closed — no test
    at this level existed to catch that.
    """
    bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content)
        return httpx.Response(200, json={"text": "hello there", "duration_ms": 900})

    stt = WhisperSTTAdapter(
        base_url="http://stt-whisper:8003",
        client=_client(handler),
        sample_rate=DEFAULT_PCM_SAMPLE_RATE,
    )
    sink = _Sink()
    worker = PipelineWorker(
        Pipeline([stt, sink]),
        params=PipelineParams(enable_metrics=False),
        cancel_on_idle_timeout=False,
    )
    runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
    await runner.add_workers(worker)
    run_task = asyncio.create_task(runner.run())
    try:
        chunk = b"\x2a\x01" * 320  # 20 ms of PCM16 at 16 kHz
        await worker.queue_frames(
            [VADUserStartedSpeakingFrame()]
            + [
                InputAudioRawFrame(audio=chunk, sample_rate=DEFAULT_PCM_SAMPLE_RATE, num_channels=1)
                for _ in range(50)
            ]
            + [VADUserStoppedSpeakingFrame()]
        )
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5.0
        while not any(isinstance(f, TranscriptionFrame) for f in sink.frames):
            if loop.time() > deadline:
                raise AssertionError(
                    "no TranscriptionFrame; sink saw "
                    f"{[type(f).__name__ for f in sink.frames]!r}, "
                    f"{len(bodies)} /stt POST(s)"
                )
            await asyncio.sleep(0.05)
    finally:
        await runner.cancel()
        run_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await run_task  # join so no task outlives the test

    assert len(bodies) == 1, f"expected one POST for the utterance, got {len(bodies)}"
    with wave.open(io.BytesIO(bodies[0]), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (
            DEFAULT_PCM_SAMPLE_RATE,
            1,
            2,
        )
        pcm = w.readframes(w.getnframes())
    assert pcm.startswith(b"\x2a\x01" * 320)
    assert len(pcm) >= 50 * 640, "segment is shorter than the spoken chunks"
    transcript = next(f for f in sink.frames if isinstance(f, TranscriptionFrame))
    assert transcript.text == "hello there"
