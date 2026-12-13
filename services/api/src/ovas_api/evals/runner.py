"""Run one eval job: play each scenario repeat through the runtime, one at a time (evals FR-7).

`call_runtime` is looked up as a module attribute at call time so tests can replace it with a fake
(NFR-2); the worker never needs a real model or network.
"""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api.config import get_settings
from ovas_api.evals.checks import evaluate_checks, repeat_passed
from ovas_api.models import Agent, EvalResult, EvalRun, Scenario, Session, SessionEvent
from ovas_api.routes.sessions import RunTarget, resolve_run_target

log = logging.getLogger(__name__)

UNSUPPORTED = "Voice scenarios are not supported yet."


async def call_runtime(
    session_id: uuid.UUID,
    turns: list[str],
    persona: dict[str, Any] | None = None,
    judge: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Play the caller (scripted `turns` or a `persona`) into a stored session, then judge it.

    Returns the runtime's {"outcome", "error", "judged": [{check_index, passed, reasoning}]};
    raises on an HTTP error (evals FR-2, FR-5, FR-7).
    """
    settings = get_settings()
    url = f"{settings.runtime_url}/v1/eval/sessions/{session_id}/run"
    async with httpx.AsyncClient(timeout=300) as client:
        response = await client.post(
            url,
            json={"turns": turns, "persona": persona, "judge": judge or []},
            headers={"x-internal-key": settings.internal_key},
        )
        response.raise_for_status()
        body: dict[str, Any] = response.json()
    return body


async def _events(db: AsyncSession, session_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(SessionEvent).where(SessionEvent.session_id == session_id).order_by(SessionEvent.seq)
    )
    return [{"type": event.type, "payload": event.payload} for event in rows]


def _result(
    run: EvalRun,
    scenario: Scenario,
    repeat: int,
    status: str,
    checks: list[dict[str, Any]],
    session_id: uuid.UUID | None,
    error: str | None,
) -> EvalResult:
    return EvalResult(
        workspace_id=run.workspace_id,
        eval_run_id=run.id,
        scenario_id=scenario.id,
        repeat=repeat,
        preset=None,
        session_id=session_id,
        status=status,
        error=error,
        checks=checks,
    )


async def _run_repeat(
    db: AsyncSession,
    run: EvalRun,
    scenario: Scenario,
    target: RunTarget,
    repeat: int,
) -> None:
    """One repeat: a stored session, the runtime plays the turns, the checks decide the status."""
    if scenario.mode == "voice":
        db.add(_result(run, scenario, repeat, "errored", [], None, UNSUPPORTED))
        await db.commit()
        return

    session = Session(
        workspace_id=run.workspace_id,
        agent_id=run.agent_id,
        version_number=run.version_number,
        draft_revision=target.draft_revision,
        mode="text",
        channel="eval",
        end_user_id=None,
        spec=target.spec,
        tools=target.tools,
        variables={},
        usage={},
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)

    caller = scenario.caller
    persona = caller if caller.get("kind") == "persona" else None
    judge = [
        {"check_index": index, "text": check["text"]}
        for index, check in enumerate(scenario.checks)
        if check.get("kind") == "judged"
    ]
    reply: dict[str, Any]
    try:
        reply = await call_runtime(
            session.id, list(caller.get("turns") or []), persona=persona, judge=judge
        )
    except Exception as exc:  # provider down, timeout: errored, not failed (evals FR-9)
        reply = {"error": str(exc)}
    if reply.get("error"):
        db.add(_result(run, scenario, repeat, "errored", [], session.id, str(reply["error"])))
        await db.commit()
        return

    await db.refresh(session)
    events = await _events(db, session.id)
    results = evaluate_checks(
        list(scenario.checks), session.outcome, session.variables or {}, events
    )
    for verdict in reply.get("judged") or []:  # advisory: stored, never scored (FR-5)
        index = int(verdict["check_index"])
        if 0 <= index < len(results) and results[index]["judged"]:
            results[index]["passed"] = verdict.get("passed")
            results[index]["reasoning"] = verdict.get("reasoning")
    status = "passed" if repeat_passed(results) else "failed"
    db.add(_result(run, scenario, repeat, status, results, session.id, None))
    await db.commit()


async def run_eval_job(db: AsyncSession, workspace_id: uuid.UUID, payload: dict[str, Any]) -> None:
    """Job handler for kind "eval_run": run every repeat of every scenario in the run."""
    run = await db.scalar(
        select(EvalRun).where(
            EvalRun.id == uuid.UUID(str(payload["eval_run_id"])),
            EvalRun.workspace_id == workspace_id,
        )
    )
    if run is None or run.status != "queued":  # already run, cancelled or deleted
        return

    run.status, run.started_at = "running", datetime.now(UTC)
    await db.commit()

    agent = await db.scalar(
        select(Agent).where(Agent.id == run.agent_id, Agent.workspace_id == workspace_id)
    )
    target: RunTarget | None = None
    if agent is not None:
        version: int | str = run.version_number if run.version_number is not None else "draft"
        try:
            target = await resolve_run_target(db, workspace_id, agent, version)
        except HTTPException as exc:
            log.warning("eval run %s cannot start: %s", run.id, exc.detail)
    if target is None or target.issues:
        run.status, run.finished_at = "failed", datetime.now(UTC)
        await db.commit()
        return

    try:
        for raw_id in run.scenario_ids:
            scenario = await db.scalar(
                select(Scenario).where(
                    Scenario.id == uuid.UUID(str(raw_id)),
                    Scenario.workspace_id == workspace_id,
                )
            )
            if scenario is None:
                continue  # the scenario was deleted after the run was queued
            for repeat in range(1, run.repeats + 1):
                await db.refresh(run)  # the cancel endpoint may have stopped us (evals FR-9)
                if run.status == "cancelled":
                    return  # finished_at was already set; a repeat in flight keeps its result
                await _run_repeat(db, run, scenario, target, repeat)  # one at a time (FR-7)
    except Exception:  # a half-run is not worth retrying: it would duplicate results
        log.exception("eval run %s failed", run.id)
        run.status, run.finished_at = "failed", datetime.now(UTC)
        await db.commit()
        return

    await db.refresh(run)  # do not stamp "done" over a cancellation (evals FR-9)
    if run.status == "cancelled":
        return
    run.status, run.finished_at = "done", datetime.now(UTC)
    await db.commit()
