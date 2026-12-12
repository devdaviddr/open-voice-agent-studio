"""Reliability T-2 (#150): retry unusable output once; count calls, retries and fallbacks."""

from ovas_core.engine import LlmError, TextSession
from ovas_core.templates import receptionist
from ovas_core.testing import FakeLlm


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    async def __call__(self, kind: str, payload: dict) -> None:
        self.events.append((kind, payload))

    def of(self, kind: str) -> list[dict]:
        return [p for k, p in self.events if k == kind]


async def run(llm):
    rec = Recorder()
    session = TextSession(spec=receptionist(), llm=llm, emit=rec, default_model="test-model")
    await session.start()
    return session, rec


def fail_first(prop: str, errors: list[Exception]):
    """Raise each of `errors` in turn for calls whose schema has `prop`, then succeed."""
    pending = list(errors)

    def hook(props):
        if prop in props and pending:
            return pending.pop(0)
        return None

    return hook


def extract_name(props):
    return {k: ("Ana" if k == "caller.name" else None) for k in props}


async def test_unparsable_then_valid_extraction_retries_once():  # reliability AC-3
    llm = FakeLlm(
        replies=["What day suits you?"],
        choices=[1],
        extract=extract_name,
        fail=fail_first("caller.name", [LlmError("unparsable")]),
    )
    session, rec = await run(llm)
    await session.user_message("I'd like a cleaning. I'm Ana.")
    assert session.variables["caller"] == {"name": "Ana"}
    assert rec.of("error") == []
    assert session.usage["llm_by_call"]["extract"] == {"calls": 2, "retries": 1, "fallbacks": 0}


async def test_two_unusable_answers_fall_back_and_say_retried():  # reliability FR-4
    llm = FakeLlm(
        replies=["Could I get your name?"],
        choices=[1],
        extract=extract_name,
        fail=fail_first("caller.name", [ValueError("bad json"), LlmError("invalid")]),
    )
    session, rec = await run(llm)
    await session.user_message("I'd like a cleaning.")
    assert session.variables == {}
    [err] = rec.of("error")
    assert err["call"] == "extract"
    assert err["failure"] == "invalid"
    assert err["retried"] is True
    assert session.usage["llm_by_call"]["extract"] == {"calls": 2, "retries": 1, "fallbacks": 1}


async def test_transport_failures_are_not_retried():  # reliability FR-4: only unusable output
    llm = FakeLlm(replies=["Sure."], fail=fail_first("choice", [LlmError("http")]))
    session, rec = await run(llm)
    await session.user_message("Hello")
    [err] = rec.of("error")
    assert err["failure"] == "http"
    assert err["retried"] is False
    assert session.usage["llm_by_call"]["router"] == {"calls": 1, "retries": 0, "fallbacks": 1}


async def test_successful_calls_are_counted_per_call_type():  # reliability FR-5
    llm = FakeLlm(replies=["What day suits you?"], choices=[1], extract=extract_name)
    session, _ = await run(llm)
    await session.user_message("I'd like a cleaning. I'm Ana.")
    by_call = session.usage["llm_by_call"]
    assert by_call["router"] == {"calls": 1, "retries": 0, "fallbacks": 0}
    assert by_call["extract"] == {"calls": 1, "retries": 0, "fallbacks": 0}
    assert session.usage["llm_calls"] >= 2  # the existing total still counts every model call
