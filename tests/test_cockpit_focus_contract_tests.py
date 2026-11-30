"""#1118: 注目銘柄の前日差分（#1043）と継続診断（#1044）の横断契約テスト。

担当: 🪐ソラ（SORA_SCHEDULED）

同じ合成 fixture（日次 Morning dataset の列）を、マージ済みの2関数
``scripts.morning_focus_delta.build_focus_delta``（隣り合う2日）と
``scripts.focus_persistence_diagnostics.build_focus_persistence``（全日）に与え、
「入力の欠損だけで、同じ候補が確定除外（REMOVED）や固定化の異常
（evidence_date_regressed / 継続の確定値）と判定されない」ことを固定する。

既存モジュール・既存テストは変更しない。合成 fixture のみ。
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.focus_persistence_diagnostics import build_focus_persistence
from scripts.morning_focus_delta import (
    CONTINUED,
    EVIDENCE_AMBIGUOUS,
    EVIDENCE_CHANGED,
    EVIDENCE_UNAVAILABLE,
    NOT_VERIFIED_CURRENT,
    REMOVED,
    STATUS_OK,
    STATUS_UNKNOWN,
    UNKNOWN,
    build_focus_delta,
)

SESSIONS = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]  # 週末を飛ばす
A, A_NAME = "8035", "東京エレクトロン"
B, B_NAME = "6857", "アドバンテスト"
EVIDENCE_DATE = "2026-11-20"


def _reason(key: str = "k1") -> dict:
    return {
        "factor_type": "momentum",
        "factor_key": key,
        "value_numeric": 1.0,
        "value_text": None,
        "polarity": "POSITIVE",
        "source_reference": "ref:synthetic",
    }


def _row(code: str = A, name: str = A_NAME, *, rank: int = 1, last=EVIDENCE_DATE, status="CURRENT") -> dict:
    return {
        "security_code": code,
        "company_name": name,
        "rank": rank,
        "total_priority": 10.0 - rank,
        "status": status,
        "last_researched_at": last,
        "reasons": [_reason()],
    }


def _ds(day: str, rows=None, source: str = "OK") -> dict:
    return {
        "as_of": day,
        "source_status": [{"name": "candidates", "status": source, "as_of": day}],
        "candidates": [_row(A, A_NAME, rank=1), _row(B, B_NAME, rank=2)] if rows is None else rows,
    }


def _week() -> list[dict]:
    return [_ds(day) for day in SESSIONS]


def _deltas(datasets: list[dict]) -> list[dict]:
    return [build_focus_delta(prev, cur) for prev, cur in zip(datasets, datasets[1:])]


def _classes(delta: dict) -> dict[str, dict]:
    return {item["security_code"]: item for item in delta["securities"]}


def _focuses(persistence: dict) -> dict[str, dict]:
    return {item["security_code"]: item for item in persistence["focuses"]}


def _focus(persistence, code):
    focuses = _focuses(persistence)
    assert code in focuses, f"expected {code} in focuses, got {sorted(focuses)}"
    return focuses[code]


def _assert_no_removed(deltas: list[dict]) -> None:
    for delta in deltas:
        for item in delta["securities"]:
            assert item["classification"] != REMOVED, (delta["previous"]["as_of"], delta["current"]["as_of"], item)


def _assert_no_regression_flag(persistence: dict) -> None:
    for item in persistence["focuses"]:
        assert item["evidence_date_regressed"] is False, item


# --- 正常 ---------------------------------------------------------------------


def test_clean_week_is_continued_in_delta_and_exact_in_persistence():
    week = _week()
    for delta in _deltas(week):
        assert delta["status"] == STATUS_OK
        assert {code: item["classification"] for code, item in _classes(delta).items()} == {
            A: CONTINUED,
            B: CONTINUED,
        }
    persistence = build_focus_persistence(week, sessions=SESSIONS)
    focuses = _focuses(persistence)
    assert set(focuses) == {A, B}
    for item in focuses.values():
        assert item["observed_days"] == 5
        assert item["consecutive_sessions"] == 5
        assert item["consecutive_sessions_status"] == "EXACT"
        assert item["evidence_unchanged_since_observation"] == SESSIONS[0]
    assert persistence["data_gap_days"] == []
    _assert_no_regression_flag(persistence)


# --- 欠損：途中の日 -------------------------------------------------------------


def _gap_source_error(week):
    week[2] = _ds(SESSIONS[2], source="ERROR")


def _gap_candidates_missing(week):
    del week[2]["candidates"]


def _gap_candidates_not_list(week):
    week[2]["candidates"] = None


def _gap_non_object_entry(week):
    week[2]["candidates"].append("broken-entry")


@pytest.mark.parametrize(
    "make_gap",
    [_gap_source_error, _gap_candidates_missing, _gap_candidates_not_list, _gap_non_object_entry],
    ids=["source_error", "candidates_missing", "candidates_not_list", "non_object_entry"],
)
def test_mid_week_data_gap_is_never_removal_and_run_is_only_a_lower_bound(make_gap):
    week = _week()
    make_gap(week)
    deltas = _deltas(week)
    _assert_no_removed(deltas)
    # 欠損日に触れる2つの比較は、全体が UNKNOWN（銘柄を分類しない）
    for delta in deltas[1:3]:
        assert delta["status"] == STATUS_UNKNOWN
        assert delta["securities"] == []
        assert delta["counts"] is None
    # 欠損日に触れない比較は通常どおり
    for delta in (deltas[0], deltas[3]):
        assert delta["status"] == STATUS_OK
        assert {item["classification"] for item in delta["securities"]} == {CONTINUED}

    persistence = build_focus_persistence(week, sessions=SESSIONS)
    assert persistence["data_gap_days"] == [SESSIONS[2]]
    focuses = _focuses(persistence)
    assert set(focuses) == {A, B}
    for item in focuses.values():
        # 欠損日で継続が途切れたと確定しない（下限値として扱う）
        assert item["consecutive_sessions_status"] == "LOWER_BOUND_DATA_GAP"
        assert item["consecutive_sessions"] == 2
        assert item["observed_days"] == 4
    _assert_no_regression_flag(persistence)


def test_absent_day_in_list_is_a_gap_in_persistence_and_delta_never_removes():
    week = _week()
    del week[2]  # 11-26 の dataset 自体がない
    deltas = _deltas(week)
    _assert_no_removed(deltas)
    persistence = build_focus_persistence(week, sessions=SESSIONS)
    assert persistence["data_gap_days"] == [SESSIONS[2]]
    for item in _focuses(persistence).values():
        assert item["consecutive_sessions_status"] == "LOWER_BOUND_DATA_GAP"
    _assert_no_regression_flag(persistence)


def test_conflicting_copies_of_one_day_are_a_gap_not_a_non_selection():
    week = _week()
    other = _ds(SESSIONS[2], rows=[_row(B, B_NAME, rank=1)])  # 同じ日の食い違う写し（A がない）
    persistence = build_focus_persistence(week + [other], sessions=SESSIONS)
    assert persistence["data_gap_days"] == [SESSIONS[2]]
    focus_a = _focus(persistence, A)
    assert focus_a["consecutive_sessions_status"] == "LOWER_BOUND_DATA_GAP"
    assert focus_a["observed_days"] == 4
    _assert_no_regression_flag(persistence)


# --- 欠損：最新の日 -------------------------------------------------------------


@pytest.mark.parametrize(
    "latest",
    [
        _ds(SESSIONS[-1], source="STALE"),
        {"as_of": SESSIONS[-1], "source_status": [{"name": "candidates", "status": "OK", "as_of": SESSIONS[-1]}]},
        _ds(SESSIONS[-1], rows=[_row(A, A_NAME), "broken-entry"]),
    ],
    ids=["source_not_ok", "candidates_missing", "non_object_entry"],
)
def test_unusable_latest_day_neither_removes_nor_claims_current_focus(latest):
    week = _week()
    week[-1] = latest
    last = _deltas(week)[-1]
    assert last["status"] == STATUS_UNKNOWN
    assert last["securities"] == []
    persistence = build_focus_persistence(week, sessions=SESSIONS)
    assert persistence["latest_session_usable"] is False
    assert persistence["focuses"] == []  # 継続・固定化の主張をしない
    assert SESSIONS[-1] in persistence["data_gap_days"]


def test_codeless_row_on_latest_day_blocks_delta_but_keeps_verified_focus():
    week = _week()
    week[-1]["candidates"].append({"company_name": "コード不明"})
    last = _deltas(week)[-1]
    assert last["status"] == STATUS_UNKNOWN  # 不在を証明できないので REMOVED/ADDED を出さない
    assert last["securities"] == []
    focuses = _focuses(build_focus_persistence(week, sessions=SESSIONS))
    assert set(focuses) == {A, B}
    assert all(item["consecutive_sessions_status"] == "EXACT" for item in focuses.values())


# --- 欠損：同じ候補の行はあるが検証できない -------------------------------------


@pytest.mark.parametrize(
    "mutate",
    [
        lambda row: row.update(status="STALE"),
        lambda row: row.pop("last_researched_at"),
        lambda row: row.update(last_researched_at="not-a-date"),
    ],
    ids=["stale_status", "evidence_date_missing", "evidence_date_invalid"],
)
def test_present_but_unverified_row_today_is_unknown_not_removed(mutate):
    week = _week()
    mutate(week[-1]["candidates"][0])  # A の行は残っている
    last = _classes(_deltas(week)[-1])
    assert last[A]["classification"] == UNKNOWN
    assert last[A]["unknown_reason"] == NOT_VERIFIED_CURRENT
    assert last[B]["classification"] == CONTINUED
    persistence = build_focus_persistence(week, sessions=SESSIONS)
    focuses = _focuses(persistence)
    assert A not in focuses  # 検証できない日は注目として主張しない
    assert focuses[B]["consecutive_sessions"] == 5
    assert focuses[B]["consecutive_sessions_status"] == "EXACT"
    _assert_no_regression_flag(persistence)


def test_present_but_unverified_row_mid_week_never_becomes_removed_or_regressed():
    week = _week()
    week[3]["candidates"][0].pop("last_researched_at")  # 11-27 の A だけ根拠日付が欠ける
    deltas = _deltas(week)
    _assert_no_removed(deltas)
    for delta in deltas[2:4]:
        assert _classes(delta)[A]["classification"] == UNKNOWN
    persistence = build_focus_persistence(week, sessions=SESSIONS)
    focus_a = _focus(persistence, A)
    assert focus_a["observed_days"] == 4
    assert focus_a["evidence_date_regressed"] is False
    assert focus_a["evidence_last_changed_observed_on"] is None


# --- 根拠が比較できない・曖昧 ---------------------------------------------------


@pytest.mark.parametrize("reasons", [[], [{"factor_type": "momentum"}], None])
def test_incomparable_reasons_are_unknown_in_delta_and_not_a_persistence_anomaly(reasons):
    week = _week()
    week[-1]["candidates"][0]["reasons"] = reasons
    last = _classes(_deltas(week)[-1])
    assert last[A]["classification"] == UNKNOWN
    assert last[A]["unknown_reason"] == EVIDENCE_UNAVAILABLE
    persistence = build_focus_persistence(week, sessions=SESSIONS)
    focus_a = _focus(persistence, A)
    assert focus_a["evidence_date_regressed"] is False
    assert focus_a["evidence_last_changed_observed_on"] is None


def test_ambiguous_evidence_date_does_not_fabricate_unchanged_or_changed_history():
    week = _week()
    week[3]["candidates"].append(_row(A, A_NAME, rank=3, last="2026-11-25"))  # 11-27 に A の行が2つ
    deltas = _deltas(week)
    _assert_no_removed(deltas)
    assert _classes(deltas[2])[A]["unknown_reason"] == EVIDENCE_AMBIGUOUS
    assert _classes(deltas[3])[A]["unknown_reason"] == EVIDENCE_AMBIGUOUS
    persistence = build_focus_persistence(week, sessions=SESSIONS)
    focus_a = _focus(persistence, A)
    assert focus_a["evidence_unchanged_since_observation"] is None  # 曖昧な日をまたいで「変化なし」と言わない
    assert focus_a["evidence_last_changed_observed_on"] is None
    assert focus_a["evidence_date_regressed"] is False
    assert {"code": "EVIDENCE_DATE_UNAVAILABLE", "as_of": SESSIONS[3], "security_code": A} in persistence["anomalies"]


# --- 矛盾 ---------------------------------------------------------------------


def test_identity_conflict_today_is_unknown_and_not_a_focus_claim():
    week = _week()
    week[-1]["candidates"].append(_row(A, "別の社名", rank=3))
    last = _classes(_deltas(week)[-1])
    assert last[A]["classification"] == UNKNOWN
    assert last[A]["classification"] != REMOVED
    focuses = _focuses(build_focus_persistence(week, sessions=SESSIONS))
    assert A not in focuses
    assert focuses[B]["consecutive_sessions_status"] == "EXACT"


# --- 境界・対照（本当に消えた／本当に戻った場合は確定値が出る） ----------------


def test_real_absence_is_removed_in_delta_and_breaks_run_exactly():
    week = _week()
    week[-1] = _ds(SESSIONS[-1], rows=[_row(B, B_NAME, rank=1)])  # A の行そのものがない
    last = _classes(_deltas(week)[-1])
    assert last[A]["classification"] == REMOVED
    assert last[B]["classification"] == CONTINUED
    focuses = _focuses(build_focus_persistence(week, sessions=SESSIONS))
    assert A not in focuses
    assert focuses[B]["consecutive_sessions"] == 5


def test_real_one_day_absence_then_return_gives_exact_short_run():
    week = _week()
    week[3] = _ds(SESSIONS[3], rows=[_row(B, B_NAME, rank=1)])  # 11-27 は A が本当にいない
    deltas = _deltas(week)
    assert _classes(deltas[2])[A]["classification"] == REMOVED
    assert _classes(deltas[3])[A]["classification"] == "ADDED"
    focus_a = _focuses(build_focus_persistence(week, sessions=SESSIONS))[A]
    assert focus_a["consecutive_sessions"] == 1
    assert focus_a["consecutive_sessions_status"] == "EXACT"
    assert focus_a["observed_days"] == 4


def test_empty_list_on_latest_day_is_not_confirmed_removal_in_delta():
    week = _week()
    week[-1] = _ds(SESSIONS[-1], rows=[])
    last = _deltas(week)[-1]
    assert last["status"] == STATUS_UNKNOWN  # 検証済み注目が0件の日は差分を確定しない
    assert last["securities"] == []
    persistence = build_focus_persistence(week, sessions=SESSIONS)
    assert persistence["latest_session_usable"] is True  # 選定なしの有効な日
    assert persistence["focuses"] == []


def test_only_real_dates_raise_the_regression_flag():
    week = _week()
    week[-1]["candidates"][0]["last_researched_at"] = "2026-11-10"  # 根拠日付が実際に過去へ戻る
    last = _classes(_deltas(week)[-1])
    assert last[A]["classification"] == EVIDENCE_CHANGED
    focus_a = _focuses(build_focus_persistence(week, sessions=SESSIONS))[A]
    assert focus_a["evidence_date_regressed"] is True


def test_without_calendar_nothing_is_claimed_as_a_consecutive_run():
    week = _week()
    del week[2]
    for item in build_focus_persistence(week)["focuses"]:
        assert item["consecutive_sessions"] is None
        assert item["consecutive_sessions_status"] == "UNKNOWN_NO_CALENDAR"


# --- 副作用・決定性 -------------------------------------------------------------


def test_inputs_not_mutated_and_both_results_deterministic():
    week = _week()
    week[2] = _ds(SESSIONS[2], source="ERROR")
    snapshot = copy.deepcopy(week)
    first = (_deltas(week), build_focus_persistence(week, sessions=SESSIONS))
    second = (_deltas(week), build_focus_persistence(week, sessions=SESSIONS))
    assert week == snapshot
    assert json.dumps(first, sort_keys=True, ensure_ascii=False) == json.dumps(second, sort_keys=True, ensure_ascii=False)
    for delta in first[0]:
        assert delta["assessment"] == "NOT_ASSESSED"
    assert first[1]["assessment"] == "NOT_ASSESSED"
