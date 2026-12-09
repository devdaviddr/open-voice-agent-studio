"""Fake pipecat services for compiling pipelines without audio or providers.

Used by runtime tests and by the CI voice e2e slice (T-10, AC-10): CI never calls
real STT/TTS/LLM providers. Lives inside the pipeline package because it imports
pipecat (containment rule, see tests/test_pipecat_containment.py).
"""

from collections.abc import AsyncGenerator

from pipecat.frames.frames import Frame
from pipecat.services.llm_service import LLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService


class FakeSTT(STTService):
    """Emits nothing; T-10 drives canned transcripts instead."""

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        if False:  # pragma: no cover - makes this an (empty) async generator
            yield None


class FakeTTS(TTSService):
    """Swallows text; T-10 asserts on text frames, not audio bytes."""

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        if False:  # pragma: no cover
            yield None


class FakeLLM(LLMService):
    """Base LLMService is concrete; response driving arrives with the T-4 engine bridge."""
