"""Create, read, edit, duplicate and delete an agent's eval scenarios, and turn a finished
test-console session into one (evals FR-1, FR-2, FR-3, NFR-4)."""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ovas_api.auth import CurrentUser, Db
from ovas_api.evals.scenarios import ScenarioIn, new_scenario
from ovas_api.models import Scenario, Session, SessionEvent
from ovas_api.routes.agents import get_agent

router = APIRouter(prefix="/v1/agents/{agent_id}/scenarios", tags=["scenarios"])


class ScenarioOut(ScenarioIn):
    id: uuid.UUID
    agent_id: uuid.UUID
    created_at: datetime


class FromSession(BaseModel):
    """Save a finished test-console session as a scripted scenario (evals FR-3, AC-2)."""

    session_id: uuid.UUID
    name: str | None = Field(default=None, max_length=120)


def to_out(scenario: Scenario) -> ScenarioOut:
    return ScenarioOut.model_validate(
        {
            "id": scenario.id,
            "agent_id": scenario.agent_id,
            "name": scenario.name,
            "mode": scenario.mode,
            "caller": scenario.caller,
            "checks": scenario.checks,
            "audio_presets": list(scenario.audio_presets),
            "caller_voice_id": scenario.caller_voice_id,
            "created_at": scenario.created_at,
        }
    )


async def get_scenario(
    db: Db, principal: CurrentUser, agent_id: uuid.UUID, scenario_id: uuid.UUID
) -> Scenario:
    await get_agent(db, principal, agent_id)  # 404 for an agent in another workspace
    scenario = await db.scalar(
        select(Scenario).where(
            Scenario.id == scenario_id,
            Scenario.agent_id == agent_id,
            Scenario.workspace_id == principal.workspace_id,
        )
    )
    if scenario is None:
        raise HTTPException(404, "Scenario not found.")
    return scenario


@router.get("")
async def list_scenarios(agent_id: uuid.UUID, principal: CurrentUser, db: Db) -> list[ScenarioOut]:
    await get_agent(db, principal, agent_id)
    rows = await db.scalars(
        select(Scenario)
        .where(Scenario.workspace_id == principal.workspace_id, Scenario.agent_id == agent_id)
        .order_by(Scenario.created_at, Scenario.name)
    )
    return [to_out(s) for s in rows]


@router.post("", status_code=201)
async def create_scenario(
    agent_id: uuid.UUID, body: ScenarioIn, principal: CurrentUser, db: Db
) -> ScenarioOut:
    await get_agent(db, principal, agent_id)
    scenario = new_scenario(principal.workspace_id, agent_id, body)
    db.add(scenario)
    await db.commit()
    await db.refresh(scenario)
    return to_out(scenario)


@router.post("/from-session", status_code=201)
async def scenario_from_session(
    agent_id: uuid.UUID, body: FromSession, principal: CurrentUser, db: Db
) -> ScenarioOut:
    """Replay a finished console session as a scripted scenario (evals FR-3, AC-2)."""
    await get_agent(db, principal, agent_id)  # 404 for an agent in another workspace
    session = await db.scalar(
        select(Session).where(
            Session.id == body.session_id,
            Session.agent_id == agent_id,
            Session.workspace_id == principal.workspace_id,
        )
    )
    if session is None:
        raise HTTPException(404, "Session not found.")
    if session.ended_at is None:
        raise HTTPException(422, "End the session first.")

    events = await db.scalars(
        select(SessionEvent).where(SessionEvent.session_id == session.id).order_by(SessionEvent.seq)
    )
    turns = [
        text
        for event in events
        if event.type == "user_message" and (text := str(event.payload.get("text", "")).strip())
    ]
    if not turns:
        raise HTTPException(422, "The session has no caller lines.")

    checks: list[dict[str, Any]] = []
    if session.outcome is not None:
        checks.append({"kind": "exact", "on": "outcome", "equals": session.outcome})
    for name, value in session.variables.items():
        # tool.* variables are bookkeeping, not something an eval should assert.
        if name.startswith("tool.") or value is None:
            continue
        checks.append({"kind": "exact", "on": "variable", "name": name, "equals": value})

    scenario = Scenario(
        workspace_id=principal.workspace_id,
        agent_id=agent_id,
        name=body.name or f"Session of {session.created_at:%Y-%m-%d %H:%M}"[:120],
        mode="text",
        caller={"kind": "scripted", "turns": turns},
        checks=checks,
        audio_presets=[],
        caller_voice_id=None,
    )
    db.add(scenario)
    await db.commit()
    await db.refresh(scenario)
    return to_out(scenario)


@router.get("/{scenario_id}")
async def read_scenario(
    agent_id: uuid.UUID, scenario_id: uuid.UUID, principal: CurrentUser, db: Db
) -> ScenarioOut:
    return to_out(await get_scenario(db, principal, agent_id, scenario_id))


@router.put("/{scenario_id}")
async def replace_scenario(
    agent_id: uuid.UUID,
    scenario_id: uuid.UUID,
    body: ScenarioIn,
    principal: CurrentUser,
    db: Db,
) -> ScenarioOut:
    scenario = await get_scenario(db, principal, agent_id, scenario_id)
    scenario.name = body.name
    scenario.mode = body.mode
    scenario.caller = body.caller.model_dump(mode="json")
    scenario.checks = [check.model_dump(mode="json", exclude_none=True) for check in body.checks]
    scenario.audio_presets = list(body.audio_presets)
    scenario.caller_voice_id = body.caller_voice_id
    await db.commit()
    await db.refresh(scenario)
    return to_out(scenario)


@router.post("/{scenario_id}/duplicate", status_code=201)
async def duplicate_scenario(
    agent_id: uuid.UUID, scenario_id: uuid.UUID, principal: CurrentUser, db: Db
) -> ScenarioOut:
    source = await get_scenario(db, principal, agent_id, scenario_id)
    copy = Scenario(
        workspace_id=principal.workspace_id,
        agent_id=agent_id,
        name=f"{source.name} (copy)"[:120],
        mode=source.mode,
        caller=source.caller,
        checks=source.checks,
        audio_presets=source.audio_presets,
        caller_voice_id=source.caller_voice_id,
    )
    db.add(copy)
    await db.commit()
    await db.refresh(copy)
    return to_out(copy)


@router.delete("/{scenario_id}", status_code=204)
async def delete_scenario(
    agent_id: uuid.UUID, scenario_id: uuid.UUID, principal: CurrentUser, db: Db
) -> None:
    await db.delete(await get_scenario(db, principal, agent_id, scenario_id))
    await db.commit()
