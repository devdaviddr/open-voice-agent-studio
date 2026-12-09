"""Apply the agent's pronunciation dictionary before synthesis (voice/1.0.0 FR-5, T-9).

FR-5: the agent's ``pronunciation`` entries (term -> say) MUST be applied to reply
text immediately before speech synthesis. This processor sits between the LLM and
the TTS service in the session pipeline, so both streamed LLM output and anything
else arriving as ``LLMTextFrame`` is rewritten before the TTS adapter ever sees it
(AC-7: the spoken audio for a mapped term differs from the unmapped audio).

Matching policy (documented + tested, T-9):
- Whole-word, case-sensitive: a term matches only as its own word (``\\b`` word
  boundaries), so ``Davy`` rewrites in "meet Davy today" but not inside
  "Davyjones" and not for lowercase "davy".
- Longest term first: entries are one alternation sorted by descending length, so
  a phrase entry ("Davy Crockett") wins over an entry for one of its words.

Streaming safety: the LLM delivers a reply as several ``LLMTextFrame`` token
chunks, and a term can straddle a chunk boundary. Text is released only once it
can no longer take part in a match: all complete words, except held back at any
of the last ``W - 1`` that could start a term continuing into the still-partial
trailing word (``W`` = longest entry's word count). The held tail is flushed
ahead of ``LLMFullResponseEndFrame`` (end of reply) and cleared on
``InterruptionFrame`` / ``reset()`` (barge-in: that text will never be spoken).

Frames other than ``LLMTextFrame`` pass through untouched; ``skip_tts`` text
frames are never spoken, so they are never rewritten.
"""

import re
from collections.abc import Iterable

from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from ovas_core.spec import AgentSpec, PronunciationEntry

# One word plus any whitespace that follows it: the buffer is chunked into these.
_WORD_CHUNK_RE = re.compile(r"\S+\s*")


def compile_pronunciation_rules(
    entries: Iterable[PronunciationEntry],
) -> tuple[re.Pattern[str], dict[str, str], int] | None:
    """One alternation pattern (longest term first), the term -> say lookup, and
    the longest entry's word count (how much context a match may still need).

    Returns None when there is nothing to rewrite, so the processor stays a
    zero-cost pass-through for agents without a dictionary.
    """
    by_term: dict[str, str] = {}
    for entry in entries:
        by_term[entry.term] = entry.say  # later entry wins on duplicate terms
    if not by_term:
        return None
    # Sorting the alternation by descending term length makes the regex engine
    # try the longest term first at every position (leftmost-longest intent).
    alternation = "|".join(
        rf"\b{re.escape(term)}\b" for term in sorted(by_term, key=len, reverse=True)
    )
    return re.compile(alternation), by_term, max(len(term.split()) for term in by_term)


class PronunciationRewriter(FrameProcessor):
    """Rewrites mapped terms in LLMTextFrames on their way to the TTS service."""

    def __init__(
        self,
        entries: Iterable[PronunciationEntry],
        *,
        name: str | None = None,
    ) -> None:
        super().__init__(name=name)
        compiled = compile_pronunciation_rules(entries)
        if compiled is None:
            self._pattern, self._say, self._max_words = None, {}, 1
        else:
            self._pattern, self._say, self._max_words = compiled
        self._pending = ""  # words not yet safe to release

    @classmethod
    def from_spec(cls, spec: AgentSpec) -> "PronunciationRewriter":
        """The rewriter for one agent, straight off its ``AgentSpec.pronunciation``."""
        return cls(spec.pronunciation)

    @property
    def active(self) -> bool:
        """False when the agent has no dictionary (pass-through)."""
        return self._pattern is not None

    def apply(self, text: str) -> str:
        """Replace every whole-word occurrence of a term with its say (longest first)."""
        if self._pattern is None:
            return text
        return self._pattern.sub(lambda m: self._say[m.group(0)], text)

    def reset(self) -> None:
        """Drop held text (barge-in: the unfinished reply will never be spoken)."""
        self._pending = ""

    def _is_term_prefix(self, s: str) -> bool:
        """True if s is a proper prefix of a term (a match could still complete)."""
        return any(term != s and term.startswith(s) for term in self._say)

    def _safe_release_len(self) -> int:
        """How much of ``self._pending`` can no longer be part of a term match.

        Release every complete word (one followed by whitespace) up to the end of
        the complete-word region — but only if none of the last ``W - 1`` complete
        words starts a term whose tail could continue into the partial trailing
        word (detected with a proper-prefix check); if one does, stop there so the
        regex window always contains the full span of a potential match.
        """
        buf = self._pending
        chunks = list(_WORD_CHUNK_RE.finditer(buf))
        if not chunks:
            return len(buf)  # whitespace only: nothing to protect
        if buf[-1].isspace():
            end_complete, n_complete = len(buf), len(chunks)
        else:  # trailing word is still streaming in
            end_complete, n_complete = chunks[-1].start(), len(chunks) - 1
        frontier = end_complete
        for chunk in chunks[max(0, n_complete - (self._max_words - 1)) : n_complete]:
            if self._is_term_prefix(buf[chunk.start() :]):
                frontier = chunk.start()
                break
        return frontier

    async def _release(self, text: str) -> None:
        """Push rewritten text downstream as a fresh LLMTextFrame (if any)."""
        if text:
            await self.push_frame(LLMTextFrame(text=self.apply(text)))

    async def _flush(self) -> None:
        await self._release(self._pending)
        self._pending = ""

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if isinstance(frame, LLMTextFrame) and not frame.skip_tts:
            self._pending += frame.text
            safe_to = self._safe_release_len()
            chunk, self._pending = self._pending[:safe_to], self._pending[safe_to:]
            await self._release(chunk)
            return

        if isinstance(frame, LLMFullResponseEndFrame):
            # End of reply: nothing more is coming, release the held tail first.
            await self._flush()
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, InterruptionFrame):
            self.reset()
            await self.push_frame(frame, direction)
            return

        await self.push_frame(frame, direction)
