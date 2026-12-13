"""Settings → setup check: the owner runs one canned voice turn (reference-stack FR-1)."""

import httpx
from fastapi import APIRouter

from ovas_api.auth import Db, Owner
from ovas_api.routes.llm import resolve_llm
from ovas_api.setup_check import SetupCheck, run_setup_check

router = APIRouter(prefix="/v1/settings", tags=["settings"])


def http_client() -> httpx.AsyncClient:
    """Looked up at call time so tests can swap in a mock transport."""
    return httpx.AsyncClient()


@router.post("/setup-check")
async def setup_check(owner: Owner, db: Db) -> SetupCheck:
    llm = await resolve_llm(db, owner.workspace_id)
    async with http_client() as client:
        return await run_setup_check(llm, client)
