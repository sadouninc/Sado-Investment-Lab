"""#1569: 💰ユメの1日限りの買い指値と、同じ日の寄り成行の比較値（研究用）。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1569（💰ユメ YR-20261215-02、親 #1530）、
#1571（#1570 レビュー P3 の follow-up：未発注の買い指値と約定数量 0 の扱い）。

台帳（``yume-ledger-v1``、E2 ``scripts/yume/ledger.py`` の出力）と日足 CSV から、
**1日限りの現物買い指値**（``side=BUY``・``order_type=LIMIT``・``effective_from`` =
``valid_until``）ごとに「同じ日・同じ数量を寄り成行で買った場合」との差を出す。
約定した指値だけを集計すると、買えずに上昇を逃した日と、買わずに下落を避けた日が抜けるため、
失効した指値も同じ物差しで並べる。

計算（すべて丸め前の Decimal。費用率は台帳の ``COST_RATE`` = 片道 0.10%、買い費用のみ）:
- 指値側: ``FILLED`` なら 約定数量 ×（当日終値 − 約定値）− 約定代金 × 0.10%。``EXPIRED`` なら 0。
  約定値・約定数量は台帳の ``fills``（CSV の株数の基準）を使う。
- 寄り成行側: 同じ数量 ×（当日終値 − 当日始値）− 始値 × 数量 × 0.10%。
- 比較値 = 指値側 − 寄り成行側（正なら指値のほうが当日終値の評価で良かった）。

判定対象外（比較値を出さず、理由別に件数だけ数える）:
- ``CANCELLED``（取消）、``INSUFFICIENT_CASH``（資金不足）
- データ不足: ``PRICE_MISSING``・``UNKNOWN``、または対象日の始値・終値が日足に無い
- その他: 上記以外の状態（``INVALID_ORDER``・``PENDING`` など）や、台帳の契約にない side・order_type。
  状態ごとの件数も出す。``effective_from`` が null の買い指値（台帳上まだ発注されていない、または
  発注前に止まった）は種類を決められないため ``NOT_PLACED:<status>``、対象日の約定数量の合計が 0 の
  約定は ``FILL_QUANTITY_ZERO`` としてここに入れる
対象外の種類（複数日有効の指値・成行・売り）は判定対象外とは分けて、種類ごとの件数だけ出す。

寄り成行を実際に買えたか（#1577、💰ユメ YR-20261215-03）:
上の比較値は「同じ数量を寄り成行で買えた」前提の理論差。指値の予約額が資金内でも、始値で買う
成行の必要額だけが余力を超える日がある。行ごとに次を足し、理論差（``summary``）とは別に、
実際に成行で買えた行だけの集計（``summary_feasible``）を出す。
- ``open_required_jpy`` = 始値 × 数量 × ``RESERVE_RATE``（1.001、台帳の予約額と同じ式）
- ``usable_cash_before_jpy`` = 台帳の注文の同名の値（予約判定の時点・自分の予約を足す前の使える現金）
- ``open_feasibility``: ``FEASIBLE``（必要額 ≤ 余力）／``INSUFFICIENT``（必要額 > 余力）／
  ``UNKNOWN``（余力が null、または台帳にその値が無い）。``INSUFFICIENT`` と ``UNKNOWN`` は別に数え、
  どちらも ``summary_feasible`` には入れない

これは仮想運用の研究用の比較値であり、正式の台帳・損益・資金には合算しない。投資判断・
売買推奨ではない。日足は台帳の ``as_of`` より後を読まない。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

from scripts.yume import ledger as yl

OUTPUT_SCHEMA = "yume-limit-vs-open-v1"
LEDGER_SCHEMA = yl.OUTPUT_SCHEMA
COST_RATE: Decimal = yl.COST_RATE
RESERVE_RATE: Decimal = yl.RESERVE_RATE
MEAN_QUANT = Decimal("0.000001")

# #1585: 説明文の率は RESERVE_RATE から作る（率を変えたときに説明だけが古くならないように）。
NOTES = (
    "研究用の比較値。正式の台帳・損益・資金には合算しない（契約 v1 の約定ルール・費用は変えない）",
    "評価は対象日の終値で行う（その後の値動きは含めない）。費用は買いの片道 0.10% のみで、売りの費用は双方とも入れない",
    "約定値・約定数量は台帳の fills（CSV の株数の基準）。寄り成行側は同じ数量を対象日の始値で買った場合",
    "日足の高値・安値に指値が届いたことを約定とみなす台帳の仮定をそのまま使う（実際の約定の保証ではない）",
    "平均は合計 ÷ 件数を小数6桁（偶数丸め）で表示する。行と合計は丸めない",
    (
        "summary は寄り成行を同じ数量で買えた前提の理論差。summary_feasible は寄り成行の必要額"
        f"（始値 × 数量 × {format(RESERVE_RATE.normalize(), 'f')}）が余力以下だった行（FEASIBLE）だけの集計"
    ),
    "余力は予約判定の時点（自分の予約を足す前）の値。同じ日の寄りまでのほかの約定による変化は含めない",
)

EXCLUDED_REASONS = ("CANCELLED", "INSUFFICIENT_CASH", "DATA_MISSING", "OTHER")
NOT_APPLICABLE_KINDS = ("BUY_LIMIT_MULTI_DAY", "BUY_MARKET", "SELL")
KNOWN_SIDES = ("BUY", "SELL")
KNOWN_ORDER_TYPES = ("MARKET_NEXT_OPEN", "LIMIT")
FEASIBILITIES = ("FEASIBLE", "INSUFFICIENT", "UNKNOWN")


class InputError(ValueError):
    """台帳の形が想定と違う（比較を始められない）。"""


def _text(value: Decimal) -> str:
    """Decimal → 末尾の 0 を省き、指数表記にしない文字列（-0 は 0）。"""
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def _number(value: Any) -> Decimal:
    """台帳の JSON 数値 → Decimal（float は repr の文字列経由で、2進誤差を持ち込まない）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"expected a number, got {value!r}")
    return Decimal(repr(value)) if isinstance(value, float) else Decimal(value)


