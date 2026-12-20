"""Engine bridge tests (T-4, spec/voice/1.0.0 FR-2/DD-2; verified by AC-3).

AC-3 says a voice turn runs the *text-mode engine step*. These tests drive the
exact text-mode rig (``TextSession`` + ``FakeLlm``) through the compiled pipecat
pipeline: an injected ``TranscriptionFrame`` stands in for live audio, the
user-aggregator's turn strategy closes the turn like VAD would, and the observable
turn output is the bridge's streamed text (``LLMTextFrame``s at the TTS input)
plus the engine events. If edges, tools, extracts and node changes behave here
exactly as in ``packages/core/tests/test_engine.py``, there is one brain.

Hermetic: pipecat fakes only (AC-10). No transport, no audio, no provider.
"""

import asyncio
import contextlib
from datetime import UTC, datetime
from typing import Any, cast

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    Frame,
    LLMRunFrame,
    LLMTextFrame,
    ServiceUpdateSettingsFrame,
    TranscriptionFrame,
    TTSUpdateSettingsFrame,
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
from pipecat.services.tts_service import TTSService
from pipecat.turns.user_stop.speech_timeout_user_turn_stop_strategy import (
    SpeechTimeoutUserTurnStopStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from ovas_core.engine import TextSession, ToolCall
from ovas_core.spec import (
    AgentSettings,
    AgentSpec,
    AgentStepData,
    AgentStepNode,
    BuiltinToolRef,
    Edge,
    EndNode,
    Graph,
    LlmCondition,
    Position,
    SettingsOverride,
    StartData,
    StartNode,
    VoiceSettings,
    WorkspaceToolRef,
)
from ovas_core.testing import FakeLlm
from ovas_core.tools import WebhookTool
from ovas_runtime.api_client import ApiClient
from ovas_runtime.pipeline.bridge import EngineLLMService
from ovas_runtime.pipeline.builder import build_voice_pipeline
from ovas_runtime.pipeline.instrumentation import TurnInstrumentation
from ovas_runtime.pipeline.session import VoiceEvents
from ovas_runtime.pipeline.testing import FakeSTT, FakeTTS

POS = Position(x=0, y=0)


def step(node_id: str, label: str, prompt: str) -> AgentStepNode:
    return AgentStepNode(id=node_id, position=POS, data=AgentStepData(label=label, prompt=prompt))


def make_spec(nodes: list[Any], edges: list[Edge], *, tools: list[Any] | None = None) -> AgentSpec:
    return AgentSpec(
        settings=AgentSettings(prompt="You are a test agent.", first_message="Hello there."),
        graph=Graph(nodes=nodes, edges=edges),
        tools=tools or [],
    )


def base_graph() -> tuple[list[Any], list[Edge]]:
    return (
        [
            StartNode(id="start", position=POS, data=StartData(first_message="Hello there.")),
            step("a1", "Main", "Handle the call."),
            EndNode(id="end", position=POS),
        ],
        [Edge(id="e1", source="start", target="a1")],
    )


class Collector(FrameProcessor):
    """Observes the text chunks the bridge feeds into TTS (LLMTextFrames).

    Positioned between the bridge and FakeTTS: proving the engine's reply reaches
    the TTS input is the media-half claim; T-3's real adapter + loopback (T-2)
    cover what comes out the other side.
    """

    def __init__(self) -> None:
        super().__init__()
        self.text: list[str] = []
        self.updates: list[ServiceUpdateSettingsFrame] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMTextFrame):
            self.text.append(frame.text)
        if isinstance(frame, ServiceUpdateSettingsFrame):
            self.updates.append(frame)
        await self.push_frame(frame, direction)


