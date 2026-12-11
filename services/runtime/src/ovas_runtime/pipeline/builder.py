"""Compile an AgentSpec into a Pipecat pipeline (spec/voice/1.0.0 FR-1, DD-1).

Pipecat owns the media loop; the workflow engine owns the conversation brain. This module
only *compiles*: graph walk, effective per-node settings (including T-5 turn-taking:
VAD + smart-turn params and the barge-in switch) and the processor chain. Live transport
wiring is T-2, real provider adapters are T-3 and the engine bridge is T-4.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.pipeline.pipeline import Pipeline
from pipecat.services.llm_service import LLMService
from pipecat.services.settings import LLMSettings, STTSettings, TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_transport import BaseTransport
from pipecat.turns.user_start import TranscriptionUserTurnStartStrategy, VADUserTurnStartStrategy
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import (
    TurnAnalyzerUserTurnStopStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from ovas_core.spec import AgentSpec, AgentStepNode, LlmSettings, Node, TurnSettings, VoiceSettings
from ovas_runtime.pipeline.pronunciation import PronunciationRewriter

# Agent "turn-taking sensitivity" (core spec TurnSettings) -> pipecat VAD thresholds.
# low = slower but fewer false triggers; high = snappier but more eager to cut in.
SENSITIVITY_VAD: dict[str, VADParams] = {
    "low": VADParams(confidence=0.85, start_secs=0.30, stop_secs=0.30, min_volume=0.80),
    "medium": VADParams(),
    "high": VADParams(confidence=0.60, start_secs=0.10, stop_secs=0.10, min_volume=0.40),
}

# Same sensitivity dial on the smart-turn end-of-turn analyzer (T-5, FR-3): the
# analyzer closes the user's turn on its model *or* after `stop_secs` of silence,
# so tightening that window makes turn boundaries snappier and loosening it more
# patient. "medium" keeps pipecat's shipped defaults.
SENSITIVITY_SMART_TURN: dict[str, SmartTurnParams] = {
    "low": SmartTurnParams(stop_secs=4.0),
    "medium": SmartTurnParams(),
    "high": SmartTurnParams(stop_secs=2.0),
}


@dataclass(frozen=True)
class EffectiveSettings:
    """Agent settings with the current node's overrides applied (spec §5 FR-3/FR-4)."""

    language: str
    voice: VoiceSettings
    llm: LlmSettings
    turn: TurnSettings


def effective_settings(spec: AgentSpec, node: Node | None) -> EffectiveSettings:
    base = spec.settings
    overrides = node.data.overrides if isinstance(node, AgentStepNode) else None
    if overrides is None:
        return EffectiveSettings(base.language, base.voice, base.llm, base.turn)
    return EffectiveSettings(
        language=overrides.language or base.language,
        voice=overrides.voice or base.voice,
        llm=overrides.llm or base.llm,
        turn=overrides.turn or base.turn,
    )


def entry_agent_step(spec: AgentSpec) -> AgentStepNode | None:
    """First Agent step reached from Start by following lowest-ordered outgoing edges.

    A voice session must speak something when it opens; without an Agent step in the
    reachable graph there is no brain to wire (validation keeps real graphs legal).
    """
    graph = spec.graph
    by_id = {n.id: n for n in graph.nodes}
    start = next((n for n in graph.nodes if n.type == "start"), None)
    node = start
    seen: set[str] = set()
    while node is not None and node.id not in seen:
        seen.add(node.id)
        if isinstance(node, AgentStepNode):
            return node
        outgoing: Sequence = sorted(
            (e for e in graph.edges if e.source == node.id), key=lambda e: (e.order, e.id)
        )
        node = by_id.get(outgoing[0].target) if outgoing else None
    return None


