"""Server-side recording of every voice session (voice/1.0.0 FR-7, T-7; AC-8).

One WAV per session mixing BOTH sides of the pipeline: user audio arrives as
``InputAudioRawFrame`` from the transport, agent audio as ``TTSAudioRawFrame``
from TTS. A :class:`RecordingObserver` taps each frame once (first push) into a
:class:`SessionRecorder`, which resamples each track to the mix rate, places it
at its pipeline-clock offset, and sums the tracks with saturation at close.

stdlib only (``wave`` + ``array``): no new dependency, and pipecat's
``soundfile<0.14`` pin is untouched. The mix rate is 16 kHz — the transport's
input rate; kokoro's 24 kHz output is resampled down (linear interpolation:
deterministic, and exact for constant signals, which keeps tests honest).
"""

import array
import io
import math
import sys
import wave

from pipecat.frames.frames import InputAudioRawFrame, TTSAudioRawFrame
from pipecat.observers.base_observer import BaseObserver, FramePushed

# The mix rate: transport input audio is 16 kHz; agent audio is resampled to it.
MIX_SAMPLE_RATE = 16_000


def _resample(samples: "array.array[int]", src: int, dst: int) -> "array.array[int]":
    """Linear-interpolation resampling (exact for constant signals)."""
    if src == dst or not samples:
        return samples
    up, down = dst // math.gcd(src, dst), src // math.gcd(src, dst)
    out_len = (len(samples) * up) // down
    out = array.array("h", bytes(out_len * 2))
    for i in range(out_len):
        pos = i * down / up
        j = int(pos)
        frac = pos - j
        a = samples[j]
        b = samples[j + 1] if j + 1 < len(samples) else a
        out[i] = int(a + (b - a) * frac)
    return out


def _sum_clamped(target: "array.array[int]", src: "array.array[int]") -> None:
    """Overlap-add ``src`` into ``target`` (``target`` is at least as long)."""
    for i, v in enumerate(src):
        s = target[i] + v
        target[i] = -32768 if s < -32768 else 32767 if s > 32767 else s


class SessionRecorder:
    """Mixes user and agent PCM16 mono into one WAV, kept in memory until close.

    ``add_audio`` is fed by :class:`RecordingObserver` (ts in pipeline-clock
    nanoseconds) and by tests; ``finish`` returns the WAV bytes — a valid, empty
    WAV for a session that captured nothing.
    """

    def __init__(self, mix_rate: int = MIX_SAMPLE_RATE) -> None:
        self._mix_rate = mix_rate
        self._chunks: dict[str, list[tuple[int, array.array[int]]]] = {
            "user": [],
            "agent": [],
        }
        self._t0_ns: int | None = None
        self.frame_count = 0

    def add_audio(self, role: str, pcm: bytes, sample_rate: int, ts_ns: int) -> None:
        """Append one audio frame for ``role`` ("user" | "agent") at ``ts_ns``.

        The first frame seen defines t=0, so placement survives whichever zero
        point pipecat's clock uses.
        """
        if role not in self._chunks or not pcm:
            return
        if self._t0_ns is None:
            self._t0_ns = ts_ns
        samples = array.array("h", pcm)
        if sys.byteorder != "little":  # pipecat PCM is little-endian
            samples.byteswap()
        samples = _resample(samples, sample_rate, self._mix_rate)
        offset = (ts_ns - self._t0_ns) * self._mix_rate // 1_000_000_000
        self._chunks[role].append((offset, samples))
        self.frame_count += 1

    def _track(self, role: str) -> "array.array[int]":
        chunks = self._chunks[role]
        if not chunks:
            return array.array("h")
        end = max(off + len(s) for off, s in chunks)
        track = array.array("h", bytes(end * 2))
        for off, samples in chunks:
            # overlap-add at this chunk's offset (saturation keeps int16 valid)
            for i, v in enumerate(samples):
                j = off + i
                s = track[j] + v
                track[j] = -32768 if s < -32768 else 32767 if s > 32767 else s
        return track

    def finish(self) -> bytes:
        """Mix both tracks and return a mono PCM16 WAV at the mix rate."""
        user, agent = self._track("user"), self._track("agent")
        length = max(len(user), len(agent))
        mixed = array.array("h", bytes(length * 2))
        _sum_clamped(mixed, user)
        _sum_clamped(mixed, agent)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self._mix_rate)
            w.writeframes(mixed.tobytes())
        return buf.getvalue()


class RecordingObserver(BaseObserver):
    """Taps both audio sides of the pipeline into one :class:`SessionRecorder`.

    Registered with the worker, first push only: every audio frame is captured
    exactly once, at the moment it enters the pipeline (user) or is synthesised
    (agent). Non-audio frames are ignored, so the observer never perturbs media.
    """

    def __init__(self, recorder: SessionRecorder) -> None:
        super().__init__(observe_every_push=False)
        self._recorder = recorder

    async def on_push_frame(self, data: FramePushed) -> None:
        frame = data.frame
        if isinstance(frame, InputAudioRawFrame):
            self._recorder.add_audio("user", frame.audio, frame.sample_rate, data.timestamp)
        elif isinstance(frame, TTSAudioRawFrame):
            self._recorder.add_audio("agent", frame.audio, frame.sample_rate, data.timestamp)
