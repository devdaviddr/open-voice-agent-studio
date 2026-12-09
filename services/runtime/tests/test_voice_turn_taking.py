"""T-5 (spec/voice/1.0.0 FR-3): turn-taking configured from agent settings.

Unit half: sensitivity compiles into VAD *and* smart-turn windows, the
interruptions switch compiles into the user-turn start strategies, and
per-node turn overrides resolve through ``effective_settings``.

Integration half (the T-4 rig: engine bridge + pipecat fakes, no transport,
no provider network — AC-10): AC-2 shows a barge-in broadcasts an
InterruptionFrame into the speaking TTS within 500 ms of the user's
transcript and the utterance is transcribed and processed anyway; AC-6
shows ``interruptions: off`` leaves agent output fully uninterrupted while
the utterance is still transcribed and answered after the agent finishes.
Per-node overrides are proven mid-session: entering a node whose override
flips turn-taking re-tunes the live VAD analyzer and swaps the live
strategies (the same path ``VoiceEvents`` runs in a real call).

Hermetic rule (AC-10): the smart-turn v3 ONNX model ships inside the
pinned pipecat wheel — these tests assert which strategies/params get
configured and never run analyzer inference on audio.
"""

import asyncio
import contextlib
import time
from datetime import UTC, datetime
from typing import Any, cast

from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    LLMRunFrame,
    LLMTextFrame,
    TranscriptionFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import (
    LLMContext,
    LLMContextMessage,
)
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.turns.user_start import TranscriptionUserTurnStartStrategy, VADUserTurnStartStrategy
from pipecat.turns.user_stop.speech_timeout_user_turn_stop_strategy import (
    SpeechTimeoutUserTurnStopStrategy,
)
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import (
    TurnAnalyzerUserTurnStopStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from ovas_core.engine import TextSession
from ovas_core.spec import (
    AgentSettings,
    AgentSpec,
    AgentStepData,
    AgentStepNode,
    Edge,
    EndNode,
    Graph,
    LlmCondition,
    Position,
    SettingsOverride,
    StartData,
    StartNode,
    TurnSettings,
)
from ovas_core.testing import FakeLlm
from ovas_runtime.api_client import ApiClient
from ovas_runtime.pipeline.bridge import EngineLLMService
from ovas_runtime.pipeline.builder import (
    SENSITIVITY_SMART_TURN,
    SENSITIVITY_VAD,
    build_voice_pipeline,
)
from ovas_runtime.pipeline.session import VoiceEvents
from ovas_runtime.pipeline.testing import FakeLLM, FakeSTT, FakeTTS

POS = Position(x=0, y=0)


def _interrupts(strategy: Any) -> bool:
    """The barge-in switch pipecat stores on a start strategy."""
    return bool(strategy._enable_interruptions)


# --- unit half: settings compile into strategies ------------------------------------


def spec_with(
    *,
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
                data=AgentStepData(label="Main", overrides=entry_overrides),
            ),
            EndNode(id="end", position=POS),
        ],
        edges=[
            Edge(id="e1", source="start", target="a1"),
            Edge(id="e2", source="a1", target="end"),
        ],
    )
    settings = AgentSettings(prompt="You are a test agent.")
    if turn is not None:
        settings.turn = turn
    return AgentSpec(settings=settings, graph=graph)


def build(spec: AgentSpec) -> Any:
    return build_voice_pipeline(spec, stt=FakeSTT(), llm=FakeLLM(), tts=FakeTTS())


def test_t5_sensitivity_compiles_vad_and_smart_turn_windows() -> None:
    """FR-3: one sensitivity dial moves both turn analyzers."""
    vads, turns = {}, {}
    for sensitivity in ("low", "medium", "high"):
        vp = build(spec_with(turn=TurnSettings(sensitivity=sensitivity)))
        vads[sensitivity] = vp.vad_params
        turns[sensitivity] = vp.smart_turn_params
        assert vp.vad_params == SENSITIVITY_VAD[sensitivity]
        assert vp.smart_turn_params == SENSITIVITY_SMART_TURN[sensitivity]
    # low = patient, high = snappy, on both analyzers.
    assert vads["low"].start_secs > vads["medium"].start_secs > vads["high"].start_secs
    assert turns["low"].stop_secs > turns["medium"].stop_secs > turns["high"].stop_secs
    assert turns["medium"] == SmartTurnParams()  # pipecat's shipped defaults


