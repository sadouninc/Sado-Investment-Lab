from __future__ import annotations

import copy
import json

from scripts.cockpit_source_alignment import explain_source_alignment
from scripts.cockpit_source_quality_read_model import (
    ALIGNMENT_DUPLICATE_SOURCE,
    ALIGNMENT_INVALID,
    ALIGNMENT_MISSING,
    ALIGNMENT_NOT_COMPARABLE,
    ALIGNMENT_ROW_INVALID,
    ALIGNMENT_UNKNOWN,
    BASE_DATE_NOT_EXPECTED_SESSION,
    BASE_DATE_UNOBSERVED,
    CONSISTENT,
    CONTRADICTION,
    COVERAGE_AS_OF_MISMATCH,
    COVERAGE_INVALID,
    COVERAGE_KEY_INVALID,
    COVERAGE_MAP_INVALID,
    COVERAGE_MISSING,
    COVERAGE_UNKNOWN,
    FRESHNESS_NOT_ASSESSED,
    INCOMPLETE,
    MARKET_CLOSED_OBSERVATION,
    OBSERVATION_ANOMALY,
    RESULT_OK,
    RESULT_PARTIAL,
    RESULT_UNKNOWN,
    SESSION_CONFLICT,
    SESSION_DUPLICATE,
    SESSION_UNOBSERVED,
    UNKNOWN,
    build_source_quality_read_model,
)
from scripts.market_session_coverage import compute_session_coverage

AS_OF = "2026-11-27"
# Synthetic: 11/23 is a supplied special closure; 11/30 is after as_of.
EXPECTED = ["2026-11-20", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]
DUE = ["2026-11-20", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]


def _row(name: str, as_of: str | None = AS_OF, status: str = "OK") -> dict:
    return {"name": name, "source": f"synthetic/{name}", "source_reference": f"synthetic/{name}", "as_of": as_of, "status": status, "reason": None}


def _alignment(rows: list, as_of: str = AS_OF) -> dict:
    return explain_source_alignment({"as_of": as_of, "source_status": rows})


def _coverage(days=DUE, extra=(), as_of=AS_OF, expected=EXPECTED) -> dict:
    observations = [{"date": d, "close": 100.0} for d in days] + list(extra)
    return compute_session_coverage(as_of=as_of, expected_sessions=expected, observations=observations)


def _build(alignment, coverage):
    return build_source_quality_read_model(alignment=alignment, coverage_by_source=coverage)


def _by(result) -> dict:
    return {entry["source"]: entry for entry in result["sources"]}


# --- normal -------------------------------------------------------------


def test_aligned_and_complete_is_consistent_but_never_fresh():
    result = _build(_alignment([_row("market"), _row("index")]), {"market": _coverage(), "index": _coverage()})
    assert result["result_status"] == RESULT_OK
    assert result["alignment"] == "ALIGNED"
    assert result["freshness"] == FRESHNESS_NOT_ASSESSED
    for entry in result["sources"]:
        assert entry["quality"] == CONSISTENT
        assert entry["freshness"] == FRESHNESS_NOT_ASSESSED
        assert entry["alignment"]["state"] == "SAME_DAY"
        assert entry["coverage"]["state"] == "COMPLETE"
        assert entry["reasons"] == []
    assert result["counts"] == {CONSISTENT: 2, INCOMPLETE: 0, CONTRADICTION: 0, UNKNOWN: 0}
    assert result["display_only"] is True
    assert "鮮度の保証" in result["disclaimer"]
    assert '"FRESH"' not in json.dumps(result)


def test_behind_source_is_explained_without_freshness_judgement():
    rows = [_row("market"), _row("index", "2026-11-26")]
    cov_index = _coverage(days=DUE[:-1])
    result = _build(_alignment(rows), {"market": _coverage(), "index": cov_index})
    index = _by(result)["index"]
    assert index["alignment"] == {"state": "BEHIND", "base_date": "2026-11-26", "lag_days": 1}
    # 11/27 unobserved: incomplete, not stale, not contradiction (base date itself observed).
    assert index["quality"] == INCOMPLETE
    assert index["coverage"]["unobserved_sessions"] == ["2026-11-27"]
    assert SESSION_UNOBSERVED in index["reasons"]
    assert index["freshness"] == FRESHNESS_NOT_ASSESSED


