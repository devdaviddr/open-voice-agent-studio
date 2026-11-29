"""Endpoints for the runtime only, guarded by OVAS_INTERNAL_KEY (never called by browsers)."""

import hmac
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ovas_api import jobs
from ovas_api.auth import Db
from ovas_api.config import get_settings
from ovas_api.connections.tokens import connection_auth
from ovas_api.knowledge.service import Hit, search
from ovas_api.memory.service import recall, wants_memory
from ovas_api.models import Session, SessionEvent
from ovas_api.routes.llm import ResolvedLlm, resolve_llm
from ovas_api.tools import secrets as secret_store
from ovas_api.tools.executor import MaskedRequest, ToolResult, execute
from ovas_core.tools import WebhookTool, argument_errors, secret_names


def require_internal_key(x_internal_key: Annotated[str | None, Header()] = None) -> None:
    if not x_internal_key or not hmac.compare_digest(x_internal_key, get_settings().internal_key):
        raise HTTPException(403, "Internal endpoint.")


router = APIRouter(
    prefix="/internal", tags=["internal"], dependencies=[Depends(require_internal_key)]
)


class RuntimeSession(BaseModel):
    session_id: uuid.UUID
    workspace_id: uuid.UUID
    agent_id: uuid.UUID
    spec: dict[str, Any]
    variables: dict[str, Any]
    end_user_id: str | None
    ended: bool
    llm: ResolvedLlm
    tools: dict[str, dict[str, Any]] = {}


class EventIn(BaseModel):
    type: str
    payload: dict[str, Any]


class SessionEnd(BaseModel):
    outcome: str | None
    variables: dict[str, Any]
    usage: dict[str, Any]


async def _session(db: Db, session_id: uuid.UUID) -> Session:
    session = await db.get(Session, session_id)
    if session is None:
        raise HTTPException(404, "Session not found.")
    return session


@router.get("/sessions/{session_id}")
async def runtime_session(session_id: uuid.UUID, db: Db) -> RuntimeSession:
    s = await _session(db, session_id)
    return RuntimeSession(
        session_id=s.id,
        workspace_id=s.workspace_id,
        agent_id=s.agent_id,
        spec=s.spec,
        variables=s.variables,
        end_user_id=s.end_user_id,
        ended=s.ended_at is not None,
        llm=await resolve_llm(db, s.workspace_id),
        tools=s.tools or {},
    )


@router.post("/sessions/{session_id}/events", status_code=204)
async def append_events(session_id: uuid.UUID, events: list[EventIn], db: Db) -> None:
    s = await _session(db, session_id)
    await db.execute(select(Session.id).where(Session.id == s.id).with_for_update())
    seq = await db.scalar(
        select(func.coalesce(func.max(SessionEvent.seq), 0)).where(SessionEvent.session_id == s.id)
    )
    for i, e in enumerate(events, start=(seq or 0) + 1):
        db.add(
            SessionEvent(
                workspace_id=s.workspace_id, session_id=s.id, seq=i, type=e.type, payload=e.payload
            )
        )
    await db.commit()


@router.post("/sessions/{session_id}/end", status_code=204)
async def end_session(session_id: uuid.UUID, body: SessionEnd, db: Db) -> None:
    s = await _session(db, session_id)
    if s.ended_at is None:
        s.ended_at = datetime.now(UTC)
        s.outcome = body.outcome
        s.variables = body.variables
        s.usage = body.usage
        if wants_memory(s):  # MVP FR-16: extract durable facts in the background
            jobs.enqueue(db, s.workspace_id, "extract_memory", {"session_id": str(s.id)})
        await db.commit()
        jobs.wake()


class KnowledgeQuery(BaseModel):
    query: str = Field(max_length=2000)
    source_ids: list[str] | None = None  # null = every source attached to the agent
    k: int = Field(default=4, ge=1, le=10)


@router.post("/sessions/{session_id}/knowledge/search")
async def search_knowledge(session_id: uuid.UUID, body: KnowledgeQuery, db: Db) -> list[Hit]:
    """Search only the sources attached to the session's agent, in its workspace (MVP FR-15)."""
    s = await _session(db, session_id)
    attached = {r.get("source_id") for r in s.spec.get("knowledge", [])}
    wanted = attached if body.source_ids is None else attached & set(body.source_ids)
    ids: list[uuid.UUID] = []
    for raw in wanted:
        try:
            ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    return await search(db, s.workspace_id, body.query, ids, body.k)


class MemoryQuery(BaseModel):
    query: str = Field(default="", max_length=2000)  # empty = most recent facts
    k: int = Field(default=5, ge=1, le=10)


@router.post("/sessions/{session_id}/memory/recall")
async def recall_memory(session_id: uuid.UUID, body: MemoryQuery, db: Db) -> list[str]:
    """Facts about this session's end user for its agent (MVP FR-16)."""
    return await recall(db, await _session(db, session_id), body.query, body.k)


class ToolCallIn(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)
    node_id: str | None = None
    variables: dict[str, Any] | None = None  # the conversation's current values, for {{variable}}


class ToolCallOut(ToolResult):
    mock: bool = False


@router.post("/sessions/{session_id}/tools/{tool_id}/call")
async def call_tool(session_id: uuid.UUID, tool_id: str, body: ToolCallIn, db: Db) -> ToolCallOut:
    """Run a tool from the session's snapshot (spec/tools FR-6, FR-10, FR-12)."""
    s = await _session(db, session_id)
    definition = (s.tools or {}).get(tool_id)
    if definition is None:
        raise HTTPException(404, "This session has no such tool.")
    tool = WebhookTool.model_validate(definition)
    blank = MaskedRequest(method=tool.method, url=tool.url, headers={}, body=None)
    problems = argument_errors(tool, body.arguments)
    if problems:
        return ToolCallOut(
            ok=False, status="invalid", latency_ms=0, error="; ".join(problems), request=blank
        )
    if s.channel == "console" and tool.mock and tool.mock.enabled:  # FR-10
        return ToolCallOut(
            ok=200 <= tool.mock.status < 300,
            status=tool.mock.status,
            latency_ms=0,
            body=tool.mock.body,
            request=blank,
            mock=True,
        )
    needed = secret_names(tool)
    values = await secret_store.resolve(db, s.workspace_id, needed)
    missing = sorted(needed - values.keys())
    if missing:
        return ToolCallOut(
            ok=False,
            status="error",
            latency_ms=0,
            error=f"Secret {', '.join(missing)} is not set in this workspace.",
            request=blank,
        )
    variables = body.variables if body.variables is not None else (s.variables or {})
    connection = (
        await connection_auth(db, s.workspace_id, tool.auth.connection) if tool.auth else None
    )
    result = await execute(
        tool, body.arguments, variables=variables, secrets=values, connection=connection
    )
    return ToolCallOut(**result.model_dump())
