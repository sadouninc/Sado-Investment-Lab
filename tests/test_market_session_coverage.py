from __future__ import annotations

import json

import pytest

from scripts.market_session_coverage import (
    AS_OF_INVALID,
    CONFLICT,
    DUPLICATE,
    EXPECTED_SESSIONS_INVALID,
    FUTURE_OBSERVATION,
    INVALID_OBSERVATION,
    MISSING,
    NON_SESSION_OBSERVATION,
    NOT_YET_DUE,
    OBSERVATIONS_INVALID,
    OBSERVED,
    OUT_OF_RANGE,
    STATUS_COMPLETE,
    STATUS_INCOMPLETE,
    STATUS_UNKNOWN,
    compute_session_coverage,
)

AS_OF = "2026-11-27"
# Synthetic: 11/23 (Mon) is a supplied special closure; 11/30 is after as_of.
EXPECTED = ["2026-11-20", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]


def _obs(day: str, close: float = 100.0) -> dict:
    return {"date": day, "close": close}


def _run(observations, *, as_of=AS_OF, expected=EXPECTED):
    return compute_session_coverage(as_of=as_of, expected_sessions=expected, observations=observations)


def _states(result) -> dict[str, str]:
    return {item["session"]: item["state"] for item in result["sessions"]}


def test_complete_coverage_with_holiday_not_counted_as_missing():
    result = _run([_obs(d) for d in EXPECTED[:5]])
    assert result["status"] == STATUS_COMPLETE
    states = _states(result)
    assert all(states[d] == OBSERVED for d in EXPECTED[:5])
    assert states["2026-11-30"] == NOT_YET_DUE
    assert "2026-11-23" not in states  # supplied closure is never missing
    assert result["counts"][MISSING] == 0
    assert result["counts"]["due_sessions"] == 5
    assert result["range"] == {"start": "2026-11-20", "end": "2026-11-30"}


def test_missing_session_is_reported():
    result = _run([_obs(d) for d in EXPECTED[:5] if d != "2026-11-25"])
    assert result["status"] == STATUS_INCOMPLETE
    assert _states(result)["2026-11-25"] == MISSING
    assert result["counts"][MISSING] == 1


def test_identical_duplicates_vs_conflicting_duplicates():
    observations = [_obs(d) for d in EXPECTED[:5]]
    observations.append(_obs("2026-11-24"))  # identical copy
    observations.append(_obs("2026-11-26", close=101.0))  # differing content
    result = _run(observations)
    states = _states(result)
    assert states["2026-11-24"] == DUPLICATE
    assert states["2026-11-26"] == CONFLICT
    assert result["counts"][DUPLICATE] == 1 and result["counts"][CONFLICT] == 1
    assert result["status"] == STATUS_INCOMPLETE


def test_duplicate_detection_ignores_key_order():
    a = {"date": "2026-11-24", "close": 1.0, "volume": 2}
    b = {"volume": 2, "close": 1.0, "date": "2026-11-24"}
    assert _states(_run([a, b]))["2026-11-24"] == DUPLICATE


def test_observation_on_supplied_closure_is_non_session_not_observed():
    observations = [_obs(d) for d in EXPECTED[:5]] + [_obs("2026-11-23"), _obs("2026-11-22")]
    result = _run(observations)
    kinds = {(e["date"], e["kind"]) for e in result["extra_observations"]}
    assert ("2026-11-23", NON_SESSION_OBSERVATION) in kinds
    assert ("2026-11-22", NON_SESSION_OBSERVATION) in kinds
    assert result["status"] == STATUS_INCOMPLETE


def test_future_observation_is_separate_even_on_expected_session():
    observations = [_obs(d) for d in EXPECTED[:5]] + [_obs("2026-11-30"), _obs("2026-12-10")]
    result = _run(observations)
    assert _states(result)["2026-11-30"] == NOT_YET_DUE
    assert [e["kind"] for e in result["extra_observations"]] == [FUTURE_OBSERVATION, FUTURE_OBSERVATION]
    assert result["counts"][FUTURE_OBSERVATION] == 2
    assert result["counts"][MISSING] == 0
    # Future-dated data is an integrity anomaly (fail closed), not a normal prefetch.
    assert result["status"] == STATUS_INCOMPLETE


def test_out_of_range_and_invalid_observations():
    observations = [_obs(d) for d in EXPECTED[:5]] + [
        _obs("2026-11-19"),
        {"date": "2026-11-31"},
        {"date": "2026/11/24"},
        {"close": 1.0},
        "row",
        None,
    ]
    result = _run(observations)
    kinds = [e["kind"] for e in result["extra_observations"]]
    assert kinds == [OUT_OF_RANGE] + [INVALID_OBSERVATION] * 5
    assert all(state == OBSERVED for d, state in _states(result).items() if d <= AS_OF)