def test_t5_barge_in_switch_compiles_into_start_strategies() -> None:
    """FR-3: with interruptions off the start strategies never interrupt."""
    on = build(spec_with(turn=TurnSettings(interruptions=True)))
    off = build(spec_with(turn=TurnSettings(interruptions=False)))
    for vp, expected in ((on, True), (off, False)):
        strategies = vp.user_turn_strategies()
        assert strategies.start is not None
        assert [type(s) for s in strategies.start] == [
            VADUserTurnStartStrategy,
            TranscriptionUserTurnStartStrategy,
        ]
        assert all(_interrupts(s) is expected for s in strategies.start)
        assert vp.interruptions_enabled is expected


def test_t5_smart_turn_stop_strategy_is_the_local_analyzer() -> None:
    """End-of-turn detection is the smart-turn analyzer, sensitivity-tuned, local."""
    vp = build(spec_with(turn=TurnSettings(sensitivity="high")))
    strategies = vp.user_turn_strategies()
    assert strategies.stop is not None and len(strategies.stop) == 1
    stop = strategies.stop[0]
    assert isinstance(stop, TurnAnalyzerUserTurnStopStrategy)
    analyzer = stop._turn_analyzer
    assert isinstance(analyzer, LocalSmartTurnAnalyzerV3)
    assert analyzer.params.stop_secs == SENSITIVITY_SMART_TURN["high"].stop_secs


def test_t5_node_override_replaces_turn_settings_for_that_step() -> None:
    """FR-3 per-node overrides: the node's turn settings win over the agent's."""
    spec = spec_with(
        turn=TurnSettings(sensitivity="medium", interruptions=True),
        entry_overrides=SettingsOverride(
            turn=TurnSettings(sensitivity="high", interruptions=False)
        ),
    )
    vp = build(spec)
    assert vp.entry.turn == TurnSettings(sensitivity="high", interruptions=False)
    assert vp.vad_params == SENSITIVITY_VAD["high"]
    assert vp.interruptions_enabled is False
    # A node without the override inherits the agent's turn settings.
    end_node = next(n for n in spec.graph.nodes if n.type == "end")
    eff = vp.settings_for(spec, end_node)
    assert eff.turn == TurnSettings(sensitivity="medium", interruptions=True)
    strategies = vp.user_turn_strategies(eff.turn)
    assert strategies.start is not None
    assert all(_interrupts(s) is True for s in strategies.start)


# --- integration half: the T-4 rig, with barge-in probes ---------------------------


class InterruptionProbe(FrameProcessor):
    """Records InterruptionFrames reaching the TTS input, with arrival times."""

    def __init__(self) -> None:
        super().__init__()
        self.arrivals: list[float] = []
        self.spoken: list[str] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, InterruptionFrame):
            self.arrivals.append(time.monotonic())
        if isinstance(frame, LLMTextFrame):
            self.spoken.append(frame.text)
        await self.push_frame(frame, direction)


