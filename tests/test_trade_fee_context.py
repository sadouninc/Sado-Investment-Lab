"""Tests for the read-only trade fee context (#1059). Synthetic fixtures only."""

from __future__ import annotations

import json
import sqlite3

import pytest

from scripts.import_sbi_executions import SCHEMA as SBI_SCHEMA
from scripts.trade_fee_context import (
    CONTRACT_CURRENCY_NOTE,
    LOT_CONFIRMED,
    LOT_COST_UNKNOWN,
    LOT_INVALID,
    STATUS_COMPLETE,
    STATUS_EMPTY,
    STATUS_PARTIAL,
    STATUS_REJECTED,
    summarize_trade_fee_context,
)


def execution(row_id, quantity=100, fee=0.0, tax=0.0, **extra):
    row = {"id": row_id, "quantity": quantity, "fee": fee, "tax": tax}
    row.update(extra)
    return row


def lot(open_id, close_id, quantity=100, gross=10000.0, **extra):
    row = {
        "open_execution_id": open_id,
        "close_execution_id": close_id,
        "quantity": quantity,
        "gross_pnl": gross,
        "security_code": "9999",
        "security_name": "合成銘柄",
        "close_date": "2026-11-30",
    }
    row.update(extra)
    return row


def test_confirmed_lot_counts_explicit_fee_and_tax():
    result = summarize_trade_fee_context(
        [execution(1, fee=100, tax=10), execution(2, fee=200, tax=20)],
        [lot(1, 2, gross=5000)],
    )
    assert result["status"] == STATUS_COMPLETE
    assert result["read_only"] is True
    assert result["currency"] == CONTRACT_CURRENCY_NOTE
    item = result["lots"][0]
    assert item["status"] == LOT_CONFIRMED
    assert item["fee"] == pytest.approx(300)
    assert item["tax"] == pytest.approx(30)
    assert item["allocated_costs"] == pytest.approx(330)
    assert item["net_pnl"] == pytest.approx(4670)
    assert result["totals"]["net_pnl"] == pytest.approx(4670)
    assert result["counts"] == {LOT_CONFIRMED: 1, LOT_COST_UNKNOWN: 0, LOT_INVALID: 0}


def test_explicit_zero_fee_is_confirmed():
    result = summarize_trade_fee_context(
        [execution(1, fee=0, tax=0), execution(2, fee=0, tax=0)], [lot(1, 2, gross=800)]
    )
    assert result["lots"][0]["status"] == LOT_CONFIRMED
    assert result["lots"][0]["net_pnl"] == pytest.approx(800)


@pytest.mark.parametrize(
    "open_cost, close_cost, expected_unknown",
    [
        ({"fee": None}, {}, ["open.fee"]),
        ({}, {"tax": None}, ["close.tax"]),
        ({"fee": None, "tax": None}, {"fee": None}, ["open.fee", "open.tax", "close.fee"]),
    ],
)
def test_missing_fee_or_tax_is_unknown_not_zero(open_cost, close_cost, expected_unknown):
    result = summarize_trade_fee_context(
        [execution(1, fee=100, tax=10) | open_cost, execution(2, fee=100, tax=10) | close_cost],
        [lot(1, 2, gross=5000)],
    )
    item = result["lots"][0]
    assert item["status"] == LOT_COST_UNKNOWN
    assert item["unknown_fields"] == expected_unknown
    assert item["net_pnl"] is None
    assert item["allocated_costs"] is None
    assert item["gross_pnl"] == pytest.approx(5000)
    assert result["status"] == STATUS_PARTIAL
    assert result["totals"]["confirmed_lot_count"] == 0
    assert result["totals"]["net_pnl"] == 0


