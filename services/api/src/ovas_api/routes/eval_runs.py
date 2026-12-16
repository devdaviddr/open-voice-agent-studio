"""Start, list, read and cancel an agent's eval runs (evals FR-6..FR-9, NFR-4)."""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api import jobs
from ovas_api.auth import CurrentUser, Db
from ovas_api.models import AgentVersion, EvalResult, EvalRun, Scenario
from ovas_api.routes.agents import get_agent

router = APIRouter(prefix="/v1/agents/{agent_id}/eval-runs", tags=["evals"])

DEFAULT_REPEATS = 3  # scripted callers (evals FR-6, OQ-1)
PERSONA_REPEATS = 5  # personas improvise, so they need more samples (evals FR-6, OQ-1)
MAX_RUNS_LISTED = 50
MAX_PASS_RATE_RUNS = 100  # only the newest runs can be the latest per version (evals FR-8)


class EvalRunStart(BaseModel):
    """Which scenarios to run, how many times, and against the draft or a published version."""

    scenario_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    repeats: int | None = Field(default=None, ge=1, le=10)
    target: Literal["draft"] | int = "draft"


class ScenarioSummary(BaseModel):
    """One scenario's tally inside a run; errored repeats are left out of the rate (FR-9)."""

    scenario_id: uuid.UUID
    name: str
    passed: int
    failed: int
    errored: int
    pass_rate: float | None


class PassRateOut(BaseModel):
    """One scenario's latest pass rate for a version, or for the draft (evals FR-8, AC-3)."""

    version_number: int | None
    scenario_id: uuid.UUID
    name: str
    passed: int
    failed: int
    errored: int
    pass_rate: float
    run_id: uuid.UUID
    finished_at: datetime | None


class ResultOut(BaseModel):
    id: uuid.UUID
    scenario_id: uuid.UUID
    repeat: int
    status: str
    error: str | None
    session_id: uuid.UUID | None
    checks: list[dict[str, Any]]
    preset: str | None = None
    # Voice repeats: per caller line, {line, heard, latency_ms} (evals FR-12).
    heard: list[dict[str, Any]] | None = None