class TurnRig:
    """T-4's voice rig plus the T-5 production turn wiring (strategies, analyzer,
    per-node re-apply), so these tests exercise the same composer a live call runs."""

    def __init__(
        self,
        spec: AgentSpec,
        llm: FakeLlm,
        *,
        user_turn_stop_timeout: float = 0.2,
    ) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        api = ApiClient()
        api.events = self._record  # type: ignore[method-assign]
        self.composer = VoiceEvents("t5-rig", api)

        async def collect(kind: str, payload: dict[str, Any]) -> None:
            self.events.append((kind, payload))
            await self.composer.emit(kind, payload)

        self.engine = TextSession(
            spec=spec, llm=llm, emit=collect, default_model="test-model", tools={}
        )
        bridge = EngineLLMService(self.engine, emit=collect)
        self.bridge = bridge
        self.composer.bind(bridge)
        vp = build_voice_pipeline(spec, stt=FakeSTT(), llm=bridge, tts=FakeTTS())
        self.vp = vp

        # Same construction as session.py's offer path: strategies from settings,
        # stop swapped for the speech timeout because injected transcripts have no
        # VAD audio (T-4 test seam, verbatim).
        self.analyzer = SileroVADAnalyzer(params=vp.vad_params)
        strategies = vp.user_turn_strategies()
        self.injected_start = strategies.start
        pair = LLMContextAggregatorPair(
            LLMContext(messages=cast("list[LLMContextMessage]", vp.initial_messages)),
            user_params=LLMUserAggregatorParams(
                vad_analyzer=self.analyzer,
                user_turn_strategies=UserTurnStrategies(
                    start=strategies.start,
                    stop=[
                        SpeechTimeoutUserTurnStopStrategy(
                            user_speech_timeout=user_turn_stop_timeout
                        )
                    ],
                ),
            ),
        )
        self.user_agg = pair.user()
        self.probe = InterruptionProbe()
        pipeline = Pipeline([vp.stt, self.user_agg, vp.llm, self.probe, vp.tts, pair.assistant()])
        self.worker = PipelineWorker(
            pipeline, params=PipelineParams(enable_metrics=True), cancel_on_idle_timeout=False
        )
        self.composer.attach(
            vp, spec, self.worker, vad_analyzer=self.analyzer, user_agg=self.user_agg
        )
        self.runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        self.task: asyncio.Task[Any] | None = None
        self.last_say_ts = 0.0

    async def __aenter__(self) -> "TurnRig":
        await self.runner.add_workers(self.worker)
        self.task = asyncio.create_task(self.runner.run())
        await self.worker.queue_frames([LLMRunFrame()])
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.runner.cancel()
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task

    async def say(self, text: str) -> None:
        self.last_say_ts = time.monotonic()
        await self.worker.queue_frames(
            [
                TranscriptionFrame(
                    text=text, user_id="caller", timestamp=datetime.now(UTC).isoformat()
                )
            ]
        )

    def kinds(self) -> list[str]:
        return [k for k, _ in self.events]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [p for k, p in self.events if k == kind]

    def heard(self, text: str) -> bool:
        return any(text in str(p.get("text", "")) for k, p in self.events if k == "user_message")

    async def _record(self, session_id: str, events: list[dict[str, Any]]) -> None:
        pass

    async def wait_for(self, pred: Any, deadline_secs: float = 15.0) -> None:
        async def _poll() -> None:
            while not pred():  # noqa: ASYNC110 — tiny polling probe, not a worker loop
                await asyncio.sleep(0.05)

        await asyncio.wait_for(_poll(), timeout=deadline_secs)

    def spoke(self, text: str) -> Any:
        return lambda: text in "".join(self.probe.spoken)


def turn_spec(*, turn: TurnSettings, node_b_override: SettingsOverride | None = None) -> AgentSpec:
    """start -> a1 -> (llm edge) a2 -> end, a2 optionally overriding turn settings."""
    nodes: list[Any] = [
        StartNode(id="start", position=POS, data=StartData(first_message="Hello there.")),
        AgentStepNode(id="a1", position=POS, data=AgentStepData(label="Main", prompt="Handle it.")),
        AgentStepNode(
            id="a2",
            position=POS,
            data=AgentStepData(label="Narrow", prompt="Wrap up.", overrides=node_b_override),
        ),
        EndNode(id="end", position=POS),
    ]
    edges = [
        Edge(id="e1", source="start", target="a1"),
        Edge(
            id="e2",
            source="a1",
            target="a2",
            condition=LlmCondition(text="the caller says continue"),
        ),
    ]
    return AgentSpec(
        settings=AgentSettings(prompt="You are a test agent.", turn=turn),
        graph=Graph(nodes=nodes, edges=edges),
    )


