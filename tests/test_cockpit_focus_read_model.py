"""#1114: Morning Cockpit focus read model (synthetic fixtures only).

担当: 🪐ソラ（SORA_SCHEDULED）

Inputs are produced by the merged #1043 / #1044 functions from synthetic
Morning datasets, or derived from those outputs by explicit edits.
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.cockpit_focus_read_model import (
    CLASSIFICATION_UNKNOWN,
    CONFLICT,
    DUPLICATE_SECURITY,
    EVIDENCE_AFTER_OBSERVATION,
    EVIDENCE_DATE_MISMATCH,
    INPUT_CONTRADICTION,
    INPUT_INVALID,
    LATEST_SESSION_UNUSABLE,
    MISSING_DELTA,
    MISSING_EVIDENCE_DATE,
    MISSING_PERSISTENCE,
    MISSING_PERSISTENCE_ENTRY,
    NOT_ASSESSED,
    OBSERVATION_DATE_MISMATCH,
    OK,
    PARTIAL,
    PRESENCE_MISMATCH,
    UNKNOWN,
    UPSTREAM_UNKNOWN,
    build_cockpit_focus_read_model as build,
)
from scripts.focus_persistence_diagnostics import build_focus_persistence
from scripts.morning_focus_delta import build_focus_delta

PREV = "2026-11-26"
CUR = "2026-11-27"
SESSIONS = ["2026-11-25", PREV, CUR]


def _reason(key="k1"):
    return {"factor_type": "momentum", "factor_key": key, "value_numeric": 1.0, "value_text": None,
            "polarity": "POSITIVE", "source_reference": "ref:a"}


def _row(code, name, *, rank=1, researched="2026-11-20", reasons=None):
    return {"security_code": code, "company_name": name, "rank": rank, "total_priority": 10.0 - rank,
            "status": "CURRENT", "last_researched_at": researched,
            "reasons": [_reason()] if reasons is None else reasons}


def _ds(as_of, rows):
    return {"as_of": as_of, "source_status": [{"name": "candidates", "status": "OK", "as_of": as_of}],
            "candidates": rows}


def _days():
    first = _ds("2026-11-25", [_row("6758", "ソニーグループ"), _row("7203", "トヨタ自動車", rank=2)])
    prev = _ds(PREV, [_row("6758", "ソニーグループ"), _row("7203", "トヨタ自動車", rank=2)])
    cur = _ds(CUR, [
        _row("6758", "ソニーグループ"),
        _row("8035", "東京エレクトロン", rank=2, researched="2026-11-26"),
        _row("9984", "ソフトバンクグループ", rank=3, researched="2026-11-21"),
    ])
    return first, prev, cur


def _inputs():
    first, prev, cur = _days()
    return build_focus_delta(prev, cur), build_focus_persistence([first, prev, cur], sessions=SESSIONS)


def _by_code(model):
    return {item["security_code"]: item for item in model["securities"]}


def test_normal_join_keeps_classification_dates_and_persistence():
    delta, pers = _inputs()
    before = copy.deepcopy((delta, pers))
    model = build(delta, pers)
    assert (delta, pers) == before  # inputs not mutated
    assert model["status"] == OK
    assert model["observation_date"] == CUR
    assert model["assessment"] == NOT_ASSESSED
    items = _by_code(model)
    assert items["6758"]["classification"] == "CONTINUED"
    assert items["6758"]["evidence_date"] == "2026-11-20"
    assert items["6758"]["persistence"]["observed_days"] == 3
    assert items["6758"]["persistence"]["consecutive_sessions"] == 3
    assert items["6758"]["persistence"]["consecutive_sessions_status"] == "EXACT"
    assert items["8035"]["classification"] == "ADDED"
    assert items["8035"]["evidence_date"] == "2026-11-26"
    assert items["8035"]["persistence"]["observed_days"] == 1
    removed = items["7203"]
    assert removed["classification"] == "REMOVED"
    assert removed["persistence"] is None
    assert removed["evidence_date"] is None and removed["previous_evidence_date"] == "2026-11-20"
    assert all(item["status"] == OK for item in model["securities"])
    # counts copied from #1043, not recomputed differently
    assert model["delta"]["counts"] == delta["counts"]
    assert [item["security_code"] for item in model["securities"]] == sorted(items)


def test_output_is_deterministic_and_json_serialisable():
    delta, pers = _inputs()
    a = json.dumps(build(delta, pers), sort_keys=True, ensure_ascii=False, allow_nan=False)
    b = json.dumps(build(copy.deepcopy(delta), copy.deepcopy(pers)), sort_keys=True, ensure_ascii=False)
    assert a == b


# --- missing -----------------------------------------------------------------


def test_upstream_delta_unknown_is_passed_through_not_upgraded():
    first, prev, cur = _days()
    delta = build_focus_delta(cur, prev)  # wrong order -> upstream UNKNOWN
    pers = build_focus_persistence([first, prev, cur], sessions=SESSIONS)
    model = build(delta, pers)
    assert model["delta"]["status"] == UNKNOWN
    assert model["delta"]["reason"] == UPSTREAM_UNKNOWN
    assert model["delta"]["upstream_reason"] == delta["unknown_reason"]
    assert model["status"] == PARTIAL
    assert MISSING_DELTA in model["missing"]
    for item in model["securities"]:
        assert item["classification"] is None  # never shown as removed or continued
        assert MISSING_DELTA in item["missing"]
        assert item["status"] == PARTIAL


def test_persistence_unusable_latest_hides_persistence_and_is_partial():
    delta, pers = _inputs()
    pers = dict(pers, latest_session_usable=False, focuses=[])
    model = build(delta, pers)
    assert model["persistence"]["reason"] == LATEST_SESSION_UNUSABLE
    assert model["status"] == PARTIAL
    for item in model["securities"]:
        assert item["persistence"] is None
        assert MISSING_PERSISTENCE in item["missing"]


def test_both_inputs_unavailable_is_unknown_without_items():
    model = build(None, {"schema": "other"})
    assert model["status"] == UNKNOWN
    assert model["securities"] == []
    assert model["delta"]["reason"] == INPUT_INVALID
    assert model["persistence"]["reason"] == INPUT_INVALID


def test_current_security_without_persistence_entry_is_partial_missing():
    delta, pers = _inputs()
    pers = copy.deepcopy(pers)
    pers["focuses"] = [f for f in pers["focuses"] if f["security_code"] != "8035"]
    item = _by_code(build(delta, pers))["8035"]
    assert item["status"] == PARTIAL
    assert MISSING_PERSISTENCE_ENTRY in item["missing"]
    assert item["persistence"] is None
    assert item["evidence_date"] == "2026-11-26"  # delta evidence still attributable


def test_missing_evidence_date_is_listed_not_invented():
    delta, pers = _inputs()
    delta, pers = copy.deepcopy(delta), copy.deepcopy(pers)
    for entry in delta["securities"]:
        if entry["security_code"] == "8035":
            entry["current_evidence"] = None
    for f in pers["focuses"]:
        if f["security_code"] == "8035":
            f["evidence_last_researched_at"] = None
    item = _by_code(build(delta, pers))["8035"]
    assert item["evidence_date"] is None
    assert MISSING_EVIDENCE_DATE in item["missing"]
    assert item["status"] == PARTIAL


# --- contradictions ------------------------------------------------------------


def test_observation_date_mismatch_is_conflict_and_hides_persistence_numbers():
    first, prev, cur = _days()
    delta = build_focus_delta(prev, cur)
    pers = build_focus_persistence([first, prev], sessions=SESSIONS[:2])  # latest = PREV
    model = build(delta, pers)
    assert model["status"] == CONFLICT
    assert OBSERVATION_DATE_MISMATCH in model["reasons"]
    assert model["delta"]["counts"] is None
    assert model["delta"]["counts_withheld_reason"] == OBSERVATION_DATE_MISMATCH
    assert model["observation_date"] is None
    # both sides' dates stay visible for diagnosis
    assert model["delta"]["observation_date"] == CUR and model["persistence"]["latest_session"] == PREV
    for item in model["securities"]:
        assert item["status"] == CONFLICT
        assert item["persistence"] is None
        assert item["evidence_date"] is None and item["previous_evidence_date"] is None
        # nothing per security lets the hidden counts be recomputed (review 6115626404 P2)
        assert item["classification"] is None and item["upstream_reason"] is None
        assert item["observation_date"] is None
    names = {item["security_code"]: item["company_name"] for item in model["securities"]}
    assert names["6758"] == "ソニーグループ"  # identity of the affected security stays visible


def test_evidence_date_mismatch_quarantines_that_security_only():
    delta, pers = _inputs()
    pers = copy.deepcopy(pers)
    for f in pers["focuses"]:
        if f["security_code"] == "6758":
            f["evidence_last_researched_at"] = "2026-11-19"
    model = build(delta, pers)
    items = _by_code(model)
    assert items["6758"]["status"] == CONFLICT
    assert EVIDENCE_DATE_MISMATCH in items["6758"]["reasons"]
    assert items["6758"]["evidence_date"] is None and items["6758"]["persistence"] is None
    assert items["8035"]["status"] == OK
    assert model["status"] == CONFLICT


def test_removed_but_still_verified_in_persistence_is_presence_conflict():
    delta, pers = _inputs()
    pers = copy.deepcopy(pers)
    extra = copy.deepcopy(pers["focuses"][0])
    extra["security_code"] = "7203"
    pers["focuses"].append(extra)
    item = _by_code(build(delta, pers))["7203"]
    assert item["status"] == CONFLICT
    assert PRESENCE_MISMATCH in item["reasons"]
    assert item["persistence"] is None


def test_persistence_only_security_is_presence_conflict():
    delta, pers = _inputs()
    pers = copy.deepcopy(pers)
    extra = copy.deepcopy(pers["focuses"][0])
    extra["security_code"] = "4063"
    pers["focuses"].append(extra)
    item = _by_code(build(delta, pers))["4063"]
    assert item["status"] == CONFLICT
    assert item["classification"] is None and item["persistence"] is None


def test_delta_unknown_classification_quarantines_numbers():
    first, prev, cur = _days()
    cur = copy.deepcopy(cur)
    cur["candidates"][0]["company_name"] = "別名"  # identity mismatch for 6758 in #1043
    delta = build_focus_delta(prev, cur)
    pers = build_focus_persistence([first, prev, cur], sessions=SESSIONS)
    item = _by_code(build(delta, pers))["6758"]
    assert item["classification"] == UNKNOWN
    assert item["upstream_reason"] == "IDENTITY_MISMATCH"
    assert CLASSIFICATION_UNKNOWN in item["reasons"]
    assert item["persistence"] is None and item["evidence_date"] is None
    assert item["status"] == UNKNOWN


def test_duplicate_security_hides_both_entries():
    delta, pers = _inputs()
    pers = copy.deepcopy(pers)
    dup = copy.deepcopy(next(f for f in pers["focuses"] if f["security_code"] == "6758"))
    dup["observed_days"] = 2  # differs from the first copy
    pers["focuses"].append(dup)
    item = _by_code(build(delta, pers))["6758"]
    assert DUPLICATE_SECURITY in item["reasons"]
    assert item["status"] == UNKNOWN and item["persistence"] is None


def test_duplicate_security_in_delta_withholds_counts():
    """Review 6115626404 P1: a duplicated delta row with its count bumped must not
    leave upstream counts that disagree with the displayed security list."""

    delta, pers = _inputs()
    delta = copy.deepcopy(delta)
    dup = copy.deepcopy(delta["securities"][0])
    delta["securities"].append(dup)
    delta["counts"][dup["classification"]] += 1  # tally still matches the raw list
    model = build(delta, pers)
    assert model["delta"]["status"] == OK
    assert model["delta"]["counts"] is None
    assert model["delta"]["counts_withheld_reason"] == DUPLICATE_SECURITY
    items = _by_code(model)
    dup_item = items[dup["security_code"]]
    assert DUPLICATE_SECURITY in dup_item["reasons"]
    assert dup_item["status"] == UNKNOWN
    assert dup_item["classification"] is None and dup_item["persistence"] is None
    assert len(model["securities"]) == len({s["security_code"] for s in delta["securities"]})
    assert model["status"] == PARTIAL
    # other securities are unaffected
    assert all(item["status"] == OK for code, item in items.items() if code != dup["security_code"])


def test_counts_are_shown_with_no_withheld_reason_when_clean():
    delta, pers = _inputs()
    model = build(delta, pers)
    assert model["delta"]["counts"] == delta["counts"]
    assert model["delta"]["counts_withheld_reason"] is None


def test_previous_evidence_after_previous_observation_date_is_unknown():
    """Review 6115626404 P3: REMOVED previous evidence later than the delta's previous date."""

    delta, pers = _inputs()
    delta = copy.deepcopy(delta)
    for entry in delta["securities"]:
        if entry["security_code"] == "7203":
            entry["previous_evidence"]["last_researched_at"] = CUR  # after PREV, not after CUR
    item = _by_code(build(delta, pers))["7203"]
    assert item["classification"] == "REMOVED"
    assert EVIDENCE_AFTER_OBSERVATION in item["reasons"]
    assert item["status"] == UNKNOWN
    assert item["previous_evidence_date"] is None


