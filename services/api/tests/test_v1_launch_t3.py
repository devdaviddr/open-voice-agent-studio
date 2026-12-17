"""v1-launch T-3 (#175): an urgent call pings the on-call vet in Slack (FR-3, FR-8, NFR-1,
NFR-4; AC-2, AC-3).

The vet template brings the gallery's Slack tool. A scripted engine session runs through the API's
internal endpoints, as the runtime does, with the tool pointed at a local test receiver.
"""

import json
import logging
from typing import Any

import httpx

from ovas_api.tools.templates import templates
from ovas_core.engine import TextSession
from ovas_core.spec import AgentSpec
from ovas_core.templates import SLACK_ALERT
from ovas_core.testing import FakeLlm
from ovas_core.tools import WebhookTool

from .test_sessions import internal_headers
from .test_tools import Recorder

WEBHOOK_PATH = "T0VET/B0ONCALL/never-show-this-path"
CHOCOLATE = {
    "call_type": "emergency",
    "pet.name": "Max",
    "pet.species": "dog",
    "problem": "ate a block of dark chocolate",
    "caller.phone": "0400 111 222",
}


async def create_vet(c: httpx.AsyncClient, name: str = "Riley") -> str:
    res = await c.post("/v1/agents", json={"name": name, "template": "vet_clinic"})
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def draft_of(c: httpx.AsyncClient, agent_id: str) -> dict:
    return (await c.get(f"/v1/agents/{agent_id}/draft")).json()["spec"]


async def slack_tools(c: httpx.AsyncClient) -> list[dict]:
    return [t for t in (await c.get("/v1/tools")).json() if t["template"] == "slack_post_message"]


def alert_node(spec: dict) -> dict:
    return next(n for n in spec["graph"]["nodes"] if n["id"] == "alert_vet")


async def test_vet_agent_brings_the_gallery_slack_tool_once(owner):  # T-3 FR-3 NFR-1 NFR-4
    first = await create_vet(owner, "Riley")
    second = await create_vet(owner, "Riley 2")

    [tool] = await slack_tools(owner)
    gallery = templates()["slack_post_message"].definition
    assert tool["definition"]["name"] == "slack_post_message"
    assert tool["definition"]["url"] == gallery.url
    assert tool["definition"]["body"] == gallery.body
    assert tool["definition"]["wait_message"] == SLACK_ALERT.wait_message
    assert tool["missing_secrets"] == ["SLACK_WEBHOOK_PATH"]
    for agent_id in (first, second):
        spec = await draft_of(owner, agent_id)
        assert alert_node(spec)["data"]["tool"] == {"kind": "workspace", "tool_id": tool["id"]}
        assert spec["tools"] == [
            {"kind": "builtin", "name": "end_session"},
            {"kind": "builtin", "name": "search_knowledge"},
        ]  # the alert runs only at its node, never at the LLM's choice
        issues = (await owner.post(f"/v1/agents/{agent_id}/validate", json=spec)).json()
        assert issues["issues"] == []


async def test_an_existing_gallery_slack_tool_is_reused_as_it_is(owner):  # T-3 FR-3
    mine = await owner.post("/v1/tools/from-template", json={"template": "slack_post_message"})
    assert mine.status_code == 201
    agent_id = await create_vet(owner)
    [tool] = await slack_tools(owner)
    assert tool["id"] == mine.json()["id"] and tool["definition"]["wait_message"] is None
    assert alert_node(await draft_of(owner, agent_id))["data"]["tool"]["tool_id"] == tool["id"]


