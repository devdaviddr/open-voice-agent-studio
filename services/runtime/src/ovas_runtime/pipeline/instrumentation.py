"""Per-turn latency and speaking-state events (voice/1.0.0 FR-6, T-6; AC-5).

One ``TurnInstrumentation`` rides each voice pipeline as a pipecat observer and
composes the spec's data-model events (spec §7)::

    turn_latency      {speech_end_ts, first_audio_ts, stt_ms, llm_ms, pre_reply_ms, tts_ms, e2e_ms}
    speaking_started  |  speaking_stopped   (agent)
    user_speaking     {state: started|stopped}   (user)

A *turn* runs from the user's speech ending (``UserStoppedSpeakingFrame``) to the
first agent audio (``TTSAudioRawFrame``) — NFR-1's measured interval (``e2e_ms``).
Provider durations come from the seams we own:

- ``stt_ms`` — the STT service's own TTFB metric (speech-end → finalized
  transcript), reported by the base ``STTService`` once the adapter opts into
  metrics (``can_generate_metrics``). In audio-less test rigs no VAD stop frame
  ever fires, so it stays ``null`` there.
- ``llm_ms`` — the engine's response window (``LLMFullResponseStart/EndFrame``),
  the same span as text mode's ``llm.total_ms``.
- ``tts_ms`` — the TTS service's TTFA (request → audible audio), falling back to
  TTFB (request → first byte); needs ``push_start_frame`` so the base starts the
  measurement (the adapters enable it, T-6).

Agent speaking state is bounded by the first audio chunk and the service's
``TTSStoppedFrame`` (or an ``InterruptionFrame`` on barge-in — the agent stopped,
and the already-measured first audio still stands as that turn's latency). A turn
whose agent reply produced no audio carries no latency number and is dropped.

All timestamps are Unix epoch seconds, so they interleave with the stored event
timeline. Only each frame's first downstream push counts: pipecat re-broadcasts
speaking frames upstream/downstream with sibling copies (which is also why
``TTSStoppedFrame`` must arrive from the TTS service itself).
"""

import logging
import time
from dataclasses import dataclass

from pipecat.frames.frames import (
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    MetricsFrame,
    TTSAudioRawFrame,
    TTSStoppedFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import TTFAMetricsData, TTFBMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection

from .bridge import Emit

log = logging.getLogger("ovas.runtime.voice.latency")


def _ts(t: float) -> float:
    return round(t, 3)


def _ms(secs: float) -> float:
    return round(secs * 1000.0, 1)


@dataclass
class _Turn:
    """The turn in flight: opened at the user's speech end, closed at first stop."""

    speech_end_ts: float
    stt_ms: float | None = None
    llm_start_ts: float | None = None
    llm_ms: float | None = None
    pre_reply_ms: float | None = None  # engine turn start -> first reply text (natural-call FR-5)
    tts_ms: float | None = None
    first_audio_ts: float | None = None


class TurnInstrumentation(BaseObserver):
    """Observer composing turn_latency / speaking_* / user_speaking events.

    Args:
        emit: the session's event composer (``VoiceEvents.emit``) — events are
            appended and flushed with the turn they close.
        stt_name / tts_name: pipecat processor names of the session's services,
            used to attribute ``MetricsFrame`` entries to the right provider.
    """

    def __init__(self, *, emit: Emit, stt_name: str, tts_name: str) -> None:
        super().__init__()
        self._emit = emit
        self._stt_name = stt_name
        self._tts_name = tts_name
        self._turn: _Turn | None = None
        self._speaking = False
        self._stt_ttfb_ms: float | None = None
        self._tts_ttfb_ms: float | None = None
        self._tts_ttfa_ms: float | None = None

    async def on_push_frame(self, data: FramePushed) -> None:
        if not data.first_push or data.direction is not FrameDirection.DOWNSTREAM:
            return  # sibling re-broadcasts of the same frame
        frame = data.frame
        now = time.time()
        if isinstance(frame, UserStartedSpeakingFrame):
            self._stt_ttfb_ms = None
            await self._emit("user_speaking", {"state": "started", "ts": _ts(now)})
        elif isinstance(frame, UserStoppedSpeakingFrame):
            await self._emit("user_speaking", {"state": "stopped", "ts": _ts(now)})
            if self._turn is not None:
                await self._close_turn()  # previous reply never reached audio
            self._turn = _Turn(speech_end_ts=_ts(now), stt_ms=self._stt_ttfb_ms)
            self._stt_ttfb_ms = None
        elif isinstance(frame, LLMFullResponseStartFrame):
            if self._turn is not None and self._turn.llm_start_ts is None:
                self._turn.llm_start_ts = now
        elif isinstance(frame, LLMTextFrame):
            t = self._turn
            if t is not None and t.llm_start_ts is not None and t.pre_reply_ms is None:
                t.pre_reply_ms = _ms(now - t.llm_start_ts)
        elif isinstance(frame, LLMFullResponseEndFrame):
            if self._turn is not None and self._turn.llm_start_ts is not None:
                self._turn.llm_ms = _ms(now - self._turn.llm_start_ts)
        elif isinstance(frame, TTSAudioRawFrame):
            if not self._speaking:
                self._speaking = True
                await self._emit("speaking_started", {"ts": _ts(now)})
            if self._turn is not None and self._turn.first_audio_ts is None:
                self._turn.first_audio_ts = _ts(now)
        elif isinstance(frame, TTSStoppedFrame):
            await self._stop_speaking(now)
            await self._close_turn()
        elif isinstance(frame, InterruptionFrame):
            # Barge-in: the agent stopped speaking; the turn's first audio, if it
            # happened, was still measured and stays valid.
            await self._stop_speaking(now)
            await self._close_turn()
        elif isinstance(frame, MetricsFrame):
            self._collect_metrics(frame)

    def _collect_metrics(self, frame: MetricsFrame) -> None:
        for metric in frame.data:
            if isinstance(metric, TTFBMetricsData):
                if metric.processor == self._stt_name:
                    self._stt_ttfb_ms = _ms(metric.value)
                elif metric.processor == self._tts_name:
                    self._tts_ttfb_ms = _ms(metric.value)
            elif isinstance(metric, TTFAMetricsData) and metric.processor == self._tts_name:
                self._tts_ttfa_ms = _ms(metric.ttfa)

    async def _stop_speaking(self, now: float) -> None:
        if not self._speaking:
            return
        self._speaking = False
        await self._emit("speaking_stopped", {"ts": _ts(now)})

    async def _close_turn(self) -> None:
        turn, self._turn = self._turn, None
        # The service reports TTFB/TTFA just *after* the first chunk (that is
        # where its clock stops), so the TTS duration is read here, at close.
        if turn is not None and turn.tts_ms is None:
            turn.tts_ms = self._tts_ttfa_ms if self._tts_ttfa_ms is not None else self._tts_ttfb_ms
        self._tts_ttfb_ms = self._tts_ttfa_ms = None
        if turn is None or turn.first_audio_ts is None:
            return  # no agent audio this turn: no first-audio latency to record
        await self._emit(
            "turn_latency",
            {
                "speech_end_ts": turn.speech_end_ts,
                "first_audio_ts": turn.first_audio_ts,
                "stt_ms": turn.stt_ms,
                "llm_ms": turn.llm_ms,
                "pre_reply_ms": turn.pre_reply_ms,
                "tts_ms": turn.tts_ms,
                "e2e_ms": _ms(turn.first_audio_ts - turn.speech_end_ts),
            },
        )


__all__ = ["TurnInstrumentation"]