def test_market_closure_is_not_missing_and_observation_on_closure_is_listed():
    cov = _coverage(extra=[{"date": "2026-11-23", "close": 1.0}])
    result = _build(_alignment([_row("market")]), {"market": cov})
    market = _by(result)["market"]
    assert "2026-11-23" not in market["coverage"]["unobserved_sessions"]
    assert market["coverage"]["market_closed_observation_dates"] == ["2026-11-23"]
    # Upstream marks an observation on a closure as INCOMPLETE; we show it as listed, not missing.
    assert market["coverage"]["state"] == "INCOMPLETE"
    assert market["quality"] == INCOMPLETE
    assert MARKET_CLOSED_OBSERVATION in market["reasons"]
    assert SESSION_UNOBSERVED not in market["reasons"]


def test_not_yet_due_sessions_are_not_unobserved():
    result = _build(_alignment([_row("market")]), {"market": _coverage()})
    cov = _by(result)["market"]["coverage"]
    assert cov["not_yet_due_sessions"] == ["2026-11-30"]
    assert cov["unobserved_sessions"] == []


# --- missing ------------------------------------------------------------


def test_source_on_one_side_only_is_unknown_and_not_filled():
    result = _build(_alignment([_row("market"), _row("events")]), {"market": _coverage(), "fx": _coverage()})
    by = _by(result)
    assert by["events"]["quality"] == UNKNOWN
    assert by["events"]["coverage"] == {"state": "NOT_SUPPLIED"}
    assert COVERAGE_MISSING in by["events"]["reasons"]
    assert by["fx"]["quality"] == UNKNOWN
    assert by["fx"]["alignment"]["state"] == "NOT_SUPPLIED"
    assert ALIGNMENT_MISSING in by["fx"]["reasons"]
    assert result["result_status"] == RESULT_PARTIAL


def test_unobserved_session_vs_base_date_unobserved_contradiction():
    # Alignment says market is as of 11/27, but coverage says 11/27 was not observed.
    result = _build(_alignment([_row("market")]), {"market": _coverage(days=DUE[:-1])})
    market = _by(result)["market"]
    assert market["quality"] == CONTRADICTION
    assert BASE_DATE_UNOBSERVED in market["reasons"]
    assert SESSION_UNOBSERVED in market["reasons"]


def test_not_comparable_alignment_is_unknown():
    result = _build(_alignment([_row("market", status="STALE")]), {"market": _coverage()})
    market = _by(result)["market"]
    assert market["quality"] == UNKNOWN
    assert market["alignment"]["state"] == "NOT_COMPARABLE"
    assert "STATUS_NOT_OK" in market["alignment"]["not_comparable_reasons"]
    assert ALIGNMENT_NOT_COMPARABLE in market["reasons"]


def test_coverage_unknown_is_propagated():
    cov = compute_session_coverage(as_of=AS_OF, expected_sessions=[], observations=[])
    result = _build(_alignment([_row("market")]), {"market": cov})
    market = _by(result)["market"]
    assert market["quality"] == UNKNOWN
    assert market["coverage"] == {"state": "UNKNOWN", "unknown_reason": "EXPECTED_SESSIONS_INVALID"}
    assert COVERAGE_UNKNOWN in market["reasons"]


def test_alignment_unknown_makes_whole_result_unknown():
    result = _build(_alignment([_row("market")], as_of="bad"), {"market": _coverage()})
    assert result["result_status"] == RESULT_UNKNOWN
    assert result["problems"][0]["problem"] == ALIGNMENT_UNKNOWN
    assert result["sources"] == []