async def test_t5_ac2_barge_in_interrupts_agent_and_transcribes() -> None:
    """AC-2: with interruptions on (default), user speech interrupts the speaking
    agent within 500 ms at the TTS seam, and the utterance is transcribed/processed.
    (Wall-clock audio stop is measured end-to-end by T-10; this is the hermetic
    frame-level twin: the InterruptionFrame lands at the TTS input < 500 ms after
    the user's transcript appears.)"""
    spec = turn_spec(turn=TurnSettings())  # medium, interruptions True
    llm = FakeLlm(replies=["Reply one.", "Heard your barge in."])
    async with TurnRig(spec, llm) as rig:
        await rig.wait_for(rig.spoke("Hello there."))
        await rig.say("first question")
        await rig.wait_for(rig.spoke("Reply one."))
        # Agent is mid/consecutively speaking; the caller jumps in.
        await rig.say("hold on, let me talk")
        await rig.wait_for(lambda: rig.probe.arrivals, deadline_secs=1.0)
        assert rig.probe.arrivals[0] - rig.last_say_ts < 0.5  # AC-2's 500 ms at the seam
        await rig.wait_for(lambda: rig.heard("hold on, let me talk"))
        await rig.wait_for(rig.spoke("Heard your barge in."))
        assert rig.engine.ended is False


async def test_t5_ac6_interruptions_off_agent_finishes_utterance_still_transcribed() -> None:
    """AC-6: with interruptions off, user speech during agent audio never stops
    the agent (no InterruptionFrame reaches TTS, the full reply is spoken), and
    the utterance is still transcribed and answered once the agent finishes."""
    spec = turn_spec(turn=TurnSettings(sensitivity="medium", interruptions=False))
    llm = FakeLlm(replies=["Reply one.", "Heard you after I finished."])
    async with TurnRig(spec, llm) as rig:
        await rig.wait_for(rig.spoke("Hello there."))
        await rig.say("first question")
        await rig.wait_for(rig.spoke("Reply one."))
        await rig.say("I am talking over the agent")
        # The agent's output is complete and was never interrupted...
        assert rig.probe.arrivals == []
        assert "Reply one." in "".join(rig.probe.spoken)
        # ...and the utterance was captured and processed afterwards.
        await rig.wait_for(lambda: rig.heard("I am talking over the agent"))
        await rig.wait_for(rig.spoke("Heard you after I finished."))
        assert rig.probe.arrivals == []


async def test_t5_node_override_reapplies_turn_taking_mid_session() -> None:
    """FR-3 per-node overrides reach the *live* pipeline: entering a2 (override
    interruptions off, sensitivity high) re-tunes the running VAD analyzer and
    swaps the live strategies, without tearing down media."""
    spec = turn_spec(
        turn=TurnSettings(sensitivity="medium", interruptions=True),
        node_b_override=SettingsOverride(
            turn=TurnSettings(sensitivity="high", interruptions=False)
        ),
    )
    llm = FakeLlm(replies=["Moving on.", "Narrow node reply."], choices=[1])
    async with TurnRig(spec, llm) as rig:
        await rig.wait_for(rig.spoke("Hello there."))
        assert rig.analyzer.params == SENSITIVITY_VAD["medium"]  # a1: agent settings
        await rig.say("please continue")
        # Barge-in is ON at a1: this first turn interrupts (the switch is real).
        await rig.wait_for(lambda: len(rig.probe.arrivals) >= 1, deadline_secs=1.0)
        await rig.wait_for(lambda: rig.engine.current == "a2")
        # Production composer ran the node_enter re-apply; verify the live objects.
        await rig.wait_for(lambda: rig.analyzer.params == SENSITIVITY_VAD["high"])
        controller = rig.user_agg._user_turn_controller
        live = controller._user_turn_strategies
        assert live.start is not None
        assert all(_interrupts(s) is False for s in live.start)
        # And the swapped barge-in switch is real: a turn after the node change
        # never interrupts at the TTS seam.
        await rig.wait_for(rig.spoke("Moving on."))
        before = len(rig.probe.arrivals)
        await rig.say("talking over again")
        await rig.wait_for(lambda: rig.heard("talking over again"), deadline_secs=5.0)
        assert len(rig.probe.arrivals) == before
