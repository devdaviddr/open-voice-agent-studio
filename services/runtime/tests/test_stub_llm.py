"""The stub LLM drives the real OpenAI-compatible adapter (as the end-to-end suite does)."""

import httpx
import pytest
from openai import AsyncOpenAI

from ovas_runtime.llm import OpenAICompatibleLlm

from . import stub_llm


@pytest.fixture
def llm():
    llm = OpenAICompatibleLlm(base_url="http://stub/v1", default_model="stub")
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_llm.app))
    llm.client = AsyncOpenAI(base_url="http://stub/v1", api_key="x", http_client=http)
    return llm


async def test_streams_an_echo(llm):
    chunks = [
        c.text
        async for c in llm.stream(
            [{"role": "user", "content": "Hi there"}], model=None, temperature=0
        )
    ]
    assert "".join(t or "" for t in chunks) == "You said: Hi there"


async def test_routes_on_goodbye(llm):
    schema = {"type": "object", "properties": {"choice": {"type": "integer"}}}
    bye = await llm.json([{"role": "user", "content": "ok bye"}], model=None, schema=schema)
    stay = await llm.json([{"role": "user", "content": "tell me more"}], model=None, schema=schema)
    assert bye == {"choice": 1} and stay == {"choice": 0}


async def test_extracts_memory_and_recalls_it(llm):
    schema = {"type": "object", "properties": {"facts": {"type": "array"}}}
    found = await llm.json(
        [{"role": "user", "content": "Caller: my dog is called Rex"}], model=None, schema=schema
    )
    assert found == {"facts": ["Their dog is called Rex."]}
    system = (
        "Be kind.\n\nWhat you remember about this caller:\n- Their dog is called Rex.\n\nReply."
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "Do you remember me?"},
    ]
    reply = "".join([c.text or "" async for c in llm.stream(messages, model=None, temperature=0)])
    assert reply == "Yes, I remember: Their dog is called Rex."


async def test_calls_a_workspace_tool_then_answers_from_it(llm):
    tools = [
        {
            "type": "function",
            "function": {"name": "end_session", "parameters": {"type": "object", "properties": {}}},
        },
        {
            "type": "function",
            "function": {
                "name": "find_slots",
                "parameters": {
                    "type": "object",
                    "properties": {"email": {"type": "string"}, "day": {"type": "string"}},
                    "required": ["email", "day"],
                },
            },
        },
    ]
    said = [{"role": "user", "content": "Any slots on Tuesday for ana@example.com?"}]
    chunks = [c async for c in llm.stream(said, model=None, temperature=0, tools=tools)]
    call = next(c.tool_call for c in chunks if c.tool_call)
    assert call.name == "find_slots"
    assert call.arguments == {"email": "ana@example.com", "day": "tuesday"}
    after = [
        *said,
        {
            "role": "tool",
            "tool_call_id": "x",
            "content": '{"ok": true, "result": {"slots": ["14:00"]}}',
        },
    ]
    reply = "".join(
        [c.text or "" async for c in llm.stream(after, model=None, temperature=0, tools=tools)]
    )
    assert reply.startswith("From the tool: ") and "14:00" in reply


async def test_drives_the_builder_assistant_loop(llm):
    from ovas_core.templates import receptionist
    from ovas_runtime.assistant import run_turn

    from .test_assistant import ctx

    result = await run_turn(llm, ctx(receptionist()), "Please also collect their email")
    assert result.proposal and result.proposal["issues"] == []
    step = await run_turn(llm, ctx(receptionist()), "Add a step called Billing")
    assert step.proposal and "Added Agent step 'Billing'" in step.proposal["summary"]
