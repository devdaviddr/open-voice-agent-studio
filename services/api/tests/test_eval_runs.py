"""Start, list, read and cancel an agent's eval runs (evals FR-6, FR-8, FR-9, NFR-4).

The runtime is replaced with the fake from test_eval_runner, so no test reaches a model, the
runtime or the network (evals NFR-2).
"""

import uuid
from typing import Any

import httpx
from sqlalchemy import select

from ovas_api import jobs
from ovas_api.db import get_sessionmaker
from ovas_api.evals import runner
from ovas_api.models import Session

from .test_eval_runner import FakeRuntime
from .test_scenarios import create_scenario, scripted, second_workspace
from .test_sessions import new_agent

DAY_CHECK = {"kind": "exact", "on": "variable", "name": "day", "equals": "tuesday"}
TURNS = ["Hi, I need a vet for my dog.", "Tuesday morning is fine."]
ZERO_UUID = "00000000-0000-0000-0000-000000000000"


def runs_url(agent_id: str, run_id: str | None = None) -> str:
    """The agent's run collection, or one run inside it."""
    base = f"/v1/agents/{agent_id}/eval-runs"
    return f"{base}/{run_id}" if run_id else base


def cancel_url(agent_id: str, run_id: str) -> str:
    """Cancel one run (evals FR-9)."""
    return f"{runs_url(agent_id, run_id)}/cancel"


def rates_url(agent_id: str) -> str:
    """The agent's latest pass rate per scenario and version (evals FR-8)."""
    return f"{runs_url(agent_id)}/pass-rates"


async def pass_rates(c: httpx.AsyncClient, agent_id: str) -> list[dict[str, Any]]:
    res = await c.get(rates_url(agent_id))
    assert res.status_code == 200, res.text
    return res.json()


async def post_run(c: httpx.AsyncClient, agent_id: str, body: dict) -> httpx.Response:
    return await c.post(runs_url(agent_id), json=body)


async def start_run(c: httpx.AsyncClient, agent_id: str, scenario_ids: list[str], **extra) -> dict:
    res = await post_run(c, agent_id, {"scenario_ids": scenario_ids, **extra})
    assert res.status_code == 201, res.text
    return res.json()


async def read_run(c: httpx.AsyncClient, agent_id: str, run_id: str) -> dict:
    res = await c.get(runs_url(agent_id, run_id))
    assert res.status_code == 200, res.text
    return res.json()


async def drain_jobs() -> int:
    """Run the queued eval_run job (evals FR-7); returns how many jobs ran."""
    return await jobs.run_pending(get_sessionmaker())


async def eval_sessions(agent_id: str) -> list[Session]:
    async with get_sessionmaker()() as db:
        return list(
            await db.scalars(
                select(Session)
                .where(Session.agent_id == agent_id, Session.channel == "eval")
                .order_by(Session.id)
            )
        )


