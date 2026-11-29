"""Builder assistant: the per-user thread, its proposals and accepting them (builder-assistant).

The conversation itself runs in the runtime (ADR-0021); these endpoints store and review it.
"""

import copy
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select, update

from ovas_api.auth import CurrentUser, Db
from ovas_api.config import get_settings
from ovas_api.connections.assistant_view import needs_connections
from ovas_api.models import Agent, AssistantProposal, AssistantThread, Tool
from ovas_api.routes.agents import get_agent
from ovas_core.assistant import DRAFT_PREFIX, draft_refs
from ovas_core.spec import AgentSpec
from ovas_core.tokens import sign_session
from ovas_core.tools import ConnectionProvider, WebhookTool

router = APIRouter(prefix="/v1/agents/{agent_id}/assistant", tags=["assistant"])


def resolve_drafts(spec: dict[str, Any], created: dict[str, uuid.UUID]) -> dict[str, Any]:
    """A copy of `spec` with every "draft:<name>" tool ref swapped for the created tool's id.

    Covers the agent's tools, step tool lists and Tool call nodes (integrations FR-8).
    """
    out = copy.deepcopy(spec)
    for ref in draft_refs(out):
        tool_id = str(ref.get("tool_id") or "")
        name = tool_id.removeprefix(DRAFT_PREFIX)
        if tool_id.startswith(DRAFT_PREFIX) and name in created:
            ref["tool_id"] = str(created[name])
    return out


class AssistantMessage(BaseModel):
    role: str
    text: str
    quick_replies: list[str] = []
    proposal_id: uuid.UUID | None = None
    plan: dict[str, Any] | None = None


class ProposalOut(BaseModel):
    id: uuid.UUID
    base_revision: int
    summary: list[str]
    issues: list[dict[str, Any]]
    ops: list[dict[str, Any]]
    spec: AgentSpec
    drafted_tools: list[str]
    # Providers the proposal's tools use that are not connected yet (integrations FR-9).
    needs_connections: list[ConnectionProvider] = []
    status: str
    created_at: datetime


class ThreadOut(BaseModel):
    id: uuid.UUID
    state: str
    messages: list[AssistantMessage]
    open_proposal: ProposalOut | None


class StreamOut(BaseModel):
    stream_url: str


class Accepted(BaseModel):
    spec: AgentSpec  # the proposal's spec with drafted tools replaced by their new ids
    created_tools: dict[str, uuid.UUID]


class Stale(BaseModel):
    detail: str
    current_revision: int


async def proposal_out(db: Db, p: AssistantProposal) -> ProposalOut:
    """The proposal for review; `needs_connections` is worked out now, so it follows Settings."""
    return ProposalOut(
        id=p.id,
        base_revision=p.base_revision,
        summary=p.summary,
        issues=p.issues,
        ops=p.ops,
        spec=AgentSpec.model_validate(p.spec),
        drafted_tools=[t["name"] for t in p.drafted_tools],
        needs_connections=await needs_connections(db, p.workspace_id, p.spec, p.drafted_tools),
        status=p.status,
        created_at=p.created_at,
    )


def _is_empty(agent: Agent) -> bool:
    """A new agent the assistant should interview for: the blank template, untouched."""
    nodes = agent.draft.get("graph", {}).get("nodes", [])
    steps = [n for n in nodes if n.get("type") == "agent_step"]
    return (
        agent.draft_revision <= 1
        and len(steps) <= 1
        and not any((s.get("data") or {}).get("prompt") for s in steps)
    )


async def thread_for(db: Db, principal: CurrentUser, agent: Agent) -> AssistantThread:
    thread = await db.scalar(
        select(AssistantThread).where(
            AssistantThread.agent_id == agent.id,
            AssistantThread.user_id == principal.user.id,
            AssistantThread.workspace_id == principal.workspace_id,
        )
    )
    if thread is None:
        thread = AssistantThread(
            workspace_id=principal.workspace_id,
            agent_id=agent.id,
            user_id=principal.user.id,
            state="interviewing" if _is_empty(agent) else "editing",
            messages=[],
        )
        db.add(thread)
        await db.commit()
        await db.refresh(thread)
    return thread


async def _open_proposal(db: Db, thread: AssistantThread) -> AssistantProposal | None:
    return await db.scalar(
        select(AssistantProposal)
        .where(AssistantProposal.thread_id == thread.id, AssistantProposal.status == "open")
        .order_by(AssistantProposal.created_at.desc())
    )


