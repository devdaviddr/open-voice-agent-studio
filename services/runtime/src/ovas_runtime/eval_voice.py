"""Play a voice scenario into the real voice pipeline over WebRTC (evals FR-10, FR-12).

The runtime is the caller: each scripted line is synthesised with Kokoro (a voice other than the
agent's), turned into 48 kHz audio and streamed through an in-process WebRTC peer into
`VoiceSessionManager`, the same path a browser call takes (WebRTC, Whisper, engine, Kokoro). The
player then waits for the agent's reply to finish before the next line, and stores per line what
was scripted, what Whisper heard and the turn latency.

Nothing here talks to the API: the voice session stores its own events and ends its own session.
"""

import asyncio
import contextlib
import io
import time
import wave
from collections.abc import Awaitable, Callable
from fractions import Fraction
from typing import Any

import numpy as np
from aiortc import AudioStreamTrack, RTCPeerConnection, RTCSessionDescription
from av import AudioFrame

from ovas_runtime.api_client import ApiClient
from ovas_runtime.config import get_settings
from ovas_runtime.pipeline.session import VoiceSessionManager

RATE = 48_000
FRAME_SAMPLES = 960  # 20 ms
CONNECT_TIMEOUT_S = 20.0
GREETING_GRACE_S = 3.0  # how long to wait for an opening line to begin
HEARD_SLACK_S = 25.0  # time to transcribe a line after its audio has played
REPLY_TIMEOUT_S = 60.0  # first agent audio after the line was heard
SPEECH_TIMEOUT_S = 90.0  # the agent finishing its reply

Synth = Callable[[str], Awaitable[bytes]]


class VoiceEvalError(Exception):
    """The call could not be played; the message is shown on the errored repeat (evals FR-9)."""


class TapApi(ApiClient):
    """The voice session's API client, remembering every event it successfully stored."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[dict[str, Any]] = []

    async def events(self, session_id: str, events: list[dict[str, Any]]) -> None:
        await super().events(session_id, events)
        self.seen.extend(events)


def wav_to_pcm48(wav: bytes) -> bytes:
    """Mono PCM16 WAV of any rate to 48 kHz mono PCM16 (linear interpolation)."""
    with wave.open(io.BytesIO(wav)) as reader:
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
            raise VoiceEvalError("The text-to-speech service sent audio that is not mono 16-bit.")
        rate, frames = reader.getframerate(), reader.readframes(reader.getnframes())
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32)
    if rate != RATE and len(samples):
        n = int(len(samples) * RATE / rate)
        samples = np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)), samples)
    return samples.astype("<i2").tobytes()


def apply_preset(pcm48: bytes, preset: str) -> bytes:
    """The audio the caller plays for a preset; only `clean` exists yet (evals T-7 adds more)."""
    if preset != "clean":
        raise VoiceEvalError(f"The {preset} audio preset is not supported yet.")
    return pcm48


class CallerTrack(AudioStreamTrack):
    """Streams queued caller audio in real time, and silence whenever nothing is queued."""

    _start: float
    _timestamp: int

    def __init__(self) -> None:
        super().__init__()
        self._buffer = bytearray()
        self._silence = b"\x00" * (FRAME_SAMPLES * 2)

    def push(self, pcm48: bytes) -> None:
        self._buffer.extend(pcm48)

    async def recv(self) -> AudioFrame:
        if hasattr(self, "_timestamp"):
            self._timestamp += FRAME_SAMPLES
            wait = self._start + (self._timestamp / RATE) - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
        else:
            self._start = time.monotonic()
            self._timestamp = 0
        size = FRAME_SAMPLES * 2
        data = bytes(self._buffer[:size]) or self._silence
        del self._buffer[:size]
        frame = AudioFrame(format="s16", layout="mono", samples=FRAME_SAMPLES)
        frame.planes[0].update(data + b"\x00" * (frame.planes[0].buffer_size - len(data)))
        frame.pts = self._timestamp
        frame.sample_rate = RATE
        frame.time_base = Fraction(1, RATE)
        return frame


class Timeline:
    """The call's events as they happen, with a way to wait for a condition on them."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.changed = asyncio.Event()

    async def listen(self, kind: str, payload: dict[str, Any]) -> None:
        self.events.append({"type": kind, "payload": payload})
        self.changed.set()

    def count(self, kind: str) -> int:
        return sum(1 for e in self.events if e["type"] == kind)

    def last(self, kind: str) -> dict[str, Any] | None:
        found = [e["payload"] for e in self.events if e["type"] == kind]
        return found[-1] if found else None

    async def wait(self, ready: Callable[[], bool], seconds: float) -> bool:
        """True once `ready()` holds; False if the time ran out first."""
        deadline = time.monotonic() + seconds
        while not ready():
            self.changed.clear()
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            try:
                await asyncio.wait_for(self.changed.wait(), left)
            except TimeoutError:
                return ready()
        return True


