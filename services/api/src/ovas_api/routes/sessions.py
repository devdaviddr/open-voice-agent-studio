"""Sessions: start one for the console, list them, read their transcript (MVP FR-17, FR-20)."""

import logging
import uuid
from datetime import datetime
from typing import Any, Literal, NamedTuple

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api import retention
from ovas_api.auth import CurrentUser, Db
from ovas_api.config import get_settings
from ovas_api.knowledge.service import knowledge_ids
from ovas_api.models import Agent, AgentVersion, Recording, Session, SessionEvent
from ovas_api.routes.agents import get_agent
from ovas_api.tools.snapshot import snapshot, tool_ids
from ovas_api.voice_ice import ice_servers
from ovas_core.spec import AgentSpec
from ovas_core.tokens import sign_session
from ovas_core.validate import Issue, validate

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/sessions", tags=["sessions"])


class SessionStart(BaseModel):
    agent_id: uuid.UUID
    target: Literal["draft", "live"] | int = "draft"
    end_user_id: str | None = Field(default=None, max_length=200)
    variables: dict[str, Any] = {}
    mode: Literal["text", "voice"] = "text"


class SessionStarted(BaseModel):
    session_id: uuid.UUID
    stream_url: str


class SessionNotRunnable(BaseModel):
    detail: str
    issues: list[Issue] = []


