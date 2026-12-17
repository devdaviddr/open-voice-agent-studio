"""Put a background job on the queue and wake the worker (the worker is `ovas_api.jobs`).

Kept apart from the job handlers so any module can enqueue without importing them: the handlers
import the eval runner, which imports the session and agent routes.
"""

import asyncio
import contextlib
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api.models import Job

_wake = asyncio.Event()


def enqueue(db: AsyncSession, workspace_id: uuid.UUID, kind: str, payload: dict[str, Any]) -> Job:
    """Add a job to the session; it runs after the caller commits."""
    job = Job(workspace_id=workspace_id, kind=kind, payload=payload, status="pending")
    db.add(job)
    return job


def wake() -> None:
    _wake.set()


async def wait_for_wake(seconds: float) -> None:
    """Sleep until `wake()` or `seconds` pass, whichever comes first."""
    _wake.clear()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(_wake.wait(), timeout=seconds)
