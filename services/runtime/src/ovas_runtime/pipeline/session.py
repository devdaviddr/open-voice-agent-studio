"""A live voice session: SmallWebRTC transport + compiled pipeline in a Pipecat worker.

T-2 (spec/voice/1.0.0 FR-2, DD-3). Signaling is plain HTTP JSON like pipecat's own
SmallWebRTC examples: ``POST offer`` (SDP in, answer + ``pc_id`` out) and ``PATCH ice``
(trickle candidates by ``pc_id``). Media then flows peer-to-peer over host ICE — no
STUN/TURN by default, which is exactly DD-3: dev and single-box deployments have the
browser and the runtime on the same host/LAN. ``OVAS_ICE_SERVERS`` (comma-separated
urls) opts into STUN/TURN for anything beyond that.

The pipeline is the one the builder compiles (FR-1): transport in -> STT -> user
aggregator (VAD/turn-taking live here in pipecat 1.18) -> LLM -> TTS -> assistant
aggregator -> transport out.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, cast

from aiortc.sdp import candidate_from_sdp
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame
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
from pipecat.services.llm_service import LLMService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from ovas_core.spec import AgentSpec
from ovas_runtime.config import get_settings
from ovas_runtime.pipeline.adapters import KokoroTTSAdapter, WhisperSTTAdapter
from ovas_runtime.pipeline.builder import build_voice_pipeline

log = logging.getLogger("ovas.runtime.voice")


def production_services(
    llm_cfg: dict[str, Any],
) -> tuple[STTService, LLMService[Any], TTSService]:
    """The real services for a session: whisper/kokoro adapters + the workspace LLM.

    ``llm_cfg`` is what the API hands for the session (base_url/model/api_key), the
    same shape ``make_llm`` uses for text sessions — one brain config for both modes.
    """
    settings = get_settings()
    llm: LLMService[Any] = OpenAILLMService(
        model=llm_cfg.get("model") or "gpt-4o",
        api_key=llm_cfg.get("api_key") or None,
        base_url=llm_cfg.get("base_url") or None,
    )
    return (
        WhisperSTTAdapter(base_url=settings.stt_url),
        llm,
        KokoroTTSAdapter(base_url=settings.tts_url),
    )


@dataclass
class VoiceSession:
    pc_id: str
    session_id: str
    conn: SmallWebRTCConnection
    worker: PipelineWorker
    runner: WorkerRunner
    task: asyncio.Task[Any] = field(default=None, repr=False)  # type: ignore[assignment]
    closed: bool = False


class VoiceSessionManager:
    """Tracks live voice sessions by ``pc_id`` (offer/PATCH/disconnect lifecycle)."""

    def __init__(self) -> None:
        self._sessions: dict[str, VoiceSession] = {}

    async def handle_offer(
        self,
        session_id: str,
        spec: AgentSpec,
        llm_cfg: dict[str, Any],
        sdp: str,
        sdp_type: str,
        *,
        services: tuple[STTService, LLMService[Any], TTSService] | None = None,
    ) -> dict[str, str]:
        """Create transport+pipeline for one call and answer the SDP offer.

        ``services`` lets tests inject the fakes from ``pipeline.testing`` (AC-10);
        production passes nothing and gets whisper/kokoro/OpenAI-compatible LLM.
        """
        ice = [s.strip() for s in get_settings().ice_servers.split(",") if s.strip()]
        conn = SmallWebRTCConnection(ice_servers=ice or None)
        await conn.initialize(sdp, sdp_type)

        transport = SmallWebRTCTransport(
            webrtc_connection=conn,
            params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
        )
        stt, llm, tts = services if services is not None else production_services(llm_cfg)
        vp = build_voice_pipeline(spec, stt=stt, llm=llm, tts=tts)

        context = LLMContext(messages=cast("list[LLMContextMessage]", vp.initial_messages))
        pair = LLMContextAggregatorPair(
            context,
            user_params=LLMUserAggregatorParams(
                vad_analyzer=SileroVADAnalyzer(params=vp.vad_params)
            ),
        )
        pipeline = Pipeline(
            [
                transport.input(),
                vp.stt,
                pair.user(),
                vp.llm,
                vp.tts,
                pair.assistant(),
                transport.output(),
            ]
        )
        # cancel_on_idle_timeout off: a live call must not be reaped by pipecat's
        # generic idle guard; OVAS idle limits (spec Limits) are enforced by the
        # engine bridge (T-4), which knows the agent's idle_timeout_seconds.
        worker = PipelineWorker(
            pipeline, params=PipelineParams(enable_metrics=True), cancel_on_idle_timeout=False
        )
        runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        await runner.add_workers(worker)

        vs = VoiceSession(pc_id="", session_id=session_id, conn=conn, worker=worker, runner=runner)

        @transport.event_handler("on_client_connected")
        async def _connected(_transport: Any, _conn: Any) -> None:
            # Media is up: speak the opening message (system prompt + first_message
            # are already in the LLM context the pair was built with).
            await worker.queue_frames([LLMRunFrame()])

        @transport.event_handler("on_client_disconnected")
        async def _disconnected(_transport: Any, _conn: Any) -> None:
            await self._close(vs.pc_id)

        async def _conn_down(*_args: Any) -> None:
            await self._close(vs.pc_id)

        for name in ("disconnected", "closed", "failed"):
            conn.event_handler(name)(_conn_down)

        vs.pc_id = conn.pc_id or ""
        self._sessions[vs.pc_id] = vs
        vs.task = asyncio.create_task(runner.run())

        answer = conn.get_answer()  # sync in 1.18: the answer was built inside initialize()
        if answer is None:
            raise RuntimeError(f"No SDP answer produced for voice session {session_id}")
        log.info("voice session %s: offer answered pc_id=%s", session_id, vs.pc_id)
        return answer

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

    async def _close(self, pc_id: str) -> None:
        vs = self._sessions.pop(pc_id, None)
        if vs is None or vs.closed:
            return
        vs.closed = True
        log.info("voice session %s (%s) closing", vs.session_id, pc_id)
        try:
            await vs.conn.disconnect()
        except Exception:
            log.debug("conn disconnect raised (already gone?)", exc_info=True)
        await vs.runner.cancel()
        if vs.task is not None:
            vs.task.cancel()

    def active(self) -> list[str]:
        return list(self._sessions)

    async def close_all(self) -> None:
        """Deterministic teardown (process shutdown, test cleanup)."""
        for pc_id in list(self._sessions):
            await self._close(pc_id)
