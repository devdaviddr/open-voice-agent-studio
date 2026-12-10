"""Workspace settings (MVP FR-2: open sign-up)."""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ovas_api.auth import CurrentUser, Db, Owner
from ovas_api.models import Workspace

router = APIRouter(prefix="/v1", tags=["settings"])


class WorkspaceSettings(BaseModel):
    name: str
    open_signup: bool
    recording_retention_days: int


class WorkspaceSettingsPatch(BaseModel):
    name: str | None = None
    open_signup: bool | None = None
    # Voice FR-7 (T-7): days a session recording survives; expiry keeps transcripts.
    recording_retention_days: int | None = Field(default=None, ge=0, le=36_500)


@router.get("/settings")
async def get_settings(principal: CurrentUser, db: Db) -> WorkspaceSettings:
    ws = await db.get(Workspace, principal.workspace_id)
    assert ws is not None
    return WorkspaceSettings(
        name=ws.name,
        open_signup=ws.open_signup,
        recording_retention_days=ws.recording_retention_days,
    )


@router.patch("/settings")
async def patch_settings(body: WorkspaceSettingsPatch, owner: Owner, db: Db) -> WorkspaceSettings:
    ws = await db.get(Workspace, owner.workspace_id)
    assert ws is not None
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(ws, field, value)
    await db.commit()
    return WorkspaceSettings(
        name=ws.name,
        open_signup=ws.open_signup,
        recording_retention_days=ws.recording_retention_days,
    )
