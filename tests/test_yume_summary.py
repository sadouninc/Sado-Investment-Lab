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


def _pct(value: Decimal, places: str) -> float:
    return float((value * 100).quantize(Decimal(places), rounding="ROUND_HALF_EVEN"))


def test_rates_match_ledger(ledger):
    """🎐リン判断 #1588 7861261034: 累計損益率は小数1桁の％、現金比率は整数の％、円は出さない。"""
    summary = sm.build_summary(ledger)
    initial = Decimal(str(ledger["start"]["initial_cash_jpy"]))
    for row, out in zip(ledger["daily"], summary["daily"], strict=True):
        total = Decimal(str(row["total_jpy"]))
        bench = Decimal(str(row["benchmark_value_jpy"]))
        assert set(out) == {"date", "status", "cum_return_pct", "topix_cum_return_pct", "cash_ratio_pct"}
        assert out["cum_return_pct"] == _pct(total / initial - 1, "0.1")
        assert out["topix_cum_return_pct"] == _pct(bench / initial - 1, "0.1")
        assert out["cash_ratio_pct"] == int(_pct(Decimal(str(row["cash_jpy"])) / total, "1"))
        assert isinstance(out["cash_ratio_pct"], int)
    for holding, out in zip(ledger["holdings"], summary["holdings"], strict=True):
        ratio = Decimal(str(holding["value_jpy"])) / Decimal(str(holding["cost_jpy"]))
        assert out["return_pct"] == _pct(ratio - 1, "0.1")


def test_no_yen_amount_in_daily(ledger):
    summary = sm.build_summary(ledger)
    assert all("total_jpy" not in row for row in summary["daily"])
    with pytest.raises(sm.PublishGuardError, match="total_jpy"):
        sm.assert_publishable({"daily": [{"total_jpy": 4000000}]})


# --- 逆算テスト（🎐リン判断 #1588 7861261034 の 4）---------------------------------------------
# ❤️レイ P2-1 の手順（約定日の前後の現金の差 ÷ 約定数量）を、丸めの幅を考えた区間で行う。
# 攻撃者が知っているもの: 要約・初期資金（契約 v1 で公開）・費用率 0.10%。
# 現金は約定のない日には変わらないので、同じ区間の日は全部の範囲を重ねて（積集合）狭める。
FEE = Decimal("0.001")
MIN_UNCERTAINTY = Decimal("0.05")  # 約定値の ±5%


def _cash_bounds(row: dict, initial: Decimal, total_half: Decimal, cash_half: Decimal, old: bool) -> tuple[Decimal, Decimal]:
    if old:  # 変更前の出力（total_jpy 円単位・cash_ratio 小数6桁）
        total = Decimal(str(row["total_jpy"]))
        ratio = Decimal(str(row["cash_ratio"]))
    else:
        total = initial * (1 + Decimal(str(row["cum_return_pct"])) / 100)
        ratio = Decimal(row["cash_ratio_pct"]) / 100
    lo_total, hi_total = total - total_half, total + total_half
    return max(Decimal(0), lo_total * (ratio - cash_half)), hi_total * (ratio + cash_half)


def _price_intervals(summary: dict, initial: Decimal, total_half: Decimal, cash_half: Decimal, old: bool = False):
    fills = {o["fill_date"]: o for o in summary["orders"] if o["fill_date"]}
    assert len(fills) == sum(1 for o in summary["orders"] if o["fill_date"]), "1日1件の約定を前提にした fixture"
    segments: list[tuple[Decimal, Decimal]] = [(initial, initial)]  # 運用開始前の現金は初期資金ちょうど
    fill_order: list[dict] = []
    for row in summary["daily"]:
        lo, hi = _cash_bounds(row, initial, total_half, cash_half, old)
        if row["date"] in fills:
            segments.append((lo, hi))
            fill_order.append(fills[row["date"]])
        else:
            prev_lo, prev_hi = segments[-1]
            if len(segments) == 1:  # 開始日より前に約定のない日は初期資金のまま
                continue
            segments[-1] = (max(prev_lo, lo), min(prev_hi, hi))
    result = {}
    for index, order in enumerate(fill_order):
        before, after = segments[index], segments[index + 1]
        delta_lo, delta_hi = after[0] - before[1], after[1] - before[0]
        quantity = Decimal(order["fill_quantity"])
        if order["side"] == "BUY":
            lo, hi = -delta_hi / (quantity * (1 + FEE)), -delta_lo / (quantity * (1 + FEE))
        else:
            lo, hi = delta_lo / (quantity * (1 - FEE)), delta_hi / (quantity * (1 - FEE))
        result[order["decision_id"]] = (lo, hi)
    return result


def test_fill_price_cannot_be_recovered_within_5pct(ledger):
    """要約だけから約定値を推定したときの不確かさが、約定値の ±5% より小さくならない（＝逆算できない）。"""
    summary = sm.build_summary(ledger)
    initial = Decimal(str(ledger["start"]["initial_cash_jpy"]))
    intervals = _price_intervals(summary, initial, initial * Decimal("0.0005"), Decimal("0.005"))
    truth = {fill["decision_id"]: Decimal(str(fill["price"])) for fill in ledger["fills"]}
    assert set(intervals) == set(truth)
    for decision_id, (lo, hi) in intervals.items():
        price = truth[decision_id]
        assert lo <= price <= hi, (decision_id, lo, price, hi)  # 区間の作り方が正しい
        assert (hi - lo) / 2 >= price * MIN_UNCERTAINTY, (decision_id, lo, price, hi)


def test_old_granularity_was_recoverable(ledger):
    """テストが効いていることの確認: 変更前の粒度（円単位の評価額・小数6桁の現金比率）なら ±5% 以内に絞れる。"""
    summary = sm.build_summary(ledger)
    initial = Decimal(str(ledger["start"]["initial_cash_jpy"]))
    old_daily = []
    for row in ledger["daily"]:
        total = Decimal(str(row["total_jpy"]))
        ratio = (Decimal(str(row["cash_jpy"])) / total).quantize(Decimal("0.000001"))
        old_daily.append({"date": row["date"], "total_jpy": int(total.quantize(Decimal(1))), "cash_ratio": float(ratio)})
    old = summary | {"daily": old_daily}
    intervals = _price_intervals(old, initial, Decimal("0.5"), Decimal("0.0000005"), old=True)
    truth = {fill["decision_id"]: Decimal(str(fill["price"])) for fill in ledger["fills"]}
    for decision_id, (lo, hi) in intervals.items():
        price = truth[decision_id]
        assert lo <= price <= hi
        assert (hi - lo) / 2 < price * Decimal("0.01")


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