def test_previous_evidence_on_previous_observation_date_is_allowed():
    delta, pers = _inputs()
    delta = copy.deepcopy(delta)
    for entry in delta["securities"]:
        if entry["security_code"] == "7203":
            entry["previous_evidence"]["last_researched_at"] = PREV
    item = _by_code(build(delta, pers))["7203"]
    assert item["status"] == OK and item["previous_evidence_date"] == PREV


def test_counts_not_matching_securities_is_input_contradiction():
    delta, pers = _inputs()
    delta = copy.deepcopy(delta)
    delta["counts"]["ADDED"] += 1
    model = build(delta, pers)
    assert model["delta"]["status"] == UNKNOWN
    assert model["delta"]["reason"] == INPUT_CONTRADICTION
    assert model["status"] == PARTIAL


def test_evidence_after_observation_date_is_unknown():
    delta, pers = _inputs()
    delta, pers = copy.deepcopy(delta), copy.deepcopy(pers)
    for entry in delta["securities"]:
        if entry["security_code"] == "8035":
            entry["current_evidence"]["last_researched_at"] = "2026-11-28"
    for f in pers["focuses"]:
        if f["security_code"] == "8035":
            f["evidence_last_researched_at"] = "2026-11-28"
    item = _by_code(build(delta, pers))["8035"]
    assert EVIDENCE_AFTER_OBSERVATION in item["reasons"]
    assert item["evidence_date"] is None and item["persistence"] is None


