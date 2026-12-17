"""v1-launch T-3 (#175): an urgent call pings the on-call vet in Slack (FR-3, FR-8; AC-2, AC-3).

Engine text sessions with a scripted LLM drive the vet template's emergency path. The workspace
tool is a stand-in with the gallery Slack tool's name and parameters; the API tests send the real
gallery definition to a local receiver.
"""

from typing import Any

from ovas_core.engine import TextSession
from ovas_core.templates import TEMPLATES, GalleryTool
from ovas_core.testing import FakeLlm
from ovas_core.tools import WebhookTool

from .test_v1_launch_t2 import Recorder, fills, vet

CHOCOLATE = {
    "call_type": "emergency",
    "pet.name": "Max",
    "pet.species": "dog",
    "problem": "ate a block of dark chocolate",
    "caller.phone": "0400 111 222",
}


def slack_alert() -> GalleryTool:
    [alert] = [t for t in TEMPLATES["vet_clinic"].tools if t.gallery_id == "slack_post_message"]
    return alert


def stand_in(alert: GalleryTool) -> WebhookTool:
    return WebhookTool(
        name="slack_post_message",
        parameters={
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
        },
        method="POST",
        url="https://hooks.slack.com/services/{{secrets.SLACK_WEBHOOK_PATH}}",
        body='{"text": "{{message}}"}',
        wait_message=alert.wait_message,
    )


async def emergency_call(answer: dict[str, Any]) -> tuple[TextSession, Recorder, FakeLlm, list]:
    alert = slack_alert()
    calls: list[tuple[str, dict[str, Any], str]] = []

    async def call_tool(tool_id: str, arguments: dict[str, Any], node_id: str) -> dict[str, Any]:
        calls.append((tool_id, arguments, node_id))
        return answer

    llm = FakeLlm(
        replies=["Bring Max to the side door on Example Lane now."],
        choices=[1, 1],  # triage: said why they call; advice: understood
        extract=fills(CHOCOLATE),
    )
    rec = Recorder()
    session = TextSession(
        spec=vet(),
        llm=llm,
        emit=rec,
        default_model="test-model",
        tools={alert.ref.tool_id: stand_in(alert)},
        call_tool=call_tool,
    )
    await session.start()
    await session.user_message("My dog Max ate a block of dark chocolate! Call me on 0400 111 222.")
    await session.user_message("OK, we're leaving now.")
    return session, rec, llm, calls


async def test_chocolate_call_alerts_the_on_call_vet_in_slack():  # v1-launch T-3 AC-2 FR-3
    session, rec, llm, calls = await emergency_call({"ok": True, "status": 200, "body": "ok"})

    [(tool_id, arguments, node_id)] = calls
    assert tool_id == slack_alert().ref.tool_id
    message = arguments["message"]
    for detail in ("Max", "dog", "ate a block of dark chocolate", "0400 111 222"):
        assert detail in message
    visited = rec.visited()
    assert (
        visited.index("emergency_details")
        < visited.index(node_id)
        < visited.index("emergency_advice")
    )
    assert session.outcome == "emergency"


async def test_caller_hears_a_wait_message_while_the_alert_posts():  # v1-launch T-3 FR-3
    _, rec, _, _ = await emergency_call({"ok": True, "status": 200, "body": "ok"})
    wait = slack_alert().wait_message
    assert wait
    kinds = [(k, p.get("text")) for k, p in rec.events if k in ("assistant_message", "tool_call")]
    said = kinds.index(("assistant_message", wait))
    assert kinds[said + 1][0] == "tool_call"


async def test_after_the_alert_the_agent_says_what_to_do_and_that_the_vet_will_call():  # T-3 FR-3
    _, _, llm, _ = await emergency_call({"ok": True, "status": 200, "body": "ok"})
    advice = llm.stream_calls[-1]["messages"][0]["content"]
    assert "emergency entrance now" in advice
    assert "will call" in advice and "0400 111 222" in advice


async def test_without_the_slack_secret_the_call_still_ends_sensibly():  # v1-launch T-3 AC-3 FR-8
    missing = {
        "ok": False,
        "status": "error",
        "latency_ms": 0,
        "error": "Secret SLACK_WEBHOOK_PATH is not set in this workspace.",
    }
    session, rec, llm, calls = await emergency_call(missing)

    assert len(calls) == 1
    [result] = rec.of("tool_result")
    assert result["ok"] is False and "SLACK_WEBHOOK_PATH" in result["error"]
    visited = rec.visited()
    assert "emergency_advice_no_alert" in visited and "emergency_advice" not in visited
    advice = llm.stream_calls[-1]["messages"][0]["content"]
    assert "emergency entrance now" in advice and "do not promise a call back" in advice
    assert session.outcome == "emergency"
