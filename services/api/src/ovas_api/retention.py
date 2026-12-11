"""Retention for voice recordings (voice/1.0.0 FR-7, T-7; verified by AC-8).

``expires_at`` is stamped at upload from the workspace retention setting
(default 30 days). An expiry pass deletes the WAV file and the row — the
session transcript is untouched. The API runs the pass hourly in-process, next
to the job worker; several processes doing it is harmless (missing files are
ignored, deletes are idempotent).
"""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ovas_api.config import get_settings
from ovas_api.models import Recording

log = logging.getLogger(__name__)

RETENTION_INTERVAL_SECONDS = 3600.0


def recording_file(path: str) -> Path:
    """Absolute path of a stored recording from its volume-relative column."""
    return Path(get_settings().recordings_dir) / path


def _delete_files(paths: list[str]) -> None:
    for p in paths:
        try:
            recording_file(p).unlink(missing_ok=True)
        except OSError:  # a stuck file must not stop the retention pass
            log.exception("could not delete recording file %s", p)


async def expire_recordings(db: AsyncSession, now: datetime | None = None) -> int:
    """Delete recordings past their retention window (rows + files). Returns count."""
    cutoff = now or datetime.now(UTC)
    rows = (await db.scalars(select(Recording).where(Recording.expires_at <= cutoff))).all()
    if not rows:
        return 0
    await db.execute(delete(Recording).where(Recording.id.in_([r.id for r in rows])))
    await db.commit()
    _delete_files([r.path for r in rows])
    return len(rows)


async def retention_loop(sessions: async_sessionmaker[AsyncSession]) -> None:
    """Hourly expiry pass for the life of the API process (FR-7)."""
    while True:
        try:
            async with sessions() as db:
                n = await expire_recordings(db)
            if n:
                log.info("recording retention: expired %d recording(s)", n)
        except Exception:  # database or disk hiccup: keep the loop alive
            log.exception("recording retention pass failed")
        await asyncio.sleep(RETENTION_INTERVAL_SECONDS)
