"""The eval worker: scripted text repeats through the runtime, scored from the stored record.

The runtime is replaced with a fake that writes the session's events, outcome and variables
straight into the database, so no test reaches a model or the network (evals NFR-2).
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select

from ovas_api import jobs
from ovas_api.db import get_sessionmaker
from ovas_api.evals import runner
from ovas_api.models import Agent, EvalResult, EvalRun, Memory, Scenario, Session, SessionEvent

from .test_sessions import new_agent

TURNS = ["Hi, I need a vet for my dog.", "Tuesday morning is fine."]
DAY_CHECK = {"kind": "exact", "on": "variable", "name": "day", "equals": "tuesday"}


class FakeRuntime:
    """Stands in for the runtime's /v1/eval/sessions/{id}/run, counting concurrent calls."""

    def __init__(
        self,
        variables: dict[str, Any] | None = None,
        down: bool = False,
        judged_passed: bool | None = False,
        heard: list[dict[str, Any]] | None = None,
    ) -> None:
        self.heard = heard
        self.voices: list[dict[str, Any] | None] = []
        self.variables = variables or {"day": "tuesday"}
        self.down = down
        self.judged_passed = judged_passed
        self.personas: list[dict[str, Any] | None] = []
        self.judges: list[list[dict[str, Any]]] = []
        self.calls: list[uuid.UUID] = []
        self.running = 0
        self.max_running = 0

    async def __call__(
        self,
        session_id: uuid.UUID,
        turns: list[str],
        persona: dict[str, Any] | None = None,
        judge: list[dict[str, Any]] | None = None,
        voice: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.voices.append(voice) if voice else None
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        self.personas.append(persona)
        self.judges.append(judge or [])
        try:
            await asyncio.sleep(0)  # yield, so overlapping repeats would show up in max_running
            if self.down:
                raise httpx.ConnectError("runtime is down")
            async with get_sessionmaker()() as db:
                session = await db.get(Session, session_id)
                assert session is not None
                for seq, event in enumerate(
                    [
                        {"type": "node_enter", "payload": {"node_id": "extract"}},
                        {"type": "assistant_message", "payload": {"text": "Booked for Tuesday."}},
                    ],
                    start=1,
                ):
                    db.add(
                        SessionEvent(
                            workspace_id=session.workspace_id,
                            session_id=session.id,
                            seq=seq,
                            type=event["type"],
                            payload=event["payload"],
                        )
                    )
                session.outcome = "booked"
                session.variables = dict(self.variables)
                session.ended_at = datetime.now(UTC)
                await db.commit()
            self.calls.append(session_id)
            judged = [
                {
                    "check_index": item["check_index"],
                    "passed": self.judged_passed,
                    "reasoning": "The agent never said sorry.",
                }
                for item in judge or []
            ]
            return {"outcome": "booked", "error": None, "judged": judged, "heard": self.heard}
        finally:
            self.running -= 1


def scripted(
    name: str,
    checks: list[dict[str, Any]],
    mode: str = "text",
    caller: dict[str, Any] | None = None,
) -> Scenario:
    """A scenario row, written straight to the database rather than through the route."""
    return Scenario(
        name=name,
        mode=mode,
        caller=caller or {"kind": "scripted", "turns": TURNS},
        checks=checks,
        audio_presets=[],
    )


async def start_run(
    agent_id: str, scenarios: list[Scenario], version: int | None, repeats: int
) -> uuid.UUID:
    """Insert the scenarios, an EvalRun (queued) and the eval_run job, then return the run id."""
    async with get_sessionmaker()() as db:
        agent = await db.get(Agent, uuid.UUID(agent_id))
        assert agent is not None
        for scenario in scenarios:
            scenario.workspace_id, scenario.agent_id = agent.workspace_id, agent.id
            db.add(scenario)
        await db.flush()
        run = EvalRun(
            workspace_id=agent.workspace_id,
            agent_id=agent.id,
            version_number=version,
            draft_revision=None,
            scenario_ids=[str(s.id) for s in scenarios],
            repeats=repeats,
            status="queued",
            started_by="owner@example.com",
        )
        db.add(run)
        await db.flush()
        jobs.enqueue(db, agent.workspace_id, "eval_run", {"eval_run_id": str(run.id)})
        await db.commit()
        return run.id


async def load_run(run_id: uuid.UUID) -> tuple[EvalRun, list[EvalResult], list[Session]]:
    async with get_sessionmaker()() as db:
        run = await db.get(EvalRun, run_id)
        assert run is not None
        results = list(
            await db.scalars(
                select(EvalResult)
                .where(
                    EvalResult.eval_run_id == run_id, EvalResult.workspace_id == run.workspace_id
                )
                .order_by(EvalResult.scenario_id, EvalResult.repeat)
            )
        )
        sessions = list(
            await db.scalars(select(Session).where(Session.channel == "eval").order_by(Session.id))
        )
    return run, results, sessions


async def test_eval_run_scores_three_repeats_of_a_scripted_scenario(
    owner, monkeypatch
):  # evals AC-3
    agent_id = await new_agent(owner)
    published = (await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})).json()
    fake = FakeRuntime()
    monkeypatch.setattr(runner, "call_runtime", fake)
    run_id = await start_run(
        agent_id,
        [
            scripted(
                "Books a vet appointment",
                [{"kind": "exact", "on": "outcome", "equals": "booked"}, DAY_CHECK],
            )
        ],
        version=published["number"],
        repeats=3,
    )
    assert await jobs.run_pending(get_sessionmaker()) == 1

    run, results, sessions = await load_run(run_id)
    assert run.status == "done" and run.started_at and run.finished_at
    assert [(r.repeat, r.status) for r in results] == [(1, "passed"), (2, "passed"), (3, "passed")]
    assert results[0].checks == [
        {"check_index": 0, "passed": True, "reasoning": None, "judged": False},
        {"check_index": 1, "passed": True, "reasoning": None, "judged": False},
    ]
    assert [r.preset for r in results] == [None, None, None]
    assert len(sessions) == 3 and all(s.version_number == 1 for s in sessions)
    assert all(s.mode == "text" and s.agent_id == uuid.UUID(agent_id) for s in sessions)
    assert {r.session_id for r in results} == {s.id for s in sessions}
    assert len(fake.calls) == 3  # pass rate 3/3
    version_spec = (await owner.get(f"/v1/agents/{agent_id}/versions/1")).json()["spec"]
    assert all(s.spec == version_spec and s.draft_revision is None for s in sessions)
    assert fake.max_running == 1


