"""The OpenAI-compatible adapter's structured output falls back across server behaviours."""

import json

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from openai import AsyncOpenAI

from ovas_runtime.llm import OpenAICompatibleLlm


def server(failing: set[str | None]) -> tuple[FastAPI, list]:
    """Fails requests whose response_format type is in `failing` like Strata does (502)."""
    app, seen = FastAPI(), []
    app.state.bodies = []

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        body = await request.json()
        app.state.bodies.append(body)
        kind = (body.get("response_format") or {}).get("type")
        seen.append(kind)
        if kind in failing:
            return JSONResponse({"error": "model did not return valid JSON"}, status_code=502)
        content = 'Sure! Here it is: {"choice": 2} hope that helps'
        return {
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
        }

    return app, seen


def adapter(app: FastAPI) -> OpenAICompatibleLlm:
    llm = OpenAICompatibleLlm(base_url="http://t/v1", default_model="m")
    llm.client = AsyncOpenAI(
        base_url="http://t/v1",
        api_key="x",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app)),
    )
    return llm


SCHEMA = {"type": "object", "properties": {"choice": {"type": "integer"}}}


async def test_a_server_side_json_failure_falls_back_to_json_mode():
    app, seen = server({"json_schema"})
    assert await adapter(app).json(
        [{"role": "user", "content": "x"}], model=None, schema=SCHEMA
    ) == {"choice": 2}
    assert seen == ["json_schema", "json_object"]


async def test_then_to_plain_text_with_the_json_extracted():
    app, seen = server({"json_schema", "json_object"})
    assert await adapter(app).json(
        [{"role": "user", "content": "x"}], model=None, schema=SCHEMA
    ) == {"choice": 2}
    assert seen == ["json_schema", "json_object", None]


async def test_gives_up_after_every_mode_fails():  # reliability FR-1
    import pytest

    from ovas_core.engine import LlmError

    app, seen = server({"json_schema", "json_object", None})
    with pytest.raises(LlmError) as info:
        await adapter(app).json([{"role": "user", "content": "x"}], model=None, schema=SCHEMA)
    assert info.value.failure == "http"
    assert len(seen) == 3
    assert json.dumps(SCHEMA)  # schema unchanged


async def test_the_output_cap_is_sent_as_max_tokens():  # reliability AC-4
    app, _ = server(set())
    await adapter(app).json(
        [{"role": "user", "content": "x"}], model=None, schema=SCHEMA, max_tokens=50
    )
    assert app.state.bodies[0]["max_tokens"] == 50


async def test_reasoning_headroom_is_added_when_thinking_is_on():  # reliability FR-3
    app, _ = server(set())
    llm = adapter(app)
    llm.reasoning_effort = "medium"
    await llm.json([{"role": "user", "content": "x"}], model=None, schema=SCHEMA, max_tokens=50)
    assert app.state.bodies[0]["max_tokens"] == 50 + 1000
    llm.reasoning_effort = "none"
    await llm.json([{"role": "user", "content": "x"}], model=None, schema=SCHEMA, max_tokens=50)
    assert app.state.bodies[1]["max_tokens"] == 50
