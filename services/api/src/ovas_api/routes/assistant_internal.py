"""Endpoints the runtime's assistant loop uses (guarded by OVAS_INTERNAL_KEY)."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from ovas_api.auth import Db
from ovas_api.connections.assistant_view import (
    ProviderStatus,
    connection_statuses,
    tool_connection,
)
from ovas_api.knowledge.service import knowledge_ids
from ovas_api.models import Agent, AssistantProposal, AssistantThread, KnowledgeSource, Tool
from ovas_api.routes.internal import require_internal_key
from ovas_api.routes.llm import ResolvedLlm, resolve_llm
from ovas_api.tools.snapshot import tool_ids
from ovas_api.tools.templates import templates as gallery
from ovas_core.tools import ConnectionProvider, WebhookTool

router = APIRouter(
    prefix="/internal/assistant/threads",
    tags=["internal"],
    dependencies=[Depends(require_internal_key)],
)


class TemplateInfo(BaseModel):
    """A gallery template as the assistant sees it (integrations FR-9): no request details."""

    id: str
    tool_name: str  # the drafted tool is referred to as "draft:<tool_name>" until accepted
    title: str
    service: str
    summary: str
    connection: ConnectionProvider | None  # the connection the tool needs, if any
    parameters: dict[str, Any]


class Context(BaseModel):
    """What the assistant may see (FR-6, FR-11): no secret values, no session transcripts.

    `connections` and `templates` go into the prompt (integrations FR-9); `template_tools` holds
    the templates' tool definitions (placeholders only, never secret values) for apply_ops and is
    never shown to the LLM.
    """

    thread_id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str
    state: str
    messages: list[dict[str, Any]]
    draft: dict[str, Any]
    revision: int
    documents: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    knowledge_ids: list[str]
    tool_ids: list[str]
    connections: list[ProviderStatus]
    templates: list[TemplateInfo]
    template_tools: dict[str, WebhookTool]
    llm: ResolvedLlm


class Messages(BaseModel):
    messages: list[dict[str, Any]]
    state: str | None = None


class NewProposal(BaseModel):
    base_revision: int
    ops: list[dict[str, Any]]
    spec: dict[str, Any]
    issues: list[dict[str, Any]] = Field(default_factory=list)
    summary: list[str] = Field(default_factory=list)
    drafted_tools: list[dict[str, Any]] = Field(default_factory=list)
    # Sent by the runtime for its own message; not stored, the review endpoint works it out live.
    needs_connections: list[str] = Field(default_factory=list)


class Created(BaseModel):
    id: uuid.UUID


async def _thread(db: Db, thread_id: uuid.UUID) -> tuple[AssistantThread, Agent]:
    thread = await db.get(AssistantThread, thread_id)
    if thread is None:
        raise HTTPException(404, "Thread not found.")
    agent = await db.scalar(
        select(Agent).where(Agent.id == thread.agent_id, Agent.workspace_id == thread.workspace_id)
    )
    if agent is None:
        raise HTTPException(404, "Agent not found.")
    return thread, agent


@router.get("/{thread_id}")
async def context(thread_id: uuid.UUID, db: Db) -> Context:
    thread, agent = await _thread(db, thread_id)
    ws = thread.workspace_id
    docs = await db.execute(
        select(KnowledgeSource.id, KnowledgeSource.name, KnowledgeSource.status).where(
            KnowledgeSource.workspace_id == ws
        )
    )
    tools = await db.scalars(select(Tool).where(Tool.workspace_id == ws).order_by(Tool.name))
    return Context(
        thread_id=thread.id,
        agent_id=agent.id,
        agent_name=agent.name,
        state=thread.state,
        messages=thread.messages,
        draft=agent.draft,
        revision=agent.draft_revision,
        documents=[{"id": str(i), "name": n, "status": s} for i, n, s in docs],
        tools=[
            {
                "id": str(t.id),
                "name": t.definition.get("name"),
                "description": t.definition.get("description", ""),
                "parameters": t.definition.get("parameters", {}),
                "connection": tool_connection(t.definition),
            }
            for t in tools
        ],
        knowledge_ids=await knowledge_ids(db, ws),
        tool_ids=await tool_ids(db, ws),
        connections=await connection_statuses(db, ws),
        templates=[
            TemplateInfo(
                id=t.id,
                tool_name=t.definition.name,
                title=t.title,
                service=t.service,
                summary=t.summary,
                connection=t.definition.auth.connection if t.definition.auth else None,
                parameters=t.definition.parameters,
            )
            for t in gallery().values()
        ],
        template_tools={t.id: t.definition for t in gallery().values()},
        llm=await resolve_llm(db, ws),
    )


@router.post("/{thread_id}/messages", status_code=204)
async def append_messages(thread_id: uuid.UUID, body: Messages, db: Db) -> None:
    thread, _ = await _thread(db, thread_id)
    thread.messages = [*thread.messages, *body.messages][-200:]
    if body.state:
        thread.state = body.state
    await db.commit()


@router.post("/{thread_id}/proposals", status_code=201)
async def store_proposal(thread_id: uuid.UUID, body: NewProposal, db: Db) -> Created:
    thread, _ = await _thread(db, thread_id)
    await db.execute(  # one open proposal at a time: older ones are superseded
        update(AssistantProposal)
        .where(AssistantProposal.thread_id == thread.id, AssistantProposal.status == "open")
        .values(status="stale")
    )
    proposal = AssistantProposal(
        workspace_id=thread.workspace_id,
        thread_id=thread.id,
        base_revision=body.base_revision,
        ops=body.ops,
        spec=body.spec,
        issues=body.issues,
        summary=body.summary,
        drafted_tools=body.drafted_tools,
        status="open",
    )
    db.add(proposal)
    await db.commit()
    return Created(id=proposal.id)