async def chocolate_call(c: httpx.AsyncClient, agent_id: str) -> tuple[str, TextSession]:
    """A console text call, run like the runtime runs it: the engine against the API."""
    res = await c.post("/v1/sessions", json={"agent_id": agent_id})
    assert res.status_code == 201, res.text
    sid = res.json()["session_id"]
    runtime = (await c.get(f"/internal/sessions/{sid}", headers=internal_headers())).json()
    events: list[dict[str, Any]] = []

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        events.append({"type": kind, "payload": payload})

    async def call_tool(tool_id: str, arguments: dict[str, Any], node_id: str) -> dict[str, Any]:
        res = await c.post(
            f"/internal/sessions/{sid}/tools/{tool_id}/call",
            json={"arguments": arguments, "node_id": node_id, "variables": session.variables},
            headers=internal_headers(),
        )
        assert res.status_code == 200, res.text
        return res.json()

    session = TextSession(
        spec=AgentSpec.model_validate(runtime["spec"]),
        llm=FakeLlm(
            replies=["Bring Max to the side door on Example Lane now."],
            choices=[1, 1],  # triage: said why they call; advice: understood
            extract=lambda props: {k: CHOCOLATE.get(k, "") for k in props},
        ),
        emit=emit,
        default_model="test-model",
        tools={i: WebhookTool.model_validate(d) for i, d in runtime["tools"].items()},
        call_tool=call_tool,
    )
    await session.start()
    await session.user_message("My dog Max ate a block of dark chocolate! I'm on 0400 111 222.")
    await session.user_message("OK, we're leaving now.")
    stored = await c.post(
        f"/internal/sessions/{sid}/events", json=events, headers=internal_headers()
    )
    assert stored.status_code == 204, stored.text
    return sid, session


def tool_result(stored: dict) -> dict:
    [result] = [e["payload"] for e in stored["events"] if e["type"] == "tool_result"]
    return result


async def test_chocolate_alert_reaches_the_receiver_without_leaking_the_path(  # T-3 AC-2 NFR-4
    owner, server, caplog
):
    caplog.set_level(logging.DEBUG)
    created = await owner.post(
        "/v1/secrets", json={"name": "SLACK_WEBHOOK_PATH", "value": WEBHOOK_PATH}
    )
    assert created.status_code == 201
    agent_id = await create_vet(owner)
    [tool] = await slack_tools(owner)
    # The test receiver stands in for hooks.slack.com; the path still comes from the secret.
    receiver = {**tool["definition"], "url": server + "/services/{{secrets.SLACK_WEBHOOK_PATH}}"}
    assert (
        await owner.patch(f"/v1/tools/{tool['id']}", json={"definition": receiver})
    ).status_code == 200

    sid, session = await chocolate_call(owner, agent_id)

    [sent] = Recorder.seen
    assert sent["method"] == "POST" and sent["path"] == f"/services/{WEBHOOK_PATH}"
    text = json.loads(sent["body"])["text"]
    for detail in ("Max", "dog", "ate a block of dark chocolate", "0400 111 222"):
        assert detail in text
    assert session.outcome == "emergency"

    stored = (await owner.get(f"/v1/sessions/{sid}")).json()
    assert tool_result(stored)["ok"] is True
    visited = [e["payload"]["node_id"] for e in stored["events"] if e["type"] == "node_enter"]
    assert "alert_vet" in visited and "emergency_advice" in visited
    said = [e["payload"]["text"] for e in stored["events"] if e["type"] == "assistant_message"]
    assert SLACK_ALERT.wait_message in said
    secret_parts = (WEBHOOK_PATH, "never-show-this-path")
    for where in (
        json.dumps(stored),
        json.dumps(await draft_of(owner, agent_id)),
        (await owner.get("/v1/tools")).text,
        caplog.text,
    ):
        assert not any(part in where for part in secret_parts)


async def test_without_the_secret_the_error_names_it_and_the_call_ends(  # T-3 AC-3 FR-8
    owner, server
):
    agent_id = await create_vet(owner)

    sid, session = await chocolate_call(owner, agent_id)

    assert Recorder.seen == []
    stored = (await owner.get(f"/v1/sessions/{sid}")).json()
    result = tool_result(stored)
    assert result["ok"] is False and "SLACK_WEBHOOK_PATH" in result["error"]
    visited = [e["payload"]["node_id"] for e in stored["events"] if e["type"] == "node_enter"]
    assert "emergency_advice_no_alert" in visited
    assert session.outcome == "emergency"