def test_partial_totals_exclude_unknown_lots():
    result = summarize_trade_fee_context(
        [
            execution(1, fee=100, tax=0),
            execution(2, fee=100, tax=0),
            execution(3, fee=None, tax=0),
            execution(4, fee=50, tax=0),
        ],
        [lot(1, 2, gross=1000), lot(3, 4, gross=999999)],
    )
    assert result["status"] == STATUS_PARTIAL
    assert result["counts"][LOT_CONFIRMED] == 1
    assert result["counts"][LOT_COST_UNKNOWN] == 1
    assert result["totals"]["gross_pnl"] == pytest.approx(1000)
    assert result["totals"]["net_pnl"] == pytest.approx(800)
    assert "not zero" in result["totals"]["scope"]


def test_partial_close_allocates_costs_pro_rata():
    # Same pro-rata rule as build_closed_trades.py: cost * lot_qty / execution_qty.
    result = summarize_trade_fee_context(
        [execution(1, quantity=300, fee=300, tax=30), execution(2, quantity=100, fee=90, tax=9)],
        [lot(1, 2, quantity=100, gross=2000)],
    )
    item = result["lots"][0]
    assert item["fee"] == pytest.approx(100 + 90)
    assert item["tax"] == pytest.approx(10 + 9)
    assert item["net_pnl"] == pytest.approx(2000 - 209)


def test_allocated_costs_column_is_not_trusted():
    # closed_trades.allocated_costs is built with (fee or 0); it must not hide unknowns.
    result = summarize_trade_fee_context(
        [execution(1, fee=None), execution(2)],
        [lot(1, 2, gross=100, allocated_costs=0.0, net_pnl=100.0)],
    )
    assert result["lots"][0]["status"] == LOT_COST_UNKNOWN
    assert result["lots"][0]["net_pnl"] is None


def test_duplicate_execution_rejects_summary():
    result = summarize_trade_fee_context(
        [execution(1), execution(1), execution(2)], [lot(1, 2)]
    )
    assert result["status"] == STATUS_REJECTED
    assert result["totals"] is None
    assert result["lots"] == []
    assert any(p.startswith("DUPLICATE_EXECUTION") for p in result["problems"])


def test_duplicate_lot_pair_rejects_summary():
    result = summarize_trade_fee_context([execution(1), execution(2)], [lot(1, 2), lot(1, 2)])
    assert result["status"] == STATUS_REJECTED
    assert any(p.startswith("DUPLICATE_LOT") for p in result["problems"])


def test_mixed_currency_rejects_summary():
    result = summarize_trade_fee_context(
        [execution(1, currency="JPY"), execution(2, currency="USD")], [lot(1, 2)]
    )
    assert result["status"] == STATUS_REJECTED
    assert result["currency"] is None
    assert result["totals"] is None
    assert any("CURRENCY_MISMATCH" in p for p in result["problems"])


def test_partial_currency_presence_rejects_summary():
    result = summarize_trade_fee_context(
        [execution(1, currency="USD"), execution(2)], [lot(1, 2)]
    )
    assert result["status"] == STATUS_REJECTED
    assert any("CURRENCY_MISMATCH" in p for p in result["problems"])


def test_single_explicit_currency_is_reported():
    result = summarize_trade_fee_context(
        [execution(1, currency="jpy"), execution(2, currency="JPY")], [lot(1, 2)]
    )
    assert result["status"] == STATUS_COMPLETE
    assert result["currency"] == "JPY"


