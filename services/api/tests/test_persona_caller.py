"""v1-launch T-7 (#179): a persona scenario drives the simulated caller (FR-7, FR-11, FR-12).

The browser sends the call so far; the API runs the persona caller (`ovas_core.evals.
next_caller_line`) with the workspace's LLM and returns the next line and whether the caller is
done. The LLM is an `httpx.MockTransport` that answers like `/chat/completions`.
"""

import json

import httpx
import pytest

from ovas_api.config import get_settings
from ovas_api.evals import caller

from .test_scenarios import create_scenario, scripted, second_workspace
from .test_sessions import new_agent

SECRET = "sk-workspace-llm-key"
BASE_URL = "http://llm.test/v1"

CHOCOLATE = {
    "name": "Chocolate panic",
    "mode": "text",
    "caller": {
        "kind": "persona",
        "goal": "Get help because your dog ate a block of dark chocolate.",
        "description": "A panicked owner.",
        "max_turns": 6,
    },
}


class FakeLlm:
    """An OpenAI-compatible /chat/completions endpoint (tests never call a real model)."""

    def __init__(self, *replies: dict, reject_schema: bool = False, down: bool = False):
        self.replies = list(replies)
        self.reject_schema, self.down = reject_schema, down
        self.requests: list[httpx.Request] = []

    def body(self, index: int = -1) -> dict:
        return json.loads(self.requests[index].content)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        body = json.loads(request.content)
        if self.reject_schema and body["response_format"]["type"] == "json_schema":
            return httpx.Response(400, json={"error": "json_schema not supported"})
        reply = self.replies.pop(0) if self.replies else {"say": "Bye.", "done": True}
        content = json.dumps(reply)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.fixture(autouse=True)
def no_real_llm(monkeypatch):
    monkeypatch.setattr(caller, "transport", httpx.MockTransport(FakeLlm(down=True)))


def use_llm(monkeypatch, llm: FakeLlm) -> FakeLlm:
    monkeypatch.setattr(caller, "transport", httpx.MockTransport(llm))
    return llm


