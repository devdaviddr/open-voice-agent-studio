"""Test helpers: a scripted stand-in for the LLM, used by engine and runtime tests."""

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from ovas_core.engine import LlmChunk, ToolCall


class FakeLlm:
    def __init__(
        self,
        replies: Sequence[str | ToolCall] | None = None,
        choices: list[int] | None = None,
        extract: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        agreements: list[bool] | None = None,
        fail: Callable[[dict[str, Any]], Exception | None] | None = None,
    ) -> None:
        self.replies = list(replies or [])
        self.choices = list(choices or [])
        self.agreements = list(agreements or [])
        self.extract = extract or (lambda props: {k: None for k in props})
        self.fail = fail
        self.stream_calls: list[dict[str, Any]] = []
        self._taken: dict[asyncio.Task[Any], str | ToolCall] = {}
        self.json_calls: list[dict[str, Any]] = []

    async def stream(
        self, messages, *, model, temperature, tools=None, max_tokens=None
    ) -> AsyncIterator[LlmChunk]:
        self.stream_calls.append(
            {"messages": messages, "model": model, "tools": tools, "max_tokens": max_tokens}
        )
        reply = self.replies.pop(0) if self.replies else "OK."
        if self.replies is not None and (task := asyncio.current_task()) is not None:
            self._taken[task] = reply
        if isinstance(reply, ToolCall):
            yield LlmChunk(tool_call=reply)
            return
        for word in reply.split(" "):
            yield LlmChunk(text=word + " ")

    def discarded(self, task: "asyncio.Task[Any]") -> None:
        """The engine threw away the reply a held stream in `task` took (natural-call FR-4): a
        scripted model puts it back, so the script stays in step whatever the timing."""
        reply = self._taken.pop(task, None)
        if reply is not None:
            self.replies.insert(0, reply)

    async def json(self, messages, *, model, schema, max_tokens=None) -> dict[str, Any]:
        self.json_calls.append(
            {"messages": messages, "model": model, "schema": schema, "max_tokens": max_tokens}
        )
        if self.fail is not None:
            err = self.fail(schema["properties"])
            if err is not None:
                raise err
        props = schema["properties"]
        if "choice" in props:
            return {"choice": self.choices.pop(0) if self.choices else 0}
        if "agreed" in props:
            return {"agreed": self.agreements.pop(0) if self.agreements else True}
        if "summary" in props:
            return {"summary": "Caller is chatting."}
        return self.extract(props)