class CancellingRuntime:
    """The fake runtime, whose first call cancels the run through the API (evals FR-9)."""

    def __init__(self, client: httpx.AsyncClient, agent_id: str, run_id: str) -> None:
        self.inner = FakeRuntime(variables={"day": "tuesday"})
        self.client = client
        self.agent_id = agent_id
        self.run_id = run_id
        self.done_once = False

    async def __call__(
        self,
        session_id: uuid.UUID,
        turns: list[str],
        persona: dict[str, Any] | None = None,
        judge: list[dict[str, Any]] | None = None,
        voice: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        reply = await self.inner(session_id, turns)
        if not self.done_once:
            self.done_once = True
            res = await self.client.post(cancel_url(self.agent_id, self.run_id))
            assert res.status_code == 200, res.text
        return reply


def entry(scenario: dict, passed: int, failed: int, errored: int, rate: float | None) -> dict:
    """One summary row, as the API returns it (evals FR-8, FR-9)."""
    return {
        "scenario_id": scenario["id"],
        "name": scenario["name"],
        "passed": passed,
        "failed": failed,
        "errored": errored,
        "pass_rate": rate,
    }


async def test_three_repeats_of_a_scripted_scenario_pass(owner, monkeypatch):
    # evals AC-3, FR-6, FR-7, FR-8
    agent_id = await new_agent(owner)
    published = (await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})).json()
    scenario = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    fake = FakeRuntime(variables={"day": "tuesday"})
    monkeypatch.setattr(runner, "call_runtime", fake)

    run = await start_run(owner, agent_id, [scenario["id"]], repeats=3)
    assert run["id"] and run["agent_id"] == agent_id
    assert run["scenario_ids"] == [scenario["id"]]
    assert run["status"] == "queued" and run["repeats"] == 3
    assert run["version_number"] is None and run["draft_revision"] is not None  # draft (FR-6)
    assert run["started_by"] == "owner@example.com"
    assert run["started_at"] is None and run["finished_at"] is None
    assert run["summary"] == [entry(scenario, 0, 0, 0, None)]

    assert await drain_jobs() == 1
    done = await read_run(owner, agent_id, run["id"])
    assert done["status"] == "done" and done["started_at"] and done["finished_at"]
    assert done["summary"] == [entry(scenario, 3, 0, 0, 1.0)]
    assert len(done["results"]) == 3
    assert [(r["repeat"], r["status"]) for r in done["results"]] == [
        (n, "passed") for n in (1, 2, 3)
    ]
    assert all(r["error"] is None and r["session_id"] for r in done["results"])
    assert all(
        r["checks"] == [{"check_index": 0, "passed": True, "reasoning": None, "judged": False}]
        for r in done["results"]
    )
    assert len(fake.calls) == 3  # one repeat at a time (FR-7)
    assert len(await eval_sessions(agent_id)) == 3

    # the same scenario against a published version records that version, not the draft
    version_run = await start_run(owner, agent_id, [scenario["id"]], target=published["number"])
    assert version_run["version_number"] == published["number"]
    assert version_run["draft_revision"] is None


async def test_a_failing_check_scores_the_scenario_zero(owner, monkeypatch):  # evals FR-8, AC-3
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Wrong day", TURNS, checks=[DAY_CHECK])
    )
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(variables={"day": "monday"}))
    run = await start_run(owner, agent_id, [scenario["id"]], repeats=2)
    assert await drain_jobs() == 1
    done = await read_run(owner, agent_id, run["id"])
    assert done["summary"] == [entry(scenario, 0, 2, 0, 0.0)]
    assert [r["repeat"] for r in done["results"]] == [1, 2]
    assert [r["status"] for r in done["results"]] == ["failed", "failed"]
    assert all(r["checks"][0]["passed"] is False for r in done["results"])


async def test_repeats_default_to_three_and_are_capped(owner):  # evals FR-6, OQ-1
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Scripted caller", ["Ask for a quote."])
    )
    persona = await create_scenario(
        owner,
        agent_id,
        {"name": "Impatient caller", "caller": {"kind": "persona", "goal": "a callback"}},
    )
    assert (await start_run(owner, agent_id, [scenario["id"]]))["repeats"] == 3
    assert (await start_run(owner, agent_id, [persona["id"]]))["repeats"] == 5
    assert (await start_run(owner, agent_id, [scenario["id"]], repeats=1))["repeats"] == 1
    for repeats in (11, 0):
        res = await post_run(
            owner, agent_id, {"scenario_ids": [scenario["id"]], "repeats": repeats}
        )
        assert res.status_code == 422
    assert (await post_run(owner, agent_id, {"scenario_ids": []})).status_code == 422
    listed = (await owner.get(runs_url(agent_id))).json()
    assert [r["repeats"] for r in listed] == [1, 5, 3]  # the rejected bodies never queued