@pytest.mark.parametrize(
    "executions, lots, reason",
    [
        ([execution(1)], [lot(1, 2)], "close_execution_missing"),
        ([execution(2)], [lot(1, 2)], "open_execution_missing"),
        ([execution(1)], [lot(1, 1)], "same_open_and_close_execution"),
        ([execution(1), execution(2)], [lot(1, 2, quantity=0)], "invalid_lot_quantity"),
        ([execution(1), execution(2)], [lot(1, 2, gross=None)], "gross_pnl_missing_or_invalid"),
        ([execution(1), execution(2)], [lot(1, 2, gross="nan")], "gross_pnl_missing_or_invalid"),
        ([execution(1, quantity=50), execution(2)], [lot(1, 2)], "lot_quantity_exceeds_open_execution"),
        ([execution(1), execution(2, quantity=0)], [lot(1, 2)], "close_execution_invalid_quantity"),
        ([execution(1, fee=-1), execution(2)], [lot(1, 2)], "open_negative_fee"),
        ([execution(1), execution(2, tax=float("inf"))], [lot(1, 2)], "close_tax_not_finite"),
        ([execution(1, fee="NaN"), execution(2)], [lot(1, 2)], "open_fee_not_finite"),
    ],
)
def test_contradictions_mark_lot_invalid(executions, lots, reason):
    result = summarize_trade_fee_context(executions, lots)
    item = result["lots"][0]
    assert item["status"] == LOT_INVALID
    assert reason in item["reasons"]
    assert item["net_pnl"] is None
    assert result["status"] == STATUS_PARTIAL


def test_invalid_lot_does_not_hide_other_lots():
    result = summarize_trade_fee_context(
        [execution(1), execution(2), execution(3, fee=-5), execution(4)],
        [lot(1, 2, gross=300), lot(3, 4, gross=700)],
    )
    assert [item["status"] for item in result["lots"]] == [LOT_CONFIRMED, LOT_INVALID]
    assert result["totals"]["net_pnl"] == pytest.approx(300)


def test_negative_tax_is_allowed_as_explicit_value():
    result = summarize_trade_fee_context(
        [execution(1, tax=-15), execution(2)], [lot(1, 2, gross=100)]
    )
    assert result["lots"][0]["status"] == LOT_CONFIRMED
    assert result["lots"][0]["net_pnl"] == pytest.approx(115)


def test_boundary_full_close_with_float_noise():
    result = summarize_trade_fee_context(
        [execution(1, quantity=0.3, fee=3), execution(2, quantity=0.1 + 0.2, fee=3)],
        [lot(1, 2, quantity=0.30000000000000004, gross=10)],
    )
    assert result["lots"][0]["status"] == LOT_CONFIRMED
    assert result["lots"][0]["net_pnl"] == pytest.approx(4)


def test_empty_input():
    result = summarize_trade_fee_context([], [])
    assert result["status"] == STATUS_EMPTY
    assert result["lots"] == []
    assert result["totals"]["confirmed_lot_count"] == 0


def test_invalid_execution_id_rejects_summary():
    result = summarize_trade_fee_context([execution(None), execution(2)], [lot(1, 2)])
    assert result["status"] == STATUS_REJECTED
    assert "EXECUTION_ID_INVALID" in result["problems"]


def test_reads_canonical_sqlite_rows_without_writing():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(SBI_SCHEMA)
    for row_id, side, fee in ((1, "BUY", 110.0), (2, "SELL", None)):
        db.execute(
            """INSERT INTO executions (id, source_file, source_row, fingerprint, trade_date,
               side, security_name, quantity, price, fee, tax, raw_json, imported_at)
               VALUES (?, 'synthetic.csv', ?, ?, '2026-11-30', ?, '合成銘柄', 100, 1000,
               ?, 0, '{}', '2026-11-30T00:00:00')""",
            (row_id, row_id, f"fp{row_id}", side, fee),
        )
    db.execute(
        """INSERT INTO closed_trades (open_execution_id, close_execution_id, security_name,
           position_side, open_date, close_date, quantity, open_price, close_price,
           gross_pnl, allocated_costs, net_pnl, holding_days)
           VALUES (1, 2, '合成銘柄', 'LONG', '2026-11-29', '2026-11-30', 100, 1000, 1010,
           1000, 110, 890, 1)"""
    )
    before = db.total_changes
    result = summarize_trade_fee_context(
        db.execute("SELECT * FROM executions").fetchall(),
        db.execute("SELECT * FROM closed_trades").fetchall(),
    )
    assert db.total_changes == before
    assert result["currency"] == CONTRACT_CURRENCY_NOTE
    assert result["lots"][0]["status"] == LOT_COST_UNKNOWN
    assert result["lots"][0]["unknown_fields"] == ["close.fee"]


