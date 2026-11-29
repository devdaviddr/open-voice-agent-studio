"""What the builder assistant may know about connections (spec/integrations FR-9, ADR-0022).

Only provider names and statuses: never accounts' tokens, client secrets or client ids.
"""

import uuid
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api.models import Connection, Tool
from ovas_core.assistant import DRAFT_PREFIX, draft_refs
from ovas_core.tools import CONNECTION_PROVIDERS, ConnectionProvider

ConnectionStatus = Literal["connected", "needs_reconnect", "not_connected"]


class ProviderStatus(BaseModel):
    provider: ConnectionProvider
    status: ConnectionStatus


async def connection_statuses(db: AsyncSession, workspace_id: uuid.UUID) -> list[ProviderStatus]:
    """One entry per known provider; a provider without a connection row is "not_connected"."""
    rows = await db.execute(
        select(Connection.provider, Connection.status).where(
            Connection.workspace_id == workspace_id
        )
    )
    found: dict[str, str] = dict(rows.tuples().all())

    def status(provider: str) -> ConnectionStatus:
        if provider not in found:
            return "not_connected"
        return "needs_reconnect" if found[provider] == "needs_reconnect" else "connected"

    return [ProviderStatus(provider=p, status=status(p)) for p in CONNECTION_PROVIDERS]


def tool_connection(definition: dict[str, Any]) -> ConnectionProvider | None:
    """The provider a tool definition authenticates through, if any."""
    auth = definition.get("auth") or {}
    provider = auth.get("connection") if isinstance(auth, dict) else None
    return next((p for p in CONNECTION_PROVIDERS if p == provider), None)


async def needs_connections(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    spec: dict[str, Any],
    drafted_tools: list[dict[str, Any]],
) -> list[ConnectionProvider]:
    """Providers a proposal's tools use that are not connected (FR-9), in registry order.

    Looks at the tools the proposal drafts and the workspace tools its spec refers to.
    """
    wanted = {p for t in drafted_tools if (p := tool_connection(t))}
    ids: list[uuid.UUID] = []
    for ref in draft_refs(spec):
        tool_id = str(ref.get("tool_id") or "")
        if tool_id.startswith(DRAFT_PREFIX):
            continue
        try:
            ids.append(uuid.UUID(tool_id))
        except ValueError:
            continue  # validation reports it as a missing tool
    if ids:
        definitions = await db.scalars(
            select(Tool.definition).where(Tool.workspace_id == workspace_id, Tool.id.in_(ids))
        )
        wanted |= {p for d in definitions if (p := tool_connection(d))}
    if not wanted:
        return []
    connected = {
        s.provider for s in await connection_statuses(db, workspace_id) if s.status == "connected"
    }
    return [p for p in CONNECTION_PROVIDERS if p in wanted and p not in connected]