async def test_a_failing_check_marks_every_repeat_failed(owner, monkeypatch):  # evals FR-8
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(variables={"day": "monday"}))
    run_id = await start_run(
        agent_id,
        [scripted("Wrong day", [DAY_CHECK])],
        version=1,
        repeats=3,
    )
    await jobs.run_pending(get_sessionmaker())
    run, results, _ = await load_run(run_id)
    assert run.status == "done"
    assert [r.status for r in results] == ["failed", "failed", "failed"]
    assert all(r.checks[0]["passed"] is False for r in results)


async def test_eval_repeats_isolate_memory_and_run_one_at_a_time(owner, monkeypatch):  # evals AC-6
    agent_id = await new_agent(owner)
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    draft["spec"]["memory"] = {"enabled": True}
    assert (await owner.put(f"/v1/agents/{agent_id}/draft", json=draft)).status_code == 200
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    fake = FakeRuntime()
    monkeypatch.setattr(runner, "call_runtime", fake)
    run_id = await start_run(
        agent_id,
        [scripted("Memory on", [{"kind": "exact", "on": "outcome", "equals": "booked"}])],
        version=1,
        repeats=3,
    )
    await jobs.run_pending(get_sessionmaker())
    run, results, sessions = await load_run(run_id)
    assert run.status == "done" and len(results) == 3 and fake.max_running == 1
    async with get_sessionmaker()() as db:
        memories = list(await db.scalars(select(Memory)))
        memory_jobs = list(
            await db.scalars(
                select(jobs.Job).where(
                    jobs.Job.kind == "extract_memory", jobs.Job.status != "failed"
                )
            )
        )
    assert memories == [] and memory_jobs == []
    assert all(s.end_user_id is None and s.channel == "eval" for s in sessions)


async def test_a_down_runtime_errors_repeats_without_failing_them(owner, monkeypatch):  # evals AC-5
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(down=True))
    run_id = await start_run(
        agent_id, [scripted("Runtime down", [DAY_CHECK])], version=1, repeats=3
    )
    await jobs.run_pending(get_sessionmaker())
    run, results, _ = await load_run(run_id)
    assert run.status == "done"
    assert [r.status for r in results] == ["errored", "errored", "errored"]
    assert all(r.error and "runtime is down" in r.error for r in results)
    assert all(r.checks == [] for r in results)
    scored = [r for r in results if r.status in ("passed", "failed")]
    assert scored == []  # errored repeats are excluded from the pass rate (FR-9)


async def test_a_voice_scenario_plays_through_the_runtime_and_stores_what_was_heard(
    owner, monkeypatch
):  # evals FR-10, FR-12
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    fake = FakeRuntime(heard=[{"line": "Hi", "heard": "Hi there", "latency_ms": 640}])
    monkeypatch.setattr(runner, "call_runtime", fake)
    scenario = scripted("Phone call", [DAY_CHECK], mode="voice")
    scenario.audio_presets = ["clean"]
    scenario.caller_voice_id = "am_adam"
    run_id = await start_run(agent_id, [scenario], version=1, repeats=2)
    await jobs.run_pending(get_sessionmaker())
    run, results, sessions = await load_run(run_id)
    assert run.status == "done" and [r.status for r in results] == ["passed", "passed"]
    assert all(r.preset == "clean" for r in results)
    assert results[0].heard == [{"line": "Hi", "heard": "Hi there", "latency_ms": 640}]
    assert fake.voices == [
        {"preset": "clean", "caller_voice": "am_adam"},
        {"preset": "clean", "caller_voice": "am_adam"},
    ]
    assert all(s.mode == "voice" and s.channel == "eval" for s in sessions)


