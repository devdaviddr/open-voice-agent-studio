"""Exact checks are decided from the session record alone (evals FR-4, FR-8, AC-3, AC-4).

These tests are pure: they need no database, so they do not take the suite's autouse fixtures
that migrate and truncate the test tables.
"""

from collections.abc import Iterator
from typing import Any

import pytest

from ovas_api.evals.checks import evaluate_checks, repeat_passed


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[None]:
    """No schema needed here: the checks read only the dicts handed to them."""
    yield


@pytest.fixture(autouse=True)
def clean_tables(migrated_database: None) -> Iterator[None]:
    """Nothing is written to the database by these tests."""
    yield


BOOKED_EVENTS: list[dict[str, Any]] = [
    {"type": "node_enter", "payload": {"node_id": "n1"}},
    {"type": "tool_call", "payload": {"name": "book", "args": {"day": "tuesday"}}},
]


def test_outcome_check_passes_and_fails():
    # evals FR-4, AC-2
    passed = evaluate_checks(
        [{"kind": "exact", "on": "outcome", "equals": "booked"}], "booked", {}, []
    )
    assert passed == [{"check_index": 0, "passed": True, "reasoning": None, "judged": False}]
    failed = evaluate_checks([{"kind": "exact", "on": "outcome", "equals": "booked"}], None, {}, [])
    assert failed[0]["passed"] is False


def test_variable_equals_passes_and_fails():
    # evals FR-4
    results = evaluate_checks(
        [
            {"kind": "exact", "on": "variable", "name": "day", "equals": "tuesday"},
            {"kind": "exact", "on": "variable", "name": "day", "equals": "wednesday"},
        ],
        "booked",
        {"day": "tuesday"},
        BOOKED_EVENTS,
    )
    assert [r["passed"] for r in results] == [True, False]


def test_variable_equals_with_a_non_string_value():
    # evals FR-4: equals is `unknown`, so numbers count too
    results = evaluate_checks(
        [{"kind": "exact", "on": "variable", "name": "guests", "equals": 2}],
        "booked",
        {"guests": 2},
        [],
    )
    assert results[0]["passed"] is True
    absent = evaluate_checks(
        [{"kind": "exact", "on": "variable", "name": "guests", "equals": 2}], "booked", {}, []
    )
    assert absent[0]["passed"] is False


def test_variable_present_true_and_false():
    # evals FR-4
    results = evaluate_checks(
        [
            {"kind": "exact", "on": "variable", "name": "day", "present": True},
            {"kind": "exact", "on": "variable", "name": "time", "present": False},
            {"kind": "exact", "on": "variable", "name": "time", "present": True},
        ],
        "booked",
        {"day": "tuesday"},
        [],
    )
    assert [r["passed"] for r in results] == [True, True, False]


def test_variable_equals_and_present_both_have_to_hold():
    # evals FR-4
    results = evaluate_checks(
        [{"kind": "exact", "on": "variable", "name": "day", "equals": "tuesday", "present": False}],
        "booked",
        {"day": "tuesday"},
        [],
    )
    assert results[0]["passed"] is False


def test_variable_with_no_equals_or_present_needs_only_existence():
    # evals FR-4, FR-3 (checks pre-filled from a session's variables)
    results = evaluate_checks(
        [{"kind": "exact", "on": "variable", "name": "day"}], "booked", {"day": None}, []
    )
    assert results[0]["passed"] is True
    missing = evaluate_checks(
        [{"kind": "exact", "on": "variable", "name": "day"}], "booked", {}, []
    )
    assert missing[0]["passed"] is False


def test_tool_check_passes_and_fails():
    # evals FR-4
    results = evaluate_checks(
        [
            {"kind": "exact", "on": "tool", "name": "book", "called": True},
            {"kind": "exact", "on": "tool", "name": "cancel", "called": False},
            {"kind": "exact", "on": "tool", "name": "book", "called": False},
        ],
        "booked",
        {},
        BOOKED_EVENTS,
    )
    assert [r["passed"] for r in results] == [True, True, False]


def test_node_check_passes_and_fails():
    # evals FR-4
    results = evaluate_checks(
        [
            {"kind": "exact", "on": "node", "node_id": "n1", "visited": True},
            {"kind": "exact", "on": "node", "node_id": "n2", "visited": False},
            {"kind": "exact", "on": "node", "node_id": "n1", "visited": False},
        ],
        "booked",
        {},
        BOOKED_EVENTS,
    )
    assert [r["passed"] for r in results] == [True, True, False]


def test_judged_check_is_undecided_and_does_not_fail_the_repeat():
    # evals FR-5, AC-4
    results = evaluate_checks(
        [
            {"kind": "exact", "on": "outcome", "equals": "booked"},
            {"kind": "judged", "text": "Was polite?"},
        ],
        "booked",
        {},
        BOOKED_EVENTS,
    )
    assert results[1] == {"check_index": 1, "passed": None, "reasoning": None, "judged": True}
    assert repeat_passed(results) is True


def test_results_are_in_check_order():
    # evals FR-8: the stored result rows line up with the scenario's check list
    results = evaluate_checks(
        [
            {"kind": "exact", "on": "outcome", "equals": "booked"},
            {"kind": "exact", "on": "tool", "name": "book", "called": True},
            {"kind": "exact", "on": "node", "node_id": "n9", "visited": True},
        ],
        "booked",
        {},
        BOOKED_EVENTS,
    )
    assert [r["check_index"] for r in results] == [0, 1, 2]
    assert [r["passed"] for r in results] == [True, True, False]
    assert repeat_passed(results) is False


def test_a_repeat_with_no_exact_checks_passes():
    # evals FR-8
    assert repeat_passed([]) is True
    assert repeat_passed(evaluate_checks([], "booked", {}, [])) is True


def test_a_variable_present_check_as_the_api_stores_it():  # evals FR-4
    from ovas_api.routes.scenarios import ExactVariable

    stored = ExactVariable(on="variable", name="day", present=True).model_dump(
        mode="json", exclude_none=True
    )
    assert "equals" not in stored
    [result] = evaluate_checks([stored], None, {"day": "tuesday"}, [])
    assert result["passed"] is True


def test_a_failed_judged_result_does_not_fail_the_repeat():  # evals FR-5, AC-4
    results = [
        {"check_index": 0, "passed": True, "reasoning": None, "judged": False},
        {"check_index": 1, "passed": False, "reasoning": "Rude.", "judged": True},
    ]
    assert repeat_passed(results) is True