async def test_an_unknown_scenario_or_a_missing_version_is_rejected(owner):  # evals FR-6, NFR-4
    agent_id = await new_agent(owner)
    other_agent = await new_agent(owner, "blank")
    scenario = await create_scenario(owner, agent_id, scripted("Mine", ["Hi there."]))

    res = await post_run(owner, agent_id, {"scenario_ids": [ZERO_UUID]})
    assert res.status_code == 422 and "Unknown scenario." in res.text
    # a scenario belongs to one agent, so it is unknown for another one
    res = await post_run(owner, other_agent, {"scenario_ids": [scenario["id"]]})
    assert res.status_code == 422 and "Unknown scenario." in res.text
    missing = await post_run(owner, agent_id, {"scenario_ids": [scenario["id"]], "target": 3})
    assert missing.status_code == 404 and "Version 3 not found." in missing.text
    assert (await owner.get(runs_url(agent_id))).json() == []  # nothing was queued
    assert (await owner.get(runs_url(agent_id, scenario["id"]))).status_code == 404


async def test_errored_repeats_are_excluded_from_the_pass_rate(owner, monkeypatch):
    # evals FR-9, AC-5
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(down=True))
    run = await start_run(owner, agent_id, [scenario["id"]], repeats=2)
    assert await drain_jobs() == 1
    done = await read_run(owner, agent_id, run["id"])
    assert done["status"] == "done"
    assert done["summary"] == [entry(scenario, 0, 0, 2, None)]  # no rate, rather than 0.0
    assert [r["status"] for r in done["results"]] == ["errored", "errored"]
    assert all("runtime is down" in r["error"] for r in done["results"])
    assert all(r["checks"] == [] for r in done["results"])
    assert len(await eval_sessions(agent_id)) == 2  # the repeat still ran as a stored session


async def test_a_queued_run_can_be_cancelled_before_it_starts(owner, monkeypatch):
    # evals FR-9
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    fake = FakeRuntime(variables={"day": "tuesday"})
    monkeypatch.setattr(runner, "call_runtime", fake)
    run = await start_run(owner, agent_id, [scenario["id"]], repeats=3)

    res = await owner.post(cancel_url(agent_id, run["id"]))
    assert res.status_code == 200, res.text
    cancelled = res.json()
    assert cancelled["id"] == run["id"] and cancelled["status"] == "cancelled"
    assert cancelled["started_at"] is None and cancelled["finished_at"]
    assert cancelled["results"] == []
    assert cancelled["summary"] == [entry(scenario, 0, 0, 0, None)]

    assert await drain_jobs() == 1  # the queued job runs, but stops before the first repeat
    after = await read_run(owner, agent_id, run["id"])
    assert after["status"] == "cancelled"
    assert after["finished_at"] == cancelled["finished_at"]  # the worker left it alone
    assert after["results"] == []
    assert fake.calls == [] and await eval_sessions(agent_id) == []


async def test_a_running_run_stops_after_the_repeat_in_flight(owner, monkeypatch):
    # evals FR-9
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    run = await start_run(owner, agent_id, [scenario["id"]], repeats=3)
    monkeypatch.setattr(runner, "call_runtime", CancellingRuntime(owner, agent_id, run["id"]))
    assert await drain_jobs() == 1

    detail = await read_run(owner, agent_id, run["id"])
    assert detail["status"] == "cancelled" and detail["started_at"] and detail["finished_at"]
    assert len(detail["results"]) == 1  # the repeat already running is kept (FR-7)
    assert detail["results"][0]["repeat"] == 1 and detail["results"][0]["status"] == "passed"
    assert detail["summary"] == [entry(scenario, 1, 0, 0, 1.0)]
    assert len(await eval_sessions(agent_id)) == 1


async def test_cancelling_a_finished_run_is_a_no_op(owner, monkeypatch):  # evals FR-9
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(variables={"day": "tuesday"}))
    run = await start_run(owner, agent_id, [scenario["id"]], repeats=2)
    await drain_jobs()
    done = await read_run(owner, agent_id, run["id"])

    res = await owner.post(cancel_url(agent_id, run["id"]))
    assert res.status_code == 200, res.text
    assert res.json() == done