class Rig:
    """Voice-mode twin of test_engine.py's run(): TextSession + FakeLlm in a live pipeline."""

    bridge: EngineLLMService  # set in __init__; `collect` closes over it before then

    def __init__(
        self,
        spec: AgentSpec,
        llm: FakeLlm,
        *,
        tools: dict[str, WebhookTool] | None = None,
        call_tool: Any = None,
        tts: TTSService | None = None,
        instrument: bool = False,
    ) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.flushed: list[dict[str, Any]] = []

        api = ApiClient()
        # AC-10: this rig never talks to the API; event batches are recorded only.
        api.events = self._record  # type: ignore[method-assign]

        # The *production* composer (session.py): token streaming into the bridge,
        # assistant_message fallback, node_enter media re-apply all run for real.
        self.composer = VoiceEvents("t4-rig", api)

        async def collect(kind: str, payload: dict[str, Any]) -> None:
            self.events.append((kind, payload))
            await self.composer.emit(kind, payload)

        self.engine = TextSession(
            spec=spec,
            llm=llm,
            emit=collect,
            default_model="test-model",
            tools=tools or {},
            call_tool=call_tool,
        )
        bridge = EngineLLMService(self.engine, emit=collect)
        self.bridge = bridge
        self.composer.bind(bridge)  # same as session.py: composer streams through the bridge
        tts_service = tts or FakeTTS()
        vp = build_voice_pipeline(spec, stt=FakeSTT(), llm=bridge, tts=tts_service)
        pair = LLMContextAggregatorPair(
            LLMContext(messages=cast("list[LLMContextMessage]", vp.initial_messages)),
            user_params=LLMUserAggregatorParams(
                vad_analyzer=SileroVADAnalyzer(params=vp.vad_params),
                # TranscriptionFrame injection has no VAD audio; the speech-timeout
                # strategy closes the turn like hearing the caller stop would.
                user_turn_strategies=UserTurnStrategies(
                    stop=[SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=0.2)]
                ),
            ),
        )
        self.collector = Collector()
        pipeline = Pipeline(
            [vp.stt, pair.user(), vp.llm, self.collector, tts_service, pair.assistant()]
        )
        observers = None
        if instrument:
            # T-6: the production observer, exactly as session.py attaches it.
            self.instrument = TurnInstrumentation(
                emit=self.composer.emit, stt_name=vp.stt.name, tts_name=vp.tts.name
            )
            observers = [self.instrument]
        self.worker = PipelineWorker(
            pipeline,
            params=PipelineParams(enable_metrics=True),
            observers=observers,
            cancel_on_idle_timeout=False,
        )
        self.composer.attach(vp, spec, self.worker)
        self.runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        self.task: asyncio.Task[Any] | None = None

    async def __aenter__(self) -> "Rig":
        await self.runner.add_workers(self.worker)
        self.task = asyncio.create_task(self.runner.run())
        # Same kickoff the transport's on_client_connected does in a live call.
        await self.worker.queue_frames([LLMRunFrame()])
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.runner.cancel()
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task  # join so no thread/task outlives the test

    async def say(self, text: str) -> None:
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

    def spoken(self) -> str:
        return "".join(self.collector.text)

    async def _record(self, session_id: str, events: list[dict[str, Any]]) -> None:
        self.flushed.extend(events)

    async def wait_for(self, pred: Any, deadline_secs: float = 15.0) -> None:
        async def _poll() -> None:
            while not pred():  # noqa: ASYNC110 — tiny polling probe, not a worker loop
                await asyncio.sleep(0.05)

        await asyncio.wait_for(_poll(), timeout=deadline_secs)

    def saw_message(self, text: str) -> Any:
        return lambda: any(
            text in str(p.get("text", "")) for k, p in self.events if k == "assistant_message"
        )


async def test_t4_first_bot_turn_speaks_the_engine_opening() -> None:
    """AC-1 media half: the opening line flows engine -> bridge -> TTS, no provider."""
    nodes, edges = base_graph()
    spec = make_spec(nodes, edges)
    async with Rig(spec, FakeLlm(replies=["OK."])) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.wait_for(lambda: "Hello there." in rig.spoken())
        # Exact text-mode sequence: enter start, say the opening, take e1, enter a1.
        assert rig.kinds()[:4] == ["node_enter", "assistant_message", "edge", "node_enter"]
        assert rig.of("edge")[0]["edge_id"] == "e1"
        assert rig.of("node_enter")[-1]["node_id"] == "a1"


async def test_t4_user_turn_runs_edges_and_node_change_ac3() -> None:
    """AC-3 core: the finalized transcript drives edge eval + node change in-pipeline."""
    nodes, edges = base_graph()
    edges.append(
        Edge(
            id="e2",
            source="a1",
            target="a2",
            condition=LlmCondition(text="the caller wants a human"),
        )
    )
    nodes.append(
        AgentStepNode(
            id="a2",
            position=POS,
            data=AgentStepData(
                label="Warm transfer",
                prompt="Say you are transferring.",
                overrides=SettingsOverride(voice=VoiceSettings(voice_id="bf_emma")),
            ),
        )
    )
    spec = make_spec(nodes, edges)
    llm = FakeLlm(replies=["Transferring you now.", "Anything else?"], choices=[1])
    async with Rig(spec, llm) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("I want a human please.")
        await rig.wait_for(lambda: rig.engine.current == "a2")
        assert any(e["edge_id"] == "e2" for e in rig.of("edge"))
        assert rig.of("node_enter")[-1]["node_id"] == "a2"
        await rig.wait_for(lambda: "Transferring you now." in rig.spoken())
        # T-4: entering a2 re-applied its per-node media settings *in the live
        # pipeline* — control frames, same services, no media teardown.
        await rig.wait_for(
            lambda: any(isinstance(f, TTSUpdateSettingsFrame) for f in rig.collector.updates[2:])
        )
        tts_updates = [f for f in rig.collector.updates if isinstance(f, TTSUpdateSettingsFrame)]
        delta = tts_updates[-1].delta
        assert delta is not None and delta.voice == "bf_emma"
        # The pipeline survived the node change: another turn still speaks.
        await rig.say("No that is all.")
        await rig.wait_for(rig.saw_message("Anything else?"))
        assert rig.engine.ended is False


