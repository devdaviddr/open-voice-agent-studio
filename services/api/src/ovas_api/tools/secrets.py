"""Resolve secrets for a call; values only ever exist in this process's memory."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api.crypto import decrypt
from ovas_api.models import Secret


async def resolve(db: AsyncSession, workspace_id: uuid.UUID, names: set[str]) -> dict[str, str]:
    """Decrypted values for the named secrets; missing names are absent from the result."""
    if not names:
        return {}
    rows = await db.execute(
        select(Secret.name, Secret.value_encrypted).where(
            Secret.workspace_id == workspace_id, Secret.name.in_(names)
        )
    )
    found = {name: decrypt(value) for name, value in rows}
    if found:
        await db.execute(
            update(Secret)
            .where(Secret.workspace_id == workspace_id, Secret.name.in_(found))
            .values(last_used_at=datetime.now(UTC))
        )
        await db.commit()
    return found
