"""Voice pipeline scaffold (spec/voice/1.0.0 FR-1, plan DD-1).

The ONLY production package allowed to import pipecat (ADR-0004); the boundary is
enforced by tests/test_pipecat_containment.py so the pin can be upgraded in one place.
"""

from .adapters import KokoroTTSAdapter, WhisperSTTAdapter
from .bridge import EngineLLMService
from .builder import (
    EffectiveSettings,
    VoicePipeline,
    build_voice_pipeline,
    effective_settings,
    entry_agent_step,
)
from .pronunciation import PronunciationRewriter
from .session import VoiceSessionManager

__all__ = [
    "EffectiveSettings",
    "EngineLLMService",
    "KokoroTTSAdapter",
    "PronunciationRewriter",
    "VoicePipeline",
    "VoiceSessionManager",
    "WhisperSTTAdapter",
    "build_voice_pipeline",
    "effective_settings",
    "entry_agent_step",
]
