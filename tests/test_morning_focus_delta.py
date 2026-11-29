from __future__ import annotations

import copy
import json

import pytest

from scripts.morning_focus_delta import (
    ADDED,
    CONTINUED,
    EVIDENCE_AMBIGUOUS,
    EVIDENCE_CHANGED,
    EVIDENCE_UNAVAILABLE,
    IDENTITY_CONFLICT,
    IDENTITY_MISMATCH,
    NOT_VERIFIED_CURRENT,
    NOT_VERIFIED_PREVIOUS,
    REMOVED,
    SNAPSHOT_DATE_UNKNOWN,
    SNAPSHOT_INCOMPLETE,
    SNAPSHOT_NOT_VERIFIED,
    SNAPSHOT_ORDER_INVALID,
    STATUS_OK,
    STATUS_UNKNOWN,
    UNKNOWN,
    build_focus_delta,
)

PREV = "2026-11-26"
CUR = "2026-11-27"


def _reason(key: str, ref: str = "ref:a", value: float = 1.0) -> dict:
    return {
        "factor_type": "momentum",
        "factor_key": key,
        "value_numeric": value,
        "value_text": None,
        "contribution": 0.5,
        "polarity": "POSITIVE",
        "source_reference": ref,
    }


def _row(code: str, name: str, *, rank: int = 1, researched: str = PREV, status: str = "CURRENT", reasons=None) -> dict:
    return {
        "security_code": code,
        "company_name": name,
        "rank": rank,
        "total_priority": 10.0 - rank,
        "status": status,
        "last_researched_at": researched,
        "reasons": [_reason("k1")] if reasons is None else reasons,
    }


def _dataset(as_of: str, rows: list[dict], source_status: str = "OK") -> dict:
    return {
        "as_of": as_of,
        "source_status": [{"name": "candidates", "status": source_status, "as_of": as_of}],
        "candidates": rows,
    }


def _by_code(result: dict) -> dict[str, dict]:
    return {item["security_code"]: item for item in result["securities"]}


def test_added_removed_continued_and_evidence_changed():
    previous = _dataset(
        PREV,
        [
            _row("8035", "東京エレクトロン", rank=1),
            _row("6857", "アドバンテスト", rank=2),
            _row("6920", "レーザーテック", rank=3),
        ],
    )
    current = _dataset(
        CUR,
        [
            _row("8035", "東京エレクトロン", rank=2),  # same evidence, rank moved
            _row("6857", "アドバンテスト", rank=1, researched=CUR, reasons=[_reason("k1"), _reason("k2", "ref:b")]),
            _row("7735", "SCREENホールディングス", rank=3, researched=CUR),
        ],
    )
    result = build_focus_delta(previous, current)
    assert result["status"] == STATUS_OK
    items = _by_code(result)
    assert items["8035"]["classification"] == CONTINUED
    assert items["6857"]["classification"] == EVIDENCE_CHANGED
    changes = items["6857"]["evidence_changes"]
    assert changes["last_researched_at_changed"] is True
    assert [r["factor_key"] for r in changes["reasons_added"]] == ["k2"]
    assert changes["reasons_removed"] == []
    assert items["6857"]["current_evidence"]["evidence_refs"] == ["ref:a", "ref:b"]
    assert items["6920"]["classification"] == REMOVED
    assert items["6920"]["previous_evidence"]["evidence_refs"] == ["ref:a"]
    assert items["7735"]["classification"] == ADDED
    assert result["counts"] == {ADDED: 1, REMOVED: 1, CONTINUED: 1, EVIDENCE_CHANGED: 1, UNKNOWN: 0}
    assert result["assessment"] == "NOT_ASSESSED"


def test_rank_change_alone_is_not_evidence_change_and_no_rank_is_emitted():
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン", rank=1)])
    current = _dataset(CUR, [_row("8035", "東京エレクトロン", rank=5)])
    result = build_focus_delta(previous, current)
    assert _by_code(result)["8035"]["classification"] == CONTINUED
    serialized = json.dumps(result, ensure_ascii=False)
    for forbidden in ('"rank"', "BUY", "SELL", "HOLD"):
        assert forbidden not in serialized


def test_contribution_change_is_not_evidence_change():
    changed = _reason("k1")
    changed["contribution"] = 9.9
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン")])
    current = _dataset(CUR, [_row("8035", "東京エレクトロン", reasons=[changed])])
    assert _by_code(build_focus_delta(previous, current))["8035"]["classification"] == CONTINUED


def test_reason_order_does_not_matter():
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン", reasons=[_reason("a"), _reason("b")])])
    current = _dataset(CUR, [_row("8035", "東京エレクトロン", reasons=[_reason("b"), _reason("a")])])
    assert _by_code(build_focus_delta(previous, current))["8035"]["classification"] == CONTINUED


def test_stale_row_today_is_unknown_not_removed():
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン"), _row("6857", "アドバンテスト", rank=2)])
    current = _dataset(
        CUR,
        [_row("8035", "東京エレクトロン"), _row("6857", "アドバンテスト", rank=2, status="STALE")],
    )
    item = _by_code(build_focus_delta(previous, current))["6857"]
    assert item["classification"] == UNKNOWN
    assert item["unknown_reason"] == NOT_VERIFIED_CURRENT


def test_unverified_row_previous_day_is_unknown_not_added():
    previous = _dataset(
        PREV, [_row("8035", "東京エレクトロン"), _row("6857", "アドバンテスト", rank=2, researched="2026-11-27")]
    )  # researched after previous as_of => not verified
    current = _dataset(CUR, [_row("8035", "東京エレクトロン"), _row("6857", "アドバンテスト", rank=2)])
    item = _by_code(build_focus_delta(previous, current))["6857"]
    assert item["classification"] == UNKNOWN
    assert item["unknown_reason"] == NOT_VERIFIED_PREVIOUS


