"""The simulated caller's persona lines, from the workspace's LLM (v1-launch T-7; FR-11, FR-12).

The browser plays the caller of a simulated call and asks for each line with the call so far; this
module runs the persona caller the evals use (`ovas_core.evals.next_caller_line`) against the
workspace's own LLM. Only the API can decrypt the workspace's key, so the call is made here and the
key never leaves the server (CLAUDE.md rule 5).
"""

import json
from typing import Any

import httpx

from ovas_api.routes.llm import ResolvedLlm
from ovas_core.caps import with_reasoning
from ovas_core.engine import LlmError
from ovas_core.evals import next_caller_line

PERSONA_TEMPERATURE = 0.7
TIMEOUT_S = 60.0  # one short line; a cold local model can still take a while

# Tests swap this for an httpx.MockTransport that answers like an OpenAI-compatible server.
transport: httpx.AsyncBaseTransport | None = None


class WorkspaceLlm:
    """Structured output from an OpenAI-compatible endpoint, as `ovas_core.evals.JsonLlm`.

    Tries json_schema, then json_object with the schema as a hint (servers without schema support
    answer 400, some answer 5xx), the same fallback the runtime's adapter uses.
    """

    def __init__(self, llm: ResolvedLlm, temperature: float = 0) -> None:
        self.llm = llm
        self.temperature = temperature

    async def json(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None,
        schema: dict[str, Any],
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        hint = {"role": "system", "content": "Reply with only JSON matching: " + json.dumps(schema)}
        strict = {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}}
        modes: list[tuple[dict[str, Any], list[dict[str, Any]]]] = [
            (strict, messages),
            ({"type": "json_object"}, [*messages, hint]),
        ]
        headers = {"authorization": f"Bearer {self.llm.api_key}"} if self.llm.api_key else {}
        url = f"{self.llm.base_url.rstrip('/')}/chat/completions"
        last = "invalid"
        async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport) as client:
            for response_format, msgs in modes:
                body: dict[str, Any] = {
                    "model": model or self.llm.model,
                    "messages": msgs,
                    "temperature": self.temperature,
                    "response_format": response_format,
                }
                if max_tokens:
                    body["max_tokens"] = with_reasoning(max_tokens, self.llm.reasoning_effort)
                if self.llm.reasoning_effort:
                    body["reasoning_effort"] = self.llm.reasoning_effort
                try:
                    res = await client.post(url, json=body, headers=headers)
                except httpx.TimeoutException as e:
                    raise LlmError("timeout", type(e).__name__) from e
                except httpx.HTTPError as e:
                    raise LlmError("connection", type(e).__name__) from e
                if res.status_code == 400 or res.status_code >= 500:
                    last = "http"
                    continue  # a looser mode may work
                if res.status_code >= 400:
                    raise LlmError("http", f"HTTP {res.status_code}")
                result = _object(res)
                if result is not None:
                    return result
                last = "unparsable"
        raise LlmError(last)


def _object(res: httpx.Response) -> dict[str, Any] | None:
    """The JSON object in a chat completion's text, or None."""
    try:
        text = str(res.json()["choices"][0]["message"].get("content") or "")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    start, end = text.find("{"), text.rfind("}")
    try:
        result = json.loads(text[start : end + 1]) if start >= 0 else None
    except json.JSONDecodeError:
        return None
    return result if isinstance(result, dict) else None


async def persona_line(
    llm: ResolvedLlm, persona: dict[str, Any], lines: list[tuple[str, str]]
) -> tuple[str, bool]:
    """The persona's next line given the call so far, and whether it hangs up after it."""
    # A person does not say the same thing the same way twice: the persona runs warm (the judge and
    # the engine's structured calls stay at 0).
    return await next_caller_line(
        WorkspaceLlm(llm, temperature=PERSONA_TEMPERATURE), llm.model, persona, lines
    )