# --- boundary / malformed ------------------------------------------------------


def test_evidence_on_observation_date_is_allowed():
    delta, pers = _inputs()
    delta, pers = copy.deepcopy(delta), copy.deepcopy(pers)
    for entry in delta["securities"]:
        if entry["security_code"] == "8035":
            entry["current_evidence"]["last_researched_at"] = CUR
    for f in pers["focuses"]:
        if f["security_code"] == "8035":
            f["evidence_last_researched_at"] = CUR
    item = _by_code(build(delta, pers))["8035"]
    assert item["status"] == OK and item["evidence_date"] == CUR


def test_run_without_calendar_is_copied_as_unknown_not_zero():
    first, prev, cur = _days()
    delta = build_focus_delta(prev, cur)
    pers = build_focus_persistence([first, prev, cur])
    item = _by_code(build(delta, pers))["6758"]
    assert item["persistence"]["consecutive_sessions"] is None
    assert item["persistence"]["consecutive_sessions_status"] == "UNKNOWN_NO_CALENDAR"


@pytest.mark.parametrize("bad", [True, -1, 1.0, 10**400, "3", float("nan")])
def test_bad_observed_days_makes_persistence_invalid_without_crash(bad):
    delta, pers = _inputs()
    pers = copy.deepcopy(pers)
    pers["focuses"][0]["observed_days"] = bad
    model = build(delta, pers)
    assert model["persistence"]["status"] == UNKNOWN
    assert model["persistence"]["reason"] == INPUT_INVALID
    assert all(item["persistence"] is None for item in model["securities"])


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(securities="x"),
    lambda d: d["securities"].append("x"),
    lambda d: d["securities"][0].update(security_code=6758),
    lambda d: d["securities"][0].update(security_code=" 6758"),
    lambda d: d["securities"][0].update(classification="NEW"),
    lambda d: d["current"].update(as_of="2026-13-01"),
    lambda d: d["securities"][0].update(current_evidence={"last_researched_at": 20261120}),
    lambda d: d.update(counts={"ADDED": True}),
    lambda d: d["current"].update(as_of="２０２６-１１-２７"),  # full-width digits
    lambda d: d["securities"][0].update(current_evidence={"last_researched_at": "２０２６-１１-２０"}),
])
def test_malformed_delta_is_input_invalid_without_crash(mutate):
    delta, pers = _inputs()
    delta = copy.deepcopy(delta)
    mutate(delta)
    model = build(delta, pers)
    assert model["delta"]["status"] == UNKNOWN
    assert model["delta"]["reason"] == INPUT_INVALID
    assert all(item["classification"] is None for item in model["securities"])


@pytest.mark.parametrize("bad", [None, [], "x", 1, {"schema": "morning_focus_delta_v1"}])
def test_non_mapping_or_partial_inputs_never_raise(bad):
    model = build(bad, bad)
    assert model["status"] == UNKNOWN
    assert model["securities"] == []


def test_counts_larger_than_history_are_invalid():
    delta, pers = _inputs()
    pers = copy.deepcopy(pers)
    pers["focuses"][0]["consecutive_sessions"] = len(pers["days"]) + 1
    model = build(delta, pers)
    assert model["persistence"]["reason"] == INPUT_INVALID
