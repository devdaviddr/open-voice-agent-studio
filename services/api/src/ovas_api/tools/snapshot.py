"""Which workspace tools a spec uses, and copies of their definitions (spec/tools FR-12)."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api.models import Tool


def referenced_tool_ids(spec: dict[str, Any]) -> set[str]:
    ids = {t["tool_id"] for t in spec.get("tools", []) if t.get("kind") == "workspace"}
    for node in spec.get("graph", {}).get("nodes", []):
        data = node.get("data") or {}
        for t in data.get("tools") or []:
            if t.get("kind") == "workspace":
                ids.add(t["tool_id"])
        tool = data.get("tool")  # Tool call node
        if isinstance(tool, dict) and tool.get("kind") == "workspace":
            ids.add(tool["tool_id"])
    return ids


async def snapshot(
    db: AsyncSession, workspace_id: uuid.UUID, spec: dict[str, Any]
) -> dict[str, Any]:
    """Current definitions of the tools the spec references that still exist."""
    ids = []
    for raw in referenced_tool_ids(spec):
        try:
            ids.append(uuid.UUID(raw))
        except ValueError:
            continue
    if not ids:
        return {}
    rows = await db.scalars(select(Tool).where(Tool.workspace_id == workspace_id, Tool.id.in_(ids)))
    return {str(t.id): t.definition for t in rows}


async def tool_ids(db: AsyncSession, workspace_id: uuid.UUID) -> list[str]:
    """Every tool id in the workspace, for draft validation (missing_tool)."""
    return [
        str(i) for i in await db.scalars(select(Tool.id).where(Tool.workspace_id == workspace_id))
    ]
