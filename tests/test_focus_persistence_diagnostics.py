"""#1044: focus persistence history diagnostics (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.focus_persistence_diagnostics import (
    DAY_CONFLICT,
    DAY_MALFORMED,
    DAY_MISSING,
    DAY_OK,
    DAY_SOURCE_NOT_OK,
    build_focus_persistence as build,
)

SESSIONS = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]  # skips weekend


def row(code="6758", name="ソニーグループ", last="2026-11-20", status="CURRENT", rank=1, priority=0.9):
    return {"security_code": code, "company_name": name, "rank": rank, "status": status,
            "total_priority": priority, "last_researched_at": last}


def ds(day, rows=None, source="OK"):
    return {"as_of": day, "source_status": [{"name": "candidates", "status": source, "as_of": day}],
            "candidates": [row()] if rows is None else rows}


def week(**kw):
    return [ds(d, **kw) for d in SESSIONS]


def focus(result, code="6758"):
    matches = [f for f in result["focuses"] if f["security_code"] == code]
    assert matches, f"{code} not among focuses: {[f['security_code'] for f in result['focuses']]}"
    return matches[0]


def test_same_focus_every_session_with_calendar_is_exact_run():
    r = build(week(), sessions=SESSIONS)
    f = focus(r)
    assert r["latest_session"] == "2026-11-30" and r["latest_session_usable"] is True
    assert f["observed_days"] == 5
    assert f["consecutive_sessions"] == 5 and f["consecutive_sessions_status"] == "EXACT"
    assert f["evidence_last_researched_at"] == "2026-11-20"
    assert f["evidence_unchanged_since_observation"] == "2026-11-24"
    assert f["evidence_last_changed_observed_on"] is None
    assert r["data_gap_days"] == []
    assert r["assessment"] == "NOT_ASSESSED"


def test_without_calendar_run_is_unknown_and_only_observations_are_counted():
    f = focus(build(week()))
    assert f["observed_days"] == 5
    assert f["consecutive_sessions"] is None
    assert f["consecutive_sessions_status"] == "UNKNOWN_NO_CALENDAR"


def test_weekend_gap_is_not_a_break_when_calendar_skips_it():
    # 11-27 (Fri) -> 11-30 (Mon) are consecutive sessions in the supplied calendar
    f = focus(build(week(), sessions=SESSIONS))
    assert f["consecutive_sessions"] == 5


def test_missing_session_is_a_data_gap_and_makes_run_a_lower_bound():
    data = week()
    del data[2]  # 11-26 not fetched
    r = build(data, sessions=SESSIONS)
    f = focus(r)
    assert "2026-11-26" in r["data_gap_days"]
    assert next(d for d in r["days"] if d["as_of"] == "2026-11-26")["status"] == DAY_MISSING
    assert f["consecutive_sessions"] == 2
    assert f["consecutive_sessions_status"] == "LOWER_BOUND_DATA_GAP"
    assert f["observed_days"] == 4  # observation count is not the run


def test_not_selected_day_breaks_run_exactly_unlike_a_gap():
    data = week()
    data[2] = ds("2026-11-26", rows=[row(code="7203", name="トヨタ自動車")])
    f = focus(build(data, sessions=SESSIONS))
    assert f["consecutive_sessions"] == 2
    assert f["consecutive_sessions_status"] == "EXACT"
    assert f["observed_days"] == 4


@pytest.mark.parametrize("bad,status", [
    (ds("2026-11-26", source="PARTIAL"), DAY_SOURCE_NOT_OK),
    (ds("2026-11-26", source="UNKNOWN"), DAY_SOURCE_NOT_OK),
])
def test_source_not_ok_day_is_a_gap_not_a_non_selection(bad, status):
    data = week()
    data[2] = bad
    r = build(data, sessions=SESSIONS)
    assert next(d for d in r["days"] if d["as_of"] == "2026-11-26")["status"] == status
    assert focus(r)["consecutive_sessions_status"] == "LOWER_BOUND_DATA_GAP"


def test_conflicting_copies_for_one_day_are_a_gap():
    data = week() + [ds("2026-11-26", rows=[row(last="2026-11-25")])]
    r = build(data, sessions=SESSIONS)
    assert next(d for d in r["days"] if d["as_of"] == "2026-11-26")["status"] == DAY_CONFLICT
    assert focus(r)["consecutive_sessions_status"] == "LOWER_BOUND_DATA_GAP"


def test_identical_copies_count_once():
    r = build(week() + [ds("2026-11-26")], sessions=SESSIONS)
    assert focus(r)["observed_days"] == 5
    assert r["anomalies"] == []


def test_evidence_change_date_is_reported():
    data = week()
    for d in data[3:]:
        d["candidates"] = [row(last="2026-11-26")]
    f = focus(build(data, sessions=SESSIONS))
    assert f["evidence_last_researched_at"] == "2026-11-26"
    assert f["evidence_last_changed_observed_on"] == "2026-11-27"
    assert f["evidence_unchanged_since_observation"] == "2026-11-27"
    assert f["evidence_date_regressed"] is False


def test_evidence_date_going_backwards_is_flagged():
    data = week()
    for d in data[:3]:
        d["candidates"] = [row(last="2026-11-22")]
    f = focus(build(data, sessions=SESSIONS))
    assert f["evidence_date_regressed"] is True


def test_stale_or_unverified_rows_are_not_focuses_via_949_contract():
    data = week(rows=[row(status="STALE")])
    r = build(data, sessions=SESSIONS)
    assert r["focuses"] == []
    assert all(d["status"] == DAY_OK and d["verified_security_codes"] == [] for d in r["days"])


def test_latest_session_unusable_reports_no_current_focus():
    data = week()
    del data[-1]
    r = build(data, sessions=SESSIONS)
    assert r["latest_session_usable"] is False
    assert r["focuses"] == []


@pytest.mark.parametrize("bad", [None, "x", [], {"as_of": "2026-02-30"}, {"as_of": 20261126},
                                 {"as_of": "2026-11-26", "x": float("nan")}])
def test_unplaceable_dataset_is_counted_not_raised(bad):
    r = build(week() + [bad], sessions=SESSIONS)
    assert r["unplaced_datasets"] == 1
    assert any(a["code"] == "UNPLACED_DATASET" for a in r["anomalies"])


def test_malformed_dataset_day_is_a_gap():
    data = week()
    data[2] = {"as_of": "2026-11-26", "source_status": "broken", "candidates": "broken"}
    r = build(data, sessions=SESSIONS)
    status = next(d for d in r["days"] if d["as_of"] == "2026-11-26")["status"]
    assert status in {DAY_MALFORMED, DAY_SOURCE_NOT_OK}
    assert focus(r)["consecutive_sessions_status"] == "LOWER_BOUND_DATA_GAP"


@pytest.mark.parametrize("sessions", [["2026-11-24", "bad"], ["2026-11-24", "2026-11-24"], [], "2026-11-24", 5])
def test_invalid_calendar_falls_back_to_unknown_run(sessions):
    r = build(week(), sessions=sessions)
    assert r["calendar_supplied"] is False
    assert any(a["code"] == "SESSION_CALENDAR_INVALID" for a in r["anomalies"])
    assert focus(r)["consecutive_sessions_status"] == "UNKNOWN_NO_CALENDAR"


def test_dataset_outside_calendar_is_flagged():
    r = build(week() + [ds("2026-11-28")], sessions=SESSIONS)  # Saturday
    assert any(a["code"] == "DATASET_OUTSIDE_CALENDAR" for a in r["anomalies"])


def test_non_list_input_is_safe():
    r = build({"datasets": []})
    assert r["focuses"] == [] and any(a["code"] == "DATASETS_NOT_A_LIST" for a in r["anomalies"])


def test_ambiguous_evidence_date_for_one_code_is_none():
    data = week(rows=[row(last="2026-11-20"), row(last="2026-11-21")])
    r = build(data, sessions=SESSIONS)
    f = focus(r)
    assert f["evidence_last_researched_at"] is None
    assert f["evidence_unchanged_since_observation"] is None
    assert any(a["code"] == "EVIDENCE_DATE_UNAVAILABLE" for a in r["anomalies"])


def test_evidence_date_comes_only_from_the_row_that_verified_the_code():
    # a STALE duplicate row for the same code (same name) must not make the date ambiguous
    data = week(rows=[row(last="2026-11-20"), row(last="2026-11-10", status="STALE", rank=None, priority=None)])
    r = build(data, sessions=SESSIONS)
    assert focus(r)["evidence_last_researched_at"] == "2026-11-20"
    assert not any(a["code"] == "EVIDENCE_DATE_UNAVAILABLE" for a in r["anomalies"])


def test_multiple_codes_have_independent_run_status():
    data = week(rows=[row(), row(code="7203", name="トヨタ自動車")])
    data[1]["candidates"] = [row()]  # 7203 not selected on 11-25 -> exact break for 7203 only
    r = build(data, sessions=SESSIONS)
    assert focus(r)["consecutive_sessions"] == 5
    assert focus(r, "7203")["consecutive_sessions"] == 3
    assert focus(r, "7203")["consecutive_sessions_status"] == "EXACT"


def test_no_ranking_or_replacement_output_and_deterministic():
    data = week()
    before = copy.deepcopy(data)
    a = build(data, sessions=SESSIONS)
    b = build(list(reversed(data)), sessions=list(reversed(SESSIONS)))
    assert data == before
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    text = json.dumps(a, ensure_ascii=False)
    for word in ("BUY", "SELL", "replace", "rerank"):
        assert word not in text.split("disclaimer")[0]
    assert "not evidence of poor quality" in a["disclaimer"]



# --- Rei #1075 (7e7548a): malformed codes, unverified same-code rows, broken candidates ---

@pytest.mark.parametrize("bad_code", [["6758"], {"c": 1}, None, 6758])
def test_malformed_code_row_does_not_raise_or_hide_valid_focus(bad_code):
    data = week(rows=[row(), {**row(), "security_code": bad_code}])
    r = build(data, sessions=SESSIONS)
    f = focus(r)
    assert f["evidence_last_researched_at"] == "2026-11-20"
    assert f["consecutive_sessions"] == 5


@pytest.mark.parametrize("unverified", [
    dict(rank=None), dict(priority=None), dict(name=""), dict(status="IN_PROGRESS"), dict(last="2026-12-31"),
])
def test_unverified_same_code_row_does_not_contaminate_evidence(unverified):
    data = week(rows=[row(), row(**{"last": "2026-11-01", **unverified})])
    r = build(data, sessions=SESSIONS)
    assert focus(r)["evidence_last_researched_at"] == "2026-11-20"
    assert not any(a["code"] == "EVIDENCE_DATE_UNAVAILABLE" for a in r["anomalies"])


@pytest.mark.parametrize("candidates", ["__missing__", None, {}, "x", 3, [row(), "junk"], [row(), None]])
def test_missing_or_broken_candidates_is_malformed_gap_not_non_selection(candidates):
    data = week()
    if candidates == "__missing__":
        del data[2]["candidates"]
    else:
        data[2]["candidates"] = candidates
    r = build(data, sessions=SESSIONS)
    assert next(d for d in r["days"] if d["as_of"] == "2026-11-26")["status"] == DAY_MALFORMED
    assert "2026-11-26" in r["data_gap_days"]
    f = focus(r)
    assert f["consecutive_sessions"] == 2
    assert f["consecutive_sessions_status"] == "LOWER_BOUND_DATA_GAP"


def test_empty_candidate_list_is_a_valid_no_selection_day():
    data = week()
    data[2]["candidates"] = []
    r = build(data, sessions=SESSIONS)
    assert next(d for d in r["days"] if d["as_of"] == "2026-11-26")["status"] == DAY_OK
    assert focus(r)["consecutive_sessions_status"] == "EXACT"
