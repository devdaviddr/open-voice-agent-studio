"""Reliability T-1 (#149): structured LLM calls survive failures (spec/reliability 1.0.0)."""

from ovas_core.engine import LlmError, TextSession, ToolCall
from ovas_core.spec import blank_spec
from ovas_core.templates import receptionist
from ovas_core.testing import FakeLlm


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    async def __call__(self, kind: str, payload: dict) -> None:
        self.events.append((kind, payload))

    def of(self, kind: str) -> list[dict]:
        return [p for k, p in self.events if k == kind]


async def run(spec, llm):
    rec = Recorder()
    session = TextSession(spec=spec, llm=llm, emit=rec, default_model="test-model")
    await session.start()
    return session, rec


def failing(on: str, error: Exception):
    """FakeLlm `fail` hook: raise `error` for the structured call whose schema has property `on`."""
    return lambda props: error if on in props else None


async def test_router_http_error_falls_back_and_the_turn_completes():  # reliability AC-1
    llm = FakeLlm(replies=["Sure, what can I do?"], fail=failing("choice", LlmError("http")))
    session, rec = await run(receptionist(), llm)
    await session.user_message("Hi there")
    assert session.current == "triage"  # no LLM edge fired
    assert rec.of("assistant_message")[-1]["text"] == "Sure, what can I do?"
    [err] = rec.of("error")
    assert err["call"] == "router"
    assert err["failure"] == "http"
    assert err["node_id"] == "triage"
    assert err["retried"] is False
    assert err["fallback"]
    assert err["message"]


async def test_extract_unreachable_llm_extracts_nothing_and_asks():  # reliability AC-2
    llm = FakeLlm(
        replies=["Could I get your name?"],
        choices=[1],
        fail=lambda props: LlmError("connection") if "caller.name" in props else None,
    )
    session, rec = await run(receptionist(), llm)
    await session.user_message("I'd like a cleaning please.")
    assert session.current == "collect"
    assert session.variables == {}
    errors = rec.of("error")
    assert [e["call"] for e in errors] == ["extract"]
    assert errors[0]["failure"] == "connection"
    assert rec.of("assistant_message")[-1]["text"] == "Could I get your name?"


async def test_unparsable_router_answer_is_reported_as_unparsable():  # reliability FR-1, FR-2
    llm = FakeLlm(replies=["OK then."], fail=failing("choice", ValueError("bad json")))
    session, rec = await run(receptionist(), llm)
    await session.user_message("Hello")
    assert session.current == "triage"
    assert rec.of("error")[0]["failure"] == "unparsable"


async def test_summary_failure_keeps_the_raw_history():  # reliability FR-1
    spec = blank_spec()
    spec.settings.history_token_budget = 500
    llm = FakeLlm(
        replies=["A fairly long answer " * 10] * 20,
        choices=[0] * 20,
        fail=failing("summary", LlmError("timeout")),
    )
    session, rec = await run(spec, llm)
    for i in range(20):
        await session.user_message(f"Question {i}: " + "tell me more about that " * 8)
    errors = [e for e in rec.of("error") if e["call"] == "summary"]
    assert errors and errors[0]["failure"] == "timeout"
    assert rec.of("summary")  # the summary event still fires, with the raw history kept
    assert not session.ended


async def test_malformed_tool_arguments_are_an_error_and_the_tool_does_not_run():  # AC-5
    bad = ToolCall(id="c1", name="end_session", arguments={}, arguments_error="malformed JSON")
    llm = FakeLlm(replies=[bad, "Sorry, let me try that again."])
    session, rec = await run(blank_spec(), llm)
    await session.user_message("Bye")
    assert not session.ended  # end_session did not run
    assert rec.of("tool_call") == []
    [err] = rec.of("error")
    assert err["call"] == "tool_args"
    assert err["failure"] == "invalid"
    assert rec.of("assistant_message")[-1]["text"] == "Sorry, let me try that again."
