"""Decide a scenario's checks from a finished session's record (evals FR-4, FR-8).

Pure and synchronous: the outcome, the extracted variables and the stored event list are enough
for every exact check, so an eval repeat can be scored without a database, a network call or an
LLM. Judged checks (FR-5) are returned undecided here - the workspace LLM scores them elsewhere
and they never affect pass or fail.
"""

from typing import Any


def _payloads(events: list[dict[str, Any]], event_type: str) -> list[dict[str, Any]]:
    """Payloads of the stored events of a given type, ignoring malformed rows."""
    return [
        payload
        for event in events
        if event.get("type") == event_type
        for payload in [event.get("payload")]
        if isinstance(payload, dict)
    ]


def _check_passed(
    check: dict[str, Any],
    outcome: str | None,
    variables: dict[str, Any],
    events: list[dict[str, Any]],
) -> bool | None:
    """True/False for an exact check; None when the record alone cannot decide it."""
    if check.get("kind") != "exact":
        return None  # judged checks (FR-5) are scored by the workspace LLM, not here
    on = check.get("on")
    if on == "outcome":
        return outcome == check.get("equals")
    if on == "variable":
        name = check["name"]
        present = check.get("present")
        if present is None and "equals" not in check:
            return name in variables
        passed = (name in variables) == bool(present) if present is not None else True
        if "equals" in check:
            passed = passed and variables.get(name) == check["equals"]
        return passed
    if on == "tool":
        called = any(p.get("name") == check["name"] for p in _payloads(events, "tool_call"))
        return called == bool(check.get("called", False))
    if on == "node":
        visited = any(p.get("node_id") == check["node_id"] for p in _payloads(events, "node_enter"))
        return visited == bool(check.get("visited", False))
    return None  # an unknown check shape cannot be decided from the record


def evaluate_checks(
    checks: list[dict[str, Any]],
    outcome: str | None,
    variables: dict[str, Any],
    events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """One result per check, in input order (FR-4): {"check_index", "passed", "reasoning"}."""
    return [
        {
            "check_index": index,
            "passed": _check_passed(check, outcome, variables, events),
            "reasoning": None,  # exact checks need no explanation; judges fill this in later
            "judged": check.get("kind") == "judged",
        }
        for index, check in enumerate(checks)
    ]


def repeat_passed(results: list[dict[str, Any]]) -> bool:
    """A repeat passes when every exact check passed (FR-8, AC-4).

    Judged checks never count, whatever the judge said (FR-5); undecided checks are ignored too.
    """
    return all(
        bool(result["passed"])
        for result in results
        if result.get("passed") is not None and not result.get("judged")
    )
