"""#1530 E3: 公開用の要約（yume-summary-v1）に出さない項目が混ざらないこと。合成データのみ。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1530 7733620309（👑Owner 判断 案A）。
出さない項目: 約定値・取得単価・銘柄ごとの評価額などの金額の絶対値・日足（OHLC）・指値。
🎐リン判断 #1588 7865787615 (E): 日々の成績の数値（累計損益率・TOPIX 比較・現金比率・保有銘柄の損益率）も出さない。
"""
from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

import jsonschema
import pytest

from scripts.yume import ledger as yl
from scripts.yume import summary as sm
from tests.test_yume_run_daily import FIXTURE, FakeGitHub, FakeProvider, _comments, _run

REPO = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((REPO / "data" / "contracts" / "yume-summary-v1.schema.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ledger(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("ledger")
    _run(tmp, get=FakeGitHub(_comments()), provider=FakeProvider())
    return json.loads((tmp / "private" / "ledger.json").read_text(encoding="utf-8"))


QUANTITY_KEYS = {"quantity", "fill_quantity"}  # 株数は公開してよい（偶然の一致を除くため比べない）


def _numbers(value) -> list[float]:
    if isinstance(value, bool):
        return []
    if isinstance(value, (int, float)):
        return [float(value)]
    if isinstance(value, dict):
        return [n for key, child in value.items() if key not in QUANTITY_KEYS for n in _numbers(child)]
    if isinstance(value, list):
        return [n for child in value for n in _numbers(child)]
    return []


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for child in value.values() for k in _keys(child)}
    if isinstance(value, list):
        return {k for child in value for k in _keys(child)}
    return set()


def _secret_values(ledger: dict) -> set[float]:
    """要約に現れてはいけない値: 日足・指値・約定値・約定代金・費用・取得単価・銘柄ごとの評価額・予約額。"""
    values: set[float] = set()
    for path in (FIXTURE / "prices").glob("*.csv"):
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                values.update(float(row[key]) for key in ("Open", "High", "Low", "Close"))
    for fill in ledger["fills"]:
        values.update(float(fill[key]) for key in ("price", "notional_jpy", "cost_jpy"))
        values.add(abs(float(fill["cash_change_jpy"])))
    for order in ledger["orders"]:
        for key in ("limit_price", "limit_price_basis", "reserve_price", "reservation_jpy"):
            if order[key] is not None:
                values.add(float(order[key]))
    for holding in ledger["holdings"]:
        values.update(float(holding[key]) for key in ("cost_jpy", "average_cost", "close", "value_jpy"))
    for row in ledger["daily"]:
        for key in ("cash_jpy", "holdings_value_jpy", "benchmark_value_jpy", "reserved_jpy"):
            if row[key] is not None:
                values.add(float(row[key]))
                values.add(float(round(row[key])))
    values.add(float(ledger["benchmark"]["start_price"]))
    values.discard(0.0)  # 0（予約なしなど）は秘密の値ではなく、損益率 0.0% と偶然一致するだけ
    return values


def test_ledger_fixture_has_details(ledger):
    """前提: 台帳には明細がある（要約で消えていることを確かめる意味がある）。"""
    assert len(ledger["fills"]) == 3
    assert ledger["holdings"]


def test_summary_has_no_forbidden_keys(ledger):
    summary = sm.build_summary(ledger)
    assert not _keys(summary) & sm.FORBIDDEN_KEYS


def test_summary_has_no_price_or_amount_values(ledger):
    summary = sm.build_summary(ledger)
    leaked = set(_numbers(summary)) & _secret_values(ledger)
    assert not leaked, leaked


def test_summary_schema_rejects_extra_fields(ledger):
    summary = sm.build_summary(ledger)
    jsonschema.validate(summary, SCHEMA)
    summary["orders"][0]["limit_price"] = 480
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(summary, SCHEMA)


PRICE_DERIVED_KEYS = {"cum_return_pct", "topix_cum_return_pct", "cash_ratio_pct", "return_pct"}


def test_no_price_derived_numbers(ledger):
    """(E): 要約にある数値は、💰ユメが #1531 に書いた株数と件数だけ（価格から作った数値が無い）。"""
    summary = sm.build_summary(ledger)
    assert set(summary) == {
        "schema", "contract", "status", "status_reasons", "as_of", "market_data_as_of", "notes",
        "start", "order_counts", "orders",
    }
    assert PRICE_DERIVED_KEYS <= sm.FORBIDDEN_KEYS
    assert not _keys(summary) & PRICE_DERIVED_KEYS
    assert not {"daily", "holdings", "benchmark"} & set(summary)

    def numeric_paths(value, path="$"):
        if isinstance(value, bool):
            return []
        if isinstance(value, (int, float)):
            return [path]
        if isinstance(value, dict):
            return [p for key, child in value.items() for p in numeric_paths(child, f"{path}.{key}")]
        if isinstance(value, list):
            return [p for child in value for p in numeric_paths(child, f"{path}[]")]
        return []

    allowed = {"$.orders[].quantity", "$.orders[].fill_quantity", "$.order_counts.total"}
    paths = set(numeric_paths(summary))
    extra = {p for p in paths - allowed if not p.startswith("$.order_counts.by_status.")}
    assert not extra, extra


def test_order_quantities_match_public_decisions(ledger):
    """約定数量は注文数量（#1531 で公開済み）と同じで、価格から決まる値ではない（fixture に分割なし）。"""
    summary = sm.build_summary(ledger)
    for order in summary["orders"]:
        if order["fill_quantity"] is not None:
            assert order["fill_quantity"] == order["quantity"]


def test_order_counts(ledger):
    summary = sm.build_summary(ledger)
    assert summary["order_counts"] == {"total": 3, "by_status": {"FILLED": 3}}
    mixed = [{"status": "FILLED"}, {"status": "PENDING"}, {"status": "FILLED"}]
    assert sm._order_counts(mixed) == {"total": 3, "by_status": {"FILLED": 2, "PENDING": 1}}


@pytest.mark.parametrize("key", sorted(PRICE_DERIVED_KEYS | {"total_jpy"}))
def test_guard_stops_price_derived_key(key):
    with pytest.raises(sm.PublishGuardError, match=key):
        sm.assert_publishable({"daily": [{key: 1.2}]})


def test_notes_state_assumptions(ledger):
    notes = sm.build_summary(ledger)["notes"]
    assert any("配当・税 未計上" in note for note in notes)
    assert any("指値約定は日足" in note for note in notes)


def test_notes_do_not_show_english_identifier_for_status(ledger):
    """#1661（⭐️ミナ D-P3-1）: 台帳の状態の注記は日本語で書き、識別子 status を読み手に出さない。"""
    notes = sm.build_summary(ledger)["notes"]
    assert "台帳の状態が確定（OK）でないときは確定値ではない（日足の欠け・結果を決められない注文がある）" in notes
    assert not any(note.startswith("status") or "status が" in note for note in notes)
    assert len(notes) == len(sm.NOTES) == 7


def test_unknown_ledger_summary_is_valid():
    empty = yl._empty_ledger(date(2026, 12, 15), ["BENCHMARK_MISSING"])
    summary = sm.build_summary(empty)
    jsonschema.validate(summary, SCHEMA)
    assert summary["status"] == "UNKNOWN"
    assert summary["orders"] == [] and summary["start"] is None
    assert summary["order_counts"] == {"total": 0, "by_status": {}}


def test_guard_stops_forbidden_key():
    with pytest.raises(sm.PublishGuardError, match="close"):
        sm.assert_publishable({"orders": [{"code": "9001", "close": 1000}]})


def test_guard_runs_inside_build(ledger, monkeypatch):
    original = sm._order

    def leaky(order, fill):
        return original(order, fill) | {"price": fill["price"] if fill else None}

    monkeypatch.setattr(sm, "_order", leaky)
    with pytest.raises(sm.PublishGuardError):
        sm.build_summary(ledger)


def test_wrong_schema_rejected():
    with pytest.raises(sm.InputError):
        sm.build_summary({"schema": "yume-decisions-v1"})


def test_cli(tmp_path, ledger):
    source = tmp_path / "ledger.json"
    source.write_text(json.dumps(ledger), encoding="utf-8")
    out = tmp_path / "summary.json"
    assert sm.main(["--ledger", str(source), "--output", str(out)]) == 0
    jsonschema.validate(json.loads(out.read_text(encoding="utf-8")), SCHEMA)
    assert sm.main(["--ledger", str(tmp_path / "missing.json"), "--output", str(out)]) == 2