def test_open_execution_overallocated_across_lots_is_invalid():
    # Rei review 6128579115 P2: two lots draw 200 from a 100-share opening execution.
    result = summarize_trade_fee_context(
        [execution(1, fee=100, tax=10), execution(2), execution(3)],
        [lot(1, 2), lot(1, 3)],
    )
    assert [item["status"] for item in result["lots"]] == [LOT_INVALID, LOT_INVALID]
    assert all("open_execution_overallocated" in item["reasons"] for item in result["lots"])
    assert result["status"] == STATUS_PARTIAL
    assert result["totals"]["allocated_costs"] == 0
    assert result["totals"]["confirmed_lot_count"] == 0


def test_close_execution_overallocated_across_lots_is_invalid():
    result = summarize_trade_fee_context(
        [execution(1), execution(2), execution(3, fee=90)],
        [lot(1, 3), lot(2, 3)],
    )
    assert all(item["status"] == LOT_INVALID for item in result["lots"])
    assert all("close_execution_overallocated" in item["reasons"] for item in result["lots"])


def test_partial_closes_summing_exactly_to_execution_stay_confirmed():
    result = summarize_trade_fee_context(
        [execution(1, quantity=300, fee=300), execution(2, fee=10), execution(3, quantity=200, fee=20)],
        [lot(1, 2, quantity=100, gross=1000), lot(1, 3, quantity=200, gross=2000)],
    )
    assert [item["status"] for item in result["lots"]] == [LOT_CONFIRMED, LOT_CONFIRMED]
    # 300 + 10 + 20: each execution's fee is allocated exactly once in total.
    assert result["totals"]["allocated_costs"] == pytest.approx(330)
    assert result["status"] == STATUS_COMPLETE


def test_overallocated_execution_does_not_hide_unrelated_lots():
    result = summarize_trade_fee_context(
        [execution(1), execution(2), execution(3), execution(4), execution(5)],
        [lot(1, 2), lot(1, 3), lot(4, 5, gross=500)],
    )
    assert [item["status"] for item in result["lots"]] == [LOT_INVALID, LOT_INVALID, LOT_CONFIRMED]
    assert result["totals"]["net_pnl"] == pytest.approx(500)


@pytest.mark.parametrize(
    "open_extra, close_extra, lot_extra, reason",
    [
        ({"security_code": "8001"}, {"security_code": "9999"}, {}, "open_security_code_mismatch"),
        ({"security_code": "9999"}, {"security_code": "8001"}, {}, "close_security_code_mismatch"),
        ({"account": "特定"}, {"account": "一般"}, {"account": "特定"}, "close_account_mismatch"),
    ],
)
def test_lot_and_execution_identity_mismatch_is_invalid(open_extra, close_extra, lot_extra, reason):
    result = summarize_trade_fee_context(
        [execution(1, **open_extra), execution(2, **close_extra)], [lot(1, 2, **lot_extra)]
    )
    assert result["lots"][0]["status"] == LOT_INVALID
    assert reason in result["lots"][0]["reasons"]


def test_identity_is_not_checked_when_one_side_is_blank():
    result = summarize_trade_fee_context(
        [execution(1, security_code=None), execution(2, security_code="9999")],
        [lot(1, 2, account=None)],
    )
    assert result["lots"][0]["status"] == LOT_CONFIRMED


def test_non_ascii_digit_id_rejects_without_crashing():
    result = summarize_trade_fee_context([execution("²"), execution(2)], [lot(1, 2)])
    assert result["status"] == STATUS_REJECTED
    assert "EXECUTION_ID_INVALID" in result["problems"]


# --- #1174: technical limit on numbers -------------------------------------------------

