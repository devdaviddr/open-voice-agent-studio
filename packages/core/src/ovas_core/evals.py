"""The LLM-played parts of an eval repeat: the persona caller and the judge (evals FR-2, FR-5).

Both use the workspace LLM's structured-output call, so they work with any provider the engine
does. Neither decides pass or fail on its own: the persona only produces caller lines, and a judged
check only stores a verdict and its reasoning.
"""

from typing import Any, Protocol

from ovas_core.caps import cap_for


class JsonLlm(Protocol):
    """The one call the persona and the judge need: the engine's `Llm` has it, and so does the
    API's workspace-LLM adapter for the simulated caller (v1-launch T-7)."""

    async def json(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None,
        schema: dict[str, Any],
        max_tokens: int | None = None,
    ) -> dict[str, Any]: ...


CALLER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"say": {"type": "string"}, "done": {"type": "boolean"}},
    "required": ["say", "done"],
}
JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"passed": {"type": "boolean"}, "reasoning": {"type": "string"}},
    "required": ["passed", "reasoning"],
}
MAX_LINE = 1000  # a caller line is one spoken turn, not an essay


def transcript(events: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(speaker, text) pairs, "caller" or "agent", from stored session events in order."""
    lines: list[tuple[str, str]] = []
    for event in events:
        if event.get("type") == "turn_abandoned":
            # The caller went on: that piece is part of the whole line stored next
            # (natural-call FR-2).
            last = max((i for i, (who, _) in enumerate(lines) if who == "caller"), default=None)
            if last is not None:
                del lines[last]
            continue
        payload = event.get("payload") or {}
        text = str(payload.get("text") or "").strip()
        if not text:
            continue
        if event.get("type") == "user_message":
            lines.append(("caller", text))
        elif event.get("type") == "assistant_message":
            lines.append(("agent", text))
    return lines


def _render(lines: list[tuple[str, str]]) -> str:
    return "\n".join(f"{speaker}: {text}" for speaker, text in lines) or "(nothing said yet)"


async def next_caller_line(
    llm: JsonLlm,
    model: str | None,
    persona: dict[str, Any],
    lines: list[tuple[str, str]],
) -> tuple[str, bool]:
    """The persona's next line, and whether the caller is finished (hangs up after this line)."""
    system = (
        "You play a real person on a phone call with a voice agent, for a test. Be that person, "
        "not an actor, and never mention the test.\n"
        "How people really talk on the phone:\n"
        "- Short turns: usually a single sentence under 15 words (join two thoughts with a comma, "
        "not a full stop). Never a monologue.\n"
        "- Answer what was just asked, and only that. Give other details when asked or when they "
        "matter, one at a time; do not dump everything at once.\n"
        "- Listen: react to what the agent actually said (a quick 'okay', 'right', 'oh'), and ask "
        "the one thing a real person would ask next.\n"
        "- Plain spoken English with contractions and the odd 'um' or 'yeah'. No lists, no stage "
        "directions, no emoji.\n"
        "- Do not repeat yourself or plead twice. Do not ask again what you were already told. "
        "If you are upset, show it in a word or two.\n"
        "Ending: do not end early. Keep going until the agent has given you what you called for "
        "and you understand what happens next. Then close as a person would, with a brief thanks "
        "and goodbye in one short line, such as 'Okay, thanks, I'll do that. Bye.' Set done to "
        "true on that closing line only, never while the agent is still helping or has just "
        "asked you a question.\n"
        f"Your goal: {persona.get('goal', '')}\n"
        f"About you: {persona.get('description') or 'an ordinary caller'}\n"
        'Reply as JSON: {"say": your next line, "done": true only on your closing line}.'
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"The call so far:\n{_render(lines)}\n\nYour next line?"},
    ]
    result = await llm.json(
        messages, model=model, schema=CALLER_SCHEMA, max_tokens=cap_for("caller")
    )
    return str(result.get("say") or "").strip()[:MAX_LINE], bool(result.get("done"))


async def judge(
    llm: JsonLlm,
    model: str | None,
    criterion: str,
    lines: list[tuple[str, str]],
) -> tuple[bool, str]:
    """Whether the transcript meets the criterion, with the judge's reasoning (evals FR-5)."""
    system = (
        "You judge a recorded phone call between a caller and a voice agent against one "
        "criterion. Base the verdict only on the transcript. "
        'Reply as JSON: {"passed": true or false, "reasoning": one or two sentences}.'
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Criterion: {criterion}\n\nTranscript:\n{_render(lines)}"},
    ]
    result = await llm.json(messages, model=model, schema=JUDGE_SCHEMA, max_tokens=cap_for("judge"))
    return bool(result.get("passed")), str(result.get("reasoning") or "").strip()
