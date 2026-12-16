"""Output caps per LLM call type (spec/reliability FR-3, AC-4).

Measured on the reference stack (Strata, qwen3.8-flash-next q2_0, 2026-12-13) by sending
representative prompts for each call type and reading the output token counts. The caps below are
several times the largest output seen, so a normal answer is never cut but a model that rambles or
loops is stopped. Spoken replies stay short on purpose: a voice agent should not speak for minutes.

    call type  largest seen  cap
    reply      55            300   a spoken answer
    ask        16            100   one question for a missing detail
    router     7             50    {"choice": n}
    extract    35            300   a few fields; scales with the schema, so more headroom
    confirm    7             50    {"agreed": bool}
    summary    54            250   "under 80 words" is about 110 tokens
    caller     28            150   one eval caller line
    judge      41            250   a verdict and one or two sentences

With thinking on, the same prompts used about 120-150 tokens in total: `REASONING_HEADROOM` is added
by the provider adapter when `reasoning_effort` is set and is not "none".
"""

OUTPUT_CAPS: dict[str, int] = {
    "reply": 300,
    "ask": 100,
    "router": 50,
    "extract": 300,
    "confirm": 50,
    "summary": 250,
    "caller": 150,
    "judge": 250,
}
DEFAULT_CAP = 300  # a call type nobody measured: roomy but bounded
REASONING_HEADROOM = 1000  # reasoning tokens count against max_tokens on most servers


def cap_for(call: str) -> int:
    """The output cap for a call type, before any reasoning headroom."""
    return OUTPUT_CAPS.get(call, DEFAULT_CAP)


def with_reasoning(cap: int, reasoning_effort: str | None) -> int:
    """The cap sent to the provider: room for reasoning tokens when thinking is on."""
    return cap + (REASONING_HEADROOM if reasoning_effort not in (None, "", "none") else 0)
