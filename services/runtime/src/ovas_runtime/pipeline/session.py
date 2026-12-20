"""A live voice session: SmallWebRTC transport + compiled pipeline in a Pipecat worker.

T-2 (spec/voice/1.0.0 FR-2, DD-3). Signaling is plain HTTP JSON like pipecat's own
SmallWebRTC examples: ``POST offer`` (SDP in, answer + ``pc_id`` out) and ``PATCH ice``
(trickle candidates by ``pc_id``). Media then flows peer-to-peer over host ICE — no
STUN/TURN by default, which is exactly DD-3: dev and single-box deployments have the
browser and the runtime on the same host/LAN. ``OVAS_ICE_SERVERS`` (comma-separated
urls) opts into STUN/TURN for anything beyond that.

T-4 (FR-2, DD-2) wires the brain in: the session payload the API returns drives the
same ``TextSession`` the text WebSocket builds, and the pipeline's LLM slot is the
:class:`EngineLLMService` bridge — one conversation loop, voice adds only media.
Engine events (user/assistant messages, node changes, ended) are flushed to the API
in batches exactly like text mode; session limits from the spec (idle timeout, max
duration) are enforced here, over the voice turn stream.

The pipeline is the one the builder compiles (FR-1): transport in -> STT -> user
aggregator (VAD/turn-taking live here in pipecat 1.18; T-5 configures them from
agent settings: sensitivity -> VAD + smart-turn windows, interruptions -> the
barge-in switch on the start strategies, re-applied per node on node changes) ->
LLM -> pronunciation rewriter (T-9, FR-5: term -> say applied immediately before
synthesis) -> TTS -> assistant aggregator -> transport out.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, cast

from aiortc.sdp import candidate_from_sdp
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    LLMRunFrame,
    STTUpdateSettingsFrame,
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
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.turns.user_stop.speech_timeout_user_turn_stop_strategy import (
    SpeechTimeoutUserTurnStopStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from ovas_core.engine import Emit, TextSession
from ovas_core.spec import AgentSpec
from ovas_core.tools import WebhookTool
from ovas_runtime.api_client import ApiClient
from ovas_runtime.config import get_settings
from ovas_runtime.llm import OpenAICompatibleLlm
from ovas_runtime.pipeline.bridge import EngineLLMService

from .adapters import KokoroTTSAdapter, WhisperSTTAdapter
from .builder import SENSITIVITY_VAD, build_voice_pipeline
from .instrumentation import TurnInstrumentation
from .recording import RecordingObserver, SessionRecorder

log = logging.getLogger("ovas.runtime.voice")

# Same rule as the text WebSocket: token chunks are streamed to the caller (here:
# to TTS through the bridge) and never stored as events.
NOT_STORED = {"token"}


def production_services() -> tuple[STTService, TTSService]:
    """The real media services for a session: the whisper/kokoro adapters (T-3).

    The LLM slot is *not* a provider service: DD-2 keeps one brain, so the LLM is
    always the engine bridge (T-4); the workspace LLM config feeds the TextSession.
    """
    settings = get_settings()
    return (
        WhisperSTTAdapter(base_url=settings.stt_url),
        KokoroTTSAdapter(base_url=settings.tts_url),
    )


@dataclass
class VoiceServices:
    """Test seam (AC-10): inject fake media services and/or a scripted engine.

    ``engine`` (e.g. a ``TextSession`` over ``FakeLlm``) replaces the session-built
    engine; its ``emit`` is re-bound to the live event composer by the manager.
    """

    stt: STTService
    tts: TTSService
    engine: TextSession | None = None


FLUSH_ON = frozenset(
    {
        "assistant_message",
        "user_message",
        "ended",
        "node_enter",
        "turn_latency",
        "edge",
        "variable_set",
        "variable_rejected",
        "tool_call",
        "tool_result",
        "card",  # live-chat FR-12
    }
)


class VoiceEvents:
    """One voice session's engine-event sink: speak replies, store everything else.

    Mirrors the text WS emitter in ``main.py``: ``token`` chunks stream live to TTS
    via the bridge; ``_say`` lines (first message, node/end lines) have no tokens,
    so the full text is streamed when the assistant message arrives instead; every
    non-token event is buffered and flushed to the API in batches.
    """

    def __init__(self, session_id: str, api: ApiClient) -> None:
        self.session_id = session_id
        self._api = api
        self._bridge: EngineLLMService | None = None
        self._vp: Any = None
        self._spec: AgentSpec | None = None
        self._worker: PipelineWorker | None = None
        self._vad_analyzer: Any = None
        self._user_agg: Any = None
        self._events: list[dict[str, Any]] = []
        self._lock = asyncio.Lock()
        self._streamed_tokens = False
        self.ended = False
        self.last_user_activity = time.monotonic()
        # Someone is talking right now: the agent mid-reply or the caller mid-sentence. The idle
        # limit measures silence, so it does not run while either side speaks.
        self._agent_speaking = False
        self._agent_spoke = 0  # how many times the agent has started speaking
        self._user_speaking = False
        # Sees every event as it happens, before it is batched for the API: the eval player
        # (evals FR-10) waits on the agent's speaking state without polling stored events.
        self.listener: Emit | None = None

    def bind(self, bridge: EngineLLMService) -> None:
        self._bridge = bridge

    def attach(
        self,
        vp: Any,
        spec: AgentSpec,
        worker: PipelineWorker,
        *,
        vad_analyzer: Any = None,
        user_agg: Any = None,
    ) -> None:
        """Wire per-node re-apply: needs the compiled pipeline + live worker, and
        (T-5) the live VAD analyzer and user aggregator to retune turn-taking on."""
        self._vp, self._spec, self._worker = vp, spec, worker
        self._vad_analyzer, self._user_agg = vad_analyzer, user_agg

    async def _reapply_media_settings(self, node_id: str) -> None:
        """T-4/T-5: node changes re-apply per-node settings without tearing down media.

        The LLM half is per-call inside the engine (``engine._model()``); the media
        half (STT language, TTS voice) travels as pipecat control frames through the
        *same* live services and transport — no pipeline rebuild. The turn-taking
        half (T-5, per-node overrides): the VAD analyzer is ours to retune through
        its public ``set_params``, and the user-turn strategies swap in place via
        the user aggregator's turn controller — the same idempotent
        ``update_strategies`` pipecat itself runs when an STT service recommends
        strategies mid-call (1.18 exposes no public frame for it, so this is one
        guarded private hop; a missed turn re-tune must never drop the call).
        """
        if self._vp is None or self._spec is None or self._worker is None:
            return
        node = next((n for n in self._spec.graph.nodes if n.id == node_id), None)
        eff = self._vp.settings_for(self._spec, node)
        stt_s, _llm_s, tts_s = self._vp.service_settings(eff, self._spec)
        try:
            await self._worker.queue_frames(
                [STTUpdateSettingsFrame(delta=stt_s), TTSUpdateSettingsFrame(delta=tts_s)]
            )
        except Exception:  # a missed settings update must never drop the call
            log.exception("could not re-apply media settings for node %s", node_id)
        if self._vad_analyzer is not None:
            try:
                self._vad_analyzer.set_params(SENSITIVITY_VAD[eff.turn.sensitivity])
            except Exception:  # same rule: retuning sensitivity is best-effort
                log.exception("could not re-apply VAD params for node %s", node_id)
        if self._user_agg is not None:
            try:
                controller = getattr(self._user_agg, "_user_turn_controller", None)
                if controller is not None:
                    await controller.update_strategies(self._vp.user_turn_strategies(eff.turn))
            except Exception:
                log.exception("could not re-apply turn strategies for node %s", node_id)

    @property
    def agent_speaking(self) -> bool:
        return self._agent_speaking

    @property
    def agent_spoke(self) -> int:
        return self._agent_spoke

    def quiet_for(self, now: float | None = None) -> float:
        """Seconds of silence: 0 while the agent or the caller is speaking (idle limit)."""
        if self._agent_speaking or self._user_speaking:
            return 0.0
        return (time.monotonic() if now is None else now) - self.last_user_activity

    async def emit(self, kind: str, payload: dict[str, Any]) -> None:
        if self.listener is not None and kind != "token":
            try:
                await self.listener(kind, payload)
            except Exception:  # an observer must never break the call
                log.exception("event listener failed for %s", self.session_id)
        if kind == "token":
            self._streamed_tokens = True
            if self._bridge is not None:
                await self._bridge.stream(str(payload.get("text", "")))
            return
        if kind == "speaking_started":
            self._agent_speaking = True
            self._agent_spoke += 1
        elif kind == "speaking_stopped":
            self._agent_speaking = False
            self.last_user_activity = time.monotonic()
        elif kind == "user_speaking":
            self._user_speaking = payload.get("state") == "started"
            self.last_user_activity = time.monotonic()
        elif kind == "user_message":
            self.last_user_activity = time.monotonic()
        if kind == "node_enter":
            await self._reapply_media_settings(str(payload.get("node_id", "")))
        if kind == "assistant_message" and not self._streamed_tokens and self._bridge is not None:
            await self._bridge.stream(str(payload.get("text", "")))
        self._streamed_tokens = False
        if kind == "ended":
            self.ended = True
        if kind not in NOT_STORED:
            async with self._lock:
                self._events.append({"type": kind, "payload": payload})
        # Flush at turn boundaries so a refresh/crash mid-call loses at most the
        # turn in flight (same guarantee as the text stream). T-6: turn_latency
        # closes a turn, so it flushes the speaking-state frames that rode with it.
        # Demo stage T-6 (FR-15): branches, collected details and tool events flush as they
        # happen too, so the console and an open stage see them within one poll.
        if kind in FLUSH_ON:
            await self.flush()

    async def flush(self) -> None:
        async with self._lock:
            batch, self._events[:] = list(self._events), []
        if not batch:
            return
        try:
            await self._api.events(self.session_id, batch)
        except Exception:  # keep the conversation going; the events are logged instead
            log.exception("could not store %d voice events for %s", len(batch), self.session_id)
            async with self._lock:
                self._events[:0] = batch  # re-queue for the next flush


@dataclass
class VoiceSession:
    pc_id: str
    session_id: str
    conn: SmallWebRTCConnection
    worker: PipelineWorker
    runner: WorkerRunner
    api: ApiClient
    engine: TextSession
    events: VoiceEvents
    recorder: SessionRecorder
    task: asyncio.Task[Any] = field(default=None, repr=False)  # type: ignore[assignment]
    watchdog: asyncio.Task[Any] | None = None
    closed: bool = False


class VoiceSessionManager:
    """Tracks live voice sessions by ``pc_id`` (offer/PATCH/disconnect lifecycle)."""

    # After the engine says "ended" the goodbye line is still to be voiced and played: hang up only
    # once the agent has finished speaking it. `drain_on_end_secs` is how long to wait for it to
    # start (TTS lag), `drain_max_secs` the most to wait for it to finish, `drain_tail_secs` the
    # beat that lets the last of the audio reach the caller.
    drain_on_end_secs = 3.0
    drain_max_secs = 20.0
    drain_tail_secs = 0.6

    def __init__(self) -> None:
        self._sessions: dict[str, VoiceSession] = {}

    async def handle_offer(
        self,
        session_id: str,
        data: dict[str, Any],
        sdp: str,
        sdp_type: str,
        *,
        api: ApiClient,
        services: VoiceServices | None = None,
        user_turn_stop_timeout: float | None = None,
        listener: Emit | None = None,
    ) -> dict[str, str]:
        """Create transport+engine+pipeline for one call and answer the SDP offer.

        ``data`` is the API session payload (spec, llm, tools, variables) — the same
        shape the text WebSocket consumes. ``services`` lets tests inject the fakes
        from ``pipeline.testing`` (AC-10); ``user_turn_stop_timeout`` overrides the
        turn-close timeout for transcription-only injection in tests.
        Ownership of ``api`` transfers to the session; it is closed on ``_close``.
        """
        try:
            return await self._offer(
                session_id, data, sdp, sdp_type, api, services, user_turn_stop_timeout, listener
            )
        except Exception:
            await api.aclose()  # never leak the client when the call failed to start
            raise

    async def _offer(
        self,
        session_id: str,
        data: dict[str, Any],
        sdp: str,
        sdp_type: str,
        api: ApiClient,
        services: VoiceServices | None,
        user_turn_stop_timeout: float | None,
        listener: Emit | None = None,
    ) -> dict[str, str]:
        ice = [s.strip() for s in get_settings().ice_servers.split(",") if s.strip()]
        conn = SmallWebRTCConnection(ice_servers=ice or None)
        await conn.initialize(sdp, sdp_type)

        transport = SmallWebRTCTransport(
            webrtc_connection=conn,
            params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
        )

        spec = AgentSpec.model_validate(data["spec"])
        events = VoiceEvents(session_id, api)
        events.listener = listener
        prod_stt, prod_tts = production_services()
        stt = services.stt if services else prod_stt
        tts = services.tts if services else prod_tts
        engine = (services.engine if services else None) or self._build_engine(
            session_id, data, api, spec
        )
        engine.emit = events.emit  # live streaming starts with this call
        llm = EngineLLMService(engine, emit=events.emit)
        events.bind(llm)

        vp = build_voice_pipeline(spec, stt=stt, llm=llm, tts=tts)

        # T-5 (FR-3): turn-taking comes from the entry node's effective settings —
        # sensitivity drives the VAD analyzer and the smart-turn stop window, and
        # the interruptions switch rides on the start strategies so user speech
        # only interrupts the agent when the agent allows it (AC-2 / AC-6).
        vad_analyzer = SileroVADAnalyzer(params=vp.vad_params)
        user_params = LLMUserAggregatorParams(vad_analyzer=vad_analyzer)
        strategies = vp.user_turn_strategies()
        if user_turn_stop_timeout is not None:
            # TranscriptionFrame-only injection has no VAD audio, and the smart-turn
            # stop strategy would wait the full stop timeout; a short speech timeout
            # closes injected turns promptly (tests only). Start strategies — which
            # carry the barge-in switch — stay as configured.
            strategies = UserTurnStrategies(
                start=strategies.start,
                stop=[
                    SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=user_turn_stop_timeout)
                ],
            )
        user_params.user_turn_strategies = strategies
        context = LLMContext(messages=cast("list[LLMContextMessage]", vp.initial_messages))
        pair = LLMContextAggregatorPair(context, user_params=user_params)
        user_agg = pair.user()
        pipeline = Pipeline(
            [
                transport.input(),
                vp.stt,
                user_agg,
                vp.llm,
                vp.pronunciation,  # T-9 (FR-5): dictionary applied just before synthesis
                vp.tts,
                pair.assistant(),
                transport.output(),
            ]
        )
        # cancel_on_idle_timeout off: pipecat's generic idle guard is not
        # session-aware; the OVAS limits (spec Limits: idle_timeout_seconds,
        # max_session_seconds) are enforced by the watchdog below over the voice
        # turn stream, ending the conversation through the engine.
        # T-6 (FR-6): the turn-latency/speaking-state observer rides the worker.
        instrument = TurnInstrumentation(
            emit=events.emit, stt_name=vp.stt.name, tts_name=vp.tts.name
        )
        # T-7 (FR-7): the recording observer taps user and agent audio; every
        # voice session gets one mixed server-side WAV, uploaded on close.
        recorder = SessionRecorder()
        worker = PipelineWorker(
            pipeline,
            params=PipelineParams(enable_metrics=True),
            observers=[instrument, RecordingObserver(recorder)],
            cancel_on_idle_timeout=False,
        )
        runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        await runner.add_workers(worker)

        vs = VoiceSession(
            pc_id="",
            session_id=session_id,
            conn=conn,
            worker=worker,
            runner=runner,
            api=api,
            engine=engine,
            events=events,
            recorder=recorder,
        )
        events.attach(vp, spec, worker, vad_analyzer=vad_analyzer, user_agg=user_agg)

        @transport.event_handler("on_client_connected")
        async def _connected(_transport: Any, _conn: Any) -> None:
            # Media is up: the bridge's first context run starts the engine
            # (start node + opening message spoken through the same turn path).
            await worker.queue_frames([LLMRunFrame()])

        @transport.event_handler("on_client_disconnected")
        async def _disconnected(_transport: Any, _conn: Any) -> None:
            await self._close(vs.pc_id, "disconnected")

        async def _conn_down(*_args: Any) -> None:
            await self._close(vs.pc_id, "disconnected")

        for name in ("disconnected", "closed", "failed"):
            conn.event_handler(name)(_conn_down)

        vs.pc_id = conn.pc_id or ""
        self._sessions[vs.pc_id] = vs
        vs.task = asyncio.create_task(runner.run())
        vs.watchdog = asyncio.create_task(self._watchdog(vs))

        answer = conn.get_answer()  # sync in 1.18: the answer was built inside initialize()
        if answer is None:
            raise RuntimeError(f"No SDP answer produced for voice session {session_id}")
        log.info("voice session %s: offer answered pc_id=%s", session_id, vs.pc_id)
        return answer

    def _build_engine(
        self, session_id: str, data: dict[str, Any], api: ApiClient, spec: AgentSpec
    ) -> TextSession:
        """The same TextSession the text WebSocket builds (DD-2: one brain).

        The engine ``emit`` is a placeholder here — ``handle_offer`` rebinds it to
        the VoiceEvents composer before any turn runs.
        """

        async def noop(_kind: str, _payload: dict[str, Any]) -> None:
            return None

        async def search_knowledge(
            query: str, source_ids: list[str] | None, k: int
        ) -> list[dict[str, Any]]:
            try:
                return await api.search_knowledge(session_id, query, source_ids, k)
            except Exception:  # a failed lookup should not end the conversation
                log.exception("knowledge search failed in %s", session_id)
                return []

        async def recall_memory(query: str, k: int) -> list[str]:
            try:
                return await api.recall_memory(session_id, query, k)
            except Exception:  # a failed recall should not end the conversation
                log.exception("memory recall failed in %s", session_id)
                return []

        async def call_tool(
            tool_id: str, arguments: dict[str, Any], node_id: str
        ) -> dict[str, Any]:
            try:
                return await api.call_tool(
                    session_id, tool_id, arguments, node_id, session.variables
                )
            except Exception as e:  # the API is unreachable: the agent apologises instead
                log.exception("tool call failed in %s", session_id)
                return {"ok": False, "status": "error", "latency_ms": 0, "error": type(e).__name__}

        tools = {i: WebhookTool.model_validate(d) for i, d in (data.get("tools") or {}).items()}
        session = TextSession(
            spec=spec,
            tools=tools,
            call_tool=call_tool if tools else None,
            # MVP FR-16: memory needs it switched on and a known end user.
            recall_memory=(
                recall_memory if spec.memory.enabled and data.get("end_user_id") else None
            ),
            # MVP FR-15: only agents with attached sources get the tool and auto top-k.
            search_knowledge=search_knowledge if spec.knowledge else None,
            llm=OpenAICompatibleLlm(
                base_url=data["llm"]["base_url"],
                default_model=data["llm"]["model"],
                api_key=data["llm"].get("api_key"),
                reasoning_effort=data["llm"].get("reasoning_effort"),
            ),
            emit=noop,
            default_model=data["llm"]["model"],
            variables=dict(data["variables"]),
        )
        return session

    async def _watchdog(self, vs: VoiceSession) -> None:
        """Enforce spec Limits over the voice turn stream (T-4).

        Ends the conversation *through the engine* so the goodbye path runs (the
        "ended" event triggers the finish task that talks to the API and tears down).
        """
        limits = vs.engine.spec.settings.limits
        started = time.monotonic()
        try:
            while not vs.closed:
                await asyncio.sleep(2.0)
                if vs.closed or vs.events.ended:
                    return
                now = time.monotonic()
                if vs.events.quiet_for(now) > limits.idle_timeout_seconds:
                    log.info("voice session %s: idle timeout", vs.session_id)
                    await vs.engine.end("idle_timeout")
                    return
                if now - started > limits.max_session_seconds:
                    log.info("voice session %s: max session time", vs.session_id)
                    await vs.engine.end("max_session_time")
                    return
        except asyncio.CancelledError:
            pass

    async def handle_ice(self, pc_id: str, candidates: list[dict[str, Any]]) -> bool:
        """Trickle-ICE PATCH; False if the pc_id is unknown (stale page, closed call)."""
        vs = self._sessions.get(pc_id)
        if vs is None:
            return False
        for c in candidates:
            if not c.get("candidate"):  # RFC 8840 end-of-candidates
                continue
            cand = candidate_from_sdp(c["candidate"])
            cand.sdpMid = c.get("sdp_mid")
            cand.sdpMLineIndex = c.get("sdp_mline_index")
            await vs.conn.add_ice_candidate(cand)
        return True

    def worker(self, pc_id: str) -> PipelineWorker | None:
        """The live worker for a pc_id (ops/tests: frame injection, metrics)."""
        vs = self._sessions.get(pc_id)
        return None if vs is None else vs.worker

    async def hang_up(self, pc_id: str, reason: str) -> None:
        """End a call from our side at once: store the end, upload the recording, disconnect."""
        await self._close(pc_id, reason)

    async def finish(self, pc_id: str, reason: str) -> None:
        """Engine said 'ended': close the OVAS session, then hang up after audio drain."""
        vs = self._sessions.get(pc_id)
        if vs is None or vs.closed:
            return
        await vs.events.flush()
        await self._end_api_session(vs)
        await self._drain_goodbye(vs)
        await self._close(pc_id, reason)

    async def _drain_goodbye(self, vs: VoiceSession) -> None:
        """Wait for the agent to say its last line to the end, so the call is not cut off."""
        spoke_before = vs.events.agent_spoke
        waited = 0.0
        step = 0.1
        while waited < self.drain_max_secs:
            await asyncio.sleep(step)
            waited += step
            if vs.events.agent_speaking:
                continue
            if vs.events.agent_spoke > spoke_before:
                break  # it spoke and has finished
            if waited >= self.drain_on_end_secs:
                break  # nothing to say after all
        await asyncio.sleep(self.drain_tail_secs)

    async def _close(self, pc_id: str, reason: str = "hung_up") -> None:
        vs = self._sessions.pop(pc_id, None)
        if vs is None or vs.closed:
            return
        vs.closed = True
        log.info("voice session %s (%s) closing", vs.session_id, pc_id)
        if vs.watchdog is not None:
            vs.watchdog.cancel()
        if not vs.engine.ended:
            try:
                await vs.engine.end(reason)
            except Exception:
                log.exception("engine end failed for %s", vs.session_id)
        await vs.events.flush()
        await self._end_api_session(vs)
        await self._upload_recording(vs)
        try:
            await vs.conn.disconnect()
        except Exception:
            log.debug("conn disconnect raised (already gone?)", exc_info=True)
        await vs.runner.cancel()
        if vs.task is not None:
            vs.task.cancel()
        await vs.api.aclose()

    async def _end_api_session(self, vs: VoiceSession) -> None:
        if vs.engine.outcome is None:
            return  # engine never ended: nothing to close server-side yet
        try:
            await vs.api.end(
                vs.session_id,
                {
                    "outcome": vs.engine.outcome,
                    "variables": vs.engine.variables,
                    "usage": vs.engine.usage,
                },
            )
        except Exception:
            log.exception("could not close session %s", vs.session_id)

    async def _upload_recording(self, vs: VoiceSession) -> None:
        """T-7 (FR-7): every voice session stores its mixed WAV on close.

        Runs even when the capture is empty (a valid header-only WAV): the API
        side derives expiry from the workspace retention setting. A failed
        upload never tears down the hang-up path — it is logged like events.
        """
        try:
            await vs.api.upload_recording(vs.session_id, vs.recorder.finish())
        except Exception:
            log.exception("could not store recording for %s", vs.session_id)

    def active(self) -> list[str]:
        return list(self._sessions)

    async def close_all(self) -> None:
        """Deterministic teardown (process shutdown, test cleanup)."""
        for pc_id in list(self._sessions):
            await self._close(pc_id)
