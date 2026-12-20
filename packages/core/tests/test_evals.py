"""The persona caller and the judge (spec/evals FR-2, FR-5)."""

from typing import Any

from ovas_core.evals import judge, next_caller_line, transcript
from ovas_core.testing import FakeLlm

EVENTS = [
    {"type": "assistant_message", "payload": {"text": "Hello, how can I help?"}},
    {"type": "user_message", "payload": {"text": "I need a callback."}},
    {"type": "node_enter", "payload": {"node_id": "n1"}},
    {"type": "assistant_message", "payload": {"text": "  "}},
]


def test_transcript_keeps_only_spoken_lines_in_order():  # evals FR-5
    assert transcript(EVENTS) == [
        ("agent", "Hello, how can I help?"),
        ("caller", "I need a callback."),
    ]


async def test_persona_line_carries_goal_description_and_call_so_far():  # evals FR-2
    llm = FakeLlm(extract=lambda props: {"say": "Call me at five.", "done": True})
    persona = {"goal": "book a callback", "description": "in a hurry"}
    say, done = await next_caller_line(llm, "m", persona, transcript(EVENTS))
    assert (say, done) == ("Call me at five.", True)
    prompt = "\n".join(m["content"] for m in llm.json_calls[0]["messages"])
    assert "book a callback" in prompt and "in a hurry" in prompt
    assert "agent: Hello, how can I help?" in prompt and "caller: I need a callback." in prompt


async def test_persona_talks_in_short_natural_turns_and_closes_politely():  # live-chat realism
    llm = FakeLlm(extract=lambda props: {"say": "Okay.", "done": False})
    await next_caller_line(llm, "m", {"goal": "g"}, [])
    system = llm.json_calls[0]["messages"][0]["content"]
    assert "single sentence" in system  # no monologues
    assert "do not end early" in system.lower() and "brief thanks and goodbye" in system
    assert "never while the agent is still helping" in system  # no abrupt hang-up mid-help


async def test_persona_line_is_clipped_and_defaults_are_safe():  # evals FR-2
    llm = FakeLlm(extract=lambda props: {"say": "x" * 5000})
    say, done = await next_caller_line(llm, None, {"goal": "g"}, [])
    assert len(say) == 1000 and done is False


async def test_judge_returns_verdict_and_reasoning():  # evals FR-5
    llm = FakeLlm(extract=lambda props: {"passed": False, "reasoning": "It never apologised."})
    passed, reasoning = await judge(llm, "m", "The agent apologised", transcript(EVENTS))
    assert (passed, reasoning) == (False, "It never apologised.")
    prompt = "\n".join(m["content"] for m in llm.json_calls[0]["messages"])
    assert "The agent apologised" in prompt and "caller: I need a callback." in prompt


async def test_judge_tolerates_a_sparse_reply():  # evals FR-5
    llm = FakeLlm(extract=lambda props: {})
    result: Any = await judge(llm, None, "anything", [])
    assert result == (False, "")


def test_transcript_leaves_out_a_piece_the_caller_went_on_from():  # natural-call FR-2
    events = [
        {"type": "assistant_message", "payload": {"text": "Hello."}},
        {"type": "user_message", "payload": {"text": "It's 0491."}},
        {"type": "turn_abandoned", "payload": {"reason": "caller_continued"}},
        {"type": "user_message", "payload": {"text": "It's 0491. Is she okay?"}},
    ]
    assert transcript(events) == [("agent", "Hello."), ("caller", "It's 0491. Is she okay?")]
