"""T-9 (voice/1.0.0 FR-5, AC-7): pronunciation dictionary before synthesis.

Hermetic (AC-10): every test runs a real pipecat pipeline with the fakes from
``pipeline.testing`` — no provider network. The core claim is that the text the
TTS service receives (its ``run_tts`` argument, and the LLMTextFrames on its
input wire) has term -> say substitutions applied: whole-word, case-sensitive,
longest term first, streaming-safe across token chunks.
"""

import asyncio
import contextlib

from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMTextFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.workers.runner import WorkerRunner

from ovas_core.spec import (
    AgentSettings,
    AgentSpec,
    Graph,
    Position,
    PronunciationEntry,
    StartData,
    StartNode,
)
from ovas_runtime.pipeline import build_voice_pipeline
from ovas_runtime.pipeline.pronunciation import PronunciationRewriter
from ovas_runtime.pipeline.testing import FakeLLM, FakeSTT, FakeTTS

POS = Position(x=0, y=0)

DAVY = [PronunciationEntry(term="Davy", say="DAY-vee")]
DAVY_PHRASE = [
    PronunciationEntry(term="Davy", say="DAY-vee"),
    PronunciationEntry(term="Davy Crockett", say="DAY-vee CROCK-et"),
]


class TextCollector(FrameProcessor):
    """Observes the LLMTextFrames leaving the rewriter — the TTS input wire."""

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMTextFrame):
            self.texts.append(frame.text)
        await self.push_frame(frame, direction)


class TtsCollector(FakeTTS):
    """FakeTTS that records the exact text the TTS service is about to synthesize."""

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []

    async def run_tts(self, text: str, context_id: str):  # type: ignore[override]
        self.texts.append(text)
        if False:  # pragma: no cover - keeps this an (empty) async generator
            yield None


async def _drive(processors: list[FrameProcessor], *batches: list[Frame]) -> None:
    """Run one throwaway pipeline feeding ``batches`` in order, then tear it down."""
    worker = PipelineWorker(Pipeline(processors), cancel_on_idle_timeout=False)  # type: ignore[arg-type]
    runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
    await runner.add_workers(worker)
    task = asyncio.create_task(runner.run())
    try:
        for frames in batches:
            await worker.queue_frames(frames)
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.3)  # let the last reply traverse the short pipeline
    finally:
        await runner.cancel()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def _reply_chunks(chunks: list[str]) -> list[Frame]:
    return [LLMTextFrame(text=c) for c in chunks] + [LLMFullResponseEndFrame()]


async def _rewritten(chunks: list[str], entries: list[PronunciationEntry]) -> str:
    collector = TextCollector()
    rewriter = PronunciationRewriter(entries)
    await _drive([rewriter, collector, FakeTTS()], _reply_chunks(chunks))
    return "".join(collector.texts)


async def test_t9_rewritten_text_reaches_tts_input() -> None:
    """FR-5/AC-7: the text handed to the TTS service has term -> say applied."""
    tts = TtsCollector()
    await _drive(
        [PronunciationRewriter(DAVY), tts],
        _reply_chunks(["Meet Davy today."]),
    )
    spoken = "".join(tts.texts)
    assert spoken == "Meet DAY-vee today."
    assert "Davy" not in spoken  # the raw term never reaches the synthesizer


async def test_t9_streamed_term_across_chunk_boundary_is_rewritten() -> None:
    """LLM token chunks split a term; word-boundary buffering still matches it."""
    out = await _rewritten(["Meet Da", "vy Cro", "ckett now."], DAVY_PHRASE)
    assert out == "Meet DAY-vee CROCK-et now."


async def test_t9_whole_word_case_sensitive_policy() -> None:
    """Documented T-9 policy: whole word, case-sensitive — no substring mangling."""
    out = await _rewritten(["Davyjones knew davy, but Davy knew back."], DAVY)
    assert out == "Davyjones knew davy, but DAY-vee knew back."


def test_t9_longest_term_wins_at_the_same_position() -> None:
    """A phrase entry beats an entry for one of its words (longest-first rules)."""
    rewriter = PronunciationRewriter(DAVY_PHRASE)
    assert rewriter.apply("Davy Crockett and Davy") == "DAY-vee CROCK-et and DAY-vee"


async def test_t9_empty_dictionary_is_pass_through() -> None:
    """Agents without a dictionary pay nothing and see unchanged text."""
    rewriter = PronunciationRewriter([])
    assert rewriter.active is False
    out = await _rewritten(["Meet Davy today."], [])
    assert out == "Meet Davy today."


async def test_t9_interruption_drops_unfinished_text() -> None:
    """Barge-in: the partial word held back for matching is never spoken.

    The InterruptionFrame is queued in its own batch after the first token, like
    a mid-reply barge-in in a live pipeline (system frames jump the queue by
    design in pipecat, so batching keeps the order honest here).
    """
    collector = TextCollector()
    await _drive(
        [PronunciationRewriter(DAVY), collector, FakeTTS()],
        [LLMTextFrame(text="Meet Da")],
        [InterruptionFrame(), LLMTextFrame(text="vy tomorrow.")],
        [LLMFullResponseEndFrame()],
    )
    out = "".join(collector.texts)
    assert "Davy" not in out and "DAY-vee" not in out


def test_t9_builder_compiles_rewriter_from_spec() -> None:
    """build_voice_pipeline exposes the agent's rewriter for session wiring."""
    spec = AgentSpec(
        settings=AgentSettings(prompt="You are a ranger."),
        graph=Graph(
            nodes=[
                StartNode(id="start", position=POS, data=StartData(first_message="Yelp.")),
            ],
            edges=[],
        ),
        pronunciation=[PronunciationEntry(term="Davy", say="DAY-vee")],
    )
    vp = build_voice_pipeline(spec, stt=FakeSTT(), llm=FakeLLM(), tts=FakeTTS())
    assert vp.pronunciation.active is True
    assert vp.pronunciation.apply("Davy Crockett") == "DAY-vee Crockett"
