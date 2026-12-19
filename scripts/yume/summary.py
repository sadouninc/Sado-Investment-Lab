"""#1530 E3: 💰ユメの台帳（yume-ledger-v1）→ 公開用の要約（yume-summary-v1）。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1530 7733620309（👑Owner 判断 案A: 計算は非公開・公開は要約だけ）。

公開してよい項目だけを **許可リスト** で取り出す。日足（OHLC）と約定の明細（約定値・約定代金・
取得単価・銘柄ごとの評価額）は、取得元 Yahoo の規約（#1253）が未決のため出さない。
出さない項目が混ざらないことは ``assert_publishable`` で最後にもう一度確かめる（混ざっていたら
例外にして、要約を書かない）。

公開する項目（🎐リン判断 #1588 7865787615 の (E)。日々の成績の数値は出さない）:
- 注文ごとの ``decision_id``・売買・銘柄・注文数量・注文の種類（いずれも💰ユメが #1531 に公開で
  書いた内容そのもの）と、状態・有効になった日・約定日・約定数量・終わった日
- 状態ごとの件数の集計（``order_counts``）、運用開始日、台帳の ``as_of``・``market_data_as_of``・
  ``status``・``status_reasons``（理由のコード）、注記

日々の累計損益率・TOPIX（1306）比較・現金比率・保有銘柄ごとの損益率は、丸めても区分にしても
約定値を逆算できる（#1588 7861676335・7862727531）ため出さない。成績と明細は非公開側でユメに
届ける。成績の数値の公開は #1253 の結論の後に別 slice で決める。

仮想運用であり、実資金・実発注・投資助言ではない。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

OUTPUT_SCHEMA = "yume-summary-v1"
LEDGER_SCHEMA = "yume-ledger-v1"
CONTRACT = "docs/platform/yume-virtual-trading-v1.md"

NOTES = (
    "配当・税 未計上（契約 v1 §4.6）",
    "指値約定は日足の高値・安値に指値が届いたことを約定とみなす仮定であり、実際の市場で約定したことの保証ではない（契約 v1 §4.9）",
    "費用は売買代金に対して片道 0.10% の仮定（契約 v1 §4.4）",
    "日足と約定の明細（約定値・約定代金・取得単価・銘柄ごとの評価額）は公開しない（取得元の規約 #1253 が未決）",
    "成績の数値（評価額・累計損益率・TOPIX 比較・現金比率・保有銘柄の損益率）は約定値の逆算を防ぐため公開しない。成績と明細は非公開側で計算している（#1588）",
    "status が OK でない台帳は確定値ではない（日足の欠け・結果を決められない注文がある）",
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
        # 🎐リン判断 #1588 7865787615 (E): 日々の価格から作った数値は出さない
        "cum_return_pct",
        "topix_cum_return_pct",
        "cash_ratio_pct",
        "cash_ratio",
        "return_pct",
        "return_rate",
        "excess_return_rate",
    }
)

class InputError(ValueError):
    """台帳の形が違う（要約を作れない）。"""


class PublishGuardError(RuntimeError):
    """要約に出さない項目が混ざっている（書き出さない）。"""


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


def _order_counts(orders: list[dict[str, Any]]) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    for order in orders:
        by_status[order["status"]] = by_status.get(order["status"], 0) + 1
    return {"total": len(orders), "by_status": dict(sorted(by_status.items()))}


def build_summary(ledger: Any) -> dict[str, Any]:
    """台帳から公開用の要約を作る（許可リストの項目だけ）。"""
    if not isinstance(ledger, dict) or ledger.get("schema") != LEDGER_SCHEMA:
        raise InputError(f"ledger must have schema {LEDGER_SCHEMA!r}")
    for key in ("status", "status_reasons", "as_of", "market_data_as_of", "orders", "fills", "holdings", "daily"):
        if key not in ledger:
            raise InputError(f"ledger is missing {key!r}")
    start = ledger.get("start")
    fills = {fill["decision_id"]: fill for fill in ledger["fills"]}
    orders = [_order(order, fills.get(order["decision_id"])) for order in ledger["orders"]]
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
        "order_counts": _order_counts(orders),
        "orders": orders,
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
    print(f"status={summary['status']} orders={summary['order_counts']['total']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