async def workspace_llm(c: httpx.AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    body = {"base_url": BASE_URL, "default_model": "clinic-model", "api_key": SECRET}
    assert (await c.put("/v1/settings/llm", json=body)).status_code == 200


async def persona_scenario(c: httpx.AsyncClient) -> tuple[str, str]:
    agent_id = await new_agent(c, "blank")
    scenario = await create_scenario(c, agent_id, CHOCOLATE)
    return agent_id, scenario["id"]


def line_url(agent_id: str, scenario_id: str) -> str:
    return f"/v1/agents/{agent_id}/scenarios/{scenario_id}/caller-line"


SO_FAR = {
    "lines": [
        {"speaker": "agent", "text": "Willow Creek Vet Clinic, this is Riley."},
        {"speaker": "caller", "text": "Help, my dog got into the chocolate!"},
        {"speaker": "agent", "text": "I'm sorry to hear that. What's your dog's name?"},
    ]
}


async def test_persona_line_comes_from_the_workspace_llm(owner, monkeypatch):  # T-7 FR-11
    await workspace_llm(owner, monkeypatch)
    llm = use_llm(monkeypatch, FakeLlm({"say": "Her name is Bella!", "done": False}))
    agent_id, scenario_id = await persona_scenario(owner)

    res = await owner.post(line_url(agent_id, scenario_id), json=SO_FAR)

    assert res.status_code == 200, res.text
    assert res.json() == {"say": "Her name is Bella!", "done": False}
    [request] = llm.requests
    # The workspace's own endpoint, model and key, used server-side only (CLAUDE.md rule 5).
    assert str(request.url) == f"{BASE_URL}/chat/completions"
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert SECRET not in res.text
    body = llm.body()
    assert body["model"] == "clinic-model"
    system, user = body["messages"][0]["content"], body["messages"][1]["content"]
    assert "dark chocolate" in system and "A panicked owner." in system
    # The call so far, in order, as the browser sent it.
    assert (
        "agent: Willow Creek Vet Clinic, this is Riley.\n"
        "caller: Help, my dog got into the chocolate!\n"
        "agent: I'm sorry to hear that. What's your dog's name?"
    ) in user


async def test_persona_says_when_it_is_done(owner, monkeypatch):  # T-7 FR-12
    await workspace_llm(owner, monkeypatch)
    use_llm(monkeypatch, FakeLlm({"say": "Okay, we're on our way. Thank you!", "done": True}))
    agent_id, scenario_id = await persona_scenario(owner)
    res = await owner.post(line_url(agent_id, scenario_id), json=SO_FAR)
    assert res.json() == {"say": "Okay, we're on our way. Thank you!", "done": True}


async def test_first_line_needs_no_call_so_far(owner, monkeypatch):  # T-7 FR-11
    await workspace_llm(owner, monkeypatch)
    llm = use_llm(monkeypatch, FakeLlm({"say": "Hello? Is this the vet?", "done": False}))
    agent_id, scenario_id = await persona_scenario(owner)
    res = await owner.post(line_url(agent_id, scenario_id), json={"lines": []})
    assert res.json() == {"say": "Hello? Is this the vet?", "done": False}
    assert "(nothing said yet)" in llm.body()["messages"][1]["content"]


async def test_servers_without_json_schema_still_answer(owner, monkeypatch):  # T-7 FR-11
    await workspace_llm(owner, monkeypatch)
    llm = use_llm(monkeypatch, FakeLlm({"say": "Bella.", "done": False}, reject_schema=True))
    agent_id, scenario_id = await persona_scenario(owner)
    res = await owner.post(line_url(agent_id, scenario_id), json=SO_FAR)
    assert res.json() == {"say": "Bella.", "done": False}
    assert [json.loads(r.content)["response_format"]["type"] for r in llm.requests] == [
        "json_schema",
        "json_object",
    ]


async def test_unreachable_llm_says_what_to_check(owner, monkeypatch):  # T-7 FR-11
    await workspace_llm(owner, monkeypatch)
    use_llm(monkeypatch, FakeLlm(down=True))
    agent_id, scenario_id = await persona_scenario(owner)
    res = await owner.post(line_url(agent_id, scenario_id), json=SO_FAR)
    assert res.status_code == 502
    detail = res.json()["detail"]
    # natural-call AC-6: what is wrong and what to check, with no URL or key.
    assert "Settings → LLM" in detail and "awake" in detail and "could not be reached" in detail
    assert SECRET not in res.text and BASE_URL not in res.text and "llm.test" not in res.text


async def test_a_reply_without_json_is_a_bad_gateway(owner, monkeypatch):  # T-7 FR-11
    await workspace_llm(owner, monkeypatch)

    def prose(request: httpx.Request) -> httpx.Response:
        content = "I would say hello."
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(caller, "transport", httpx.MockTransport(prose))
    agent_id, scenario_id = await persona_scenario(owner)
    res = await owner.post(line_url(agent_id, scenario_id), json=SO_FAR)
    assert res.status_code == 502


async def test_scripted_scenarios_have_no_persona_to_play(owner, monkeypatch):  # T-7 FR-11
    llm = use_llm(monkeypatch, FakeLlm())
    agent_id = await new_agent(owner, "blank")
    scenario = await create_scenario(owner, agent_id, scripted("Hours", ["When are you open?"]))
    res = await owner.post(line_url(agent_id, scenario["id"]), json=SO_FAR)
    assert res.status_code == 422
    assert "persona" in res.json()["detail"]
    assert llm.requests == []


async def test_the_call_so_far_is_validated(owner, monkeypatch):  # T-7 FR-11
    llm = use_llm(monkeypatch, FakeLlm())
    agent_id, scenario_id = await persona_scenario(owner)
    url = line_url(agent_id, scenario_id)
    bad_speaker = {"lines": [{"speaker": "narrator", "text": "Meanwhile..."}]}
    assert (await owner.post(url, json=bad_speaker)).status_code == 422
    too_long = {"lines": [{"speaker": "agent", "text": "x" * 5000}]}
    assert (await owner.post(url, json=too_long)).status_code == 422
    assert llm.requests == []


async def test_caller_lines_need_a_signed_in_user(client):  # T-7 FR-11
    url = line_url("00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002")
    assert (await client.post(url, json=SO_FAR)).status_code == 401


async def test_caller_lines_are_scoped_to_a_workspace(  # T-7 FR-11, ADR-0002
    owner, make_client, signup, monkeypatch
):
    llm = use_llm(monkeypatch, FakeLlm())
    agent_id, scenario_id = await persona_scenario(owner)
    async with make_client() as other:
        await second_workspace(other, signup, "other@example.com")
        their_agent = await new_agent(other, "blank")
        assert (await other.post(line_url(agent_id, scenario_id), json=SO_FAR)).status_code == 404
        # Their own agent with my scenario id is still not found.
        res = await other.post(line_url(their_agent, scenario_id), json=SO_FAR)
        assert res.status_code == 404
    assert llm.requests == []


async def test_vet_template_brings_one_persona_per_path(owner, monkeypatch):  # T-7 FR-7
    res = await owner.post("/v1/agents", json={"name": "Riley", "template": "vet_clinic"})
    assert res.status_code == 201, res.text
    agent_id = res.json()["id"]
    scenarios = (await owner.get(f"/v1/agents/{agent_id}/scenarios")).json()
    personas = [s for s in scenarios if s["caller"]["kind"] == "persona"]
    expected = {
        (check["name"], check["equals"])
        for s in personas
        for check in s["checks"]
        if check.get("on") == "variable"
    }
    assert expected == {
        ("call_type", "emergency"),
        ("call_type", "booking"),
        ("call_type", "question"),
    }
    # Led by the panicked owner whose dog ate dark chocolate.
    [emergency] = [
        s
        for s in personas
        if {"name": "call_type", "equals": "emergency"}.items()
        <= next(c for c in s["checks"] if c.get("on") == "variable").items()
    ]
    assert "dark chocolate" in emergency["caller"]["goal"]
    assert "panic" in emergency["caller"]["description"].lower()

    # And each one drives the simulated caller.
    await workspace_llm(owner, monkeypatch)
    use_llm(monkeypatch, FakeLlm({"say": "My dog ate chocolate!", "done": False}))
    res = await owner.post(line_url(agent_id, emergency["id"]), json={"lines": []})
    assert res.json() == {"say": "My dog ate chocolate!", "done": False}