class SessionSummary(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str
    version_number: int | None
    draft_revision: int | None
    channel: str
    mode: str
    end_user_id: str | None
    outcome: str | None
    turns: int
    latency_p50_ms: float | None = None
    started_at: datetime
    ended_at: datetime | None


class LatencyTurn(BaseModel):
    """One stored ``turn_latency`` event, flattened for the Sessions detail (FR-9)."""

    seq: int
    at: datetime
    speech_end_ts: float | None
    first_audio_ts: float | None
    stt_ms: float | None
    llm_ms: float | None
    # The engine's time before the reply's first words; absent before 0.12.0 (natural-call FR-5).
    pre_reply_ms: float | None = None
    tts_ms: float | None
    e2e_ms: float | None


class SessionLatency(BaseModel):
    """Sessions API ``latency`` view (voice/1.0.0 T-6): per-turn breakdown + p50."""

    session_id: uuid.UUID
    turns: list[LatencyTurn]
    p50_ms: float | None


class Event(BaseModel):
    seq: int
    type: str
    payload: dict[str, Any]
    at: datetime


class SessionDetail(SessionSummary):
    variables: dict[str, Any]
    events: list[Event]


class RunTarget(NamedTuple):
    """The exact spec and tools a session runs with, for the draft or one version."""

    spec: dict[str, Any]
    tools: dict[str, Any]
    version_number: int | None
    draft_revision: int | None
    issues: list[Any]


async def resolve_run_target(
    db: AsyncSession, workspace_id: uuid.UUID, agent: Agent, target: int | Literal["draft", "live"]
) -> RunTarget:
    """Resolve "draft", "live" or a version number; raises HTTPException when not runnable."""
    if target == "draft":
        spec = agent.draft
        known = await knowledge_ids(db, workspace_id)
        tools_known = await tool_ids(db, workspace_id)
        issues = [
            i
            for i in validate(AgentSpec.model_validate(spec), known, tools_known)
            if i.severity == "error"
        ]
        return RunTarget(
            spec, await snapshot(db, workspace_id, spec), None, agent.draft_revision, issues
        )
    number = agent.live_version if target == "live" else target
    if number is None:
        raise HTTPException(422, "This agent has no live version yet. Publish it first.")
    version = await db.scalar(
        select(AgentVersion).where(AgentVersion.agent_id == agent.id, AgentVersion.number == number)
    )
    if version is None:
        raise HTTPException(404, f"Version {number} not found.")
    return RunTarget(version.spec, version.tool_snapshot or {}, number, None, [])


@router.post(
    "",
    status_code=201,
    response_model=SessionStarted,
    responses={422: {"model": SessionNotRunnable}},
)
async def start_session(body: SessionStart, principal: CurrentUser, db: Db):
    agent = await get_agent(db, principal, body.agent_id)
    run = await resolve_run_target(db, principal.workspace_id, agent, body.target)
    if run.issues:
        problem = SessionNotRunnable(
            detail="Fix the problems in the draft first.", issues=run.issues
        )
        return JSONResponse(problem.model_dump(), status_code=422)
    spec, tools = run.spec, run.tools
    version_number, draft_revision = run.version_number, run.draft_revision
    session = Session(
        workspace_id=principal.workspace_id,
        agent_id=agent.id,
        version_number=version_number,
        draft_revision=draft_revision,
        mode=body.mode,
        channel="console",
        end_user_id=body.end_user_id or None,
        spec=spec,
        tools=tools,
        variables=body.variables,
        usage={},
    )
    db.add(session)
    await db.commit()
    settings = get_settings()
    token = sign_session(str(session.id), settings.internal_key)
    return SessionStarted(
        session_id=session.id,
        stream_url=f"{settings.runtime_public_path}/v1/sessions/{session.id}/stream?token={token}",
    )


def _p50(values: list[float]) -> float | None:
    """Nearest-rank p50 (FR-9's per-session first-audio p50; web mirrors this)."""
    if not values:
        return None
    return sorted(values)[(len(values) - 1) // 2]


def _latency_turn(e: SessionEvent) -> LatencyTurn:
    payload = e.payload or {}
    return LatencyTurn(
        seq=e.seq,
        at=e.created_at,
        speech_end_ts=payload.get("speech_end_ts"),
        first_audio_ts=payload.get("first_audio_ts"),
        stt_ms=payload.get("stt_ms"),
        llm_ms=payload.get("llm_ms"),
        pre_reply_ms=payload.get("pre_reply_ms"),
        tts_ms=payload.get("tts_ms"),
        e2e_ms=payload.get("e2e_ms"),
    )


def _summary(s: Session, agent_name: str, latency_p50_ms: float | None = None) -> SessionSummary:
    return SessionSummary(
        id=s.id,
        agent_id=s.agent_id,
        agent_name=agent_name,
        version_number=s.version_number,
        draft_revision=s.draft_revision,
        channel=s.channel,
        mode=s.mode,
        end_user_id=s.end_user_id,
        outcome=s.outcome,
        turns=int((s.usage or {}).get("turns", 0)),
        latency_p50_ms=latency_p50_ms,
        started_at=s.created_at,
        ended_at=s.ended_at,
    )


@router.get("")
async def list_sessions(
    principal: CurrentUser, db: Db, agent_id: uuid.UUID | None = None, limit: int = 100
) -> list[SessionSummary]:
    query = (
        select(Session, Agent.name)
        .join(Agent, Agent.id == Session.agent_id)
        .where(Session.workspace_id == principal.workspace_id)
        .order_by(Session.created_at.desc())
        .limit(min(limit, 500))
    )
    if agent_id:
        query = query.where(Session.agent_id == agent_id)
    rows = (await db.execute(query)).all()
    # FR-9: one extra query annotates the page with each session's p50 first-audio
    # latency (nearest-rank, from the stored turn_latency events; None for text).
    per: dict[uuid.UUID, list[float]] = {}
    ids = [s.id for s, _ in rows]
    if ids:
        event_rows = await db.execute(
            select(SessionEvent.session_id, SessionEvent.payload).where(
                SessionEvent.session_id.in_(ids), SessionEvent.type == "turn_latency"
            )
        )
        for sid, payload in event_rows:
            ms = (payload or {}).get("e2e_ms")
            if isinstance(ms, int | float):
                per.setdefault(sid, []).append(float(ms))
    return [_summary(s, name, _p50(per.get(s.id, []))) for s, name in rows]


async def _get(db: Db, principal: CurrentUser, session_id: uuid.UUID) -> tuple[Session, str]:
    row = (
        await db.execute(
            select(Session, Agent.name)
            .join(Agent, Agent.id == Session.agent_id)
            .where(Session.id == session_id, Session.workspace_id == principal.workspace_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Session not found.")
    return row[0], row[1]


@router.get("/{session_id}")
async def read_session(session_id: uuid.UUID, principal: CurrentUser, db: Db) -> SessionDetail:
    session, name = await _get(db, principal, session_id)
    events = (
        await db.scalars(
            select(SessionEvent)
            .where(SessionEvent.session_id == session.id)
            .order_by(SessionEvent.seq)
        )
    ).all()  # materialized: consumed twice below
    # FR-9: the detail summary carries the same p50 as the list (no extra query —
    # the timeline we already loaded holds the turn_latency events).
    latencies = [
        float(e.payload["e2e_ms"])
        for e in events
        if e.type == "turn_latency" and isinstance((e.payload or {}).get("e2e_ms"), int | float)
    ]
    return SessionDetail(
        **_summary(session, name, _p50(latencies)).model_dump(),
        variables=session.variables,
        events=[Event(seq=e.seq, type=e.type, payload=e.payload, at=e.created_at) for e in events],
    )


@router.get("/{session_id}/latency")
async def session_latency(session_id: uuid.UUID, principal: CurrentUser, db: Db) -> SessionLatency:
    """Sessions API ``latency`` view (T-6): turn_latency events as a per-turn table.

    Workspace-scoped through ``_get`` (ADR-0002). Empty for text sessions: they
    never emit turn_latency, so the view degrades honestly instead of inventing 0s.
    """
    session, _ = await _get(db, principal, session_id)
    events = (
        (
            await db.execute(
                select(SessionEvent)
                .where(SessionEvent.session_id == session.id, SessionEvent.type == "turn_latency")
                .order_by(SessionEvent.seq)
            )
        )
        .scalars()
        .all()
    )
    turns = [_latency_turn(e) for e in events]
    return SessionLatency(
        session_id=session.id,
        turns=turns,
        p50_ms=_p50([t.e2e_ms for t in turns if t.e2e_ms is not None]),
    )


@router.delete("/{session_id}", status_code=204)
async def delete_session(session_id: uuid.UUID, principal: CurrentUser, db: Db) -> None:
    session, _ = await _get(db, principal, session_id)
    recordings = await db.scalars(select(Recording).where(Recording.session_id == session.id))
    files = [r.path for r in recordings]
    await db.execute(delete(Session).where(Session.id == session.id))
    await db.commit()
    # Voice FR-7 (AC-8): deleting the session deletes its recording immediately.
    for rel in files:
        try:
            retention.recording_file(rel).unlink(missing_ok=True)
        except OSError:  # row is gone; a stuck file is logged, not fatal
            log.exception("could not delete recording file %s", rel)


# --- Voice signaling proxy (voice/1.0.0 FR-2, DD-3) -----------------------------------
# The browser only ever talks to the API origin; we verify the session belongs to the
# caller, then forward to the runtime with a freshly signed session token. Media itself
# is peer-to-peer WebRTC, never through this process.


class IceServer(BaseModel):
    urls: list[str]
    username: str
    credential: str


class IceServers(BaseModel):
    ice_servers: list[IceServer]


@router.get("/{session_id}/voice/ice-servers", response_model=IceServers)
async def voice_ice_servers(
    session_id: uuid.UUID, request: Request, principal: CurrentUser, db: Db
) -> IceServers:
    """ICE servers for this call (voice FR-11): a TCP TURN relay, or none when not configured."""
    session, _ = await _get(db, principal, session_id)
    settings = get_settings()
    # The relay is dialed at the host the browser used for the studio, unless pinned.
    host = settings.turn_public_host or request.url.hostname or "localhost"
    servers = ice_servers(
        secret=settings.turn_secret,
        host=host,
        port=settings.turn_port,
        session_id=str(session.id),
        ttl_seconds=settings.turn_credential_ttl_seconds,
    )
    return IceServers(ice_servers=[IceServer(**s) for s in servers])


@router.post("/{session_id}/voice/offer")
async def voice_offer(
    session_id: uuid.UUID, body: dict[str, Any], principal: CurrentUser, db: Db
) -> JSONResponse:
    session, _ = await _get(db, principal, session_id)
    # _get already 404s ended sessions: an offer can never reach a dead call.
    settings = get_settings()
    token = sign_session(str(session.id), settings.internal_key)
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.post(
                f"{settings.runtime_url}/v1/voice/sessions/{session.id}/offer",
                json={**body, "token": token},
            )
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Runtime unreachable: {type(e).__name__}.") from e
    return JSONResponse(resp.json(), status_code=resp.status_code)


@router.patch("/{session_id}/voice/ice")
async def voice_ice(
    session_id: uuid.UUID, body: dict[str, Any], principal: CurrentUser, db: Db
) -> JSONResponse:
    session, _ = await _get(db, principal, session_id)
    settings = get_settings()
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.patch(
                f"{settings.runtime_url}/v1/voice/ice",
                json=body,
            )
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Runtime unreachable: {type(e).__name__}.") from e
    return JSONResponse(resp.json(), status_code=resp.status_code)