def _kind(order: dict[str, Any]) -> str | None:
    """1日限りの現物買い指値なら None、それ以外は対象外の種類。

    未知の side・order_type は UNKNOWN_KIND、``effective_from`` が null の買い指値は NOT_PLACED
    （どちらも種類の件数には入れず、判定対象外 OTHER に出す）。
    """
    side = order.get("side")
    order_type = order.get("order_type")
    if side not in KNOWN_SIDES or order_type not in KNOWN_ORDER_TYPES:
        return "UNKNOWN_KIND"  # 台帳の契約にない値は種類に紛れさせず、判定対象外（OTHER）に出す
    if side == "SELL":
        return "SELL"
    if order_type == "MARKET_NEXT_OPEN":
        return "BUY_MARKET"
    first = order.get("effective_from")
    if first is None:
        return "NOT_PLACED"  # 未発注のまま（または発注前に止まった）買い指値は1日か複数日かを決めない
    if first != order.get("valid_until"):
        return "BUY_LIMIT_MULTI_DAY"
    return None


def _feasibility(required: Decimal, usable: Decimal | None) -> str:
    """寄り成行の必要額が余力に収まるか（等しいときは買える）。余力が分からなければ UNKNOWN。"""
    if usable is None:
        return "UNKNOWN"
    return "FEASIBLE" if required <= usable else "INSUFFICIENT"


def _summary(rows: list[dict[str, Any]], values: list[Decimal]) -> dict[str, Any]:
    total = sum(values, Decimal(0))
    count = len(rows)
    mean = None if count == 0 else _text((total / count).quantize(MEAN_QUANT, rounding=ROUND_HALF_EVEN))
    return {"count": count, "difference_total_jpy": _text(total), "difference_mean_jpy": mean}


