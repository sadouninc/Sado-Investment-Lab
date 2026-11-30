"""Cross-contract tests: base-date alignment and acquisition completeness are independent (Issue #1121).

Merged contracts under test (unchanged here):
- ``scripts.cockpit_source_alignment.explain_source_alignment`` (#1070)
  explains whether Morning sources share the dataset base date.
- ``scripts.market_session_coverage.compute_session_coverage`` (#1066)
  explains which expected sessions were actually observed.

The existing per-module tests check each function on its own. These tests feed
both functions the *same* synthetic scenario and fix that neither result can be
read as the other:
- ``ALIGNED`` (sources share one date) is not freshness and not completeness.
- ``COMPLETE`` (no missing session up to the supplied ``as_of``) is not
  alignment and not freshness.
- A gap or contradiction in one is never hidden or produced by the other.

Synthetic fixtures only. No threshold, signal or contract change.
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.cockpit_source_alignment import (
    ALIGNED,
    AS_OF_AFTER_DATASET,
    BEHIND,
    MIXED_DATES,
    NOT_COMPARABLE,
    RESULT_OK,
    RESULT_PARTIAL,
    RESULT_UNKNOWN,
    SAME_DAY,
    explain_source_alignment,
)
from scripts.market_session_coverage import (
    CONFLICT,
    FUTURE_OBSERVATION,
    MISSING,
    NOT_YET_DUE,
    OBSERVED,
    STATUS_COMPLETE,
    STATUS_INCOMPLETE,
    STATUS_UNKNOWN,
    compute_session_coverage,
)

# Synthetic calendar: Mon 11-23 is a supplied closure, so it is not a session.
SESSIONS = ["2026-11-20", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]


def src(name: str, as_of: str | None, status: str = "OK") -> dict:
    return {
        "name": name,
        "source": f"synthetic/{name}",
        "source_reference": f"synthetic/{name}",
        "as_of": as_of,
        "status": status,
        "reason": None,
    }


def dataset(rows: list, as_of: str = "2026-11-27") -> dict:
    return {"as_of": as_of, "source_status": rows}


def obs(day: str, close: float = 100.0) -> dict:
    return {"date": day, "close": close}


def observations(days: list[str]) -> list[dict]:
    return [obs(day) for day in days]


def evaluate(ds: dict, *, coverage_as_of: str, sessions=SESSIONS, observed=None) -> tuple[dict, dict]:
    observed = observations(SESSIONS) if observed is None else observed
    alignment = explain_source_alignment(ds)
    coverage = compute_session_coverage(as_of=coverage_as_of, expected_sessions=sessions, observations=observed)
    return alignment, coverage


def by_name(alignment: dict) -> dict:
    return {entry["name"]: entry for entry in alignment["sources"]}


def states(coverage: dict) -> dict:
    return {item["session"]: item["state"] for item in coverage["sessions"]}


def _keys(value) -> set[str]:
    found: set[str] = set()
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            found.update(str(k).lower() for k in item)
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return found


# --- normal ------------------------------------------------------------


def test_aligned_and_complete_baseline():
    alignment, coverage = evaluate(dataset([src("market", "2026-11-27"), src("events", "2026-11-27")]), coverage_as_of="2026-11-27")
    assert alignment["result_status"] == RESULT_OK
    assert alignment["alignment"] == ALIGNED
    assert coverage["status"] == STATUS_COMPLETE
    assert set(states(coverage).values()) == {OBSERVED}


def test_neither_result_carries_the_other_dimension_or_a_freshness_verdict():
    alignment, coverage = evaluate(dataset([src("market", "2026-11-27")]), coverage_as_of="2026-11-27")
    alignment_keys = _keys(alignment)
    coverage_keys = _keys(coverage)
    # Alignment does not speak about sessions; coverage does not speak about alignment.
    assert not {"sessions", "counts", "extra_observations"} & alignment_keys
    assert not {"alignment", "lag_days", "date_groups"} & coverage_keys
    # Neither defines freshness or a trading signal.
    for keys in (alignment_keys, coverage_keys):
        assert not any("fresh" in key or "signal" in key or "threshold" in key for key in keys)
    assert alignment["display_only"] is True and coverage["display_only"] is True


# --- aligned but incomplete ------------------------------------------------


def test_aligned_sources_with_missing_session_stay_incomplete():
    observed = observations([d for d in SESSIONS if d != "2026-11-25"])
    alignment, coverage = evaluate(dataset([src("market", "2026-11-27"), src("events", "2026-11-27")]), coverage_as_of="2026-11-27", observed=observed)
    assert alignment["alignment"] == ALIGNED
    assert alignment["result_status"] == RESULT_OK
    assert coverage["status"] == STATUS_INCOMPLETE
    assert states(coverage)["2026-11-25"] == MISSING
    assert coverage["counts"][MISSING] == 1


def test_old_but_shared_base_date_is_aligned_with_lag_not_fresh():
    # Every source stopped on 11-24; the dataset is dated 11-27.
    ds = dataset([src("market", "2026-11-24"), src("events", "2026-11-24")])
    observed = observations(["2026-11-20", "2026-11-24"])
    alignment, coverage_at_dataset = evaluate(ds, coverage_as_of="2026-11-27", observed=observed)
    assert alignment["alignment"] == ALIGNED  # shared date only
    assert alignment["date_groups"] == [{"base_date": "2026-11-24", "lag_days": 3, "sources": ["events", "market"]}]
    assert {e["alignment"] for e in alignment["sources"]} == {BEHIND}
    # Measured against the dataset date the stale tail is missing.
    assert coverage_at_dataset["status"] == STATUS_INCOMPLETE
    assert [d for d, s in states(coverage_at_dataset).items() if s == MISSING] == ["2026-11-25", "2026-11-26", "2026-11-27"]


def test_complete_at_source_own_date_is_not_proof_of_freshness():
    # Same stale data as above, but coverage evaluated at the source's own as_of.
    observed = observations(["2026-11-20", "2026-11-24"])
    alignment, coverage_at_source = evaluate(
        dataset([src("market", "2026-11-24")]), coverage_as_of="2026-11-24", observed=observed
    )
    assert coverage_at_source["status"] == STATUS_COMPLETE
    later = [d for d, s in states(coverage_at_source).items() if s == NOT_YET_DUE]
    assert later == ["2026-11-25", "2026-11-26", "2026-11-27"]  # not counted as missing, not observed either
    assert coverage_at_source["counts"][OBSERVED] == 2
    # The lag behind the dataset is still visible only through alignment.
    assert by_name(alignment)["market"]["alignment"] == BEHIND
    assert by_name(alignment)["market"]["lag_days"] == 3


# --- complete but misaligned ----------------------------------------------


def test_complete_coverage_with_misaligned_sources_stays_mixed():
    ds = dataset([src("market", "2026-11-27"), src("portfolio", "2026-11-26")])
    alignment, coverage = evaluate(ds, coverage_as_of="2026-11-27")
    assert coverage["status"] == STATUS_COMPLETE
    assert alignment["alignment"] == MIXED_DATES
    entries = by_name(alignment)
    assert entries["market"]["alignment"] == SAME_DAY
    assert entries["portfolio"]["alignment"] == BEHIND


def test_complete_coverage_does_not_make_unverified_source_comparable():
    ds = dataset([src("market", "2026-11-27"), src("events", "2026-11-27", status="PARTIAL")])
    alignment, coverage = evaluate(ds, coverage_as_of="2026-11-27")
    assert coverage["status"] == STATUS_COMPLETE
    assert alignment["result_status"] == RESULT_PARTIAL
    assert by_name(alignment)["events"]["alignment"] == NOT_COMPARABLE
    assert alignment["not_comparable_sources"] == ["events"]


# --- contradictions --------------------------------------------------------


def test_contradictions_are_flagged_independently_in_each_dimension():
    # Source claims a date after the dataset; data also has a future-dated row.
    ds = dataset([src("market", "2026-11-28")])
    observed = observations(SESSIONS) + [obs("2026-11-28")]
    alignment, coverage = evaluate(ds, coverage_as_of="2026-11-27", observed=observed)
    entry = by_name(alignment)["market"]
    assert entry["alignment"] == NOT_COMPARABLE
    assert AS_OF_AFTER_DATASET in entry["not_comparable_reasons"]
    assert coverage["status"] == STATUS_INCOMPLETE
    assert coverage["counts"][FUTURE_OBSERVATION] == 1
    # All expected sessions are still OBSERVED: the anomaly is not turned into a gap.
    assert set(states(coverage).values()) == {OBSERVED}


def test_conflicting_observations_do_not_affect_alignment():
    observed = observations(SESSIONS) + [obs("2026-11-26", close=101.0)]
    alignment, coverage = evaluate(dataset([src("market", "2026-11-27")]), coverage_as_of="2026-11-27", observed=observed)
    assert alignment["result_status"] == RESULT_OK
    assert alignment["alignment"] == ALIGNED
    assert coverage["status"] == STATUS_INCOMPLETE
    assert states(coverage)["2026-11-26"] == CONFLICT


@pytest.mark.parametrize(
    "bad_dataset",
    [{"as_of": "2026/11/27", "source_status": []}, {"as_of": "2026-11-27", "source_status": "market"}, None],
)
def test_unknown_alignment_does_not_change_coverage(bad_dataset):
    alignment = explain_source_alignment(bad_dataset)
    coverage = compute_session_coverage(as_of="2026-11-27", expected_sessions=SESSIONS, observations=observations(SESSIONS))
    assert alignment["result_status"] == RESULT_UNKNOWN
    assert coverage["status"] == STATUS_COMPLETE


@pytest.mark.parametrize("bad_sessions", [None, [], ["2026-11-27", "2026-11-27"], ["not-a-date"]])
def test_unknown_coverage_does_not_change_alignment(bad_sessions):
    alignment, coverage = evaluate(dataset([src("market", "2026-11-27")]), coverage_as_of="2026-11-27", sessions=bad_sessions)
    assert coverage["status"] == STATUS_UNKNOWN
    assert alignment["result_status"] == RESULT_OK
    assert alignment["alignment"] == ALIGNED


# --- boundaries -----------------------------------------------------------


def test_closure_day_dataset_lags_by_calendar_days_but_is_not_missing():
    # Dataset dated on the supplied closure 11-23; market last observed 11-20.
    ds = dataset([src("market", "2026-11-20")], as_of="2026-11-23")
    observed = observations(["2026-11-20"])
    alignment, coverage = evaluate(ds, coverage_as_of="2026-11-23", observed=observed)
    assert by_name(alignment)["market"]["lag_days"] == 3  # calendar lag, no trading-day inference
    assert by_name(alignment)["market"]["alignment"] == BEHIND
    assert coverage["status"] == STATUS_COMPLETE  # the closure is not a missing session
    assert coverage["counts"][MISSING] == 0


def test_jst_midnight_datetime_is_same_day_and_last_session_observed():
    # 2026-11-26T15:00Z == 2026-11-27 00:00 JST.
    ds = dataset([src("market", "2026-11-26T15:00:00Z")])
    alignment, coverage = evaluate(ds, coverage_as_of="2026-11-27")
    entry = by_name(alignment)["market"]
    assert entry["alignment"] == SAME_DAY
    assert entry["datetime_converted_to_jst"] is True
    assert states(coverage)["2026-11-27"] == OBSERVED
    assert coverage["status"] == STATUS_COMPLETE


def test_just_before_jst_midnight_is_behind_while_coverage_is_unchanged():
    ds = dataset([src("market", "2026-11-26T14:59:59Z")])
    alignment, coverage = evaluate(ds, coverage_as_of="2026-11-27")
    assert by_name(alignment)["market"]["lag_days"] == 1
    assert coverage["status"] == STATUS_COMPLETE


def test_missing_last_session_with_same_day_source_is_incomplete():
    observed = observations(SESSIONS[:-1])
    alignment, coverage = evaluate(dataset([src("market", "2026-11-27")]), coverage_as_of="2026-11-27", observed=observed)
    assert by_name(alignment)["market"]["alignment"] == SAME_DAY
    assert states(coverage)["2026-11-27"] == MISSING
    assert coverage["status"] == STATUS_INCOMPLETE


def test_inputs_not_mutated_and_results_deterministic():
    ds = dataset([src("market", "2026-11-27"), src("portfolio", "2026-11-26")])
    observed = observations(SESSIONS[:-1])
    ds_copy, obs_copy, sessions_copy = copy.deepcopy(ds), copy.deepcopy(observed), list(SESSIONS)
    first = evaluate(ds, coverage_as_of="2026-11-27", observed=observed)
    second = evaluate(ds, coverage_as_of="2026-11-27", observed=observed)
    assert ds == ds_copy and observed == obs_copy and SESSIONS == sessions_copy
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
