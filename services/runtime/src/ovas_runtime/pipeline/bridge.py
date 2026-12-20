"""Engine bridge (T-4, DD-2): pipecat's LLM slot is the ovas_core TextSession.

"One brain": the transcript the user aggregator finalizes goes through the exact
text-mode engine step — edge evaluation, tools, extracts, node changes — and the
engine's streamed reply becomes the pipeline's LLMTextFrames for TTS. Pipecat
keeps the media and turn-taking machinery; there is no second conversation loop
and no provider LLM in this slot.

pipecat 1.18 contract notes (verified against the pinned install):
- LLMService is frame-driven: turns arrive as ``LLMContextFrame`` (the user
  aggregator appends the user message to the shared context *before* pushing the
  frame), and there is no ``generate_response`` hook at all.
- Generation runs inline in ``process_frame``; a barge-in InterruptionFrame
  (SystemFrame) cancels the process-frame task via
  ``FrameProcessor._start_interruption``, so the engine call is cancelled too —
  no task bookkeeping needed here (barge-in semantics are T-5).
- The subclass must forward unknown frames itself: ``AIService.process_frame``
  only consumes lifecycle frames, so swallowing them stalls the pipeline.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pipecat.frames.frames import (
    Frame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import LLMService
from pipecat.services.settings import LLMSettings

from ovas_core.engine import TextSession

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]


def _msg_field(message: Any, key: str) -> Any:
    """Read a context-message field whether it's a dict or a provider model."""
    if isinstance(message, Mapping):
        return message.get(key)
    return getattr(message, key, None)


class EngineLLMService(LLMService):
    """An LLMService with no provider: every bot turn runs the TextSession engine.

    ``emit`` receives the ``user_message`` echo (finalized transcript) so the
    caller can store it in session events like the text WebSocket does; the
    engine's own events flow through the TextSession ``emit`` the caller wired.
    """

    def __init__(self, engine: TextSession, *, emit: Emit | None = None, **kwargs: Any) -> None:
        # Settings NOT_GIVEN is fatal at StartFrame (1.18 validate_complete): pin all.
        super().__init__(
            settings=LLMSettings(
                model=None,
                temperature=None,
                max_tokens=None,
                top_p=None,
                top_k=None,
                frequency_penalty=None,
                presence_penalty=None,
                seed=None,
                filter_incomplete_user_turns=None,
                user_turn_completion_config=None,
            ),
            **kwargs,
        )
        self._engine = engine
        self._emit = emit
        self._started = False
        self._spoken_user_turns = 0
        # natural-call FR-1–FR-3: the first user turn of the caller's line the agent has not yet
        # begun to answer, whether the agent pushed any reply text this engine turn, and whether
        # the last engine turn was cancelled (the caller went on) before it pushed any.
        self._line_start = 0
        self._said = False
        self._cut_short = False

    async def stream(self, text: str) -> None:
        """Push one assistant text chunk downstream (called by the event composer).

        Must happen between LLMFullResponseStart/EndFrames: TTS sentence
        aggregation and the assistant aggregator's turn depend on that window.
        """
        self._said = True
        await self._push_llm_text(text)

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            await self._run_turn(frame)
        else:
            # AIService.process_frame swallows non-lifecycle frames; the pipeline
            # needs InterruptionFrame & friends forwarded (mirror base_llm).
            await self.push_frame(frame, direction)

    async def _run_turn(self, frame: LLMContextFrame) -> None:
        messages = frame.context.get_messages()
        # Context messages are dicts for us, but provider-specific message models
        # (LLMSpecificMessage) can appear; read fields without assuming the shape.
        user_turns = [m for m in messages if _msg_field(m, "role") == "user"]
        await self.push_frame(LLMFullResponseStartFrame())
        try:
            if not self._started:
                # Kickoff (LLMRunFrame queued when media came up): the engine's
                # start() enters the start node and speaks the opening message.
                self._started = True
                await self._engine.start()
            elif len(user_turns) > self._spoken_user_turns:
                # The caller went on before the agent said anything: take that turn back and hand
                # over the whole line instead of its newest piece (FR-1, FR-2). Once a tool has
                # started the turn stands, and the new speech is a turn of its own (FR-3).
                if not (self._cut_short and await self._engine.abandon_turn()):
                    self._line_start = self._spoken_user_turns
                self._cut_short = False
                self._spoken_user_turns = len(user_turns)
                pieces = (
                    str(_msg_field(m, "content") or "").strip()
                    for m in user_turns[self._line_start :]
                )
                text = " ".join(p for p in pieces if p)
                if self._emit is not None:
                    await self._emit("user_message", {"text": text})
                if text.strip():
                    self._said = False
                    try:
                        await self._engine.user_message(text)
                    except asyncio.CancelledError:
                        # A barge-in cancelled the turn; it can be taken back only if the agent
                        # had not begun to answer.
                        self._cut_short = not self._said
                        raise
                    if self._said:
                        self._line_start = self._spoken_user_turns
            # else: a context run with no new user turn (e.g. post-interruption
            # re-run): stay silent rather than repeat the engine turn.
        finally:
            await self.push_frame(LLMFullResponseEndFrame())
