"""#1175 S1: corporate actions table (synthetic fixtures only).

担当: 🪐ソラ（SORA_SCHEDULED）
"""
from __future__ import annotations

import copy
import json
from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest

from scripts import corporate_actions as ca

D = date.fromisoformat


def row(**overrides):
    base = {
        "security_code": "9999",
        "action_type": "SPLIT",
        "effective_date": "2026-04-01",
        "ex_rights_date": "2026-03-30",
        "ratio_from": 1,
        "ratio_to": 5,
        "evidence_type": "PRIMARY_SOURCE",
        "evidence_url": "https://example.invalid/disclosure/9999-split",
        "evidence_checked_at": "2026-12-01T10:00:00+09:00",
        "recorded_by": "synthetic-recorder",
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def table(*rows):
    return ca.load_corporate_actions({"schema_version": 1, "actions": list(rows)})


# --- 調整係数 ---------------------------------------------------------------

def test_one_to_five_split_multiplies_quantity_and_divides_unit_cost():
    t = table(row())
    factor, status = t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01"))
    assert factor == Fraction(5)
    assert status == ca.STATUS_ADJUSTED
    assert ca.adjust_quantity(100, factor) == 500
    assert ca.adjust_unit_cost(5000, factor) == 1000
    assert ca.adjust_unit_cost("1234.5", factor) == Fraction("246.9")


def test_consecutive_splits_multiply():
    t = table(
        row(),
        row(effective_date="2026-10-01", ex_rights_date="2026-09-29", ratio_from=1, ratio_to=2,
            evidence_url="https://example.invalid/disclosure/9999-split-2"),
    )
    result = t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01"))
    assert result.factor == Fraction(10)
    assert result.status == ca.STATUS_ADJUSTED
    assert result.applied_rows == (0, 1)
    # 1回目の後に取得したロットは2回目だけ
    assert t.adjustment_factor("9999", D("2026-05-01"), D("2026-12-01")).factor == Fraction(2)


def test_reverse_split_reduces_quantity_and_raises_unit_cost():
    t = table(row(action_type="REVERSE_SPLIT", ratio_from=10, ratio_to=1))
    factor, status = t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01"))
    assert factor == Fraction(1, 10)
    assert status == ca.STATUS_ADJUSTED
    assert ca.adjust_quantity(1000, factor) == 100
    assert ca.adjust_unit_cost(300, factor) == 3000


@pytest.mark.parametrize(
    "from_date,to_date",
    [
        ("2026-01-10", "2026-03-29"),  # 権利落ち日より前に評価
        ("2026-03-30", "2026-12-01"),  # 権利落ち日以降に取得 → 分割の対象外
        ("2026-06-01", "2026-12-01"),
    ],
)
def test_split_outside_period_is_not_required(from_date, to_date):
    factor, status = table(row()).adjustment_factor("9999", D(from_date), D(to_date))
    assert (factor, status) == (Fraction(1), ca.STATUS_NOT_REQUIRED)


def test_boundary_is_inclusive_on_to_date_and_exclusive_on_from_date():
    t = table(row())
    assert t.adjustment_factor("9999", D("2026-03-29"), D("2026-03-30")).factor == 5
    assert t.adjustment_factor("9999", D("2026-03-30"), D("2026-03-30")).status == ca.STATUS_NOT_REQUIRED


# #1175 S1-fix（❤️レイ P2-1）: 分割・併合は権利落ち日が必須。効力発生日で代用しない。

@pytest.mark.parametrize("action_type,ratio_from,ratio_to", [("SPLIT", 1, 5), ("REVERSE_SPLIT", 10, 1)])
def test_ratio_action_without_ex_rights_date_is_invalid(action_type, ratio_from, ratio_to):
    t = table(row(action_type=action_type, ratio_from=ratio_from, ratio_to=ratio_to, ex_rights_date=None))
    assert not t.actions
    assert t.invalid[0].reasons == ("missing:ex_rights_date",)


@pytest.mark.parametrize("from_date", ["2026-03-30", "2026-03-31", "2026-01-10"])
def test_rei_repro_missing_ex_rights_date_is_unknown_not_adjusted(from_date):
    # SPLIT 1:5、effective 2026-04-01、権利落ち日なし → 効力発生日前に取得したロットは UNKNOWN
    t = table(row(ex_rights_date=None))
    factor, status = t.adjustment_factor("9999", D(from_date), D("2026-04-10"))
    assert (factor, status) == (None, ca.STATUS_UNKNOWN)


def test_missing_ex_rights_date_does_not_affect_lots_acquired_on_or_after_effective_date():
    t = table(row(ex_rights_date=None))
    assert t.adjustment_factor("9999", D("2026-04-01"), D("2026-12-01")).status == ca.STATUS_NOT_REQUIRED
    assert t.adjustment_factor("9999", D("2026-03-01"), D("2026-03-01")).status == ca.STATUS_NOT_REQUIRED
    assert t.adjustment_factor("1111", D("2026-01-10"), D("2026-12-01")).status == ca.STATUS_NOT_REQUIRED


def test_with_ex_rights_date_only_lots_before_it_are_adjusted():
    t = table(row())  # ex_rights 2026-03-30, effective 2026-04-01
    assert t.adjustment_factor("9999", D("2026-03-27"), D("2026-04-10")) == ca.AdjustmentResult(
        Fraction(5), ca.STATUS_ADJUSTED, (0,)
    )
    for acquired in ("2026-03-30", "2026-03-31"):  # 権利落ち日以降〜効力発生日前の買付は対象外
        assert tuple(t.adjustment_factor("9999", D(acquired), D("2026-04-10"))) == (1, ca.STATUS_NOT_REQUIRED)


def test_non_ratio_action_may_omit_ex_rights_date():
    t = table(row(action_type="CODE_CHANGE", ratio_from=None, ratio_to=None, ex_rights_date=None))
    assert not t.invalid
    assert t.adjustment_factor("9999", D("2026-03-31"), D("2026-04-01")).status == ca.STATUS_UNKNOWN
    assert t.adjustment_factor("9999", D("2026-04-01"), D("2026-12-01")).status == ca.STATUS_NOT_REQUIRED


def test_other_security_is_unaffected():
    factor, status = table(row()).adjustment_factor("1111", D("2026-01-10"), D("2026-12-01"))
    assert (factor, status) == (Fraction(1), ca.STATUS_NOT_REQUIRED)


def test_alphanumeric_code_is_supported():
    t = table(row(security_code="278A", evidence_url="https://example.invalid/278A"))
    assert not t.invalid
    assert t.adjustment_factor("278A", D("2026-01-10"), D("2026-12-01")).factor == 5


@pytest.mark.parametrize("code", ["278a", "12345", "999", " 999", 9999, "", "99-9", "ABCD", "A278"])
def test_bad_security_code_is_invalid(code):
    t = table(row(security_code=code))
    assert not t.actions
    assert "invalid:security_code" in t.invalid[0].reasons or "missing:security_code" in t.invalid[0].reasons


# --- 一次資料と推定の区別 ---------------------------------------------------

def test_broker_reconciled_is_used_but_marked_estimated():
    t = table(row(evidence_type="BROKER_RECONCILED", evidence_url=None))
    assert not t.invalid
    factor, status = t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01"))
    assert factor == 5
    assert status == ca.STATUS_ESTIMATED


def test_mixed_primary_and_broker_reconciled_is_estimated():
    t = table(
        row(),
        row(effective_date="2026-10-01", ex_rights_date="2026-09-29", ratio_to=2,
            evidence_type="BROKER_RECONCILED", evidence_url=None),
    )
    assert t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01")).status == ca.STATUS_ESTIMATED
    # 推定行が期間外なら一次資料だけ → ADJUSTED
    assert t.adjustment_factor("9999", D("2026-01-10"), D("2026-06-01")).status == ca.STATUS_ADJUSTED


def test_primary_source_requires_url():
    t = table(row(evidence_url=None))
    assert t.invalid[0].reasons == ("missing:evidence_url",)


@pytest.mark.parametrize("value", ["UNVERIFIED", "primary_source", ""])
def test_unknown_evidence_type_is_invalid(value):
    assert "invalid:evidence_type" in table(row(evidence_type=value)).invalid[0].reasons


# --- 行単位の INVALID -------------------------------------------------------

@pytest.mark.parametrize(
    "overrides,reason",
    [
        ({"ratio_to": 0}, "invalid:ratio_to"),
        ({"ratio_from": -1}, "invalid:ratio_from"),
        ({"ratio_to": 5.0}, "invalid:ratio_to"),
        ({"ratio_to": float("nan")}, "invalid:ratio_to"),
        ({"ratio_to": True}, "invalid:ratio_to"),
        ({"ratio_to": "5"}, "invalid:ratio_to"),
        ({"ratio_from": 5, "ratio_to": 1}, "invalid:split_ratio_not_increasing"),
        ({"ratio_from": 1, "ratio_to": 1}, "invalid:split_ratio_not_increasing"),
        ({"action_type": "REVERSE_SPLIT", "ratio_from": 1, "ratio_to": 5},
         "invalid:reverse_split_ratio_not_decreasing"),
        ({"ratio_to": None}, "missing:ratio_to"),
        ({"effective_date": "2026-02-30"}, "invalid:effective_date"),
        ({"effective_date": "20260401"}, "invalid:effective_date"),
        ({"effective_date": None}, "missing:effective_date"),
        ({"ex_rights_date": "2026-04-02"}, "invalid:ex_rights_date_after_effective_date"),
        ({"ex_rights_date": "yesterday"}, "invalid:ex_rights_date"),
        ({"action_type": "DIVIDEND"}, "invalid:action_type"),
        ({"evidence_url": "ftp://example.invalid/x"}, "invalid:evidence_url"),
        ({"evidence_checked_at": "2026/12/01"}, "invalid:evidence_checked_at"),
        ({"evidence_checked_at": "2026-12-01T10:00:00"}, "invalid:evidence_checked_at"),
        ({"recorded_by": " "}, "invalid:recorded_by"),
        ({"recorded_by": None}, "missing:recorded_by"),
        ({"reviewed_by": ""}, "invalid:reviewed_by"),
        ({"note": "free text"}, "unknown_fields:note"),
    ],
)
def test_bad_row_is_invalid_with_reason_and_others_stay_valid(overrides, reason):
    good = row(security_code="1111", evidence_url="https://example.invalid/1111")
    t = table(good, row(**overrides))
    assert [a.row_index for a in t.actions] == [0]
    assert len(t.invalid) == 1 and t.invalid[0].row_index == 1
    assert reason in t.invalid[0].reasons
    # 有効な行は使える
    assert t.adjustment_factor("1111", D("2026-01-10"), D("2026-12-01")).factor == 5


def test_non_ratio_action_with_ratio_is_invalid():
    t = table(row(action_type="CODE_CHANGE"))
    assert "invalid:ratio_not_applicable" in t.invalid[0].reasons


def test_non_object_row_is_invalid():
    t = table("not a row", row())
    assert t.invalid[0].reasons == ("row_not_object",)
    assert len(t.actions) == 1


def test_identical_duplicate_rows_are_all_invalid():
    t = table(row(), row())
    assert not t.actions
    expected = ("duplicate:same_code_same_effective_date", "duplicate:same_code_same_boundary_date")
    assert [r.reasons for r in t.invalid] == [expected] * 2
    assert t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01")).status == ca.STATUS_UNKNOWN


def test_conflicting_rows_same_code_same_date_are_all_invalid():
    t = table(row(), row(ratio_to=3))
    assert not t.actions
    assert {r.reasons for r in t.invalid} == {
        ("conflict:same_code_same_effective_date", "conflict:same_code_same_boundary_date")
    }


def test_double_entry_with_only_effective_date_differing_is_invalid():
    # P3-1: 権利落ち日は同じで効力発生日だけ違う二重入力 → 係数が 25 倍にならず INVALID
    t = table(row(), row(effective_date="2026-04-02"))
    assert not t.actions
    assert {r.reasons for r in t.invalid} == {("conflict:same_code_same_boundary_date",)}
    assert t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01")).status == ca.STATUS_UNKNOWN


def test_same_date_different_codes_are_not_duplicates():
    t = table(row(), row(security_code="1111", evidence_url="https://example.invalid/1111"))
    assert len(t.actions) == 2 and not t.invalid


# --- INVALID が絡む期間は UNKNOWN -------------------------------------------

def test_invalid_row_in_period_makes_factor_unknown():
    t = table(row(), row(effective_date="2026-10-01", ex_rights_date="2026-09-29", ratio_to=0))
    result = t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01"))
    assert result.factor is None
    assert result.status == ca.STATUS_UNKNOWN
    assert result.reasons == ("invalid_row:1",)
    # INVALID 行より前の期間だけなら有効行で計算できる
    assert t.adjustment_factor("9999", D("2026-01-10"), D("2026-06-01")).factor == 5


def test_invalid_row_with_unknown_date_affects_whole_period_for_that_code():
    t = table(row(), row(effective_date="bad", ex_rights_date=None))
    assert t.adjustment_factor("9999", D("2020-01-01"), D("2020-02-01")).status == ca.STATUS_UNKNOWN
    assert t.adjustment_factor("1111", D("2020-01-01"), D("2020-02-01")).status == ca.STATUS_NOT_REQUIRED


def test_invalid_row_with_unreadable_code_affects_every_code():
    t = table(row(security_code="??"))
    assert t.adjustment_factor("1111", D("2026-01-10"), D("2026-12-01")).status == ca.STATUS_UNKNOWN


@pytest.mark.parametrize("action_type", ["DELISTING", "CODE_CHANGE", "MERGER"])
def test_non_ratio_action_in_period_is_unknown(action_type):
    t = table(row(action_type=action_type, ratio_from=None, ratio_to=None))
    assert not t.invalid
    factor, status = t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01"))
    assert (factor, status) == (None, ca.STATUS_UNKNOWN)
    assert t.adjustment_factor("9999", D("2026-06-01"), D("2026-12-01")).status == ca.STATUS_NOT_REQUIRED


def test_double_entry_where_one_row_has_ex_rights_equal_to_effective_is_invalid():
    # ❤️レイ P3-A: 行A ex_rights == effective、行B は同じ ex_rights で effective だけ違う → 係数25倍にしない
    t = table(
        row(ex_rights_date="2026-03-30", effective_date="2026-03-30"),
        row(ex_rights_date="2026-03-30", effective_date="2026-04-01"),
    )
    assert not t.actions
    assert {r.reasons for r in t.invalid} == {("conflict:same_code_same_boundary_date",)}
    assert t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01")).status == ca.STATUS_UNKNOWN


def test_non_ratio_actions_same_code_same_day_are_duplicates():
    t = table(
        row(action_type="DELISTING", ratio_from=None, ratio_to=None, ex_rights_date=None),
        row(action_type="DELISTING", ratio_from=None, ratio_to=None, ex_rights_date=None),
    )
    assert not t.actions
    assert {r.reasons for r in t.invalid} == {
        ("duplicate:same_code_same_effective_date", "duplicate:same_code_same_boundary_date")
    }


def test_datetime_period_is_unknown_without_raising():
    from datetime import datetime

    t = table(row())
    result = t.adjustment_factor("9999", datetime(2026, 1, 10, 9, 0), D("2026-12-01"))
    assert (result.factor, result.status, result.reasons) == (None, ca.STATUS_UNKNOWN, ("invalid_period",))
    assert t.adjustment_factor("9999", D("2026-01-10"), datetime(2026, 12, 1)).status == ca.STATUS_UNKNOWN


def test_reversed_period_is_unknown():
    assert table(row()).adjustment_factor("9999", D("2026-12-01"), D("2026-01-01")).status == ca.STATUS_UNKNOWN


# --- 文書全体・ファイル -----------------------------------------------------

@pytest.mark.parametrize(
    "document,error",
    [
        ([], "document_not_object"),
        ({"schema_version": 2, "actions": []}, "unsupported_schema_version"),
        ({"schema_version": True, "actions": []}, "unsupported_schema_version"),
        ({"schema_version": 1}, "actions_not_list"),
        ({"schema_version": 1, "actions": {}}, "actions_not_list"),
    ],
)
def test_bad_document_is_unusable_without_raising(document, error):
    t = ca.load_corporate_actions(document)
    assert error in t.document_errors
    assert t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01")).status == ca.STATUS_UNKNOWN


def test_loader_does_not_mutate_input():
    document = {"schema_version": 1, "actions": [row(), row(ratio_to=0)]}
    snapshot = copy.deepcopy(document)
    ca.load_corporate_actions(document)
    assert document == snapshot


def test_repository_table_is_empty_and_valid():
    path = Path(__file__).resolve().parents[1] / "data" / "reference" / "corporate-actions.json"
    t = ca.load_corporate_actions_file(path)
    assert t.usable and not t.invalid and t.actions == ()
    assert json.loads(path.read_text(encoding="utf-8")) == {"schema_version": 1, "actions": []}


def test_file_with_nan_or_bad_json_is_document_error(tmp_path):
    p = tmp_path / "ca.json"
    p.write_text('{"schema_version":1,"actions":[{"ratio_to": NaN}]}', encoding="utf-8")
    assert ca.load_corporate_actions_file(p).document_errors == ("invalid_json",)
    p.write_text("{", encoding="utf-8")
    assert ca.load_corporate_actions_file(p).document_errors == ("invalid_json",)
    assert ca.load_corporate_actions_file(tmp_path / "missing.json").document_errors == ("file_unreadable",)


def test_json_output_is_finite_and_round_trips():
    t = table(row(), row(security_code="1111", ratio_to=0))
    text = ca.dumps(t)
    data = json.loads(text)
    assert data["actions"][0]["ratio_to"] == 5
    assert data["invalid"][0]["row_index"] == 1
    result = t.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01"))
    assert json.loads(ca.dumps(result)) == {"factor": "5", "status": "ADJUSTED", "applied_rows": [0], "reasons": []}
    rev = table(row(action_type="REVERSE_SPLIT", ratio_from=3, ratio_to=1))
    assert json.loads(ca.dumps(rev.adjustment_factor("9999", D("2026-01-10"), D("2026-12-01"))))["factor"] == "1/3"
    with pytest.raises(ValueError):
        ca.dumps({"x": float("nan")})


def test_unit_cost_and_quantity_reject_float():
    with pytest.raises(TypeError):
        ca.adjust_unit_cost(1000.0, Fraction(5))
    with pytest.raises(TypeError):
        ca.adjust_quantity(0.1, Fraction(5))
    assert ca.adjust_quantity("100", Fraction(5)) == 500


def test_cli_exit_codes(tmp_path, capsys):
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"schema_version": 1, "actions": [row()]}), encoding="utf-8")
    assert ca.main([str(good)]) == 0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_version": 1, "actions": [row(ratio_to=0)]}), encoding="utf-8")
    assert ca.main([str(bad)]) == 1
    out = capsys.readouterr().out.strip().splitlines()
    assert json.loads(out[-1])["invalid"][0]["reasons"] == ["invalid:ratio_to"]
