"""Reference stack T-1 (#152): the API warms the workspace LLM at startup (FR-3)."""

import json

import httpx

from ovas_api.config import get_settings
from ovas_api.db import get_sessionmaker
from ovas_api.warmup import warm_llm


def recording(status: int = 200) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json={"choices": []})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


async def test_warms_the_workspace_llm_with_its_key(owner, monkeypatch):  # reference-stack AC-3
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    res = await owner.put(
        "/v1/settings/llm",
        json={
            "base_url": "http://strata.test:8081/v1",
            "default_model": "qwen-q2",
            "reasoning_effort": "none",
            "api_key": "sk-warm",
        },
    )
    assert res.status_code == 200, res.text
    client, seen = recording()
    assert await warm_llm(get_sessionmaker(), client) is True
    [req] = seen
    assert str(req.url) == "http://strata.test:8081/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-warm"
    body = json.loads(req.content)
    assert body["model"] == "qwen-q2"
    assert body["max_tokens"] == 1
    assert body["reasoning_effort"] == "none"


async def test_no_workspace_yet_sends_nothing():
    client, seen = recording()
    assert await warm_llm(get_sessionmaker(), client) is False
    assert seen == []


async def test_unreachable_llm_is_logged_not_raised(owner, caplog):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    assert await warm_llm(get_sessionmaker(), client) is False
    assert "ConnectError" in caplog.text


async def test_an_error_status_is_not_warm(owner):
    client, _ = recording(status=401)
    assert await warm_llm(get_sessionmaker(), client) is False