class EvalRunOut(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    version_number: int | None
    draft_revision: int | None
    scenario_ids: list[str]
    repeats: int
    status: str
    started_by: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    summary: list[ScenarioSummary]


class EvalRunDetail(EvalRunOut):
    results: list[ResultOut]


def _base(run: EvalRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "agent_id": run.agent_id,
        "version_number": run.version_number,
        "draft_revision": run.draft_revision,
        "scenario_ids": [str(raw) for raw in run.scenario_ids],
        "repeats": run.repeats,
        "status": run.status,
        "started_by": run.started_by,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
    }


def _ordered(run: EvalRun, scenarios: list[Scenario]) -> list[Scenario]:
    """The queued scenarios that still exist, in the order they were queued."""
    by_id = {scenario.id: scenario for scenario in scenarios}
    return [by_id[sid] for sid in (uuid.UUID(str(raw)) for raw in run.scenario_ids) if sid in by_id]


async def _scenarios(db: AsyncSession, run: EvalRun) -> list[Scenario]:
    rows = await db.scalars(
        select(Scenario).where(
            Scenario.workspace_id == run.workspace_id,
            Scenario.agent_id == run.agent_id,
            Scenario.id.in_(uuid.UUID(str(raw)) for raw in run.scenario_ids),
        )
    )
    return _ordered(run, list(rows))


async def _results(db: AsyncSession, run: EvalRun) -> list[EvalResult]:
    return list(
        await db.scalars(
            select(EvalResult).where(
                EvalResult.eval_run_id == run.id,
                EvalResult.workspace_id == run.workspace_id,
            )
        )
    )


def _summary(scenarios: list[Scenario], results: list[EvalResult]) -> list[ScenarioSummary]:
    tally: dict[uuid.UUID, list[EvalResult]] = {}
    for result in results:
        tally.setdefault(result.scenario_id, []).append(result)
    summary: list[ScenarioSummary] = []
    for scenario in scenarios:
        rows = tally.get(scenario.id, [])
        passed = sum(row.status == "passed" for row in rows)
        failed = sum(row.status == "failed" for row in rows)
        errored = sum(row.status == "errored" for row in rows)
        scored = passed + failed
        summary.append(
            ScenarioSummary(
                scenario_id=scenario.id,
                name=scenario.name,
                passed=passed,
                failed=failed,
                errored=errored,
                pass_rate=passed / scored if scored else None,
            )
        )
    return summary


def _to_result(result: EvalResult) -> ResultOut:
    return ResultOut(
        id=result.id,
        scenario_id=result.scenario_id,
        repeat=result.repeat,
        status=result.status,
        error=result.error,
        session_id=result.session_id,
        checks=list(result.checks or []),
        preset=result.preset,
        heard=list(result.heard) if result.heard is not None else None,
    )


async def run_out(db: AsyncSession, run: EvalRun) -> EvalRunOut:
    scenarios = await _scenarios(db, run)
    summary = _summary(scenarios, await _results(db, run))
    return EvalRunOut.model_validate({**_base(run), "summary": summary})


async def get_run(
    db: Db, principal: CurrentUser, agent_id: uuid.UUID, run_id: uuid.UUID
) -> EvalRun:
    await get_agent(db, principal, agent_id)  # 404 for an agent in another workspace
    run = await db.scalar(
        select(EvalRun).where(
            EvalRun.id == run_id,
            EvalRun.agent_id == agent_id,
            EvalRun.workspace_id == principal.workspace_id,
        )
    )
    if run is None:
        raise HTTPException(404, "Eval run not found.")
    return run


@router.post("", status_code=201)
async def start_eval_run(
    agent_id: uuid.UUID, body: EvalRunStart, principal: CurrentUser, db: Db
) -> EvalRunOut:
    agent = await get_agent(db, principal, agent_id)
    rows = list(
        await db.scalars(
            select(Scenario).where(
                Scenario.workspace_id == principal.workspace_id,
                Scenario.agent_id == agent_id,
                Scenario.id.in_(body.scenario_ids),
            )
        )
    )
    found = {row.id: row for row in rows}
    if any(scenario_id not in found for scenario_id in body.scenario_ids):
        raise HTTPException(422, "Unknown scenario.")

    version: int | None = None
    draft_revision: int | None = None
    if isinstance(body.target, int):
        version = body.target
        existing = await db.scalar(
            select(AgentVersion.id).where(
                AgentVersion.agent_id == agent_id,
                AgentVersion.workspace_id == principal.workspace_id,
                AgentVersion.number == version,
            )
        )
        if existing is None:
            raise HTTPException(404, f"Version {version} not found.")
    else:
        draft_revision = agent.draft_revision  # results are tied to the draft (evals FR-8)

    if body.repeats is not None:
        repeats = body.repeats
    else:
        personas = any(row.caller.get("kind") == "persona" for row in found.values())
        repeats = PERSONA_REPEATS if personas else DEFAULT_REPEATS

    run = EvalRun(
        workspace_id=principal.workspace_id,
        agent_id=agent.id,
        version_number=version,
        draft_revision=draft_revision,
        scenario_ids=[str(scenario_id) for scenario_id in body.scenario_ids],
        repeats=repeats,
        status="queued",
        started_by=principal.user.email,
    )
    db.add(run)
    await db.flush()
    jobs.enqueue(db, principal.workspace_id, "eval_run", {"eval_run_id": str(run.id)})
    await db.commit()
    await db.refresh(run)
    jobs.wake()  # do not wait for the worker's next idle poll (evals FR-7)
    return await run_out(db, run)


@router.get("")
async def list_eval_runs(agent_id: uuid.UUID, principal: CurrentUser, db: Db) -> list[EvalRunOut]:
    await get_agent(db, principal, agent_id)
    runs = list(
        await db.scalars(
            select(EvalRun)
            .where(EvalRun.workspace_id == principal.workspace_id, EvalRun.agent_id == agent_id)
            .order_by(EvalRun.created_at.desc())
            .limit(MAX_RUNS_LISTED)
        )
    )
    return [await run_out(db, run) for run in runs]


def _pass_rate_key(item: PassRateOut) -> tuple[int, int, str]:
    """Versions first, ascending, with the draft (None) last; then the scenario's name."""
    return (item.version_number is None, item.version_number or 0, item.name)


@router.get("/pass-rates")
async def pass_rates(agent_id: uuid.UUID, principal: CurrentUser, db: Db) -> list[PassRateOut]:
    """Each scenario's newest pass rate per version and for the draft (evals FR-8, AC-3).

    Declared before "/{run_id}" so "pass-rates" is never read as a run id.
    """
    await get_agent(db, principal, agent_id)
    runs = list(
        await db.scalars(
            select(EvalRun)
            .where(
                EvalRun.workspace_id == principal.workspace_id,
                EvalRun.agent_id == agent_id,
                EvalRun.status == "done",
            )
            .order_by(EvalRun.created_at.desc())
            .limit(MAX_PASS_RATE_RUNS)
        )
    )
    latest: dict[tuple[int | None, uuid.UUID], PassRateOut] = {}
    for run in runs:  # newest first, so the first hit per version and scenario wins
        summary = _summary(await _scenarios(db, run), await _results(db, run))
        for item in summary:
            key = (run.version_number, item.scenario_id)
            if item.pass_rate is None or key in latest:
                continue
            latest[key] = PassRateOut(
                version_number=run.version_number,
                scenario_id=item.scenario_id,
                name=item.name,
                passed=item.passed,
                failed=item.failed,
                errored=item.errored,
                pass_rate=item.pass_rate,
                run_id=run.id,
                finished_at=run.finished_at,
            )
    return sorted(latest.values(), key=_pass_rate_key)


async def run_detail(db: AsyncSession, run: EvalRun) -> EvalRunDetail:
    """One run with its summary and its results, ordered by scenario then repeat."""
    scenarios = await _scenarios(db, run)
    results = await _results(db, run)
    rank = {scenario.id: index for index, scenario in enumerate(scenarios)}
    ordered = sorted(results, key=lambda r: (rank.get(r.scenario_id, len(rank)), r.repeat))
    return EvalRunDetail.model_validate(
        {
            **_base(run),
            "summary": _summary(scenarios, results),
            "results": [_to_result(result) for result in ordered],
        }
    )


@router.get("/{run_id}")
async def read_eval_run(
    agent_id: uuid.UUID, run_id: uuid.UUID, principal: CurrentUser, db: Db
) -> EvalRunDetail:
    run = await get_run(db, principal, agent_id, run_id)
    return await run_detail(db, run)


@router.post("/{run_id}/cancel")
async def cancel_eval_run(
    agent_id: uuid.UUID, run_id: uuid.UUID, principal: CurrentUser, db: Db
) -> EvalRunDetail:
    """Stop a queued or running run (evals FR-9); a finished run is left as it is."""
    run = await get_run(db, principal, agent_id, run_id)
    if run.status in ("queued", "running"):
        run.status, run.finished_at = "cancelled", datetime.now(UTC)
        await db.commit()
    return await run_detail(db, run)