async def _proposal(db: Db, principal: CurrentUser, agent_id: uuid.UUID, pid: uuid.UUID):
    agent = await get_agent(db, principal, agent_id)
    thread = await thread_for(db, principal, agent)
    proposal = await db.scalar(
        select(AssistantProposal).where(
            AssistantProposal.id == pid,
            AssistantProposal.thread_id == thread.id,
            AssistantProposal.workspace_id == principal.workspace_id,
        )
    )
    if proposal is None:
        raise HTTPException(404, "Proposal not found.")
    return agent, proposal


@router.get("")
async def read_thread(agent_id: uuid.UUID, principal: CurrentUser, db: Db) -> ThreadOut:
    agent = await get_agent(db, principal, agent_id)
    thread = await thread_for(db, principal, agent)
    proposal = await _open_proposal(db, thread)
    return ThreadOut(
        id=thread.id,
        state=thread.state,
        messages=[AssistantMessage.model_validate(m) for m in thread.messages],
        open_proposal=await proposal_out(db, proposal) if proposal else None,
    )


@router.delete("", status_code=204)
async def clear_thread(agent_id: uuid.UUID, principal: CurrentUser, db: Db) -> None:
    """Start over (FR-10): forget the conversation; open proposals are dropped."""
    agent = await get_agent(db, principal, agent_id)
    thread = await thread_for(db, principal, agent)
    thread.messages = []
    thread.state = "interviewing" if _is_empty(agent) else "editing"
    await db.execute(
        update(AssistantProposal)
        .where(AssistantProposal.thread_id == thread.id, AssistantProposal.status == "open")
        .values(status="rejected")
    )
    await db.commit()


@router.post("/session")
async def open_stream(agent_id: uuid.UUID, principal: CurrentUser, db: Db) -> StreamOut:
    agent = await get_agent(db, principal, agent_id)
    thread = await thread_for(db, principal, agent)
    settings = get_settings()
    token = sign_session(f"assistant:{thread.id}", settings.internal_key)
    return StreamOut(
        stream_url=f"{settings.runtime_public_path}/v1/assistant/{thread.id}/stream?token={token}"
    )


@router.post(
    "/proposals/{proposal_id}/accept",
    response_model=Accepted,
    responses={409: {"model": Stale}},
)
async def accept(agent_id: uuid.UUID, proposal_id: uuid.UUID, principal: CurrentUser, db: Db):
    """Check the draft has not moved, create drafted tools, return the spec to apply (FR-4, FR-6).

    The studio applies the returned spec as one undoable edit and saves it as usual.
    """
    agent, proposal = await _proposal(db, principal, agent_id, proposal_id)
    if proposal.status != "open":
        raise HTTPException(409, f"This proposal is {proposal.status}.")
    if agent.draft_revision != proposal.base_revision:
        proposal.status = "stale"
        await db.commit()
        stale = Stale(
            detail="The draft changed since this was proposed. Ask again to redo it.",
            current_revision=agent.draft_revision,
        )
        return JSONResponse(stale.model_dump(), status_code=409)
    taken = set(await db.scalars(select(Tool.name).where(Tool.workspace_id == agent.workspace_id)))
    created: dict[str, uuid.UUID] = {}
    for raw in proposal.drafted_tools:
        tool = WebhookTool.model_validate(raw)
        name, n = tool.name, 2
        while name in taken:
            name, n = f"{tool.name[:60]}_{n}", n + 1
        taken.add(name)
        row = Tool(
            workspace_id=agent.workspace_id,
            name=name,
            definition=tool.model_copy(update={"name": name}).model_dump(mode="json"),
        )
        db.add(row)
        await db.flush()
        created[tool.name] = row.id
    spec = resolve_drafts(proposal.spec, created)
    proposal.status = "accepted"
    proposal.accepted_revision = agent.draft_revision + 1
    await db.commit()
    return Accepted(spec=AgentSpec.model_validate(spec), created_tools=created)


@router.post("/proposals/{proposal_id}/reject", status_code=204)
async def reject(agent_id: uuid.UUID, proposal_id: uuid.UUID, principal: CurrentUser, db: Db):
    _, proposal = await _proposal(db, principal, agent_id, proposal_id)
    if proposal.status == "open":
        proposal.status = "rejected"
        await db.commit()
