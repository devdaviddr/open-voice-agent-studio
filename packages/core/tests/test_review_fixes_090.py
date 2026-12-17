"""Fixes from the 0.9.0 code review (v1-launch, #188)."""

from typing import Any

from ovas_core.engine import TextSession
from ovas_core.spec import (
    AgentSpec,
    AgentStepData,
    AgentStepNode,
    Edge,
    Graph,
    LlmCondition,
    Position,
    StartData,
    StartNode,
    ToolCallData,
    ToolCallNode,
    WorkspaceToolRef,
)
from ovas_core.testing import FakeLlm
from ovas_core.tools import WebhookTool

from .test_v1_launch_t2 import Recorder

AT = Position(x=0, y=0)


def tool(name: str, wait: str) -> WebhookTool:
    return WebhookTool(
        name=name,
        parameters={"type": "object", "properties": {}},
        method="GET",
        url="https://example.com/x",
        wait_message=wait,
    )


def two_tools_in_a_row() -> AgentSpec:
    return AgentSpec(
        graph=Graph(
            nodes=[
                StartNode(id="start", position=AT, data=StartData()),
                AgentStepNode(id="ask", position=AT, data=AgentStepData(label="Ask")),
                ToolCallNode(
                    id="first",
                    position=AT,
                    data=ToolCallData(label="First", tool=WorkspaceToolRef(tool_id="t1")),
                ),
                ToolCallNode(
                    id="second",
                    position=AT,
                    data=ToolCallData(label="Second", tool=WorkspaceToolRef(tool_id="t2")),
                ),
                AgentStepNode(id="answer", position=AT, data=AgentStepData(label="Answer")),
            ],
            edges=[
                Edge(id="e0", source="start", target="ask"),
                Edge(
                    id="e1",
                    source="ask",
                    target="first",
                    condition=LlmCondition(text="has asked to book"),
                ),
                Edge(id="e2", source="first", target="second"),
                Edge(id="e3", source="second", target="answer"),
            ],
        )
    )


async def test_two_tools_with_wait_messages_in_a_row_still_answer_the_caller():
    async def call_tool(tool_id: str, arguments: dict[str, Any], node_id: str) -> dict:
        return {"ok": True, "status": 200, "body": {}}

    rec = Recorder()
    session = TextSession(
        spec=two_tools_in_a_row(),
        llm=FakeLlm(replies=["You're booked for Tuesday at 10."], choices=[1]),
        emit=rec,
        default_model="m",
        tools={"t1": tool("first", "Let me check."), "t2": tool("second", "One moment.")},
        call_tool=call_tool,
    )
    await session.start()
    await session.user_message("Book me in on Tuesday, please.")
    said = [p["text"] for p in rec.of("assistant_message")]
    assert said[-3:] == ["Let me check.", "One moment.", "You're booked for Tuesday at 10."]


def test_the_booking_persona_can_finish_with_or_without_a_calendar_key():
    from ovas_core.templates import VET_CLINIC_PERSONAS

    [booking] = [
        p
        for p in VET_CLINIC_PERSONAS
        if {"kind": "exact", "on": "variable", "name": "call_type", "equals": "booking"}
        in p["checks"]
    ]
    assert "@" in booking["caller"]["goal"]  # Cal.com's booking asks for an email
    [judged] = [c for c in booking["checks"] if c["kind"] == "judged"]
    assert (
        "confirmed a booking time" in judged["text"]
        and "read the booking request back" in judged["text"]
    )
