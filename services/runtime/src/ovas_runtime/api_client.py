"""Calls to the API's /internal endpoints."""

from typing import Any

import httpx

from ovas_runtime.config import get_settings


class ApiClient:
    def __init__(self) -> None:
        s = get_settings()
        self.http = httpx.AsyncClient(
            base_url=s.api_url, headers={"x-internal-key": s.internal_key}, timeout=10.0
        )

    async def session(self, session_id: str) -> dict[str, Any]:
        res = await self.http.get(f"/internal/sessions/{session_id}")
        res.raise_for_status()
        return res.json()

    async def events(self, session_id: str, events: list[dict[str, Any]]) -> None:
        if events:
            res = await self.http.post(f"/internal/sessions/{session_id}/events", json=events)
            res.raise_for_status()

    async def end(self, session_id: str, body: dict[str, Any]) -> None:
        res = await self.http.post(f"/internal/sessions/{session_id}/end", json=body)
        res.raise_for_status()

    async def upload_recording(self, session_id: str, wav: bytes) -> None:
        """Voice FR-7 (T-7): store the session's mixed WAV; raw bytes body."""
        res = await self.http.post(
            f"/internal/sessions/{session_id}/recording",
            content=wav,
            headers={"content-type": "audio/wav"},
            timeout=60.0,
        )
        res.raise_for_status()

    async def search_knowledge(
        self, session_id: str, query: str, source_ids: list[str] | None, k: int
    ) -> list[dict[str, Any]]:
        res = await self.http.post(
            f"/internal/sessions/{session_id}/knowledge/search",
            json={"query": query, "source_ids": source_ids, "k": k},
        )
        res.raise_for_status()
        return res.json()

    async def recall_memory(self, session_id: str, query: str, k: int) -> list[str]:
        res = await self.http.post(
            f"/internal/sessions/{session_id}/memory/recall", json={"query": query, "k": k}
        )
        res.raise_for_status()
        return res.json()

    async def call_tool(
        self,
        session_id: str,
        tool_id: str,
        arguments: dict[str, Any],
        node_id: str,
        variables: dict[str, Any],
    ) -> dict[str, Any]:
        res = await self.http.post(
            f"/internal/sessions/{session_id}/tools/{tool_id}/call",
            json={"arguments": arguments, "node_id": node_id, "variables": variables},
            timeout=45.0,  # the tool's own timeout is at most 30 s
        )
        res.raise_for_status()
        return res.json()

    async def assistant_context(self, thread_id: str) -> dict[str, Any]:
        res = await self.http.get(f"/internal/assistant/threads/{thread_id}")
        res.raise_for_status()
        return res.json()

    async def assistant_messages(
        self, thread_id: str, messages: list[dict[str, Any]], state: str | None = None
    ) -> None:
        res = await self.http.post(
            f"/internal/assistant/threads/{thread_id}/messages",
            json={"messages": messages, "state": state},
        )
        res.raise_for_status()

    async def assistant_proposal(self, thread_id: str, proposal: dict[str, Any]) -> str:
        res = await self.http.post(
            f"/internal/assistant/threads/{thread_id}/proposals", json=proposal
        )
        res.raise_for_status()
        return res.json()["id"]

    async def aclose(self) -> None:
        await self.http.aclose()