def test_no_sources_anywhere_is_unknown():
    alignment = {"result_status": "PARTIAL", "dataset_as_of": AS_OF, "alignment": "NONE_COMPARABLE", "sources": []}
    result = _build(alignment, {})
    assert result["result_status"] == RESULT_UNKNOWN


# --- contradiction ------------------------------------------------------


def test_conflicting_session_is_contradiction():
    cov = _coverage(extra=[{"date": "2026-11-25", "close": 999.0}])
    result = _build(_alignment([_row("market")]), {"market": cov})
    market = _by(result)["market"]
    assert market["quality"] == CONTRADICTION
    assert market["coverage"]["conflict_sessions"] == ["2026-11-25"]
    assert SESSION_CONFLICT in market["reasons"]


def test_duplicate_session_is_incomplete_not_contradiction():
    cov = _coverage(extra=[{"date": "2026-11-25", "close": 100.0}])
    market = _by(_build(_alignment([_row("market")]), {"market": cov}))["market"]
    assert market["quality"] == INCOMPLETE
    assert SESSION_DUPLICATE in market["reasons"]


def test_upstream_source_conflict_is_contradiction():
    rows = [_row("market"), _row("market", "2026-11-26")]
    market = _by(_build(_alignment(rows), {"market": _coverage()}))["market"]
    assert market["quality"] == CONTRADICTION
    assert market["alignment"]["not_comparable_reasons"] == ["SOURCE_CONFLICT"]


def test_duplicate_alignment_rows_hide_both_copies():
    alignment = _alignment([_row("market")])
    alignment = copy.deepcopy(alignment)
    second = dict(alignment["sources"][0], base_date="2026-11-26", lag_days=1, alignment="BEHIND")
    alignment["sources"].append(second)
    market = _by(_build(alignment, {"market": _coverage()}))["market"]
    assert market["quality"] == CONTRADICTION
    assert market["alignment"] == {"state": "INVALID", "base_date": None, "lag_days": None}
    assert ALIGNMENT_DUPLICATE_SOURCE in market["reasons"]


def test_coverage_as_of_mismatch_is_not_combined():
    cov = _coverage(as_of="2026-11-26", days=DUE[:-1])
    market = _by(_build(_alignment([_row("market")]), {"market": cov}))["market"]
    assert market["quality"] == UNKNOWN
    assert market["coverage"] == {"state": "UNKNOWN", "as_of": "2026-11-26"}
    assert COVERAGE_AS_OF_MISMATCH in market["reasons"]


def test_coverage_status_inconsistent_with_rows_is_invalid():
    cov = copy.deepcopy(_coverage(days=DUE[:-1]))
    cov["status"] = "COMPLETE"  # but a session is MISSING
    market = _by(_build(_alignment([_row("market")]), {"market": cov}))["market"]
    assert market["quality"] == UNKNOWN
    assert market["coverage"] == {"state": "INVALID"}
    assert COVERAGE_INVALID in market["reasons"]


def test_alignment_lag_inconsistent_with_dates_is_invalid():
    alignment = copy.deepcopy(_alignment([_row("market", "2026-11-26")]))
    alignment["sources"][0]["lag_days"] = 5
    result = _build(alignment, {"market": _coverage()})
    assert _by(result)["market"]["quality"] == UNKNOWN
    assert ALIGNMENT_ROW_INVALID in _by(result)["market"]["reasons"]
    assert result["problems"][0]["problem"] == ALIGNMENT_ROW_INVALID


# --- boundary / malformed -----------------------------------------------


def test_huge_and_bool_lag_values_do_not_crash():
    for bad in (10**400, True, -1, 1.0, float("nan")):
        alignment = copy.deepcopy(_alignment([_row("market", "2026-11-26")]))
        alignment["sources"][0]["lag_days"] = bad
        market = _by(_build(alignment, {"market": _coverage()}))["market"]
        assert market["quality"] == UNKNOWN, bad