async def test_each_preset_runs_as_its_own_set_of_repeats(owner, monkeypatch):  # evals FR-11
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    fake = FakeRuntime()
    monkeypatch.setattr(runner, "call_runtime", fake)
    scenario = scripted("Three kinds of call", [DAY_CHECK], mode="voice")
    scenario.audio_presets = ["clean", "phone_band", "hesitant"]
    run_id = await start_run(agent_id, [scenario], version=1, repeats=2)
    await jobs.run_pending(get_sessionmaker())
    _, results, _ = await load_run(run_id)
    assert [r.status for r in results].count("passed") == 6  # 3 presets x 2 repeats
    assert sorted({r.preset for r in results}) == ["clean", "hesitant", "phone_band"]
    assert [v["preset"] for v in fake.voices].count("phone_band") == 2


async def test_a_preset_the_runner_does_not_know_is_errored_without_running(owner, monkeypatch):
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    fake = FakeRuntime()
    monkeypatch.setattr(runner, "call_runtime", fake)
    scenario = scripted("Odd call", [DAY_CHECK], mode="voice")
    scenario.audio_presets = ["underwater"]
    run_id = await start_run(agent_id, [scenario], version=1, repeats=1)
    await jobs.run_pending(get_sessionmaker())
    _, results, sessions = await load_run(run_id)
    assert results[0].status == "errored"
    assert results[0].error == "The underwater audio preset is not supported yet."
    assert fake.calls == [] and sessions == []


async def test_a_persona_in_a_voice_scenario_is_refused(owner, monkeypatch):  # evals FR-10
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    fake = FakeRuntime()
    monkeypatch.setattr(runner, "call_runtime", fake)
    scenario = scripted(
        "Voice persona",
        [DAY_CHECK],
        mode="voice",
        caller={"kind": "persona", "goal": "a callback", "max_turns": 4},
    )
    scenario.audio_presets = ["clean"]
    run_id = await start_run(agent_id, [scenario], version=1, repeats=1)
    await jobs.run_pending(get_sessionmaker())
    _, results, _ = await load_run(run_id)
    assert results[0].status == "errored" and results[0].error == runner.PERSONA_VOICE
    assert fake.calls == []


async def test_persona_scenario_hands_the_persona_to_the_runtime(owner, monkeypatch):
    # evals FR-2, AC-3
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    fake = FakeRuntime()
    monkeypatch.setattr(runner, "call_runtime", fake)
    persona = {"kind": "persona", "goal": "a callback", "description": "rushed", "max_turns": 4}
    run_id = await start_run(
        agent_id, [scripted("Impatient", [DAY_CHECK], caller=persona)], version=1, repeats=2
    )
    await jobs.run_pending(get_sessionmaker())
    run, results, sessions = await load_run(run_id)
    assert [r.status for r in results] == ["passed", "passed"]
    assert fake.personas == [persona, persona] and len(sessions) == 2


async def test_a_failing_judged_check_leaves_the_repeat_passed(owner, monkeypatch):
    # evals FR-5, AC-4
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    fake = FakeRuntime(judged_passed=False)
    monkeypatch.setattr(runner, "call_runtime", fake)
    judged = {"kind": "judged", "text": "The agent apologised"}
    run_id = await start_run(
        agent_id, [scripted("Polite", [DAY_CHECK, judged])], version=1, repeats=1
    )
    await jobs.run_pending(get_sessionmaker())
    _, results, _ = await load_run(run_id)
    assert results[0].status == "passed"  # the exact check passed; the judge is advisory
    assert fake.judges == [[{"check_index": 1, "text": "The agent apologised"}]]
    exact, verdict = results[0].checks
    assert exact["passed"] is True and exact["judged"] is False
    assert verdict["passed"] is False and verdict["judged"] is True
    assert verdict["reasoning"] == "The agent never said sorry."


async def test_a_failing_exact_check_still_fails_next_to_a_passing_judge(owner, monkeypatch):
    # evals FR-8, AC-4
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(judged_passed=True))
    judged = {"kind": "judged", "text": "Friendly"}
    wrong = {"kind": "exact", "on": "variable", "name": "day", "equals": "friday"}
    run_id = await start_run(agent_id, [scripted("Mixed", [wrong, judged])], version=1, repeats=1)
    await jobs.run_pending(get_sessionmaker())
    _, results, _ = await load_run(run_id)
    assert results[0].status == "failed"
