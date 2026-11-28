"""Workspace secrets: write-only values for tools (spec/tools FR-1). Values are never returned."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field
from sqlalchemy import select

from ovas_api.auth import CurrentUser, Db, Owner
from ovas_api.crypto import encrypt
from ovas_api.models import Secret
from ovas_core.tools import SECRET_NAME

router = APIRouter(prefix="/v1/secrets", tags=["secrets"])
Name = Path(pattern=SECRET_NAME)


class SecretOut(BaseModel):
    name: str
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None


class SecretCreate(BaseModel):
    name: str = Field(pattern=SECRET_NAME, description="UPPER_SNAKE_CASE")
    value: str = Field(min_length=1, max_length=10_000)


class SecretValue(BaseModel):
    value: str = Field(min_length=1, max_length=10_000)


def _out(s: Secret) -> SecretOut:
    return SecretOut(
        name=s.name, created_at=s.created_at, updated_at=s.updated_at, last_used_at=s.last_used_at
    )


async def _get(db: Db, workspace_id, name: str) -> Secret:
    secret = await db.scalar(
        select(Secret).where(Secret.workspace_id == workspace_id, Secret.name == name)
    )
    if secret is None:
        raise HTTPException(404, f"No secret named {name}.")
    return secret


@router.get("")
async def list_secrets(principal: CurrentUser, db: Db) -> list[SecretOut]:
    rows = await db.scalars(
        select(Secret).where(Secret.workspace_id == principal.workspace_id).order_by(Secret.name)
    )
    return [_out(s) for s in rows]


@router.post("", status_code=201)
async def create_secret(body: SecretCreate, owner: Owner, db: Db) -> SecretOut:
    exists = await db.scalar(
        select(Secret.id).where(Secret.workspace_id == owner.workspace_id, Secret.name == body.name)
    )
    if exists:
        raise HTTPException(409, f"A secret named {body.name} already exists; replace its value.")
    secret = Secret(
        workspace_id=owner.workspace_id, name=body.name, value_encrypted=encrypt(body.value)
    )
    db.add(secret)
    await db.commit()
    await db.refresh(secret)
    return _out(secret)


@router.put("/{name}")
async def replace_secret(body: SecretValue, owner: Owner, db: Db, name: str = Name) -> SecretOut:
    secret = await _get(db, owner.workspace_id, name)
    secret.value_encrypted = encrypt(body.value)
    await db.commit()
    await db.refresh(secret)
    return _out(secret)


@router.delete("/{name}", status_code=204)
async def delete_secret(owner: Owner, db: Db, name: str = Name) -> None:
    await db.delete(await _get(db, owner.workspace_id, name))
    await db.commit()