@pytest.mark.parametrize(
    "prev_ds, cur_ds, reason",
    [
        (_dataset(PREV, []), _dataset(CUR, [_row("8035", "東京エレクトロン")]), SNAPSHOT_NOT_VERIFIED),
        (
            _dataset(PREV, [_row("8035", "東京エレクトロン")]),
            _dataset(CUR, [_row("8035", "東京エレクトロン")], source_status="STALE"),
            SNAPSHOT_NOT_VERIFIED,
        ),
        (None, _dataset(CUR, [_row("8035", "東京エレクトロン")]), SNAPSHOT_DATE_UNKNOWN),
        (
            _dataset("2026/11/26", [_row("8035", "東京エレクトロン")]),
            _dataset(CUR, [_row("8035", "東京エレクトロン")]),
            SNAPSHOT_DATE_UNKNOWN,
        ),
        (
            _dataset(CUR, [_row("8035", "東京エレクトロン")]),
            _dataset(CUR, [_row("8035", "東京エレクトロン")]),
            SNAPSHOT_ORDER_INVALID,
        ),
        (
            _dataset(CUR, [_row("8035", "東京エレクトロン")]),
            _dataset(PREV, [_row("8035", "東京エレクトロン")]),
            SNAPSHOT_ORDER_INVALID,
        ),
    ],
)
def test_unavailable_or_unordered_snapshot_makes_whole_delta_unknown(prev_ds, cur_ds, reason):
    result = build_focus_delta(prev_ds, cur_ds)
    assert result["status"] == STATUS_UNKNOWN
    assert result["unknown_reason"] == reason
    assert result["securities"] == []
    assert result["counts"] is None


def test_company_name_change_between_days_is_identity_mismatch():
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン")])
    current = _dataset(CUR, [_row("8035", "東京エレクトロン株式会社")])
    item = _by_code(build_focus_delta(previous, current))["8035"]
    assert item["classification"] == UNKNOWN
    assert item["unknown_reason"] == IDENTITY_MISMATCH


def test_conflicting_code_on_one_day_is_identity_conflict():
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン"), _row("6857", "アドバンテスト", rank=2)])
    current = _dataset(
        CUR,
        [
            _row("8035", "東京エレクトロン"),
            _row("6857", "アドバンテスト", rank=2),
            _row("6857", "別会社", rank=3),
        ],
    )
    item = _by_code(build_focus_delta(previous, current))["6857"]
    assert item["classification"] == UNKNOWN
    assert item["unknown_reason"] == IDENTITY_CONFLICT


@pytest.mark.parametrize(
    "reasons",
    [
        None,
        "not-a-list",
        [],
        [{}],
        [{"factor_type": "x"}],
        [{"factor_type": "x", "factor_key": "  "}],
        [{"factor_type": "x", "factor_key": "y", "value_numeric": float("nan")}],
        ["bad"],
    ],
)
def test_incomparable_evidence_is_unknown(reasons):
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン")])
    row = _row("8035", "東京エレクトロン")
    if reasons is None:
        del row["reasons"]
    else:
        row["reasons"] = reasons
    current = _dataset(CUR, [row])
    item = _by_code(build_focus_delta(previous, current))["8035"]
    assert item["classification"] == UNKNOWN
    assert item["unknown_reason"] == EVIDENCE_UNAVAILABLE


def test_duplicate_rows_with_different_evidence_are_ambiguous():
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン")])
    current = _dataset(
        CUR,
        [_row("8035", "東京エレクトロン"), _row("8035", "東京エレクトロン", rank=2, reasons=[_reason("other")])],
    )
    item = _by_code(build_focus_delta(previous, current))["8035"]
    assert item["classification"] == UNKNOWN
    assert item["unknown_reason"] == EVIDENCE_AMBIGUOUS


def test_inputs_not_mutated_and_output_order_independent():
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン"), _row("6857", "アドバンテスト", rank=2)])
    current = _dataset(CUR, [_row("6857", "アドバンテスト", rank=1), _row("7735", "SCREEN", rank=2)])
    snapshot = (json.dumps(previous, sort_keys=True), json.dumps(current, sort_keys=True))
    result = build_focus_delta(previous, current)
    assert (json.dumps(previous, sort_keys=True), json.dumps(current, sort_keys=True)) == snapshot
    reordered_prev = copy.deepcopy(previous)
    reordered_prev["candidates"].reverse()
    reordered_cur = copy.deepcopy(current)
    reordered_cur["candidates"].reverse()
    assert build_focus_delta(reordered_prev, reordered_cur) == result
    assert [item["security_code"] for item in result["securities"]] == ["6857", "7735", "8035"]


@pytest.mark.parametrize("bad_entry", ["not-a-row", None, {"security_code": "bad", "company_name": "X"}, {}])
@pytest.mark.parametrize("day", ["previous", "current"])
def test_malformed_candidate_entry_makes_delta_unknown_not_removed(bad_entry, day):
    # Rei P1 regression: previous A,B / current A + malformed entry must not report B as REMOVED.
    previous = _dataset(PREV, [_row("8035", "東京エレクトロン"), _row("6857", "アドバンテスト", rank=2)])
    current = _dataset(CUR, [_row("8035", "東京エレクトロン")])
    target = previous if day == "previous" else current
    target["candidates"].append(bad_entry)
    result = build_focus_delta(previous, current)
    assert result["status"] == STATUS_UNKNOWN
    assert result["unknown_reason"] == SNAPSHOT_INCOMPLETE
    assert result["securities"] == []
    assert result["counts"] is None