def test_extreme_dates_do_not_crash():
    alignment = copy.deepcopy(_alignment([_row("market")]))
    alignment["sources"][0]["base_date"] = "0001-01-01"
    assert _by(_build(alignment, {"market": _coverage()}))["market"]["quality"] == UNKNOWN
    alignment["dataset_as_of"] = "9999-12-31"
    alignment["sources"][0]["base_date"] = "0001-01-01"
    alignment["sources"][0]["lag_days"] = 10**6
    result = _build(alignment, {"market": _coverage()})
    assert result["result_status"] in (RESULT_PARTIAL, RESULT_UNKNOWN)


def test_non_string_coverage_keys_make_result_unknown_without_collision():
    result = _build(_alignment([_row("1")]), {1: _coverage(), "1": _coverage(), None: _coverage()})
    assert result["result_status"] == RESULT_UNKNOWN
    assert [p["problem"] for p in result["problems"]] == [COVERAGE_KEY_INVALID, COVERAGE_KEY_INVALID]
    assert sorted(p["detail"] for p in result["problems"]) == ["1", "None"]


def test_non_mapping_inputs_are_unknown():
    assert _build(None, {})["problems"][0]["problem"] == ALIGNMENT_INVALID
    assert _build([], {})["result_status"] == RESULT_UNKNOWN
    gen = (x for x in [("market", _coverage())])
    result = _build(_alignment([_row("market")]), gen)
    assert result["problems"][0]["problem"] == COVERAGE_MAP_INVALID
    assert _build({"result_status": "WEIRD"}, {})["problems"][0]["problem"] == ALIGNMENT_INVALID


def test_malformed_coverage_shapes_are_invalid():
    base = _coverage()
    bads = [
        None,
        "x",
        {**base, "schema": "other"},
        {**base, "sessions": "nope"},
        {**base, "sessions": [{"session": "2026-11-20", "state": "WEIRD"}]},
        {**base, "sessions": [{"session": "2026-11-20", "state": "OBSERVED"}] * 2},
        {**base, "sessions": [{"session": "2026-11-30", "state": "OBSERVED"}]},  # future must be NOT_YET_DUE
        {**base, "sessions": []},
        {**base, "extra_observations": [{"kind": "WEIRD"}]},
        {**base, "extra_observations": [{"kind": "OUT_OF_RANGE", "date": 20261120}]},
    ]
    for bad in bads:
        market = _by(_build(_alignment([_row("market")]), {"market": bad}))["market"]
        assert market["quality"] == UNKNOWN, bad
        assert COVERAGE_INVALID in market["reasons"]


def test_base_date_on_closure_is_flagged_not_contradiction():
    # A non-market source dated on a supplied closure date.
    rows = [_row("events", "2026-11-23")]
    cov = _coverage()
    events = _by(_build(_alignment(rows), {"events": cov}))["events"]
    assert BASE_DATE_NOT_EXPECTED_SESSION in events["reasons"]
    assert events["quality"] == INCOMPLETE


def test_observation_anomalies_are_incomplete():
    cov = _coverage(extra=[{"date": "2026-12-01"}, {"date": "2026-11-01"}, {"nodate": 1}])
    market = _by(_build(_alignment([_row("market")]), {"market": cov}))["market"]
    assert market["quality"] == INCOMPLETE
    assert OBSERVATION_ANOMALY in market["reasons"]
    assert market["coverage"]["future_observation_count"] == 1
    assert market["coverage"]["out_of_range_observation_count"] == 1
    assert market["coverage"]["invalid_observation_count"] == 1


def test_inputs_are_not_mutated_and_output_is_deterministic():
    alignment = _alignment([_row("b"), _row("a")])
    coverage = {"b": _coverage(), "a": _coverage()}
    snap_a, snap_c = copy.deepcopy(alignment), copy.deepcopy(coverage)
    first = _build(alignment, coverage)
    second = _build(alignment, dict(reversed(list(coverage.items()))))
    assert alignment == snap_a and coverage == snap_c
    assert first == second
    assert [s["source"] for s in first["sources"]] == ["a", "b"]
    json.dumps(first, allow_nan=False)