def compare(ledger: Any, prices_dir: Path) -> dict[str, Any]:
    """台帳と日足から比較値を作る。"""
    if not isinstance(ledger, dict) or ledger.get("schema") != LEDGER_SCHEMA:
        raise InputError(f"ledger must have schema {LEDGER_SCHEMA!r}")
    orders = ledger.get("orders")
    fills = ledger.get("fills")
    if not isinstance(orders, list) or not isinstance(fills, list):
        raise InputError("ledger must have orders and fills lists")
    try:
        as_of = date.fromisoformat(str(ledger.get("as_of")))
    except ValueError as exc:
        raise InputError(f"ledger as_of is not a date: {ledger.get('as_of')!r}") from exc

    fills_by_id: dict[str, list[dict[str, Any]]] = {}
    for fill in fills:
        fills_by_id.setdefault(str(fill.get("decision_id")), []).append(fill)

    book = yl.PriceBook(prices_dir, as_of)
    rows: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    other_by_status: dict[str, int] = {}
    not_applicable = {kind: 0 for kind in NOT_APPLICABLE_KINDS}

    def exclude(order: dict[str, Any], reason: str, detail: str) -> None:
        excluded.append(
            {
                "decision_id": order.get("decision_id"),
                "code": order.get("code"),
                "date": order.get("effective_from"),
                "status": order.get("status"),
                "reason": reason,
                "detail": detail,
            }
        )
        if reason == "OTHER":
            other_by_status[detail] = other_by_status.get(detail, 0) + 1

    for order in orders:
        kind = _kind(order)
        if kind == "UNKNOWN_KIND":
            exclude(order, "OTHER", f"UNKNOWN_KIND:{order.get('side')}/{order.get('order_type')}")
            continue
        if kind == "NOT_PLACED":
            exclude(order, "OTHER", f"NOT_PLACED:{order.get('status')}")
            continue
        if kind is not None:
            not_applicable[kind] += 1
            continue
        status = order.get("status")
        if status in ("CANCELLED", "INSUFFICIENT_CASH"):
            exclude(order, str(status), str(status))
            continue
        if status in ("PRICE_MISSING", "UNKNOWN"):
            exclude(order, "DATA_MISSING", str(status))
            continue
        if status not in ("FILLED", "EXPIRED"):
            exclude(order, "OTHER", str(status))
            continue

        code = str(order.get("code"))
        day = date.fromisoformat(order["effective_from"])
        bar = book.bar(code, day)
        if bar is None or bar.open is None or bar.close is None:
            exclude(order, "DATA_MISSING", "NO_OPEN_OR_CLOSE" if book.bars(code) is not None else book.error(code))
            continue

        if status == "FILLED":
            own = fills_by_id.get(str(order.get("decision_id")), [])
            if not own or any(fill.get("date") != order["effective_from"] for fill in own):
                exclude(order, "OTHER", "FILL_MISSING")
                continue
            quantity = sum((_number(fill["quantity"]) for fill in own), Decimal(0))
            if quantity == 0:
                exclude(order, "OTHER", "FILL_QUANTITY_ZERO")  # 約定値（代金 ÷ 数量）を出せない
                continue
            notional = sum((_number(fill["quantity"]) * _number(fill["price"]) for fill in own), Decimal(0))
            limit_side = quantity * bar.close - notional - notional * COST_RATE
            fill_price = notional / quantity
        else:
            if order.get("quantity_basis") is None:
                exclude(order, "DATA_MISSING", "QUANTITY_BASIS_MISSING")
                continue
            quantity = _number(order["quantity_basis"])
            limit_side = Decimal(0)
            fill_price = None

        open_notional = bar.open * quantity
        open_side = quantity * bar.close - open_notional - open_notional * COST_RATE
        open_required = open_notional * RESERVE_RATE
        raw_usable = order.get("usable_cash_before_jpy")
        usable = None if raw_usable is None else _number(raw_usable)
        rows.append(
            {
                "decision_id": order.get("decision_id"),
                "code": code,
                "date": order["effective_from"],
                "status": status,
                "quantity": _text(quantity),
                "limit_price": _text(_number(order["limit_price_basis"])) if order.get("limit_price_basis") is not None else None,
                "fill_price": None if fill_price is None else _text(fill_price),
                "open": _text(bar.open),
                "close": _text(bar.close),
                "limit_side_jpy": _text(limit_side),
                "open_side_jpy": _text(open_side),
                "difference_jpy": _text(limit_side - open_side),
                "open_required_jpy": _text(open_required),
                "usable_cash_before_jpy": None if usable is None else _text(usable),
                "open_feasibility": _feasibility(open_required, usable),
                "_difference": limit_side - open_side,
            }
        )

    rows.sort(key=lambda row: (row["date"], str(row["decision_id"])))
    excluded.sort(key=lambda row: (str(row["date"]), str(row["decision_id"])))

    def group(status: str | None, feasible_only: bool = False) -> dict[str, Any]:
        chosen = [
            row
            for row in rows
            if (status is None or row["status"] == status)
            and (not feasible_only or row["open_feasibility"] == "FEASIBLE")
        ]
        return _summary(chosen, [row["_difference"] for row in chosen])

    summary = {"filled": group("FILLED"), "expired": group("EXPIRED"), "all": group(None)}
    summary_feasible = {
        "filled": group("FILLED", True),
        "expired": group("EXPIRED", True),
        "all": group(None, True),
    }
    feasibility_counts = {name: 0 for name in FEASIBILITIES}
    for row in rows:
        feasibility_counts[row["open_feasibility"]] += 1
    for row in rows:
        del row["_difference"]

    excluded_counts = {reason: 0 for reason in EXCLUDED_REASONS}
    for item in excluded:
        excluded_counts[item["reason"]] += 1

    return {
        "schema": OUTPUT_SCHEMA,
        "source_schema": LEDGER_SCHEMA,
        "as_of": as_of.isoformat(),
        "ledger_status": ledger.get("status"),
        "cost_rate": _text(COST_RATE),
        "notes": list(NOTES),
        "rows": rows,
        "summary": summary,
        "summary_feasible": summary_feasible,
        "open_feasibility_counts": feasibility_counts,
        "excluded": excluded,
        "excluded_counts": excluded_counts,
        "excluded_other_by_status": dict(sorted(other_by_status.items())),
        "not_applicable_counts": not_applicable,
    }


def dumps(result: dict[str, Any]) -> str:
    """決まった形で書き出す（キー順を固定、NaN 不可、末尾に改行）。"""
    return json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ledger", required=True, type=Path, help="E2 の出力（yume-ledger-v1）")
    parser.add_argument("--prices-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        ledger = json.loads(args.ledger.read_text(encoding="utf-8"))
        result = compare(ledger, args.prices_dir)
    except (InputError, ValueError, OSError, KeyError) as exc:
        print(f"yume limit-vs-open failed: {exc}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(dumps(result), encoding="utf-8")
    summary = result["summary"]["all"]
    print(
        f"rows={summary['count']} difference_total_jpy={summary['difference_total_jpy']} "
        f"excluded={sum(result['excluded_counts'].values())} as_of={result['as_of']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
