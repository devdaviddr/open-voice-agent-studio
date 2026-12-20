"""Behaviour tests for the ``show_card`` tool: card models and the engine (live-chat T-5)."""

import asyncio
import json
import time
from typing import Any

from ovas_core.cards import (
    ChoicesCard,
    ListCard,
    NoticeCard,
    SummaryCard,
    card_tool_spec,
    parse_card,
)
from ovas_core.engine import BUILTIN_TOOLS, TextSession, ToolCall
from ovas_core.spec import AgentSpec, blank_spec
from ovas_core.testing import FakeLlm


def _show(arguments: dict[str, Any]):
    return parse_card(arguments)


def test_each_card_kind_parses_from_a_valid_dict() -> None:  # live-chat AC-9
    cases = [
        ({"kind": "choices", "title": "Pick a time", "options": ["9am", "2pm"]}, ChoicesCard),
        (
            {"kind": "summary", "title": "Booking", "fields": [{"label": "Date", "value": "Mon"}]},
            SummaryCard,
        ),
        ({"kind": "list", "title": "Steps", "items": ["one", "two"]}, ListCard),
        ({"kind": "notice", "title": "Heads up", "text": "The line is busy."}, NoticeCard),
    ]
    for arguments, expected in cases:
        card, message = _show(arguments)
        assert message is None
        assert isinstance(card, expected)


def test_whitespace_is_stripped_from_titles_and_items() -> None:  # live-chat AC-9
    card, message = _show(
        {"kind": "choices", "title": "  Pick a time  ", "options": ["  9am  ", "2pm"]}
    )
    assert message is None
    assert isinstance(card, ChoicesCard)
    assert card.title == "Pick a time"
    assert card.options == ["9am", "2pm"]


def test_seven_options_is_rejected_with_a_readable_message() -> None:  # live-chat AC-9
    card, message = _show(
        {
            "kind": "choices",
            "title": "Pick one",
            "options": ["a", "b", "c", "d", "e", "f", "g"],
        }
    )
    assert card is None
    assert message is not None
    assert message.startswith("Card not shown")
    assert "options" in message


def test_an_unknown_kind_is_rejected() -> None:  # live-chat AC-9
    card, message = _show({"kind": "html", "title": "Raw", "text": "<b>hi</b>"})
    assert card is None
    assert message is not None
    assert message.startswith("Card not shown")


def test_an_extra_key_is_forbidden() -> None:  # live-chat AC-9
    card, message = _show({"kind": "notice", "title": "Note", "text": "ok", "html": "<b>"})
    assert card is None
    assert message is not None
    assert message.startswith("Card not shown")


def test_a_title_that_is_empty_after_stripping_is_rejected() -> None:  # live-chat AC-9
    card, message = _show({"kind": "notice", "title": "   ", "text": "hello"})
    assert card is None
    assert message is not None
    assert "title" in message


def test_arguments_must_be_an_object() -> None:  # live-chat AC-9
    card, message = parse_card(["kind", "notice"])  # type: ignore[arg-type]
    assert card is None
    assert message == "Card not shown: arguments must be an object"


def test_tool_spec_parameters_mention_all_four_kinds() -> None:  # live-chat AC-9

    parameters = card_tool_spec()["parameters"]
    assert parameters["type"] == "object"  # a top-level object, as tool servers require
    assert parameters["required"] == ["kind", "title"]
    blob = json.dumps(parameters)
    for kind in ("choices", "summary", "list", "notice"):
        assert kind in blob


# --- the engine (live-chat T-5) ------------------------------------------------------------------


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, kind: str, payload: dict[str, Any]) -> None:
        self.events.append((kind, payload))

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [p for k, p in self.events if k == kind]


async def run(spec: AgentSpec, llm: FakeLlm) -> tuple[TextSession, _Recorder]:
    rec = _Recorder()
    session = TextSession(spec=spec, llm=llm, emit=rec, default_model="test-model")
    await session.start()
    return session, rec


