"""Reliability T-1 (#149): the OpenAI-compatible client reports failures as LlmError."""

import json
from collections.abc import Callable

import httpx
import pytest
from openai import AsyncOpenAI

from ovas_core.engine import LlmError
from ovas_runtime.llm import OpenAICompatibleLlm

SCHEMA = {"type": "object", "properties": {"choice": {"type": "integer"}}, "required": ["choice"]}
MESSAGES = [{"role": "user", "content": "hi"}]


def completion(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
        },
    )


def llm_with(handler: Callable[[httpx.Request], httpx.Response]) -> OpenAICompatibleLlm:
    llm = OpenAICompatibleLlm(base_url="http://llm.test/v1", default_model="m")
    llm.client = AsyncOpenAI(
        base_url="http://llm.test/v1",
        api_key="k",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return llm


async def failure_of(handler: Callable[[httpx.Request], httpx.Response]) -> str:
    with pytest.raises(LlmError) as info:
        await llm_with(handler).json(MESSAGES, model=None, schema=SCHEMA)
    return info.value.failure


async def test_valid_json_is_returned():
    assert await llm_with(lambda r: completion('{"choice": 2}')).json(
        MESSAGES, model=None, schema=SCHEMA
    ) == {"choice": 2}


async def test_auth_refused_is_an_http_failure():  # reliability FR-1
    assert await failure_of(lambda r: httpx.Response(401, json={"error": "no"})) == "http"


async def test_server_errors_in_every_mode_are_an_http_failure():  # reliability AC-1
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(500, json={"error": "boom"})

    assert await failure_of(handler) == "http"
    assert len(calls) == 3  # json_schema, json_object, plain text


async def test_unreachable_server_is_a_connection_failure():  # reliability AC-2
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert await failure_of(handler) == "connection"


async def test_timeout_is_a_timeout_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    assert await failure_of(handler) == "timeout"


async def test_text_that_is_never_json_is_unparsable():
    assert await failure_of(lambda r: completion("sorry, I cannot do that {oops")) == "unparsable"


async def test_a_reply_with_no_json_object_is_invalid():
    assert await failure_of(lambda r: completion("no braces here")) == "invalid"


async def test_malformed_tool_arguments_are_flagged_not_emptied():  # reliability AC-5
    chunk = {
        "id": "x",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "m",
        "choices": [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "end_session", "arguments": '{"bad'},
                        }
                    ]
                },
                "finish_reason": None,
            }
        ],
    }
    body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    llm = llm_with(handler)
    calls = [
        c.tool_call async for c in llm.stream(MESSAGES, model=None, temperature=0) if c.tool_call
    ]
    assert len(calls) == 1
    assert calls[0].name == "end_session"
    assert calls[0].arguments == {}
    assert calls[0].arguments_error == "malformed JSON"
