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
        "You play a person phoning a voice agent, for a test. Stay in character and speak "
        "briefly, as on a phone call. Never mention that this is a test.\n"
        f"Your goal: {persona.get('goal', '')}\n"
        f"About you: {persona.get('description') or 'an ordinary caller'}\n"
        'Reply as JSON: {"say": your next line, "done": true only when your goal is reached '
        "or you would hang up now}."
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