def two_step_spec(tools: list[dict[str, Any]]) -> AgentSpec:
    spec = blank_spec().model_dump(mode="json")
    spec["tools"] = tools
    return AgentSpec.model_validate(spec)


async def _session_with_show_card():

    spec = two_step_spec([{"kind": "builtin", "name": "show_card"}])

    session, rec = await run(spec, FakeLlm(replies=["Hi."], choices=[0]))
    return session, rec


async def test_a_valid_show_card_emits_a_card_event() -> None:  # live-chat AC-9

    session, rec = await _session_with_show_card()
    args = {"kind": "choices", "title": " Pick a time ", "options": ["Monday 9am", "Tuesday 2pm"]}
    out = await session._run_tool(
        ToolCall(id="c1", name="show_card", arguments=args), session.nodes["main"]
    )
    assert json.loads(out) == {"ok": True, "shown": True}
    (event,) = rec.of("card")
    assert event["card"] == {
        "kind": "choices",
        "title": "Pick a time",
        "options": ["Monday 9am", "Tuesday 2pm"],
    }


async def test_an_invalid_show_card_is_rejected_and_shows_nothing() -> None:  # live-chat AC-9

    session, rec = await _session_with_show_card()
    args = {"kind": "html", "title": "x", "text": "<b>hi</b>"}
    out = await session._run_tool(
        ToolCall(id="c2", name="show_card", arguments=args), session.nodes["main"]
    )
    result = json.loads(out)
    assert result["ok"] is False and result["error"].startswith("Card not shown")
    assert rec.of("card") == []


async def test_show_card_is_offered_only_when_the_agent_lists_it() -> None:  # live-chat FR-12

    assert BUILTIN_TOOLS["show_card"]["parameters"]["type"] == "object"
    with_it, _ = await run(
        two_step_spec([{"kind": "builtin", "name": "show_card"}]), FakeLlm(replies=["Hi."])
    )
    without, _ = await run(two_step_spec([]), FakeLlm(replies=["Hi."]))
    names = lambda s: [t["function"]["name"] for t in s._tools(s.nodes["main"]) or []]  # noqa: E731
    assert "show_card" in names(with_it)
    assert "show_card" not in names(without)


async def test_a_reply_still_owed_is_given_before_the_exit_condition_is_judged() -> None:
    """Live-chat: a second piece of the caller's line that arrives while the agent is still
    running a step (a wait message was said, the real reply is owed) must not fire the step's
    "understood" exit before the agent has said anything: the agent answers first."""
    spec = AgentSpec.model_validate(blank_spec().model_dump(mode="json"))
    session, rec = await run(spec, FakeLlm(replies=["Bring her in now."], choices=[0]))
    session.reply_owed = True  # "One moment…" was said; the advice itself was never given
    await session.user_message("please, is she going to be okay?")
    assert [m["text"] for m in rec.of("assistant_message")][-1] == "Bring her in now."
    assert not rec.of("ended")
    assert session.current == "main"


# --- natural-call T-2: taking back a turn cut short --------------------------------------------


def _extract_spec() -> AgentSpec:
    """Start → main (step) --"gave a name"--> grab (extract `name`) → next (step)."""
    spec = blank_spec().model_dump(mode="json")
    spec["variables"] = [{"name": "name", "type": "string"}]
    pos = {"x": 0, "y": 0}
    spec["graph"]["nodes"] += [
        {
            "id": "grab",
            "type": "extract",
            "position": pos,
            "data": {"label": "Grab", "outputs": ["name"]},
        },
        {"id": "next", "type": "agent_step", "position": pos, "data": {"label": "Next"}},
    ]
    spec["graph"]["edges"] = [e for e in spec["graph"]["edges"] if e["id"] != "e-main-end"] + [
        {
            "id": "e-gave",
            "source": "main",
            "target": "grab",
            "condition": {"kind": "llm", "text": "gave a name"},
        },
        {"id": "e-grab", "source": "grab", "target": "next"},
    ]
    return AgentSpec.model_validate(spec)


