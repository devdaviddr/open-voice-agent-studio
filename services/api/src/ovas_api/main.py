import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from sqlalchemy import text

from ovas_api import __version__, jobs, retention, warmup
from ovas_api.config import get_settings
from ovas_api.db import get_engine, get_sessionmaker
from ovas_api.routes import (
    agents,
    assistant,
    assistant_internal,
    auth,
    connections,
    eval_runs,
    internal,
    knowledge,
    llm,
    memories,
    obsidian,
    scenarios,
    secrets,
    sessions,
    settings,
    setup_check,
    stt,
    tools,
    tts,
    versions,
)
from ovas_api.security import OriginGuard


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    tasks: list[asyncio.Task[None]] = []
    if get_settings().job_worker:
        tasks.append(asyncio.create_task(jobs.worker(get_sessionmaker())))
        # Voice FR-7 (T-7): hourly expiry of recordings, transcripts kept.
        tasks.append(asyncio.create_task(retention.retention_loop(get_sessionmaker())))
    if get_settings().llm_warmup:
        tasks.append(asyncio.create_task(_warm(), name="llm-warmup"))
    yield
    for task in tasks:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _warm() -> None:
    await warmup.warm_llm(get_sessionmaker())


app = FastAPI(title="Open Voice Agent Studio API", version=__version__, lifespan=lifespan)
app.add_middleware(OriginGuard)
app.include_router(auth.router)
app.include_router(settings.router)
app.include_router(tts.router)
app.include_router(stt.router)
app.include_router(agents.router)
app.include_router(versions.router)
app.include_router(knowledge.router)
app.include_router(memories.router)
app.include_router(scenarios.router)
app.include_router(eval_runs.router)
app.include_router(secrets.router)
app.include_router(obsidian.router)  # before connections: its paths are more specific
app.include_router(connections.router)
app.include_router(tools.router)
app.include_router(llm.router)
app.include_router(setup_check.router)
app.include_router(sessions.router)
app.include_router(internal.router)
app.include_router(assistant.router)
app.include_router(assistant_internal.router)


async def service_health(base_url: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            res = await client.get(f"{base_url}/health")
            res.raise_for_status()
            return res.json()
    except httpx.HTTPError:
        return {"status": "unreachable"}


async def db_health() -> dict:
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        return {"status": "ok"}
    except Exception as e:  # any driver or network error means the database is not usable
        return {"status": "unreachable", "detail": type(e).__name__}


@app.get("/health")
async def health() -> dict:
    settings = get_settings()
    return {
        "api": {"status": "ok", "version": __version__},
        "db": await db_health(),
        "runtime": await service_health(settings.runtime_url),
        "tts": await service_health(settings.tts_url),
        "stt": await service_health(settings.stt_url),
    }
