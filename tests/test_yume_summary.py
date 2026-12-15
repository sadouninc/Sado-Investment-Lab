"""#1530 E3: 公開用の要約（yume-summary-v1）に出さない項目が混ざらないこと。合成データのみ。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1530 7733620309（👑Owner 判断 案A）。
出さない項目: 約定値・取得単価・銘柄ごとの評価額などの金額の絶対値・日足（OHLC）・指値。
"""
from __future__ import annotations

import csv
import json
from datetime import date
from decimal import Decimal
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


def test_rates_match_ledger(ledger):
    summary = sm.build_summary(ledger)
    initial = Decimal(str(ledger["start"]["initial_cash_jpy"]))
    for row, out in zip(ledger["daily"], summary["daily"], strict=True):
        total = Decimal(str(row["total_jpy"]))
        bench = Decimal(str(row["benchmark_value_jpy"]))
        assert out["return_rate"] == pytest.approx(float(total / initial - 1), abs=1e-6)
        assert out["benchmark_return_rate"] == pytest.approx(float(bench / initial - 1), abs=1e-6)
        assert out["cash_ratio"] == pytest.approx(float(Decimal(str(row["cash_jpy"])) / total), abs=1e-6)
        assert out["excess_return_rate"] == pytest.approx(out["return_rate"] - out["benchmark_return_rate"], abs=2e-6)
        assert out["total_jpy"] == round(row["total_jpy"])
    for holding, out in zip(ledger["holdings"], summary["holdings"], strict=True):
        assert out["return_rate"] == pytest.approx(holding["value_jpy"] / holding["cost_jpy"] - 1, abs=1e-6)


def test_notes_state_assumptions(ledger):
    notes = sm.build_summary(ledger)["notes"]
    assert any("配当・税 未計上" in note for note in notes)
    assert any("指値約定は日足" in note for note in notes)


def test_unknown_ledger_summary_is_valid():
    empty = yl._empty_ledger(date(2026, 12, 15), ["BENCHMARK_MISSING"])
    summary = sm.build_summary(empty)
    jsonschema.validate(summary, SCHEMA)
    assert summary["status"] == "UNKNOWN"
    assert summary["daily"] == [] and summary["start"] is None


def test_guard_stops_forbidden_key():
    with pytest.raises(sm.PublishGuardError, match="close"):
        sm.assert_publishable({"holdings": [{"code": "9001", "close": 1000}]})


def test_guard_runs_inside_build(ledger, monkeypatch):
    original = sm._holding

    def leaky(holding):
        return original(holding) | {"average_cost": holding["average_cost"]}

    monkeypatch.setattr(sm, "_holding", leaky)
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