async def test_t4_workspace_tool_runs_in_a_voice_turn() -> None:
    """AC-3 tool half: ToolCall from the model runs the same _run_tool path."""
    calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(tool_id: str, arguments: dict[str, Any], node_id: str) -> dict[str, Any]:
        calls.append((tool_id, arguments))
        return {"ok": True, "status": "done", "latency_ms": 5, "body": {"slots": ["9:00"]}}

    slots = WebhookTool(
        name="find_slots",
        description="Find free appointment slots on a day.",
        parameters={
            "type": "object",
            "properties": {"day": {"type": "string"}},
            "required": ["day"],
        },
        url="https://cal.invalid/slots",
    )
    nodes, edges = base_graph()
    spec = make_spec(nodes, edges, tools=[WorkspaceToolRef(tool_id="t1")])
    llm = FakeLlm(
        replies=[
            ToolCall(id="1", name="find_slots", arguments={"day": "friday"}),
            "Friday has nine am.",
        ],
        choices=[0],
    )
    async with Rig(spec, llm, tools={"t1": slots}, call_tool=call_tool) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("Any slots on friday?")
        await rig.wait_for(lambda: calls)
        assert calls[0][0] == "t1"
        assert calls[0][1] == {"day": "friday"}
        assert any(e["name"] == "find_slots" for e in rig.of("tool_call"))
        await rig.wait_for(rig.saw_message("Friday has nine am."))


async def test_t4_end_session_tool_ends_exactly_like_text_mode() -> None:
    """AC-3 parity for endings: text mode breaks the tool round on end_session
    (engine.py ``if self.ended: break``), so voice ends without a follow-up line."""
    nodes, edges = base_graph()
    spec = make_spec(nodes, edges, tools=[BuiltinToolRef(name="end_session")])
    llm = FakeLlm(replies=[ToolCall(id="1", name="end_session", arguments={}), "Goodbye!"])
    async with Rig(spec, llm) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("That is everything, thanks.")
        await rig.wait_for(lambda: "ended" in rig.kinds())
        assert rig.engine.outcome == "ended_by_agent"
        assert any(e["name"] == "end_session" for e in rig.of("tool_call"))
        # Parity: the scripted "Goodbye!" is never streamed in either mode.
        assert all(p["text"] == "Hello there." for p in rig.of("assistant_message"))
        assert "Goodbye!" not in rig.spoken()


class SlowJudgeLlm(FakeLlm):
    """A model whose exit judgement takes a while, like a small local model's structured call."""

    async def json(self, messages, *, model, schema, max_tokens=None):  # type: ignore[override]
        await asyncio.sleep(0.6)
        return await super().json(messages, model=model, schema=schema, max_tokens=max_tokens)


def judged_graph() -> Any:
    nodes, edges = base_graph()
    nodes.append(step("a2", "Escalate", "Escalate."))
    edges.append(
        Edge(id="e2", source="a1", target="a2", condition=LlmCondition(text="wants a human"))
    )
    return make_spec(nodes, edges)


async def test_a_line_said_in_pieces_reaches_the_engine_as_one_turn() -> None:
    """natural-call AC-1, AC-2: the caller goes on while the agent is still working on the first
    piece (nothing spoken yet). The agent must answer the whole line, and the cut-short turn
    leaves nothing behind."""
    llm = SlowJudgeLlm(replies=["Got it."], choices=[0, 0])
    async with Rig(judged_graph(), llm) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("It's 0491 571 156.")
        await asyncio.sleep(0.45)  # the turn closed and the engine is judging the step's exit
        await rig.say("Is she going to be okay?")
        await rig.wait_for(rig.saw_message("Got it."))
        users = [m["content"] for m in rig.engine.history if m["role"] == "user"]
        assert users == ["It's 0491 571 156. Is she going to be okay?"]
        assert len(rig.of("turn_abandoned")) == 1
        assert rig.engine.current == "a1"


async def test_a_new_line_after_the_agent_spoke_is_its_own_turn() -> None:
    """natural-call AC-1 (second half), FR-3."""
    llm = SlowJudgeLlm(replies=["Got it.", "Sure."], choices=[0, 0])
    async with Rig(judged_graph(), llm) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("It's 0491 571 156.")
        await rig.wait_for(rig.saw_message("Got it."))
        await rig.say("Is she going to be okay?")
        await rig.wait_for(rig.saw_message("Sure."))
        users = [m["content"] for m in rig.engine.history if m["role"] == "user"]
        assert users == ["It's 0491 571 156.", "Is she going to be okay?"]
        assert not rig.of("turn_abandoned")
