"""Fake pipecat services for compiling pipelines without audio or providers.

Used by runtime tests and by the CI voice e2e slice (T-10, AC-10): CI never calls
real STT/TTS/LLM providers. Lives inside the pipeline package because it imports
pipecat (containment rule, see tests/test_pipecat_containment.py).
"""

from collections.abc import AsyncGenerator

from pipecat.frames.frames import Frame, TTSAudioRawFrame
from pipecat.services.llm_service import LLMService
from pipecat.services.settings import LLMSettings, STTSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService


class FakeSTT(STTService):
    """Emits nothing; T-10 drives canned transcripts instead.

    1.18 validates that every settings field was initialized at construction
    (NOT_GIVEN is fatal at StartFrame), so pin them to None here.
    """

    def __init__(self, **kwargs):
        super().__init__(settings=STTSettings(model=None, language=None), **kwargs)

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        if False:  # pragma: no cover - makes this an (empty) async generator
            yield None


class FakeTTS(TTSService):
    """Swallows text; T-10 asserts on text frames, not audio bytes.

    (The base TTSService routes run_tts output through an audio context that only
    releases with real audio, so faking audio here would test the sequencer, not us;
    T-4 asserts the bridge's feed at the TTS *input* instead.)
    """

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        if False:  # pragma: no cover
            yield None


class ChirpTTS(TTSService):
    """Yields a 20 ms silent PCM16 chunk per synthesis (T-6 instrumentation tests).

    The latency/speaking-state machinery only exists downstream of *audio*: first
    chunk -> speaking_started + first_audio_ts, TTSStoppedFrame -> speaking_stopped
    + turn close. ``push_start_frame``/``push_stop_frames`` let the base class own
    that lifecycle exactly as the production Kokoro adapter does (T-6), and
    ``can_generate_metrics`` is what makes the base report TTFB for ``tts_ms``.
    """

    def __init__(self, **kwargs):
        super().__init__(push_start_frame=True, push_stop_frames=True, **kwargs)

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        # 20 ms of silence at the service's output rate; real content is irrelevant,
        # only the frame and its timing are under test.
        rate = self.sample_rate or 16_000
        yield TTSAudioRawFrame(
            audio=bytes(int(rate * 0.02) * 2),
            sample_rate=rate,
            num_channels=1,
            context_id=context_id,
        )


class FakeLLM(LLMService):
    """Base LLMService is concrete; response driving arrives with the T-4 engine bridge."""

    def __init__(self, **kwargs):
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
