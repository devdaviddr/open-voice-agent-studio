"""Warm the workspace LLM once at startup so the first real turn is not a cold one.

Reference-stack FR-3. The API does this, not the runtime: only the API can read the workspace's
LLM settings and decrypt its key. Fire-and-forget: a failure is logged and never blocks startup.
"""

import logging

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ovas_api.models import Workspace
from ovas_api.routes.llm import resolve_llm

log = logging.getLogger(__name__)

TIMEOUT_S = 120.0  # a cold model can take a while to load


async def warm_llm(
    sessionmaker: async_sessionmaker[AsyncSession], client: httpx.AsyncClient | None = None
) -> bool:
    """Send one one-token request to the install's workspace LLM. True when it answered."""
    try:
        async with sessionmaker() as db:
            workspace_id = await db.scalar(
                select(Workspace.id).order_by(Workspace.created_at).limit(1)
            )
            if workspace_id is None:
                return False  # fresh install: nobody has signed up yet
            llm = await resolve_llm(db, workspace_id)
        body: dict[str, object] = {
            "model": llm.model,
            "messages": [{"role": "user", "content": "Hi"}],
            "max_tokens": 1,
        }
        if llm.reasoning_effort:
            body["reasoning_effort"] = llm.reasoning_effort
        headers = {"Authorization": f"Bearer {llm.api_key}"} if llm.api_key else {}
        url = llm.base_url.rstrip("/") + "/chat/completions"
        async with client or httpx.AsyncClient(timeout=TIMEOUT_S) as http:
            res = await http.post(url, json=body, headers=headers)
    except httpx.HTTPError as e:  # unreachable or timed out: log the kind, never the key
        log.warning("LLM warmup failed: %s", type(e).__name__)
        return False
    if res.status_code >= 400:
        log.warning("LLM warmup answered HTTP %s", res.status_code)
        return False
    log.info("LLM warmed: %s", llm.model)
    return True