@dataclass
class VoicePipeline:
    """A compiled, not-yet-running voice pipeline plus everything T-2..T-4 need from it.

    ``pronunciation`` (T-9, FR-5) is the rewriter built from ``spec.pronunciation``;
    the session composer inserts it between ``llm`` and ``tts`` in the live pipeline,
    immediately before synthesis. It is not part of the trivial compiled ``pipeline``
    above, which stays a structure-compile artifact for T-1's checks.
    """

    pipeline: Pipeline
    processors: list[object]
    stt: STTService
    llm: LLMService
    tts: TTSService
    pronunciation: PronunciationRewriter
    entry: EffectiveSettings
    initial_messages: list[dict[str, str]]
    vad_params: VADParams
    smart_turn_params: SmartTurnParams
    interruptions_enabled: bool

    def settings_for(self, spec: AgentSpec, node: Node) -> EffectiveSettings:
        """Effective settings when the engine moves to `node` mid-session (FR-3)."""
        return effective_settings(spec, node)

    def user_turn_strategies(self, turn: TurnSettings | None = None) -> UserTurnStrategies:
        """Compile a TurnSettings into pipecat user-turn strategies (T-5, FR-3).

        The start strategies carry the barge-in switch: with ``interruptions``
        off the user turn starts *without* broadcasting an InterruptionFrame,
        so agent speech is never cancelled (AC-6) while the utterance is still
        captured for transcription. End-of-turn detection is pipecat's default
        smart-turn analyzer, with the sensitivity-derived stop window. The v3
        ONNX model ships inside the pipecat wheel: local weights, no network
        at compile time (AC-10); tests assert wiring, never inference.
        """
        t = turn if turn is not None else self.entry.turn
        return UserTurnStrategies(
            start=[
                VADUserTurnStartStrategy(enable_interruptions=t.interruptions),
                TranscriptionUserTurnStartStrategy(enable_interruptions=t.interruptions),
            ],
            stop=[
                TurnAnalyzerUserTurnStopStrategy(
                    turn_analyzer=LocalSmartTurnAnalyzerV3(
                        params=SENSITIVITY_SMART_TURN[t.sensitivity]
                    )
                )
            ],
        )

    def service_settings(
        self, eff: EffectiveSettings, spec: AgentSpec
    ) -> tuple[STTSettings, LLMSettings, TTSSettings]:
        """Translate effective settings into pipecat per-service settings objects.

        `speed` has no base TTSSettings field, so it travels in ``extra`` for the T-3
        adapter to hand to the kokoro service.
        """
        stt = STTSettings(model=spec.settings.stt.model, language=eff.language)
        llm = LLMSettings(model=eff.llm.model, temperature=eff.llm.temperature)
        tts = TTSSettings(
            model=eff.voice.provider,
            voice=eff.voice.voice_id,
            language=eff.language,
            extra={"speed": eff.voice.speed},
        )
        return stt, llm, tts


def build_voice_pipeline(
    spec: AgentSpec,
    *,
    stt: STTService,
    llm: LLMService,
    tts: TTSService,
    transport: BaseTransport | None = None,
) -> VoicePipeline:
    """Compile spec's entry Agent step into the transport->STT->LLM->TTS chain (FR-1).

    Services are constructed by the caller (real adapters in T-3, fakes in tests) with the
    settings from ``service_settings``; keeping construction outside lets this module stay
    about compilation, and the same fakes power the CI e2e slice (T-10, AC-10).
    """
    entry_node = entry_agent_step(spec)
    entry = effective_settings(spec, entry_node)

    processors: list[object] = []
    if transport is not None:
        processors.append(transport.input())
    processors.extend([stt, llm, tts])
    if transport is not None:
        processors.append(transport.output())

    initial_messages: list[dict[str, str]] = []
    if spec.settings.prompt:
        initial_messages.append({"role": "system", "content": spec.settings.prompt})
    first = spec.settings.first_message
    if entry_node is not None:
        start_first = next(
            (n.data.first_message for n in spec.graph.nodes if n.type == "start"), None
        )
        first = start_first or first
    if first:
        initial_messages.append({"role": "assistant", "content": first})

    return VoicePipeline(
        pipeline=Pipeline(processors),  # type: ignore[arg-type]
        processors=processors,
        stt=stt,
        llm=llm,
        tts=tts,
        pronunciation=PronunciationRewriter.from_spec(spec),
        entry=entry,
        initial_messages=initial_messages,
        vad_params=SENSITIVITY_VAD[entry.turn.sensitivity],
        smart_turn_params=SENSITIVITY_SMART_TURN[entry.turn.sensitivity],
        interruptions_enabled=entry.turn.interruptions,
    )