@pytest.mark.parametrize("field,value", [
    ("gross", "1e400"), ("gross", "1e15"), ("gross", "1." + "1" * 28),
    ("quantity", "1e9999999"), ("quantity", "1e5000"),
])
def test_extreme_lot_value_is_invalid_without_inf_and_other_lots_continue(field, value):
    bad = lot(1, 2, **({"gross": value} if field == "gross" else {"quantity": value}))
    good = lot(3, 4)
    result = summarize_trade_fee_context([execution(1), execution(2), execution(3), execution(4)], [bad, good])
    statuses = {(row["open_execution_id"], row["status"]) for row in result["lots"]}
    assert (1, LOT_INVALID) in statuses and (3, LOT_CONFIRMED) in statuses
    assert result["totals"]["confirmed_lot_count"] == 1
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("value,reason", [
    ("1e400", "open_fee_out_of_range"), ("1e15", "open_fee_out_of_range"),
    ("1." + "1" * 28, "open_fee_out_of_range"),  # finite values beyond the technical limit
    ("Infinity", "open_fee_not_finite"), ("NaN", "open_fee_not_finite"),
])
def test_extreme_execution_fee_marks_lot_invalid_with_accurate_reason(value, reason):
    result = summarize_trade_fee_context([execution(1, fee=value), execution(2)], [lot(1, 2)])
    assert result["lots"][0]["status"] == LOT_INVALID
    assert result["lots"][0]["reasons"] == [reason]
    json.dumps(result, allow_nan=False)


def test_values_just_under_the_limit_are_unchanged():
    result = summarize_trade_fee_context([execution(1, fee=999.5), execution(2)],
                                         [lot(1, 2, gross=999999999999999.0)])
    assert result["lots"][0]["status"] == LOT_CONFIRMED
    assert result["lots"][0]["gross_pnl"] == 999999999999999.0


# --- #1179: technical lower bound for non-zero numbers ------------------------------------

def test_review_repro_tiny_execution_quantity_does_not_stop_the_summary():
    # Rei PR #1177 review 6130044002: exec quantity 1e-9999999 with lot quantity 1e-12 raised
    # decimal.Overflow in share = quantity / exec_qty and stopped the whole summary.
    result = summarize_trade_fee_context(
        [execution(1, quantity="1e-9999999"), execution(2), execution(3), execution(4)],
        [lot(1, 2, quantity="1e-12"), lot(3, 4)],
    )
    statuses = {row["open_execution_id"]: row["status"] for row in result["lots"]}
    assert statuses == {1: LOT_INVALID, 3: LOT_CONFIRMED}
    assert "open_execution_invalid_quantity" in result["lots"][0]["reasons"]
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("value", ["1e-9999999", "1e-500", "1e-13", "9.99e-13", "-1e-13"])
def test_tiny_non_zero_fee_is_out_of_range(value):
    result = summarize_trade_fee_context([execution(1, fee=value), execution(2)], [lot(1, 2)])
    assert result["lots"][0]["status"] == LOT_INVALID
    assert result["lots"][0]["reasons"] == ["open_fee_out_of_range"]
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("value", ["1e-500", "1e-13"])
def test_tiny_lot_quantity_is_invalid_and_other_lots_continue(value):
    result = summarize_trade_fee_context([execution(i) for i in (1, 2, 3, 4)], [lot(1, 2, quantity=value), lot(3, 4)])
    statuses = {row["open_execution_id"]: row["status"] for row in result["lots"]}
    assert statuses == {1: LOT_INVALID, 3: LOT_CONFIRMED}
    json.dumps(result, allow_nan=False)


def test_lower_bound_boundary_and_zero_are_unchanged():
    at_bound = summarize_trade_fee_context([execution(1, fee="1e-12"), execution(2)], [lot(1, 2)])
    assert at_bound["lots"][0]["status"] == LOT_CONFIRMED
    zero = summarize_trade_fee_context([execution(1, fee=0), execution(2, tax="0")], [lot(1, 2)])
    assert zero["lots"][0]["status"] == LOT_CONFIRMED and zero["lots"][0]["fee"] == 0.0
