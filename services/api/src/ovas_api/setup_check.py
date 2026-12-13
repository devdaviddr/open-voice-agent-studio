"""The setup check (reference-stack FR-1, FR-2): one canned voice turn, timed per stage.

Kokoro says a short line, Whisper transcribes it, the workspace LLM answers, Kokoro says the
answer. Failures are named in plain words from a fixed vocabulary: exception text is never
included, so the LLM key cannot leak into a result or a log (NFR-1). A failed stage skips the
stages that need it (FR-2); the whole check keeps to one time budget (NFR-2).
"""

import time
from typing import Any

import httpx
from pydantic import BaseModel

from ovas_api.config import get_settings
from ovas_api.routes.llm import ResolvedLlm
from ovas_core.caps import with_reasoning

BUDGET_S = 10.0
CANNED_LINE = "Hello, this is a setup check."
REPLY_SYSTEM = "You are a phone agent. Answer the caller in one short spoken sentence."


class Stage(BaseModel):
    id: str
    label: str
    status: str  # ok | failed | skipped
    ms: int | None = None
    detail: str | None = None


class SetupCheck(BaseModel):
    ok: bool
    total_ms: int
    model: str | None = None
    models: list[str] = []
    stages: list[Stage]


class StageFailed(Exception):
    """A stage could not complete; the message is plain words, never a provider's own text."""


def _transport_failure(exc: Exception, what: str) -> StageFailed:
    if isinstance(exc, httpx.TimeoutException):
        return StageFailed(f"{what} timed out")
    return StageFailed(f"{what} is unreachable")


def _llm_status_failure(status: int, model: str) -> StageFailed:
    if status in (401, 403):
        return StageFailed("authentication refused")
    if status == 404:
        return StageFailed(f"model not served: {model}")
    return StageFailed(f"provider error (HTTP {status})")


class _Run:
    """The state one check shares: the client, the deadline and what the stages found."""

    def __init__(self, llm: ResolvedLlm, client: httpx.AsyncClient) -> None:
        self.llm, self.client = llm, client
        self.deadline = time.monotonic() + BUDGET_S
        self.models: list[str] = []
        self.audio = b""
        self.transcript = ""
        self.reply = ""

    def remaining(self) -> float:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise StageFailed("ran out of time (10 s)")
        return left

    @property
    def llm_headers(self) -> dict[str, str]:
        return {"authorization": f"Bearer {self.llm.api_key}"} if self.llm.api_key else {}

    async def llm_models(self) -> str | None:
        try:
            res = await self.client.get(
                f"{self.llm.base_url.rstrip('/')}/models",
                headers=self.llm_headers,
                timeout=self.remaining(),
            )
        except httpx.HTTPError as e:
            raise _transport_failure(e, "the LLM endpoint") from None
        if res.status_code >= 400:
            raise _llm_status_failure(res.status_code, self.llm.model)
        try:
            self.models = sorted(m["id"] for m in res.json().get("data", []))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise StageFailed("provider error (unreadable model list)") from None
        if self.llm.model not in self.models:
            raise StageFailed(f"model not served: {self.llm.model}")
        return f"serves {self.llm.model}"

    async def synthesise(self, text: str) -> bytes:
        try:
            res = await self.client.post(
                f"{get_settings().tts_url}/tts", json={"text": text}, timeout=self.remaining()
            )
        except httpx.HTTPError as e:
            raise _transport_failure(e, "the text-to-speech service") from None
        if res.status_code != 200 or not res.content:
            raise StageFailed(f"provider error (HTTP {res.status_code})")
        return res.content

    async def say_canned(self) -> str | None:
        self.audio = await self.synthesise(CANNED_LINE)
        return f"{len(self.audio) // 1024} KB of audio"

    async def transcribe(self) -> str | None:
        try:
            res = await self.client.post(
                f"{get_settings().stt_url}/stt",
                content=self.audio,
                headers={"content-type": "audio/wav"},
                timeout=self.remaining(),
            )
        except httpx.HTTPError as e:
            raise _transport_failure(e, "the speech-to-text service") from None
        if res.status_code != 200:
            raise StageFailed(f"provider error (HTTP {res.status_code})")
        self.transcript = str(res.json().get("text") or "").strip()
        if not self.transcript:
            raise StageFailed("heard nothing in the canned line")
        return f"heard: {self.transcript}"

    async def answer(self) -> str | None:
        body: dict[str, Any] = {
            "model": self.llm.model,
            "messages": [
                {"role": "system", "content": REPLY_SYSTEM},
                {"role": "user", "content": self.transcript},
            ],
            "max_tokens": with_reasoning(100, self.llm.reasoning_effort),
        }
        if self.llm.reasoning_effort:
            body["reasoning_effort"] = self.llm.reasoning_effort
        try:
            res = await self.client.post(
                f"{self.llm.base_url.rstrip('/')}/chat/completions",
                json=body,
                headers=self.llm_headers,
                timeout=self.remaining(),
            )
        except httpx.HTTPError as e:
            raise _transport_failure(e, "the LLM endpoint") from None
        if res.status_code >= 400:
            raise _llm_status_failure(res.status_code, self.llm.model)
        try:
            self.reply = str(res.json()["choices"][0]["message"]["content"] or "").strip()
        except (ValueError, KeyError, IndexError, TypeError):
            raise StageFailed("provider error (unreadable reply)") from None
        if not self.reply:
            raise StageFailed("the model sent an empty reply")
        return f"{len(self.reply.split())} words"

    async def say_reply(self) -> str | None:
        audio = await self.synthesise(self.reply)
        return f"{len(audio) // 1024} KB of audio"


async def run_setup_check(llm: ResolvedLlm, client: httpx.AsyncClient) -> SetupCheck:
    """Run the five stages in order; a stage whose input failed is skipped, not attempted."""
    run = _Run(llm, client)
    plan: list[tuple[str, str, tuple[str, ...], Any]] = [
        ("llm", "LLM endpoint, key and model", (), run.llm_models),
        ("speak", "Kokoro says a canned line", (), run.say_canned),
        ("listen", "Whisper transcribes it", ("speak",), run.transcribe),
        ("reply", "The LLM answers", ("llm", "listen"), run.answer),
        ("speak_reply", "Kokoro says the answer", ("reply",), run.say_reply),
    ]
    started = time.monotonic()
    done: dict[str, bool] = {}
    stages: list[Stage] = []
    for stage_id, label, needs, step in plan:
        blocked = [n for n in needs if not done.get(n)]
        if blocked:
            stages.append(Stage(id=stage_id, label=label, status="skipped", detail="skipped"))
            done[stage_id] = False
            continue
        t0 = time.monotonic()
        try:
            detail = await step()
            status = "ok"
        except StageFailed as e:
            detail, status = str(e), "failed"
        done[stage_id] = status == "ok"
        stages.append(
            Stage(
                id=stage_id,
                label=label,
                status=status,
                ms=round((time.monotonic() - t0) * 1000),
                detail=detail,
            )
        )
    return SetupCheck(
        ok=all(s.status == "ok" for s in stages),
        total_ms=round((time.monotonic() - started) * 1000),
        model=llm.model if done.get("llm") else None,
        models=run.models,
        stages=stages,
    )
