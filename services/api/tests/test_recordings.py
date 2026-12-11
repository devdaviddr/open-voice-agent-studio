"""Voice session recordings: upload, retention, cascade (voice/1.0.0 FR-7, T-7).

AC-8 is the contract: the workspace retention setting (default 30 days) expires
recordings while the transcript stays, and deleting a session removes its
recording file immediately. Test bodies stand in for WAV bytes — the API stores
audio opaquely; the recorder itself is tested in the runtime suite (AC-10).
"""

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from ovas_api import retention
from ovas_api.config import get_settings
from ovas_api.db import get_sessionmaker
from ovas_api.models import Recording, SessionEvent

from .test_sessions import internal_headers, new_agent

# Not a real WAV: the upload endpoint stores bytes as given (the recorder in
# services/runtime produces the actual container, tested with the real thing).
BODY = b"RIFF\x00\x00\x00\x00WAVEfmt " + bytes(40)


@pytest.fixture
def recordings_dir(tmp_path, monkeypatch):
    root = tmp_path / "recordings"
    monkeypatch.setattr(get_settings(), "recordings_dir", str(root))
    return root


async def start_session(c, *, end_user: str = "ana") -> str:
    agent_id = await new_agent(c)
    res = await c.post("/v1/sessions", json={"agent_id": agent_id, "end_user_id": end_user})
    assert res.status_code == 201, res.text
    return res.json()["session_id"]


async def upload(c, session_id: str, body: bytes = BODY, headers: dict | None = None):
    hdrs = dict(internal_headers() if headers is None else headers)
    hdrs.setdefault("content-type", "audio/wav")
    return await c.post(f"/internal/sessions/{session_id}/recording", content=body, headers=hdrs)


async def test_upload_stores_wav_row_file_and_30_day_default_t7(owner, recordings_dir):
    sid = await start_session(owner)
    res = await upload(owner, sid)
    assert res.status_code == 201, res.text
    out = res.json()
    assert out["format"] == "wav" and out["bytes"] == len(BODY)
    expires = datetime.fromisoformat(out["expires_at"])
    window = datetime.now(UTC) + timedelta(days=30)  # FR-7 default retention
    assert abs(expires - window) < timedelta(minutes=5)

    files = list(recordings_dir.rglob("*.wav"))
    assert len(files) == 1 and files[0].read_bytes() == BODY
    async with get_sessionmaker()() as db:
        row = (await db.scalars(select(Recording))).one()
        assert str(row.session_id) == sid and row.workspace_id is not None
        assert files[0] == retention.recording_file(row.path)  # path is volume-relative


async def test_upload_guarded_by_internal_key_and_unknown_session_t7(owner, recordings_dir):
    sid = await start_session(owner)
    assert (await upload(owner, sid, headers={})).status_code == 403
    assert (await upload(owner, str(uuid.uuid4()))).status_code == 404
    assert (await upload(owner, sid, body=b"")).status_code == 422
    assert not list(recordings_dir.rglob("*.wav"))  # nothing written on rejected uploads


async def test_retention_setting_flows_to_expiry_ac8(owner, recordings_dir):
    """AC-8 (first half): expired recordings are removed; the transcript stays."""
    sid = await start_session(owner)
    await owner.post(
        f"/internal/sessions/{sid}/events",
        json=[{"type": "user_message", "payload": {"text": "keep me"}}],
        headers=internal_headers(),
    )
    assert (await owner.get("/v1/settings")).json()["recording_retention_days"] == 30  # FR-7
    patched = await owner.patch("/v1/settings", json={"recording_retention_days": 0})
    assert patched.status_code == 200 and patched.json()["recording_retention_days"] == 0

    res = await upload(owner, sid)
    assert res.status_code == 201
    assert datetime.fromisoformat(res.json()["expires_at"]) <= datetime.now(UTC)

    async with get_sessionmaker()() as db:
        assert await retention.expire_recordings(db) == 1
    assert not list(recordings_dir.rglob("*.wav"))  # recording gone
    async with get_sessionmaker()() as db:
        assert (await db.scalar(select(func.count()).select_from(Recording))) == 0
        transcript = (await db.scalars(select(SessionEvent))).all()  # transcript kept
        assert [e.payload["text"] for e in transcript] == ["keep me"]
    detail = (await owner.get(f"/v1/sessions/{sid}")).json()
    assert detail["events"][0]["payload"]["text"] == "keep me"


async def test_delete_session_removes_recording_immediately_ac8(owner, recordings_dir):
    """AC-8 (second half): session delete cascades to the row and the file now."""
    sid = await start_session(owner)
    await upload(owner, sid)
    await upload(owner, sid)  # a re-connected call leaves two recordings
    assert len(list(recordings_dir.rglob("*.wav"))) == 2
    assert (await owner.delete(f"/v1/sessions/{sid}")).status_code == 204
    async with get_sessionmaker()() as db:
        assert (await db.scalar(select(func.count()).select_from(Recording))) == 0
    assert not list(recordings_dir.rglob("*.wav"))


async def test_hourly_retention_loop_sweeps_without_dying_t7(owner, recordings_dir, monkeypatch):
    """The FR-7 expiry pass runs on the API's lifespan loop (jobs-style)."""
    monkeypatch.setattr(retention, "RETENTION_INTERVAL_SECONDS", 0.01)
    sid = await start_session(owner)
    await owner.patch("/v1/settings", json={"recording_retention_days": 0})
    await upload(owner, sid)
    task = asyncio.create_task(retention.retention_loop(get_sessionmaker()))
    remaining = 1
    try:
        for _ in range(100):  # the loop sweeps at once; poll until it landed
            async with get_sessionmaker()() as db:
                remaining = await db.scalar(select(func.count()).select_from(Recording))
            if not remaining:
                break
            await asyncio.sleep(0.05)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert remaining == 0
    assert not list(recordings_dir.rglob("*.wav"))
