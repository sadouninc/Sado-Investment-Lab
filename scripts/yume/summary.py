"""#1530 E3: 💰ユメの台帳（yume-ledger-v1）→ 公開用の要約（yume-summary-v1）。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1530 7733620309（👑Owner 判断 案A: 計算は非公開・公開は要約だけ）。

公開してよい項目だけを **許可リスト** で取り出す。日足（OHLC）と約定の明細（約定値・約定代金・
取得単価・銘柄ごとの評価額）は、取得元 Yahoo の規約（#1253）が未決のため出さない。
出さない項目が混ざらないことは ``assert_publishable`` で最後にもう一度確かめる（混ざっていたら
例外にして、要約を書かない）。

公開する項目（❤️レイ P2-1 への🎐リン判断 #1588 7861261034 で、円の絶対値を出さず粒度を粗くした）:
- 日々の累計損益率（``cum_return_pct``、初期資金比の％を小数1桁）と TOPIX（1306）の累計損益率
  （``topix_cum_return_pct``、同じ丸め）、現金比率（``cash_ratio_pct``、整数の％）。評価額の円は出さない
- 注文ごとの状態と約定日・約定数量（指値・約定値は出さない）
- 保有銘柄ごとの損益率（``return_pct``、小数1桁の％。株数・取得単価・評価額は出さない）
- 「配当・税 未計上」「指値約定は日足からの仮定」の注記、計算に使った日足の最終日

丸めは「要約だけから約定値を推定したときの不確かさが、約定値の ±5% より小さくならない」ことを
合成 fixture のテスト（tests/test_yume_summary.py の逆算テスト）で確かめる。

仮想運用であり、実資金・実発注・投資助言ではない。
"""
from __future__ import annotations

import argparse
import json
import sys
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

OUTPUT_SCHEMA = "yume-summary-v1"
LEDGER_SCHEMA = "yume-ledger-v1"
CONTRACT = "docs/platform/yume-virtual-trading-v1.md"
BENCHMARK_CODE = "1306"

NOTES = (
    "配当・税 未計上（契約 v1 §4.6）",
    "指値約定は日足の高値・安値に指値が届いたことを約定とみなす仮定であり、実際の市場で約定したことの保証ではない（契約 v1 §4.9）",
    "費用は売買代金に対して片道 0.10% の仮定（契約 v1 §4.4）",
    "TOPIX 比較は、運用開始の取引日の始値で初期資金の全額を 1306 に入れた場合（費用込み）",
    "日足と約定の明細（約定値・取得単価・銘柄ごとの評価額）と評価額の円は公開しない（取得元の規約 #1253 が未決）。率は逆算を防ぐため粗く丸める（累計損益率・保有銘柄の損益率は小数1桁の％、現金比率は整数の％）",
    "status が OK でない日の値は確定値ではない（日足の欠け・結果を決められない注文がある）",
    "仮想運用であり、実資金・実発注・投資助言ではない",
)

# 要約のどこにも現れてはいけないキー（台帳にはある）。許可リストで作るので通常は入らないが、
# 将来の変更で混ざったときに書き出す前に止める。
FORBIDDEN_KEYS = frozenset(
    {
        "price",
        "limit_price",
        "limit_price_basis",
        "reserve_price",
        "start_price",
        "average_cost",
        "cost_jpy",
        "notional_jpy",
        "cash_change_jpy",
        "value_jpy",
        "holdings_value_jpy",
        "reservation_jpy",
        "reserved_jpy",
        "usable_cash_before_jpy",
        "close",
        "open",
        "high",
        "low",
        "units",
        "post_fill_extreme",
        "range_low",
        "range_high",
        "benchmark_value_jpy",
        "cash_jpy",
        "initial_cash_jpy",
        "excess_vs_benchmark_jpy",
        "total_jpy",
    }
)

# 🎐リン判断 #1588 7861261034: 累計損益率・保有銘柄の損益率は小数1桁の％、現金比率は整数の％。
RETURN_PCT_PLACES = Decimal("0.1")
CASH_PCT_PLACES = Decimal(1)
HUNDRED = Decimal(100)


class InputError(ValueError):
    """台帳の形が違う（要約を作れない）。"""


class PublishGuardError(RuntimeError):
    """要約に出さない項目が混ざっている（書き出さない）。"""


