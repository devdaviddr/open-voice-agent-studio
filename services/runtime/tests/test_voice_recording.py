"""Server-side recording of voice sessions (voice/1.0.0 FR-7, T-7; AC-8).

Hermetic per AC-10: known PCM goes in, a WAV with expected length and amplitude
comes out. No transport, no providers, no network — plus the close-path unit
that proves every voice session uploads its recording exactly once.
"""

import array
import asyncio
import contextlib
import io
import uuid
import wave
from typing import Any

from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
)
from pipecat.observers.base_observer import FramePushed
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.workers.runner import WorkerRunner

from ovas_runtime.pipeline.recording import MIX_SAMPLE_RATE, RecordingObserver, SessionRecorder
from ovas_runtime.pipeline.session import VoiceSession, VoiceSessionManager


def pcm16(value: int, n: int) -> bytes:
    return array.array("h", [value] * n).tobytes()


def decode(wav_bytes: bytes) -> tuple[array.array[int], int]:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        samples = array.array("h", w.readframes(w.getnframes()))
        return samples, w.getframerate()


def test_recording_mixes_both_tracks_at_clock_offsets_t7() -> None:
    """User and agent audio land in ONE mono WAV at their pipeline-clock offsets."""
    rec = SessionRecorder()
    rec.add_audio("user", pcm16(1000, 1600), 16_000, 5_000_000_000)  # 0.1 s of user audio
    # 0.2 s later, agent audio synthesised at kokoro's 24 kHz (resampled to 16k)
    rec.add_audio("agent", pcm16(2000, 2400), 24_000, 5_200_000_000)
    samples, rate = decode(rec.finish())
    assert rate == MIX_SAMPLE_RATE
    # 1600 user + 1600-sample gap + 2400*16/24 = 1600 agent samples
    assert samples == array.array("h", [1000] * 1600 + [0] * 1600 + [2000] * 1600)


def test_recording_saturates_overlapping_tracks_t7() -> None:
    """Barge-in (both talking at once) must never wrap around into noise."""
    rec = SessionRecorder()
    rec.add_audio("user", pcm16(30_000, 100), 16_000, 0)
    rec.add_audio("agent", pcm16(20_000, 100), 16_000, 0)
    samples, _ = decode(rec.finish())
    assert len(samples) == 100
    assert set(samples) == {32767}


def test_recording_empty_session_is_a_valid_empty_wav_t7() -> None:
    """FR-7 says every voice session has a recording: even a silent call gets one."""
    samples, rate = decode(SessionRecorder().finish())
    assert samples == array.array("h") and rate == MIX_SAMPLE_RATE


async def test_observer_captures_each_side_once_and_ignores_the_rest_t7() -> None:
    rec = SessionRecorder()
    obs = RecordingObserver(rec)
    src, dst = FrameProcessor(), FrameProcessor()

    async def push(frame: Frame, ts: int) -> None:
        await obs.on_push_frame(
            FramePushed(
                source=src,
                destination=dst,
                frame=frame,
                direction=FrameDirection.DOWNSTREAM,
                timestamp=ts,
                first_push=True,
            )
        )

    await push(InputAudioRawFrame(audio=pcm16(1000, 320), sample_rate=16_000, num_channels=1), 0)
    await push(
        TranscriptionFrame(text="not audio", user_id="u", timestamp="2026-01-01T00:00:00+00:00"),
        10,
    )
    await push(
        TTSAudioRawFrame(audio=pcm16(500, 480), sample_rate=24_000, num_channels=1), 20_000_000
    )
    assert rec.frame_count == 2
    samples, _ = decode(rec.finish())
    # user chunk then agent chunk (0.02 s offset), resampled: 320 + 480*2/3 = 640 samples
    assert len(samples) == 640


class Relay(FrameProcessor):
    """Minimal forwarding processor: pipecat processors must push frames on.

    Two of these stand in for the real transport/STT chain: enough for frames
    to travel a hop and light up the worker's observers.
    """

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)


async def test_worker_observer_records_live_pipeline_frames_t7() -> None:
    """The observer attaches through PipelineWorker(observers=...), the production way."""
    rec = SessionRecorder()
    worker = PipelineWorker(
        Pipeline([Relay(), Relay()]),
        params=PipelineParams(enable_metrics=False),
        cancel_on_idle_timeout=False,
        observers=[RecordingObserver(rec)],
    )
    runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
    task: asyncio.Task[Any] | None = None
    try:
        await runner.add_workers(worker)
        task = asyncio.create_task(runner.run())
        await worker.queue_frames(
            [
                InputAudioRawFrame(audio=pcm16(1000, 160), sample_rate=16_000, num_channels=1),
                TTSAudioRawFrame(audio=pcm16(700, 240), sample_rate=24_000, num_channels=1),
            ]
        )
        for _ in range(100):  # frames travel the pipeline async; poll the recorder
            if rec.frame_count == 2:
                break
            await asyncio.sleep(0.05)
    finally:
        await runner.cancel()
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    assert rec.frame_count == 2
    samples, rate = decode(rec.finish())
    assert rate == MIX_SAMPLE_RATE and len(samples) >= 160


# --- close path: every voice session uploads its recording exactly once ---------------


class _StubApiClient:
    def __init__(self) -> None:
        self.uploads: list[tuple[str, bytes]] = []

    async def upload_recording(self, session_id: str, wav: bytes) -> None:
        self.uploads.append((session_id, wav))

    async def aclose(self) -> None:
        pass


class _StubEngine:
    ended = True
    outcome = None  # engine without outcome: _end_api_session skips, upload still runs


class _StubEvents:
    async def flush(self) -> None:
        pass


class _StubConn:
    async def disconnect(self) -> None:
        pass


class _StubRunner:
    async def cancel(self) -> None:
        pass


async def test_session_close_uploads_mixed_recording_t7() -> None:
    """FR-7: hang-up stores the WAV through the internal API before teardown."""
    api = _StubApiClient()
    rec = SessionRecorder()
    rec.add_audio("user", pcm16(1000, 1600), 16_000, 0)
    rec.add_audio("agent", pcm16(1500, 1600), 24_000, 1_000_000_000)
    sid = str(uuid.uuid4())
    vs = VoiceSession(
        pc_id="pc1",
        session_id=sid,
        conn=_StubConn(),  # type: ignore[arg-type]
        worker=None,  # type: ignore[arg-type]
        runner=_StubRunner(),  # type: ignore[arg-type]
        api=api,  # type: ignore[arg-type]
        engine=_StubEngine(),  # type: ignore[arg-type]
        events=_StubEvents(),  # type: ignore[arg-type]
        recorder=rec,
    )
    mgr = VoiceSessionManager()
    mgr._sessions["pc1"] = vs
    await mgr._close("pc1", "hung_up")
    assert len(api.uploads) == 1
    uploaded_sid, wav = api.uploads[0]
    assert uploaded_sid == sid
    samples, rate = decode(wav)
    assert rate == MIX_SAMPLE_RATE
    # user track (1600) then agent track at +1 s: 1600*16/24 resampled at offset 16000
    assert len(samples) == 16_000 + (1600 * 16 // 24)
    assert samples[0] == 1000 and samples[16_999] == 1500
