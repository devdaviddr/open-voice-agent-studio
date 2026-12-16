"""OpenAI-compatible LLM adapter for the engine (Ollama, vLLM, llama.cpp, Strata, OpenAI, ...)."""

import json
from collections.abc import AsyncIterator
from typing import Any

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

from ovas_core.caps import with_reasoning
from ovas_core.engine import LlmChunk, LlmError, ToolCall


class OpenAICompatibleLlm:
    def __init__(
        self,
        base_url: str,
        default_model: str,
        api_key: str | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        self.client = AsyncOpenAI(base_url=base_url, api_key=api_key or "not-needed", max_retries=1)
        self.default_model = default_model
        self.extra = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
        self.reasoning_effort = reasoning_effort

    async def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None,
        temperature: float,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[LlmChunk]:
        kwargs: dict[str, Any] = {"tools": tools} if tools else {}
        if max_tokens:
            kwargs["max_tokens"] = with_reasoning(max_tokens, self.reasoning_effort)
        stream = await self.client.chat.completions.create(
            model=model or self.default_model,
            messages=messages,  # type: ignore[arg-type]
            temperature=temperature,
            stream=True,
            extra_body=self.extra,
            **kwargs,
        )
        pending: dict[int, dict[str, str]] = {}
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                yield LlmChunk(text=delta.content)
            for call in delta.tool_calls or []:
                slot = pending.setdefault(call.index, {"id": "", "name": "", "args": ""})
                slot["id"] = call.id or slot["id"]
                if call.function:
                    slot["name"] = call.function.name or slot["name"]
                    slot["args"] += call.function.arguments or ""
        for i, slot in sorted(pending.items()):
            try:
                args: dict[str, Any] = json.loads(slot["args"] or "{}")
                error = None
            except json.JSONDecodeError:
                args, error = {}, "malformed JSON"
            yield LlmChunk(
                tool_call=ToolCall(
                    id=slot["id"] or f"call_{i}",
                    name=slot["name"],
                    arguments=args,
                    arguments_error=error,
                )
            )

    async def json(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None,
        schema: dict[str, Any],
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Structured output, trying looser modes when a server cannot do the strict one.

        json_schema first; then json_object with the schema as a hint (servers without schema
        support answer 400; Strata answers 5xx when the model's JSON fails its check); then plain
        text, with the JSON object extracted here. Only a 400 or a 5xx is worth retrying with a
        looser mode: any other status, a timeout or an unreachable server raises immediately. If
        every mode fails, raises LlmError (http, unparsable or invalid) instead of the raw error.
        """
        hint = {"role": "system", "content": "Reply with only JSON matching: " + json.dumps(schema)}
        modes: list[tuple[dict[str, Any] | None, list[dict[str, Any]]]] = [
            (
                {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}},
                messages,
            ),
            ({"type": "json_object"}, [*messages, hint]),
            (None, [*messages, hint]),
        ]
        last: Exception | None = None
        for response_format, msgs in modes:
            extra: dict[str, Any] = {"response_format": response_format} if response_format else {}
            if max_tokens:
                extra["max_tokens"] = with_reasoning(max_tokens, self.reasoning_effort)
            try:
                res = await self.client.chat.completions.create(
                    model=model or self.default_model,
                    messages=msgs,  # type: ignore[arg-type]
                    temperature=0,
                    extra_body=self.extra,
                    **extra,
                )
            except APIStatusError as e:
                if e.status_code == 400 or e.status_code >= 500:
                    last = e
                    continue
                raise LlmError("http", str(e)) from e
            except APITimeoutError as e:  # a subclass of APIConnectionError, so test it first
                raise LlmError("timeout", str(e)) from e
            except APIConnectionError as e:
                raise LlmError("connection", str(e)) from e
            text = res.choices[0].message.content or ""
            start, end = text.find("{"), text.rfind("}")
            try:
                result = json.loads(text[start : end + 1]) if start >= 0 else None
            except json.JSONDecodeError as e:
                last = e
                continue
            if isinstance(result, dict):
                return result
            last = ValueError("model did not return an object")
        assert last is not None
        if isinstance(last, APIStatusError):
            kind = "http"
        elif isinstance(last, json.JSONDecodeError):
            kind = "unparsable"
        else:
            kind = "invalid"
        raise LlmError(kind, str(last)) from last