async def test_another_workspace_cannot_cancel_a_run(owner, make_client, signup):  # evals NFR-4
    agent_id = await new_agent(owner)
    scenario = await create_scenario(owner, agent_id, scripted("Private", ["Secret line."]))
    run = await start_run(owner, agent_id, [scenario["id"]])

    other = make_client()
    workspace_id = await second_workspace(other, signup, "other@example.com")
    assert workspace_id
    assert (await other.post(cancel_url(agent_id, run["id"]))).status_code == 404
    assert (await owner.post(cancel_url(agent_id, ZERO_UUID))).status_code == 404
    assert (await owner.post(cancel_url(agent_id, run["id"]))).status_code == 200
    assert (await read_run(owner, agent_id, run["id"]))["status"] == "cancelled"
    await other.aclose()


async def test_another_workspace_cannot_see_a_run(owner, make_client, signup):  # evals NFR-4
    agent_id = await new_agent(owner)
    scenario = await create_scenario(owner, agent_id, scripted("Private", ["Secret line."]))
    run = await start_run(owner, agent_id, [scenario["id"]])

    other = make_client()
    workspace_id = await second_workspace(other, signup, "other@example.com")
    other_agent = await new_agent(other)
    assert workspace_id
    assert (await other.get(runs_url(agent_id))).status_code == 404
    assert (await other.get(runs_url(agent_id, run["id"]))).status_code == 404
    body = {"scenario_ids": [scenario["id"]]}
    assert (await other.post(runs_url(agent_id), json=body)).status_code == 404
    assert (await other.get(runs_url(other_agent))).json() == []
    assert (await owner.get(runs_url(other_agent))).status_code == 404

    listed = (await owner.get(runs_url(agent_id))).json()
    assert [r["id"] for r in listed] == [run["id"]]
    assert listed[0]["summary"] == [entry(scenario, 0, 0, 0, None)]
    await other.aclose()


async def test_the_list_is_newest_first(owner):  # evals FR-6, NFR-4
    agent_id = await new_agent(owner)
    scenario = await create_scenario(owner, agent_id, scripted("Order check", ["Ask for a quote."]))
    ids = [(await start_run(owner, agent_id, [scenario["id"]], repeats=n))["id"] for n in (1, 2, 3)]
    listed = (await owner.get(runs_url(agent_id))).json()
    assert [r["id"] for r in listed] == list(reversed(ids))
    assert [r["repeats"] for r in listed] == [3, 2, 1]
    assert listed[0]["created_at"] >= listed[-1]["created_at"]


async def test_the_list_carries_pass_rates(owner, monkeypatch):  # evals FR-8
    agent_id = await new_agent(owner)
    scenario = await create_scenario(owner, agent_id, scripted("Rates", TURNS, checks=[DAY_CHECK]))
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(variables={"day": "tuesday"}))
    await start_run(owner, agent_id, [scenario["id"]], repeats=2)
    await drain_jobs()
    [listed] = (await owner.get(runs_url(agent_id))).json()
    assert listed["summary"] == [entry(scenario, 2, 0, 0, 1.0)]


