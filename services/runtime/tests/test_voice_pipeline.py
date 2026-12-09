"""T-1 (voice/1.0.0 FR-1): spec compiles into the expected pipecat pipeline."""

from pipecat.audio.vad.vad_analyzer import VADParams

from ovas_core.spec import (
    AgentSettings,
    AgentSpec,
    AgentStepData,
    AgentStepNode,
    Edge,
    EndNode,
    Graph,
    Position,
    SettingsOverride,
    StartData,
    StartNode,
    TurnSettings,
    VoiceSettings,
)
from ovas_runtime.pipeline import build_voice_pipeline, entry_agent_step
from ovas_runtime.pipeline.testing import FakeLLM, FakeSTT, FakeTTS

POS = Position(x=0, y=0)


def spec_with(
    *,
    prompt: str = "You are a dental receptionist.",
    first_message: str = "",
    language: str = "en",
    voice: VoiceSettings | None = None,
    turn: TurnSettings | None = None,
    entry_overrides: SettingsOverride | None = None,
) -> AgentSpec:
    graph = Graph(
        nodes=[
            StartNode(
                id="start", position=POS, data=StartData(first_message="Hi, how can I help?")
            ),
            AgentStepNode(
                id="a1",
                position=POS,
                data=AgentStepData(
                    label="Reception", prompt="Triage the caller.", overrides=entry_overrides
                ),
            ),
            EndNode(id="end", position=POS),
        ],
        edges=[
            Edge(id="e1", source="start", target="a1"),
            Edge(id="e2", source="a1", target="end"),
        ],
    )
    settings = AgentSettings(prompt=prompt, first_message=first_message, language=language)
    if voice is not None:
        settings.voice = voice
    if turn is not None:
        settings.turn = turn
    return AgentSpec(settings=settings, graph=graph)


def build(spec: AgentSpec):
    return build_voice_pipeline(spec, stt=FakeSTT(), llm=FakeLLM(), tts=FakeTTS())


def test_compiles_processor_chain_without_transport() -> None:
    vp = build(spec_with())
    stt, llm, tts = vp.processors
    assert isinstance(stt, FakeSTT) and isinstance(llm, FakeLLM) and isinstance(tts, FakeTTS)
    assert vp.pipeline is not None


def test_entry_step_walk_and_initial_messages() -> None:
    spec = spec_with()
    assert entry_agent_step(spec) is spec.graph.nodes[1]
    vp = build(spec)
    assert vp.initial_messages == [
        {"role": "system", "content": "You are a dental receptionist."},
        {"role": "assistant", "content": "Hi, how can I help?"},
    ]


def test_start_first_message_overrides_agent_setting() -> None:
    spec = spec_with(first_message="Agent-level greeting.")
    vp = build(spec)
    assert vp.initial_messages[-1]["content"] == "Hi, how can I help?"


def test_node_overrides_reach_service_settings() -> None:
    spec = spec_with(
        language="es",
        voice=VoiceSettings(voice_id="af_heart", speed=1.0),
        entry_overrides=SettingsOverride(voice=VoiceSettings(voice_id="af_bella", speed=1.5)),
    )
    vp = build(spec)
    stt_s, llm_s, tts_s = vp.service_settings(vp.entry, spec)
    assert stt_s.language == "es"
    assert tts_s.voice == "af_bella" and tts_s.language == "es"
    assert tts_s.extra == {"speed": 1.5}


def test_turn_settings_compile_to_vad_and_interruptions() -> None:
    vp = build(spec_with(turn=TurnSettings(sensitivity="high", interruptions=False)))
    assert vp.vad_params != VADParams() and vp.vad_params.confidence == 0.60
    assert vp.interruptions_enabled is False

    vp_low = build(spec_with(turn=TurnSettings(sensitivity="low")))
    assert vp_low.vad_params.confidence == 0.85 and vp_low.interruptions_enabled is True


def test_graph_without_agent_step_has_no_brain() -> None:
    spec = AgentSpec(
        graph=Graph(
            nodes=[StartNode(id="start", position=POS), EndNode(id="end", position=POS)],
            edges=[Edge(id="e1", source="start", target="end")],
        )
    )
    assert entry_agent_step(spec) is None
    vp = build(spec)
    assert vp.initial_messages == []
