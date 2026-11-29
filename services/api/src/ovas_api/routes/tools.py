"""Workspace tool library: create, edit, duplicate, delete and try tools (spec/tools FR-2, FR-3)."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Float, Integer, cast, func, select

from ovas_api.auth import CurrentUser, Db
from ovas_api.connections.tokens import connection_auth
from ovas_api.models import Secret, SessionEvent, Tool
from ovas_api.tools import secrets as secret_store
from ovas_api.tools.executor import ToolResult, execute
from ovas_api.tools.templates import ToolTemplate, templates
from ovas_core.tools import SampleResponse, WebhookTool, argument_errors, secret_names

router = APIRouter(prefix="/v1/tools", tags=["tools"])


class ToolOut(BaseModel):
    id: uuid.UUID
    definition: WebhookTool
    sample: SampleResponse | None
    template: str | None
    missing_secrets: list[str]
    created_at: datetime
    updated_at: datetime


class ToolCreate(BaseModel):
    definition: WebhookTool
    template: str | None = None


class ToolUpdate(BaseModel):
    definition: WebhookTool | None = None
    sample: SampleResponse | None = None
    clear_sample: bool = False


class TryIn(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)
    variables: dict[str, Any] = Field(default_factory=dict, description="Values for {{variable}}")


async def _known_secrets(db: Db, workspace_id: uuid.UUID) -> set[str]:
    return set(await db.scalars(select(Secret.name).where(Secret.workspace_id == workspace_id)))


async def _out(db: Db, tool: Tool, known: set[str] | None = None) -> ToolOut:
    definition = WebhookTool.model_validate(tool.definition)
    known = known if known is not None else await _known_secrets(db, tool.workspace_id)
    return ToolOut(
        id=tool.id,
        definition=definition,
        sample=SampleResponse.model_validate(tool.sample) if tool.sample else None,
        template=tool.template,
        missing_secrets=sorted(secret_names(definition) - known),
        created_at=tool.created_at,
        updated_at=tool.updated_at,
    )


async def _get(db: Db, principal: CurrentUser, tool_id: uuid.UUID) -> Tool:
    tool = await db.scalar(
        select(Tool).where(Tool.id == tool_id, Tool.workspace_id == principal.workspace_id)
    )
    if tool is None:
        raise HTTPException(404, "Tool not found.")
    return tool


async def _name_free(db: Db, workspace_id: uuid.UUID, name: str, except_id=None) -> None:
    stmt = select(Tool.id).where(Tool.workspace_id == workspace_id, Tool.name == name)
    if except_id:
        stmt = stmt.where(Tool.id != except_id)
    if await db.scalar(stmt):
        raise HTTPException(409, f"A tool named {name} already exists in this workspace.")


async def _free_copy_name(db: Db, workspace_id: uuid.UUID, base: str) -> str:
    taken = set(await db.scalars(select(Tool.name).where(Tool.workspace_id == workspace_id)))
    for i in range(2, 1000):
        candidate = f"{base[:58]}_copy{'' if i == 2 else i - 1}"
        if candidate not in taken:
            return candidate
    raise HTTPException(409, "Too many copies of this tool.")


@router.get("")
async def list_tools(principal: CurrentUser, db: Db) -> list[ToolOut]:
    rows = await db.scalars(
        select(Tool).where(Tool.workspace_id == principal.workspace_id).order_by(Tool.name)
    )
    known = await _known_secrets(db, principal.workspace_id)
    return [await _out(db, t, known) for t in rows]


@router.post("", status_code=201)
async def create_tool(body: ToolCreate, principal: CurrentUser, db: Db) -> ToolOut:
    await _name_free(db, principal.workspace_id, body.definition.name)
    tool = Tool(
        workspace_id=principal.workspace_id,
        name=body.definition.name,
        definition=body.definition.model_dump(mode="json"),
        template=body.template,
    )
    db.add(tool)
    await db.commit()
    await db.refresh(tool)
    return await _out(db, tool)


class FromTemplate(BaseModel):
    template: str


class ToolStats(BaseModel):
    calls: int
    failures: int
    median_ms: int | None


@router.get("/templates")
async def list_templates(_: CurrentUser) -> list[ToolTemplate]:
    """The integration gallery (FR-4)."""
    return list(templates().values())


@router.post("/from-template", status_code=201)
async def create_from_template(body: FromTemplate, principal: CurrentUser, db: Db) -> ToolOut:
    template = templates().get(body.template)
    if template is None:
        raise HTTPException(404, "No such template.")
    taken = set(
        await db.scalars(select(Tool.name).where(Tool.workspace_id == principal.workspace_id))
    )
    name = template.definition.name
    n = 2
    while name in taken:
        name = f"{template.definition.name[:60]}_{n}"
        n += 1
    definition = template.definition.model_copy(update={"name": name})
    tool = Tool(
        workspace_id=principal.workspace_id,
        name=name,
        definition=definition.model_dump(mode="json"),
        template=template.id,
    )
    db.add(tool)
    await db.commit()
    await db.refresh(tool)
    return await _out(db, tool)


@router.get("/stats")
async def tool_stats(
    principal: CurrentUser, db: Db, days: int = Query(default=7, ge=1, le=90)
) -> dict[str, ToolStats]:
    """Live (not mock) calls per tool over the last days, from session events (FR-5)."""
    since = datetime.now(UTC) - timedelta(days=days)
    tool_id = SessionEvent.payload["tool_id"].astext
    failed = SessionEvent.payload["ok"].astext != "true"
    latency = cast(SessionEvent.payload["latency_ms"].astext, Float)
    rows = await db.execute(
        select(
            tool_id,
            func.count(),
            func.count().filter(failed),
            cast(func.percentile_cont(0.5).within_group(latency), Integer),
        )
        .where(
            SessionEvent.workspace_id == principal.workspace_id,
            SessionEvent.type == "tool_result",
            SessionEvent.created_at >= since,
            tool_id.is_not(None),
            SessionEvent.payload["mock"].astext.is_distinct_from("true"),
        )
        .group_by(tool_id)
    )
    return {
        str(tid): ToolStats(calls=calls, failures=failures, median_ms=median)
        for tid, calls, failures, median in rows
    }


@router.get("/{tool_id}")
async def read_tool(tool_id: uuid.UUID, principal: CurrentUser, db: Db) -> ToolOut:
    return await _out(db, await _get(db, principal, tool_id))


@router.patch("/{tool_id}")
async def update_tool(
    tool_id: uuid.UUID, body: ToolUpdate, principal: CurrentUser, db: Db
) -> ToolOut:
    tool = await _get(db, principal, tool_id)
    if body.definition is not None:
        await _name_free(db, principal.workspace_id, body.definition.name, tool.id)
        tool.name = body.definition.name
        tool.definition = body.definition.model_dump(mode="json")
    if body.clear_sample:
        tool.sample = None
    elif body.sample is not None:
        tool.sample = body.sample.model_dump(mode="json")
    await db.commit()
    await db.refresh(tool)
    return await _out(db, tool)


@router.post("/{tool_id}/duplicate", status_code=201)
async def duplicate_tool(tool_id: uuid.UUID, principal: CurrentUser, db: Db) -> ToolOut:
    source = await _get(db, principal, tool_id)
    name = await _free_copy_name(db, principal.workspace_id, source.name)
    copy = Tool(
        workspace_id=principal.workspace_id,
        name=name,
        definition={**source.definition, "name": name},
        sample=source.sample,
        template=source.template,
    )
    db.add(copy)
    await db.commit()
    await db.refresh(copy)
    return await _out(db, copy)


@router.delete("/{tool_id}", status_code=204)
async def delete_tool(tool_id: uuid.UUID, principal: CurrentUser, db: Db) -> None:
    await db.delete(await _get(db, principal, tool_id))
    await db.commit()


@router.post("/{tool_id}/try")
async def try_tool(tool_id: uuid.UUID, body: TryIn, principal: CurrentUser, db: Db) -> ToolResult:
    """Run the tool for real with sample arguments (FR-3). Secrets are masked in the result."""
    tool = WebhookTool.model_validate((await _get(db, principal, tool_id)).definition)
    errors = argument_errors(tool, body.arguments)
    if errors:
        raise HTTPException(422, "The arguments do not match the parameters: " + "; ".join(errors))
    needed = secret_names(tool)
    values = await secret_store.resolve(db, principal.workspace_id, needed)
    missing = sorted(needed - values.keys())
    if missing:
        raise HTTPException(422, f"Set these secrets first: {', '.join(missing)}.")
    connection = (
        await connection_auth(db, principal.workspace_id, tool.auth.connection)
        if tool.auth
        else None
    )
    return await execute(
        tool, body.arguments, variables=body.variables, secrets=values, connection=connection
    )
