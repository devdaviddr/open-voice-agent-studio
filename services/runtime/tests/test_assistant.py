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