async def test_pass_rates_are_the_newest_run_per_version_and_draft(owner, monkeypatch):
    # evals FR-8, AC-3
    agent_id = await new_agent(owner)
    published = (await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})).json()
    vet = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    quote = await create_scenario(
        owner, agent_id, scripted("Asks for a quote", ["Ask for a quote."], checks=[DAY_CHECK])
    )
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(variables={"day": "tuesday"}))

    version_run = await start_run(
        owner, agent_id, [vet["id"], quote["id"]], target=published["number"], repeats=2
    )
    draft_run = await start_run(owner, agent_id, [vet["id"], quote["id"]], repeats=2)
    assert await drain_jobs() == 2

    rows = await pass_rates(owner, agent_id)
    assert [(r["version_number"], r["name"]) for r in rows] == [
        (1, "Asks for a quote"),
        (1, "Books a vet appointment"),
        (None, "Asks for a quote"),
        (None, "Books a vet appointment"),
    ]
    assert all(
        r["scenario_id"] in (vet["id"], quote["id"])
        and r["passed"] == 2
        and r["failed"] == 0
        and r["errored"] == 0
        and r["pass_rate"] == 1.0
        and r["finished_at"]
        for r in rows
    )
    assert [r["run_id"] for r in rows[:2]] == [version_run["id"]] * 2
    assert [r["run_id"] for r in rows[2:]] == [draft_run["id"]] * 2

    # a newer run on version 1 replaces that version's rate, and leaves the draft's alone
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(variables={"day": "monday"}))
    failing = await start_run(owner, agent_id, [vet["id"]], target=published["number"], repeats=2)
    assert await drain_jobs() == 1

    rows = await pass_rates(owner, agent_id)
    assert [(r["version_number"], r["name"]) for r in rows] == [
        (1, "Asks for a quote"),
        (1, "Books a vet appointment"),
        (None, "Asks for a quote"),
        (None, "Books a vet appointment"),
    ]
    replaced = rows[1]
    assert replaced["run_id"] == failing["id"] and replaced["pass_rate"] == 0.0
    assert (replaced["passed"], replaced["failed"], replaced["errored"]) == (0, 2, 0)
    draft = next(
        r for r in rows if r["version_number"] is None and r["name"] == "Books a vet appointment"
    )
    assert draft["run_id"] == draft_run["id"] and draft["pass_rate"] == 1.0


async def test_a_run_where_every_repeat_errored_has_no_pass_rate(owner, monkeypatch):
    # evals FR-8, AC-3
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(down=True))
    run = await start_run(owner, agent_id, [scenario["id"]], repeats=2)
    assert await drain_jobs() == 1
    done = await read_run(owner, agent_id, run["id"])
    assert done["status"] == "done" and done["summary"] == [entry(scenario, 0, 0, 2, None)]
    assert await pass_rates(owner, agent_id) == []  # errored repeats carry no rate (FR-9)


async def test_a_queued_run_has_no_pass_rate_yet(owner):  # evals FR-8, AC-3
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    run = await start_run(owner, agent_id, [scenario["id"]], repeats=2)
    assert run["status"] == "queued"
    assert await pass_rates(owner, agent_id) == []


async def test_another_workspace_cannot_see_pass_rates(owner, make_client, signup, monkeypatch):
    # evals FR-8, NFR-4
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner, agent_id, scripted("Books a vet appointment", TURNS, checks=[DAY_CHECK])
    )
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(variables={"day": "tuesday"}))
    await start_run(owner, agent_id, [scenario["id"]], repeats=2)
    await drain_jobs()
    assert len(await pass_rates(owner, agent_id)) == 1

    other = make_client()
    workspace_id = await second_workspace(other, signup, "other@example.com")
    assert workspace_id
    assert (await other.get(rates_url(agent_id))).status_code == 404
    assert await pass_rates(other, await new_agent(other)) == []
    await other.aclose()


async def test_run_detail_shows_what_a_voice_repeat_heard(owner, monkeypatch):  # evals FR-12
    agent_id = await new_agent(owner)
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    body = {
        "name": "Phone call",
        "mode": "voice",
        "caller": {"kind": "scripted", "turns": ["Hello there"]},
        "checks": [DAY_CHECK],
        "audio_presets": ["clean"],
    }
    scenario = await create_scenario(owner, agent_id, body)
    heard = [{"line": "Hello there", "heard": "hello there", "latency_ms": 700}]
    monkeypatch.setattr(runner, "call_runtime", FakeRuntime(heard=heard))
    run = await start_run(owner, agent_id, [scenario["id"]], repeats=1, target=1)
    await jobs.run_pending(get_sessionmaker())
    detail = (await owner.get(f"/v1/agents/{agent_id}/eval-runs/{run['id']}")).json()
    [result] = detail["results"]
    assert result["preset"] == "clean" and result["heard"] == heard
