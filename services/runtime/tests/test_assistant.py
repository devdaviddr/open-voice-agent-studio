"""Builder assistant turn loop (spec/builder-assistant FR-2–FR-7)."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ovas_core.spec import blank_spec
from ovas_core.templates import receptionist
from ovas_core.tokens import sign_session
from ovas_runtime import main
from ovas_runtime.assistant import MAX_REPAIRS, run_turn, system_prompt
from ovas_runtime.config import get_settings

COLLECT_EMAIL = [
    {"op": "upsert_variable", "variable": {"name": "caller.email", "type": "email"}},
    {
        "op": "update_node",
        "id": "collect",
        "data": {
            "outputs": [
                "caller.name",
                "caller.phone",
                "caller.email",
                "preferred_date",
                "appointment_type",
            ]
        },
    },
]
GHOST = [{"op": "connect", "edge": {"source": "triage", "target": "ghost"}}]


class Scripted:
    """An LLM whose structured replies are scripted; records every request."""

    def __init__(self, *replies: dict[str, Any]) -> None:
        self.replies = list(replies)
        self.requests: list[list[dict[str, Any]]] = []

    async def json(self, messages, *, model, schema):
        self.requests.append(json.loads(json.dumps(messages)))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def ctx(spec=None, state="editing", **extra) -> dict[str, Any]:
    spec = spec or receptionist()
    return {
        "thread_id": "t1",
        "agent_id": "a1",
        "agent_name": "Ava",
        "state": state,
        "messages": [],
        "draft": spec.model_dump(mode="json"),
        "revision": 7,
        "documents": [{"id": "d1", "name": "handbook.md", "status": "ready"}],
        "tools": [
            {"id": "t1", "name": "find_slots", "description": "Find slots", "parameters": {}}
        ],
        "knowledge_ids": ["d1"],
        "tool_ids": ["t1"],
        "llm": {"base_url": "x", "model": "m", "api_key": None, "reasoning_effort": None},
        **extra,
    }


async def test_an_edit_becomes_a_proposal():  # builder-assistant AC-6 (loop)
    llm = Scripted({"message": "I'll also collect their email.", "ops": COLLECT_EMAIL})
    result = await run_turn(llm, ctx(), "Also ask for their email")
    assert result.attempts == 1 and result.proposal is not None
    p = result.proposal
    assert p["base_revision"] == 7 and p["issues"] == []
    assert p["summary"] == [
        "Added variable caller.email",
        "Changed Extract 'Collect details' (outputs)",
    ]
    collect = next(n for n in p["spec"]["graph"]["nodes"] if n["id"] == "collect")
    assert "caller.email" in collect["data"]["outputs"]
    system = llm.requests[0][0]["content"]
    assert '"id": "collect"' in system and "handbook.md" in system and "find_slots" in system
    assert llm.requests[0][-1] == {"role": "user", "content": "Also ask for their email"}


async def test_broken_operations_are_repaired():  # builder-assistant AC-4
    llm = Scripted({"message": "Done.", "ops": GHOST}, {"message": "Fixed.", "ops": COLLECT_EMAIL})
    result = await run_turn(llm, ctx(), "Also ask for their email")
    assert result.attempts == 2
    repair = llm.requests[1][-1]["content"]
    assert "there is no node 'ghost'" in repair and "full corrected list" in repair
    assert (
        result.proposal
        and result.proposal["issues"] == []
        and "Some problems" not in result.message
    )


async def test_unrepairable_changes_are_shown_with_their_problems():  # builder-assistant AC-4
    unreachable = [
        {
            "op": "add_node",
            "node": {
                "id": "ast-x",
                "type": "agent_step",
                "position": {"x": 0, "y": 0},
                "data": {"label": "Lonely", "prompt": ""},
            },
        }
    ]
    llm = Scripted({"message": "Added.", "ops": unreachable})
    result = await run_turn(llm, ctx(), "Add a step")
    assert result.attempts == 1 + MAX_REPAIRS
    assert result.proposal and {i["code"] for i in result.proposal["issues"]} >= {"unreachable"}
    assert "Some problems remain" in result.message


async def test_invalid_operation_shapes_are_repaired():
    llm = Scripted(
        {"message": "x", "ops": [{"op": "teleport"}]}, {"message": "ok", "ops": COLLECT_EMAIL}
    )
    result = await run_turn(llm, ctx(), "email too")
    assert result.attempts == 2 and result.proposal is not None
    assert "teleport" in llm.requests[1][-1]["content"]


async def test_problems_already_in_the_draft_do_not_trigger_repairs():
    spec = receptionist()
    spec.graph.edges = [e for e in spec.graph.edges if e.source != "route"]  # router without exits
    llm = Scripted({"message": "Done.", "ops": COLLECT_EMAIL})
    result = await run_turn(llm, ctx(spec), "email too")
    assert result.attempts == 1 and result.proposal and result.proposal["issues"] == []


async def test_interview_proposes_nothing_before_a_plan():  # builder-assistant AC-2 (loop)
    early = Scripted(
        {"message": "Who calls?", "quick_replies": ["Patients", "You decide"], "ops": COLLECT_EMAIL}
    )
    result = await run_turn(early, ctx(blank_spec(), state="interviewing"), "A clinic receptionist")
    assert result.proposal is None and result.quick_replies == ["Patients", "You decide"]
    assert "interview the user" in early.requests[0][0]["content"]
    plan = {"steps": ["Greet", "Book"], "variables": ["caller.name"], "uses": []}
    planned = await run_turn(
        Scripted({"message": "Here's the plan.", "plan": plan}),
        ctx(blank_spec(), state="interviewing"),
        "You decide",
    )
    assert planned.plan == plan and planned.state == "planned" and planned.proposal is None
    build = [
        {
            "op": "add_node",
            "node": {
                "id": "ast-book",
                "type": "agent_step",
                "position": {"x": 0, "y": 0},
                "data": {"label": "Book", "prompt": "Book a visit."},
            },
        },
        {
            "op": "connect",
            "edge": {
                "source": "main",
                "target": "ast-book",
                "condition": {"kind": "llm", "text": "wants to book"},
            },
        },
        {"op": "connect", "edge": {"source": "ast-book", "target": "end"}},
    ]
    built = await run_turn(
        Scripted({"message": "Building.", "ops": build}),
        ctx(blank_spec(), state="planned"),
        "Yes, build it",
    )
    assert built.proposal and built.proposal["issues"] == [] and built.state == "editing"


def test_the_prompt_carries_no_secrets_or_transcripts():  # builder-assistant AC-10 (runtime side)
    c = ctx(messages=[{"role": "user", "text": "hi"}])
    text = system_prompt(c)
    assert (
        "secrets." not in text
        and "headers" not in text
        and "url" not in text.lower().split("tools you may attach")[1]
    )


# --- the WebSocket ----------------------------------------------------------------------------


class FakeApi:
    stored_messages: list = []
    stored_proposals: list = []

    async def assistant_context(self, thread_id):
        return ctx()

    async def assistant_messages(self, thread_id, messages, state=None):
        FakeApi.stored_messages.append((messages, state))

    async def assistant_proposal(self, thread_id, proposal):
        FakeApi.stored_proposals.append(proposal)
        return "p1"

    async def aclose(self):
        pass


def test_stream_turns_a_message_into_a_stored_proposal(monkeypatch):
    FakeApi.stored_messages, FakeApi.stored_proposals = [], []
    monkeypatch.setattr(main, "ApiClient", FakeApi)
    monkeypatch.setattr(
        main, "make_llm", lambda _: Scripted({"message": "Added email.", "ops": COLLECT_EMAIL})
    )
    token = sign_session("assistant:t1", get_settings().internal_key)
    with TestClient(main.app).websocket_connect(f"/v1/assistant/t1/stream?token={token}") as ws:
        ws.send_json({"type": "user_message", "text": "Also ask for their email"})
        assert ws.receive_json() == {"type": "thinking"}
        msg = ws.receive_json()
        assert (
            msg["type"] == "message"
            and msg["proposal_id"] == "p1"
            and msg["text"] == "Added email."
        )
        proposal = ws.receive_json()
        assert proposal["type"] == "proposal" and proposal["id"] == "p1"
    assert FakeApi.stored_proposals[0]["base_revision"] == 7
    ((stored, state),) = FakeApi.stored_messages
    assert [m["role"] for m in stored] == ["user", "assistant"]
    assert state is None  # an edit keeps the thread in editing


def test_stream_rejects_session_tokens():
    session_token = sign_session("t1", get_settings().internal_key)  # a conversation token
    with (
        pytest.raises(WebSocketDisconnect),
        TestClient(main.app).websocket_connect(
            f"/v1/assistant/t1/stream?token={session_token}"
        ) as ws,
    ):
        ws.receive_json()


def test_steps_are_written_as_links_and_explain_proposes_nothing():  # builder-assistant AC-8
    text = system_prompt(ctx())
    assert "[[triage]]" in text and "propose no changes" in text


async def test_you_decide_is_spelled_out_and_the_interview_is_bounded():  # builder-assistant FR-2
    from ovas_runtime.assistant import MAX_QUESTIONS

    llm = Scripted({"message": "Who calls?", "quick_replies": ["You decide"]})
    asked = [{"role": "assistant", "text": f"Question {i}"} for i in range(3)]
    await run_turn(llm, ctx(blank_spec(), state="interviewing", messages=asked), "You decide")
    system, said = llm.requests[0][0]["content"], llm.requests[0][-1]["content"]
    assert "Choose a sensible answer" in said
    assert (
        "asked 3 of at most 8" in system and "Never ask a question you have already asked" in system
    )

    at_limit = [{"role": "assistant", "text": f"Q{i}"} for i in range(MAX_QUESTIONS)]
    llm2 = Scripted({"message": "Here is the plan.", "plan": {"steps": ["Greet"]}})
    await run_turn(llm2, ctx(blank_spec(), state="interviewing", messages=at_limit), "You decide")
    assert "the limit. Reply now with the" in llm2.requests[0][0]["content"]

    editing = Scripted({"message": "ok"})
    await run_turn(editing, ctx(), "You decide")  # only rewritten during an interview
    assert editing.requests[0][-1]["content"] == "You decide"


async def test_common_slips_are_normalised_and_fields_are_documented():
    ops = [
        {
            "op": "upsert_variable",
            "variable": {"name": "pizza.size", "type": "enum", "values": ["s", "m"]},
        }
    ]
    result = await run_turn(Scripted({"message": "ok", "ops": ops}), ctx(), "add a size")
    assert result.attempts == 1 and result.proposal
    size = next(v for v in result.proposal["spec"]["variables"] if v["name"] == "pizza.size")
    assert size["enum"] == ["s", "m"]
    text = system_prompt(ctx())
    assert "agent_step: label, prompt" in text and '"enum" (the list of allowed values)' in text


async def test_the_plan_is_required_at_the_question_limit():
    from ovas_runtime.assistant import MAX_QUESTIONS

    seen = []

    class Recording(Scripted):
        async def json(self, messages, *, model, schema):
            seen.append(schema["required"])
            return await super().json(messages, model=model, schema=schema)

    at_limit = [{"role": "assistant", "text": f"Q{i}"} for i in range(MAX_QUESTIONS)]
    await run_turn(
        Recording({"message": "Plan.", "plan": {"steps": ["Greet"]}}),
        ctx(blank_spec(), state="interviewing", messages=at_limit),
        "You decide",
    )
    await run_turn(Recording({"message": "Q?"}), ctx(blank_spec(), state="interviewing"), "hi")
    assert seen == [["message", "plan"], ["message"]]


# --- integrations: templates and connections (spec/integrations FR-8, FR-9) -----------------

NOTION_TOOL = {
    "name": "notion_add_page",
    "description": "Log the call as a page in a Notion database.",
    "parameters": {
        "type": "object",
        "properties": {"title": {"type": "string", "description": "Page title"}},
        "required": ["title"],
    },
    "method": "POST",
    "url": "https://api.notion.com/v1/pages",
    "headers": {"X-Template": "{{secrets.NOT_A_VALUE}}"},
    "body": '{"properties": {"Name": {"title": [{"text": {"content": "{{title}}"}}]}}}',
    "auth": {"connection": "notion"},
}


def integrations_ctx(notion="not_connected", **extra) -> dict[str, Any]:
    """A context as the API sends it with a Notion template in the gallery (FR-9)."""
    return ctx(
        connections=[
            {"provider": "google", "status": "connected"},
            {"provider": "notion", "status": notion},
        ],
        templates=[
            {
                "id": "notion_add_page",
                "tool_name": "notion_add_page",
                "title": "Add a page to a database",
                "service": "Notion",
                "summary": "Log a call as a page.",
                "connection": "notion",
                "parameters": NOTION_TOOL["parameters"],
            }
        ],
        template_tools={"notion_add_page": NOTION_TOOL},
        **extra,
    )


LOG_IN_NOTION = [
    {"op": "add_tool_from_template", "template": "notion_add_page"},
    {
        "op": "add_node",
        "node": {
            "id": "ast-log",
            "type": "tool_call",
            "position": {"x": 0, "y": 0},
            "data": {
                "label": "Log the call",
                "tool": {"kind": "workspace", "tool_id": "draft:notion_add_page"},
                "args": {"title": "caller.name"},
            },
        },
    },
    {"op": "disconnect", "id": "e-confirmed"},
    {
        "op": "connect",
        "edge": {
            "source": "confirm",
            "target": "ast-log",
            "condition": {"kind": "llm", "text": "confirmed the booking"},
        },
    },
    {"op": "connect", "edge": {"source": "ast-log", "target": "booked"}},
]


def test_the_prompt_lists_connections_and_templates_but_no_request_details():  # integrations AC-9
    text = system_prompt(integrations_ctx())
    assert "Connections: google connected, notion not_connected" in text
    assert '"id": "notion_add_page"' in text and '"connection": "notion"' in text
    assert '"title": "Page title"' in text  # parameters, so it can wire Tool call nodes
    assert "add_tool_from_template" in text and "draft:<tool_name>" in text
    assert "api.notion.com" not in text and "secrets." not in text and "headers" not in text
    assert "You cannot connect anything yourself" in text


async def test_a_template_proposal_says_what_is_not_connected():  # integrations AC-8, AC-9
    llm = Scripted({"message": "I'll log each call.", "ops": LOG_IN_NOTION})
    result = await run_turn(llm, integrations_ctx(), "Log each call in Notion")
    assert result.attempts == 1 and result.proposal is not None
    p = result.proposal
    assert p["issues"] == [] and p["needs_connections"] == ["notion"]
    assert [t["name"] for t in p["drafted_tools"]] == ["notion_add_page"]
    assert p["drafted_tools"][0]["auth"] == {"connection": "notion"}
    node = next(n for n in p["spec"]["graph"]["nodes"] if n["id"] == "ast-log")
    assert node["data"]["tool"]["tool_id"] == "draft:notion_add_page"
    assert "Notion is not connected yet" in result.message
    for request in llm.requests:  # the LLM never sees the template's request or secrets
        assert all("api.notion.com" not in m["content"] for m in request)

    connected = await run_turn(
        Scripted({"message": "Done.", "ops": LOG_IN_NOTION}),
        integrations_ctx(notion="connected"),
        "Log each call in Notion",
    )
    assert connected.proposal and connected.proposal["needs_connections"] == []
    assert "not connected" not in connected.message


async def test_attached_workspace_tools_with_a_connection_count_too():  # integrations AC-9
    c = integrations_ctx(notion="needs_reconnect")
    c["tools"] = [{**c["tools"][0], "connection": "notion"}]
    attach = [{"op": "attach_tool", "tool": {"kind": "workspace", "tool_id": "t1"}}]
    result = await run_turn(Scripted({"message": "Attached.", "ops": attach}), c, "attach it")
    assert result.proposal and result.proposal["needs_connections"] == ["notion"]
    assert '"connection": "notion"' in system_prompt(c)


def test_connection_note_says_reconnect_for_a_revoked_connection():  # integrations AC-9
    from ovas_runtime.assistant import connection_note

    ctx = {"connections": [{"provider": "google", "status": "needs_reconnect"}]}
    assert connection_note(ctx, ["google"]).startswith("Google needs reconnecting.")
    both = connection_note(ctx, ["google", "notion"])
    assert both.startswith("Google needs reconnecting; Notion is not connected yet.")


# --- integrations 1.1: Obsidian (spec/integrations FR-13) ------------------------------------

OBSIDIAN_DAILY_TOOL = {
    "name": "obsidian_append_daily_note",
    "description": "Add text to the end of today's daily note.",
    "parameters": {
        "type": "object",
        "properties": {"text": {"type": "string", "description": "The Markdown to add"}},
        "required": ["text"],
    },
    "method": "POST",
    "url": "{{connection.base_url}}/periodic/daily/",
    "headers": {"Content-Type": "text/markdown"},
    "body": "\n{{text}}\n",
    "body_format": "text",
    "auth": {"connection": "obsidian"},
}


def obsidian_ctx(obsidian="not_connected", **extra) -> dict[str, Any]:
    """A context as the API sends it with the Obsidian daily-note template in the gallery."""
    return ctx(
        connections=[
            {"provider": "google", "status": "not_connected"},
            {"provider": "notion", "status": "not_connected"},
            {"provider": "obsidian", "status": obsidian},
        ],
        templates=[
            {
                "id": "obsidian_append_daily_note",
                "tool_name": "obsidian_append_daily_note",
                "title": "Append to today's daily note",
                "service": "Obsidian",
                "summary": "Add a line to today's daily note.",
                "connection": "obsidian",
                "parameters": OBSIDIAN_DAILY_TOOL["parameters"],
            }
        ],
        template_tools={"obsidian_append_daily_note": OBSIDIAN_DAILY_TOOL},
        **extra,
    )


APPEND_DAILY = [
    {"op": "add_tool_from_template", "template": "obsidian_append_daily_note"},
    {
        "op": "add_node",
        "node": {
            "id": "ast-daily",
            "type": "tool_call",
            "position": {"x": 0, "y": 0},
            "data": {
                "label": "Append to the daily note",
                "tool": {"kind": "workspace", "tool_id": "draft:obsidian_append_daily_note"},
                "args": {"text": "'Phone call'"},
            },
        },
    },
    {"op": "disconnect", "id": "e-confirmed"},
    {
        "op": "connect",
        "edge": {
            "source": "confirm",
            "target": "ast-daily",
            "condition": {"kind": "llm", "text": "confirmed the booking"},
        },
    },
    {"op": "connect", "edge": {"source": "ast-daily", "target": "booked"}},
]


async def test_an_obsidian_proposal_says_obsidian_is_not_connected():  # integrations AC-13
    text = system_prompt(obsidian_ctx())
    assert "obsidian not_connected" in text and '"connection": "obsidian"' in text
    assert "connection.base_url" not in text and "periodic" not in text  # no request details
    llm = Scripted({"message": "I'll append each call.", "ops": APPEND_DAILY})
    result = await run_turn(llm, obsidian_ctx(), "Append each call to my daily note")
    p = result.proposal
    assert p and p["issues"] == [] and p["needs_connections"] == ["obsidian"]
    assert p["drafted_tools"][0]["auth"] == {"connection": "obsidian"}
    assert "Obsidian is not connected yet" in result.message

    connected = await run_turn(
        Scripted({"message": "Done.", "ops": APPEND_DAILY}),
        obsidian_ctx(obsidian="connected"),
        "Append each call to my daily note",
    )
    assert connected.proposal and connected.proposal["needs_connections"] == []
    assert "not connected" not in connected.message