def _dec(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return Decimal(str(value))


def _return_pct(value: Decimal | None) -> float | None:
    """率（0.0123）→ 小数1桁の％（1.2）。"""
    if value is None:
        return None
    rounded = (value * HUNDRED).quantize(RETURN_PCT_PLACES, rounding=ROUND_HALF_EVEN)
    return float(rounded) + 0.0  # -0.0 を 0.0 にそろえる


def _cash_pct(value: Decimal | None) -> int | None:
    """率（0.9243）→ 整数の％（92）。"""
    if value is None:
        return None
    return int((value * HUNDRED).quantize(CASH_PCT_PLACES, rounding=ROUND_HALF_EVEN))


def _ratio(numerator: Decimal | None, denominator: Decimal | None) -> Decimal | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def _daily(row: dict[str, Any], initial: Decimal | None) -> dict[str, Any]:
    total = _dec(row.get("total_jpy"))
    cash = _dec(row.get("cash_jpy"))
    bench = _dec(row.get("benchmark_value_jpy"))
    ret = _ratio(total, initial)
    ret = ret - 1 if ret is not None else None
    bench_ret = _ratio(bench, initial)
    bench_ret = bench_ret - 1 if bench_ret is not None else None
    return {
        "date": row["date"],
        "status": row["status"],
        "cum_return_pct": _return_pct(ret),
        "topix_cum_return_pct": _return_pct(bench_ret),
        "cash_ratio_pct": _cash_pct(_ratio(cash, total)),
    }


def _order(order: dict[str, Any], fill: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "decision_id": order["decision_id"],
        "side": order["side"],
        "code": order["code"],
        "quantity": order["quantity"],
        "order_type": order["order_type"],
        "status": order["status"],
        "effective_from": order.get("effective_from"),
        "closed_on": order.get("closed_on"),
        "fill_date": fill["date"] if fill else None,
        "fill_quantity": fill["quantity"] if fill else None,
    }


def _holding(holding: dict[str, Any]) -> dict[str, Any]:
    value = _dec(holding.get("value_jpy"))
    cost = _dec(holding.get("cost_jpy"))
    ret = _ratio(value, cost)
    return {
        "code": holding["code"],
        "status": "OK" if ret is not None else "UNKNOWN",
        "return_pct": _return_pct(ret - 1) if ret is not None else None,
    }


def build_summary(ledger: Any) -> dict[str, Any]:
    """台帳から公開用の要約を作る（許可リストの項目だけ）。"""
    if not isinstance(ledger, dict) or ledger.get("schema") != LEDGER_SCHEMA:
        raise InputError(f"ledger must have schema {LEDGER_SCHEMA!r}")
    for key in ("status", "status_reasons", "as_of", "market_data_as_of", "orders", "fills", "holdings", "daily"):
        if key not in ledger:
            raise InputError(f"ledger is missing {key!r}")
    start = ledger.get("start")
    initial = _dec(start.get("initial_cash_jpy")) if isinstance(start, dict) else None
    fills = {fill["decision_id"]: fill for fill in ledger["fills"]}
    benchmark = ledger.get("benchmark")
    summary = {
        "schema": OUTPUT_SCHEMA,
        "contract": CONTRACT,
        "status": ledger["status"],
        "status_reasons": list(ledger["status_reasons"]),
        "as_of": ledger["as_of"],
        "market_data_as_of": ledger["market_data_as_of"],
        "notes": list(NOTES),
        "start": (
            {
                "decision_id": start["decision_id"],
                "start_date": start["start_date"],
                "start_trading_day": start["start_trading_day"],
            }
            if isinstance(start, dict)
            else None
        ),
        "benchmark": (
            {
                "code": BENCHMARK_CODE,
                "start_day": benchmark.get("start_day"),
                "status": benchmark.get("status"),
            }
            if isinstance(benchmark, dict)
            else None
        ),
        "daily": [_daily(row, initial) for row in ledger["daily"]],
        "orders": [_order(order, fills.get(order["decision_id"])) for order in ledger["orders"]],
        "holdings": [_holding(holding) for holding in ledger["holdings"]],
    }
    assert_publishable(summary)
    return summary


def assert_publishable(value: Any, path: str = "$") -> None:
    """出さないキーが1つでもあれば ``PublishGuardError``。"""
    if isinstance(value, dict):
        for key, child in value.items():
            if key in FORBIDDEN_KEYS:
                raise PublishGuardError(f"forbidden key in summary: {path}.{key}")
            assert_publishable(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            assert_publishable(child, f"{path}[{index}]")


def dumps(summary: dict[str, Any]) -> str:
    return json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ledger", required=True, type=Path, help="yume-ledger-v1（非公開の明細つき台帳）")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        summary = build_summary(json.loads(args.ledger.read_text(encoding="utf-8")))
    except (InputError, PublishGuardError, KeyError, TypeError, json.JSONDecodeError, OSError) as exc:
        print(f"yume summary failed: {exc}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(dumps(summary), encoding="utf-8")
    print(f"status={summary['status']} days={len(summary['daily'])} orders={len(summary['orders'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