def test_boundary_as_of_on_first_session_and_before_range():
    result = _run([_obs("2026-11-20")], as_of="2026-11-20")
    assert result["status"] == STATUS_COMPLETE
    assert result["counts"]["due_sessions"] == 1
    early = _run([], as_of="2026-11-01")
    assert early["status"] == STATUS_COMPLETE
    assert early["counts"]["due_sessions"] == 0
    assert set(_states(early).values()) == {NOT_YET_DUE}


def test_unsorted_expected_sessions_are_sorted():
    result = _run([_obs(d) for d in EXPECTED[:5]], expected=list(reversed(EXPECTED)))
    assert [s["session"] for s in result["sessions"]] == EXPECTED


@pytest.mark.parametrize(
    "expected",
    [None, [], "2026-11-24", ["2026-11-24", "2026-11-24"], ["2026-11-24", "bad"], [20261124], 5],
)
def test_invalid_expected_sessions_make_result_unknown(expected):
    result = _run([_obs("2026-11-24")], expected=expected)
    assert result["status"] == STATUS_UNKNOWN
    assert result["unknown_reason"] == EXPECTED_SESSIONS_INVALID
    assert result["sessions"] == [] and result["counts"] is None


@pytest.mark.parametrize("as_of", [None, "2026-11-27T00:00:00", "2026-02-30"])
def test_invalid_as_of_is_unknown(as_of):
    result = _run([], as_of=as_of)
    assert result["status"] == STATUS_UNKNOWN
    assert result["unknown_reason"] == AS_OF_INVALID


def test_inputs_not_mutated_and_no_verdict():
    observations = [_obs(d) for d in EXPECTED[:5]]
    expected = list(EXPECTED)
    snapshot = json.dumps([observations, expected])
    result = _run(observations, expected=expected)
    assert json.dumps([observations, expected]) == snapshot
    serialized = json.dumps(result)
    for forbidden in ("BUY", "SELL", "HOLD", "threshold", "score"):
        assert forbidden not in serialized
    assert result["display_only"] is True


@pytest.mark.parametrize("observations", [5, "2026-11-24", b"x", {"date": "2026-11-24"}])
def test_non_list_observations_are_unknown_not_crash_or_all_missing(observations):
    result = _run(observations)
    assert result["status"] == STATUS_UNKNOWN
    assert result["unknown_reason"] == OBSERVATIONS_INVALID
    assert result["sessions"] == [] and result["counts"] is None


def test_none_and_tuple_observations_are_accepted():
    assert _run(None)["counts"][MISSING] == 5
    assert _run(tuple(_obs(d) for d in EXPECTED[:5]))["status"] == STATUS_COMPLETE


def _circular():
    item = {"date": "2026-11-24"}
    item["self"] = item
    return item


def _deep():
    item = {"date": "2026-11-24", "v": []}
    cursor = item["v"]
    for _ in range(100):  # beyond MAX_NESTING_DEPTH; rejection must not depend on the interpreter
        nxt: list = []
        cursor.append(nxt)
        cursor = nxt
    return item


@pytest.mark.parametrize(
    "bad",
    [
        lambda: {"date": "2026-11-24", "close": float("nan")},
        lambda: {"date": "2026-11-24", "close": float("inf")},
        lambda: {"date": "2026-11-24", "close": object()},
        lambda: {"date": "2026-11-24", 1: "mixed", "x": "keys"},
        _circular,
        _deep,
        lambda: {"date": "2026-11-24", "note": "\ud800"},
    ],
)
def test_non_strict_json_observation_is_invalid_not_observed(bad):
    observations = [_obs(d) for d in EXPECTED[:5] if d != "2026-11-24"] + [bad()]
    result = _run(observations)
    assert _states(result)["2026-11-24"] == MISSING
    assert [e["kind"] for e in result["extra_observations"]] == [INVALID_OBSERVATION]
    assert result["extra_observations"][0]["date"] == "2026-11-24"
    assert result["status"] == STATUS_INCOMPLETE


def test_invalid_copy_does_not_turn_valid_observation_into_duplicate():
    observations = [_obs(d) for d in EXPECTED[:5]] + [{"date": "2026-11-24", "close": float("nan")}]
    result = _run(observations)
    assert _states(result)["2026-11-24"] == OBSERVED
    assert result["counts"][INVALID_OBSERVATION] == 1


def test_moderately_nested_observation_is_still_observed():
    item = {"date": "2026-11-24", "v": [[[{"a": [1, 2]}]]]}
    observations = [_obs(d) for d in EXPECTED[:5] if d != "2026-11-24"] + [item]
    assert _states(_run(observations))["2026-11-24"] == OBSERVED