async def play_voice_call(
    voice: VoiceSessionManager,
    api: TapApi,
    session_id: str,
    data: dict[str, Any],
    lines: list[str],
    synth: Synth,
    preset: str = "clean",
) -> tuple[list[dict[str, Any]], str | None]:
    """Run the call; returns (per-line results, error). Results always cover the lines played."""
    heard: list[dict[str, Any]] = []
    timeline = Timeline()
    track = CallerTrack()
    pc = RTCPeerConnection()
    pc.addTrack(track)
    connected = asyncio.Event()

    @pc.on("track")
    async def _drain(remote: Any) -> None:
        try:
            while True:
                await remote.recv()
        except Exception:  # the call ended
            return

    @pc.on("connectionstatechange")
    async def _state() -> None:
        if pc.connectionState in ("connected", "failed", "closed"):
            connected.set()

    pc_id: str | None = None
    error: str | None = None
    try:
        await pc.setLocalDescription(await pc.createOffer())
        answer = await voice.handle_offer(
            session_id,
            data,
            pc.localDescription.sdp,
            pc.localDescription.type,
            api=api,
            listener=timeline.listen,
        )
        pc_id = answer["pc_id"]
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
        try:
            await asyncio.wait_for(connected.wait(), CONNECT_TIMEOUT_S)
        except TimeoutError:
            raise VoiceEvalError("The call never connected.") from None
        if pc.connectionState != "connected":
            raise VoiceEvalError("The call failed to connect.")

        # Let an opening line finish before the caller speaks over it.
        if await timeline.wait(lambda: timeline.count("speaking_started") > 0, GREETING_GRACE_S):
            await timeline.wait(lambda: timeline.count("speaking_stopped") > 0, SPEECH_TIMEOUT_S)

        for number, line in enumerate(lines, start=1):
            if timeline.count("ended"):
                break  # the agent hung up: nothing left to say
            audio = apply_preset(await synth(line), preset)
            users = timeline.count("user_message")
            turns = timeline.count("turn_latency")
            stops = timeline.count("speaking_stopped")
            track.push(audio)
            secs = len(audio) / (RATE * 2)
            if not await timeline.wait(
                lambda users=users: timeline.count("user_message") > users, secs + HEARD_SLACK_S
            ):
                heard.append({"line": line, "heard": None, "latency_ms": None})
                raise VoiceEvalError(f"The agent did not hear line {number}.")
            said = [e["payload"] for e in timeline.events if e["type"] == "user_message"][users]
            # The reply is done when the agent has spoken and stopped, or has hung up.
            await timeline.wait(
                lambda turns=turns: (
                    timeline.count("turn_latency") > turns or timeline.count("ended") > 0
                ),
                REPLY_TIMEOUT_S,
            )
            if timeline.count("turn_latency") > turns:
                await timeline.wait(
                    lambda stops=stops: (
                        timeline.count("speaking_stopped") > stops or timeline.count("ended") > 0
                    ),
                    SPEECH_TIMEOUT_S,
                )
            latency = (
                timeline.last("turn_latency") if timeline.count("turn_latency") > turns else None
            )
            heard.append(
                {
                    "line": line,
                    "heard": str(said.get("text", "")),
                    "latency_ms": latency.get("e2e_ms") if latency else None,
                }
            )
    except VoiceEvalError as e:
        error = str(e)
    except Exception as e:  # bad SDP, provider down: an errored repeat, not a failed one
        error = f"{type(e).__name__}: {e}"
    finally:
        if pc_id is not None:
            try:
                await voice.hang_up(pc_id, "script_finished")
            except Exception as e:
                error = error or f"{type(e).__name__}: {e}"
        else:
            await api.aclose()  # the offer never took ownership of the client
        with contextlib.suppress(Exception):
            await pc.close()
    return heard, error or _provider_failure(timeline)


def _provider_failure(timeline: Timeline) -> str | None:
    for event in timeline.events:
        payload = event["payload"]
        if event["type"] == "error" and payload.get("failure") in ("http", "connection", "timeout"):
            return str(payload.get("message") or payload["failure"])
    return None


async def make_synth(agent_voice: str, requested: str | None) -> Synth:
    """A function turning a caller line into 48 kHz audio, in a voice other than the agent's."""
    import httpx

    tts = get_settings().tts_url
    async with httpx.AsyncClient(timeout=60.0) as client:
        voice = requested
        if not voice:
            try:
                res = await client.get(f"{tts}/voices")
                res.raise_for_status()
                names = [str(v) for v in res.json().get("voices", [])]
            except (httpx.HTTPError, ValueError) as e:
                raise VoiceEvalError("The text-to-speech service is not reachable.") from e
            others = [n for n in names if n != agent_voice]
            if not others:
                raise VoiceEvalError("No caller voice other than the agent's is available.")
            voice = others[0]

    async def synth(text: str) -> bytes:
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                res = await client.post(f"{tts}/tts", json={"text": text, "voice": voice})
                res.raise_for_status()
        except httpx.HTTPError as e:
            raise VoiceEvalError("The text-to-speech service could not speak a caller line.") from e
        return wav_to_pcm48(res.content)

    return synth