async def test_a_turn_cut_short_is_taken_back() -> None:  # natural-call AC-2
    llm = FakeLlm(replies=["Thanks, Ana."], choices=[1], extract=lambda props: {"name": "Ana"})
    session, rec = await run(_extract_spec(), llm)
    before = (session.current, dict(session.variables), list(session.history))
    await session.user_message("I'm Ana")  # fires the edge, sets `name`, moves to `next`
    assert session.current == "next" and session.variables["name"] == "Ana"
    assert await session.abandon_turn() is True
    assert (session.current, dict(session.variables), list(session.history)) == before
    assert rec.of("turn_abandoned") == [{"reason": "caller_continued"}]


async def test_a_turn_that_started_a_tool_is_kept() -> None:  # natural-call AC-2, FR-2
    spec = AgentSpec.model_validate(blank_spec().model_dump(mode="json"))
    llm = FakeLlm(
        replies=[
            ToolCall(id="c1", name="set_variable", arguments={"name": "x", "value": 1}),
            "Ok.",
        ],
        choices=[0],
    )
    session, rec = await run(spec, llm)
    await session.user_message("hello")
    assert rec.of("tool_call")
    current, history = session.current, list(session.history)
    assert await session.abandon_turn() is False
    assert (session.current, list(session.history)) == (current, history)
    assert not rec.of("turn_abandoned")


# --- natural-call T-3: judge the exit and write the reply at once ------------------------------


class _SlowLlm(FakeLlm):
    """A model whose exit judgement and first reply token each take 300 ms."""

    async def json(self, messages, *, model, schema, max_tokens=None):  # type: ignore[override]
        await asyncio.sleep(0.3)
        return await super().json(messages, model=model, schema=schema, max_tokens=max_tokens)

    async def stream(self, messages, *, model, temperature, tools=None, max_tokens=None):  # type: ignore[override]
        await asyncio.sleep(0.3)
        async for chunk in super().stream(
            messages, model=model, temperature=temperature, tools=tools, max_tokens=max_tokens
        ):
            yield chunk


async def test_the_reply_is_written_while_the_exit_is_judged() -> None:  # natural-call AC-3
    spec = AgentSpec.model_validate(blank_spec().model_dump(mode="json"))
    session, rec = await run(spec, _SlowLlm(replies=["Bring her in now."], choices=[0]))
    t0 = time.monotonic()
    first: list[float] = []

    async def stamp(kind: str, payload: dict[str, Any]) -> None:
        if kind == "token" and not first:
            first.append(time.monotonic() - t0)
        await rec(kind, payload)

    session.emit = stamp
    await session.user_message("Bella ate chocolate.")
    assert first and first[0] < 0.5  # one 300 ms wait, not two in a row
    assert [m["text"] for m in rec.of("assistant_message")][-1] == "Bring her in now."
    assert session.history[-1] == {"role": "assistant", "content": "Bring her in now."}


async def test_a_held_reply_is_discarded_when_the_exit_fires() -> None:  # natural-call AC-3, FR-6
    spec = AgentSpec.model_validate(blank_spec().model_dump(mode="json"))
    session, rec = await run(spec, _SlowLlm(replies=["Bring her in now."], choices=[1]))
    said_before = len(rec.of("assistant_message"))
    await session.user_message("Thanks, bye.")
    assert session.current == "end"
    assert not [p for p in rec.of("token") if "Bring" in p["text"]]
    assert len(rec.of("assistant_message")) == said_before
    assert all(m["content"] != "Bring her in now." for m in session.history)
    assert session.usage["llm_by_call"]["reply"]["discarded"] == 1


async def test_no_reply_is_held_in_a_step_without_a_judged_exit() -> None:  # natural-call NFR-2
    spec = blank_spec().model_dump(mode="json")
    spec["graph"]["edges"] = [e for e in spec["graph"]["edges"] if e["id"] != "e-main-end"]
    session, rec = await run(AgentSpec.model_validate(spec), FakeLlm(replies=["Hi."]))
    await session.user_message("hello")
    assert "reply" not in session.usage["llm_by_call"]
    assert [m["text"] for m in rec.of("assistant_message")][-1] == "Hi."
