"""#1530 E2: 💰ユメの仮想運用の約定エンジンと台帳（yume-ledger-v1）。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1530 7656008913。
契約の正本は ``docs/platform/yume-virtual-trading-v1.md`` §4（約定と損益）。

入力:
- ``--decisions``: E1 の出力（``yume-decisions-v1``）。``status: OK`` の ``START``・
  ``ORDER``・``CANCEL`` だけを使う（SKIP・HOLD・CORRECTION・POSTMORTEM は約定に使わない）。
- ``--prices-dir``: 銘柄ごとの日足 CSV（``<code>.csv``、列 ``Date,Open,High,Low,Close,
  AdjustedClose,Volume``）。
- ``--benchmark``: TOPIX 連動 ETF（1306）の日足 CSV。**取引日はこの CSV の日付で数える**
  （推測の暦は作らない）。無い・読めないときは台帳全体を ``UNKNOWN`` にする。
- ``--as-of``: この日より後の日足は読まない（未来のデータを使わない）。
- ``--corporate-actions``（既定 ``data/reference/corporate-actions.json``）・
  ``--unit-sizes``（任意。無ければ 100 株）。

価格の基準（分割の二重調整を避ける）:
``data/market/prices/`` の CSV は ``scripts/market_phase/fetch_prices.py`` が
yfinance（``auto_adjust=False``）から取得しており、分割があると提供元が過去の始値〜終値を
**さかのぼって分割調整した値に書き換える**（同ファイルの #1423 の注記）。そのため本エンジンは
CSV の価格に corporate actions の係数を重ねない。係数は、記録時点の株数・指値を CSV の
基準（``as_of`` 時点の株数）にそろえる変換にだけ使う（記録日 < 権利落ち日 <= ``as_of``）。
次の場合はその銘柄の基準を判断できないので、その銘柄の注文を ``UNKNOWN`` にする（推測しない）:
- corporate actions の表から係数が決まらない（``UNKNOWN``）。
- 表に ``as_of`` より後の分割・併合がある（CSV がすでに新しい基準に書き換わっている可能性）。
- CSV の終値に分割と同じ大きさの段差（前日比 0.6 倍未満・1/0.6 倍超）がある（基準が混ざっている）。

仮想運用であり、実資金・実発注・投資助言ではない。配当・税は v1 では計上しない。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any

from scripts import corporate_actions as ca

OUTPUT_SCHEMA = "yume-ledger-v1"
DECISIONS_SCHEMA = "yume-decisions-v1"
CONTRACT = "docs/platform/yume-virtual-trading-v1.md"
BENCHMARK_CODE = "1306"

JST = timezone(timedelta(hours=9))
MARKET_OPEN = time(9, 0)
# 東証の大引けは 2024-11-05 から 15:30。これより前の記録は、その日の終値をまだ知らない。
MARKET_CLOSE = time(15, 30)

COST_RATE = Decimal("0.001")  # 契約 §4.4: 片道 0.10%（v1 の固定値）
RESERVE_RATE = Decimal("1.001")  # 契約 §4.5: 予約額 = 価格 × 数量 × 1.001
DEFAULT_UNIT_SIZE = 100
MAX_VALID_TRADING_DAYS = 20  # 有効日を1日目として最長 20 取引日
# 有効日を含めて 28 暦日以内なら、祝日に関係なく 20 取引日を超えない（4週間 = 平日20日）。
SAFE_VALID_CALENDAR_DAYS = 28
STEP_LOW = Decimal("0.6")
STEP_HIGH = Decimal(1) / Decimal("0.6")
PRICE_COLUMNS = ("Date", "Open", "High", "Low", "Close")

ASSUMPTIONS = (
    "配当・税 未計上（契約 v1 §4.6）",
    "日足の高値・安値に指値が届いたことを約定とみなす仮定であり、実際の市場で約定したことの保証ではない（順番待ち・板の厚さは考えない。契約 v1 §4.9）",
    "費用は売買代金に対して片道 0.10%（手数料とスリッページの仮定。契約 v1 §4.4）",
    "売却代金は次の取引日から買いに使える（同じ寄りの買いには使わない。契約 v1 §4.5）",
    "未約定の買い注文の予約額は、注文が有効になる取引日の処理で計上する（取引日の間に約定は起きないため、記録時点で予約した場合と判定は変わらない）",
    "価格は日足 CSV の基準（分割をさかのぼって調整済み）。株数・約定値は as_of 時点の株数の基準で表示する",
    "TOPIX 比較は、運用開始の取引日の始値で初期資金の全額を 1306 に入れた場合（片道 0.10% の費用込み、端数の口数を許す）",
    "日足が欠けて約定・失効を決められない注文（PRICE_MISSING）は、予約を残したまま止める。止めた注文・UNKNOWN の注文がある間は、後の買い・売りの判定（約定・現金不足・保有不足のどれも）を、それらの結果のすべての組み合わせで同じになるときだけ確定させ、そうでなければ UNKNOWN にする（止めた成行の買いは約定代金の上限が無いものとして扱う）",
    "止めた注文・UNKNOWN の注文がある日の評価（cash_jpy・total_jpy など）は、それらが約定していない前提の値で、status は UNKNOWN。表示・集計では status が OK の日の値だけを確定値として扱う",
    "corporate actions の表に載っていない分割は検出できない（日足 CSV がさかのぼって書き換わっていても、表になければ係数 1 として扱う）。表に as_of より後の分割・併合がある銘柄は、権利落ち日を過ぎるまで注文を UNKNOWN にする",
)

ORDER_STATUSES = (
    "PENDING",
    "FILLED",
    "EXPIRED",
    "CANCELLED",
    "INSUFFICIENT_CASH",
    "NO_POSITION",
    "INVALID_ORDER",
    "PRICE_MISSING",
    "UNKNOWN",
)
CANCEL_STATUSES = ("APPLIED", "ALREADY_FILLED", "NOT_CANCELLABLE", "PENDING", "UNKNOWN")

# 台帳の status が OK ではない理由のコード（出力の ``status_reasons``）。#1667。
# ``status_reasons`` に入れるコードは必ずこの定数から取る（文字列を直接書かない）。
# 一覧はテスト（tests/test_yume_ledger.py）で固定している。コードを足すときは一覧にも足す。
REASON_NO_START = "NO_START"
REASON_BENCHMARK_MISSING = "BENCHMARK_MISSING"
REASON_BENCHMARK_UNREADABLE = "BENCHMARK_UNREADABLE"
REASON_BENCHMARK_NO_ROWS = "BENCHMARK_NO_ROWS"
REASON_BENCHMARK_START_PRICE_MISSING = "BENCHMARK_START_PRICE_MISSING"
REASON_NO_TRADING_DAY_SINCE_START = "NO_TRADING_DAY_SINCE_START"
REASON_PRICE_MISSING = "PRICE_MISSING"
REASON_ORDER_UNKNOWN = "ORDER_UNKNOWN"
REASON_DEPENDS_ON_UNDETERMINED = "DEPENDS_ON_UNDETERMINED"
REASON_VALUATION_UNKNOWN = "VALUATION_UNKNOWN"
STATUS_REASON_CODES = (
    REASON_NO_START,
    REASON_BENCHMARK_MISSING,
    REASON_BENCHMARK_UNREADABLE,
    REASON_BENCHMARK_NO_ROWS,
    REASON_BENCHMARK_START_PRICE_MISSING,
    REASON_NO_TRADING_DAY_SINCE_START,
    REASON_PRICE_MISSING,
    REASON_ORDER_UNKNOWN,
    REASON_DEPENDS_ON_UNDETERMINED,
    REASON_VALUATION_UNKNOWN,
)


class InputError(ValueError):
    """入力の形が契約と違う（台帳の計算を始められない）。"""


# ---------------------------------------------------------------------------
# 数値・時刻
# ---------------------------------------------------------------------------

def _decimal(value: Any) -> Decimal | None:
    """CSV の値 → 正の有限な Decimal。空・0 以下・NaN は None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not number.is_finite() or number <= 0:
        return None
    return number


def _fraction_to_decimal(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / Decimal(value.denominator)


def _money(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))


def _price(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN))


def _post_fill_extreme(side: str, price: Decimal, bar: Bar) -> dict[str, Any]:
    """約定日の中で、約定した後に付いた有利方向の値（買い = 高値、売り = 安値）。

    始値で約定したら当日の高値（売りは安値）がそのまま約定後の値になる。日中に指値で
    約定した場合は、日足だけでは約定の前後どちらで高値（安値）が付いたか分からないので、
    値は出さず範囲だけを出す。分からない端は推測で埋めず ``None`` にする。ただし範囲の
    下端と上端がどちらも分かっていて等しい日（買いで 高値 = 終値 など）は、日足だけで値が
    決まるので、始値で約定したときと同じ形の ``OK`` を出す。
    """
    at_open = price == bar.open
    extreme = bar.high if side == "BUY" else bar.low
    if at_open:
        return {
            "status": "OK" if extreme is not None else "UNKNOWN",
            "value": _price(extreme),
            "range_low": None,
            "range_high": None,
        }
    if side == "BUY":
        low = max(price, bar.close) if bar.close is not None else None
        high = bar.high
    else:
        low = bar.low
        high = min(price, bar.close) if bar.close is not None else None
    if low is not None and high is not None and low == high:
        return {"status": "OK", "value": _price(high), "range_low": None, "range_high": None}
    return {"status": "UNKNOWN", "value": None, "range_low": _price(low), "range_high": _price(high)}


def _units(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN))


def _parse_utc(value: Any) -> datetime:
    if not isinstance(value, str):
        raise InputError(f"recorded_at must be a string: {value!r}")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InputError(f"invalid recorded_at: {value!r}") from exc
    if parsed.tzinfo is None:
        raise InputError(f"recorded_at without timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def _open_at(day: date) -> datetime:
    """その取引日の 09:00 JST（立会開始。契約 §4.1）。"""
    return datetime.combine(day, MARKET_OPEN, tzinfo=JST)


def _close_at(day: date) -> datetime:
    return datetime.combine(day, MARKET_CLOSE, tzinfo=JST)


# ---------------------------------------------------------------------------
# 日足
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Bar:
    day: date
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal | None


def _read_bars(path: Path, as_of: date) -> dict[date, Bar] | None:
    """CSV を読み、``as_of`` 以前の行だけを返す。ファイルが無い・形が違うときは None。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    reader = csv.DictReader(text.splitlines())
    if reader.fieldnames is None or any(column not in reader.fieldnames for column in PRICE_COLUMNS):
        return None
    bars: dict[date, Bar] = {}
    for row in reader:
        try:
            day = date.fromisoformat((row.get("Date") or "").strip())
        except ValueError:
            return None
        if day > as_of:
            continue  # 未来のデータは読まない
        if day in bars:
            return None  # 同じ日が2行あると、どちらが正しいか決められない
        bars[day] = Bar(
            day=day,
            open=_decimal(row.get("Open")),
            high=_decimal(row.get("High")),
            low=_decimal(row.get("Low")),
            close=_decimal(row.get("Close")),
        )
    return bars


class PriceBook:
    """銘柄ごとの日足（``as_of`` まで）。読めない銘柄は None を返す。"""

    def __init__(self, prices_dir: Path, as_of: date) -> None:
        self._dir = prices_dir
        self._as_of = as_of
        self._cache: dict[str, dict[date, Bar] | None] = {}
        self._errors: dict[str, str] = {}

    def bars(self, code: str) -> dict[date, Bar] | None:
        if code not in self._cache:
            path = self._dir / f"{code}.csv"
            if not code or "/" in code or "\\" in code or code.startswith("."):
                self._cache[code] = None
                self._errors[code] = "INVALID_CODE"
            elif not path.is_file():
                self._cache[code] = None
                self._errors[code] = "NO_PRICE_FILE"
            else:
                self._cache[code] = _read_bars(path, self._as_of)
                if self._cache[code] is None:
                    # 日付の形が壊れている・同じ日が2行ある・列が足りない（ファイルはある）
                    self._errors[code] = "PRICE_FILE_UNREADABLE"
        return self._cache[code]

    def error(self, code: str) -> str:
        """``bars`` が None を返した理由。"""
        return self._errors.get(code, "NO_PRICE_FILE")

    def bar(self, code: str, day: date) -> Bar | None:
        bars = self.bars(code)
        if bars is None:
            return None
        return bars.get(day)

    def used_days(self) -> list[date]:
        days: list[date] = []
        for bars in self._cache.values():
            if bars:
                days.extend(bars)
        return days


def _has_step(bars: dict[date, Bar], first: date, last: date) -> date | None:
    """``first``〜``last`` の終値に、分割と同じ大きさの段差があればその日。"""
    previous: Decimal | None = None
    for day in sorted(bars):
        if day > last:
            break
        close = bars[day].close
        if close is None:
            continue
        if previous is not None and day >= first:
            ratio = close / previous
            if ratio < STEP_LOW or ratio > STEP_HIGH:
                return day
        previous = close
    return None


# ---------------------------------------------------------------------------
# 注文
# ---------------------------------------------------------------------------

@dataclass
class Order:
    decision_id: str
    comment_id: int
    recorded_at: datetime
    side: str
    code: str
    quantity: int  # 記録時点の株数
    order_type: str
    limit_price: Decimal | None  # 記録時点の基準
    valid_until: date | None
    status: str = "PENDING"
    reasons: list[str] = field(default_factory=list)
    effective_from: date | None = None
    basis_factor: Fraction = Fraction(1)
    basis_status: str | None = None
    quantity_basis: int | None = None  # CSV（as_of 時点の株数）の基準
    limit_basis: Decimal | None = None
    reserved: Decimal = Decimal(0)
    potential: Decimal | None = None  # UNKNOWN にした買いの必要額（後の判定の最悪の場合に使う）
    reservation: Decimal | None = None  # 計上した予約額（記録用。約定・失効・取り消し後も残す）
    # #1577: 買いの予約を判定した時点の使える現金（自分の予約を足す前）。決められない注文があった・
    # 売り・予約判定まで進まなかった注文は None（復元できない値は推測しない）。判定には使わない記録用。
    usable_cash_before: Decimal | None = None
    reserve_price: Decimal | None = None
    reserve_price_date: date | None = None
    fill: dict[str, Any] | None = None
    closed_on: date | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "comment_id": self.comment_id,
            "recorded_at": self.recorded_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "side": self.side,
            "code": self.code,
            "quantity": self.quantity,
            "order_type": self.order_type,
            "limit_price": _price(self.limit_price),
            "valid_until": self.valid_until.isoformat() if self.valid_until else None,
            "status": self.status,
            "reasons": list(self.reasons),
            "effective_from": self.effective_from.isoformat() if self.effective_from else None,
            "closed_on": self.closed_on.isoformat() if self.closed_on else None,
            "basis_factor": f"{self.basis_factor.numerator}/{self.basis_factor.denominator}",
            "basis_status": self.basis_status,
            "quantity_basis": self.quantity_basis,
            "limit_price_basis": _price(self.limit_basis),
            "reservation_jpy": _money(self.reservation),
            "usable_cash_before_jpy": _money(self.usable_cash_before),
            "reserve_price": _price(self.reserve_price),
            "reserve_price_date": self.reserve_price_date.isoformat() if self.reserve_price_date else None,
        }


@dataclass
class Cancel:
    decision_id: str
    comment_id: int
    recorded_at: datetime
    target_decision_id: str
    status: str = "PENDING"
    applied_on: date | None = None
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "comment_id": self.comment_id,
            "recorded_at": self.recorded_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "target_decision_id": self.target_decision_id,
            "status": self.status,
            "applied_on": self.applied_on.isoformat() if self.applied_on else None,
            "reasons": list(self.reasons),
        }


def _load_unit_sizes(path: Path | None) -> dict[str, int]:
    if path is None:
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"unit sizes unreadable: {exc}") from exc
    if not isinstance(document, dict):
        raise InputError("unit sizes must be a JSON object {code: shares}")
    sizes: dict[str, int] = {}
    for code, size in document.items():
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise InputError(f"unit size for {code!r} must be a positive integer")
        sizes[str(code)] = size
    return sizes


# ---------------------------------------------------------------------------
# 台帳
# ---------------------------------------------------------------------------

def _empty_ledger(as_of: date, reasons: list[str], unit_size_source: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "schema": OUTPUT_SCHEMA,
        "contract": CONTRACT,
        "status": "UNKNOWN",
        "status_reasons": reasons,
        "as_of": as_of.isoformat(),
        "market_data_as_of": None,
        "assumptions": list(ASSUMPTIONS),
        "cost_rate": str(COST_RATE),
        "start": None,
        "unit_size_source": unit_size_source or {},
        "orders": [],
        "cancels": [],
        "fills": [],
        "holdings": [],
        "cash": None,
        "daily": [],
        "benchmark": None,
        "ignored": [],
    }


class _Engine:
    def __init__(
        self,
        decisions: dict[str, Any],
        prices: PriceBook,
        trading_days: list[date],
        benchmark: dict[date, Bar],
        as_of: date,
        corporate_actions: ca.CorporateActionTable,
        unit_sizes: dict[str, int],
    ) -> None:
        self.decisions = decisions
        self.prices = prices
        self.days = trading_days
        self.benchmark = benchmark
        self.as_of = as_of
        self.table = corporate_actions
        self.unit_sizes = unit_sizes
        self.unit_size_source: dict[str, str] = {}
        self.ignored: list[dict[str, Any]] = []
        self.status_reasons: list[str] = []

    # -- 入力の整理 ---------------------------------------------------------

    def _records(self) -> list[dict[str, Any]]:
        records = self.decisions.get("records")
        if not isinstance(records, list):
            raise InputError("decisions must have a records list")
        result = []
        for record in records:
            if not isinstance(record, dict):
                raise InputError("each record must be an object")
            for key in ("comment_id", "recorded_at", "decision_id", "type", "decision", "status"):
                if key not in record:
                    raise InputError(f"record is missing {key!r}")
            result.append(record)
        result.sort(key=lambda r: (_parse_utc(r["recorded_at"]), r["comment_id"]))
        return result

    def _ignore(self, record: dict[str, Any], reason: str) -> None:
        self.ignored.append(
            {
                "decision_id": record["decision_id"],
                "comment_id": record["comment_id"],
                "type": record["type"],
                "reason": reason,
            }
        )

    # -- 基準と単元 ---------------------------------------------------------

    def _unit_size(self, code: str) -> int:
        if code in self.unit_sizes:
            self.unit_size_source[code] = "UNIT_SIZES_FILE"
            return self.unit_sizes[code]
        self.unit_size_source[code] = "DEFAULT_100"
        return DEFAULT_UNIT_SIZE

    def _basis(self, order: Order) -> tuple[Fraction | None, str, list[str]]:
        """記録時点の基準 → CSV（as_of 時点の株数）の基準への係数。"""
        record_day = order.recorded_at.astimezone(JST).date()
        reasons: list[str] = []
        if not self.table.usable:
            return None, ca.STATUS_UNKNOWN, ["CORPORATE_ACTIONS_UNUSABLE"]
        for action in self.table.actions:
            if action.security_code == order.code and action.boundary_date > self.as_of:
                reasons.append(f"CORPORATE_ACTION_AFTER_AS_OF:{action.row_index}")
        if reasons:
            return None, ca.STATUS_UNKNOWN, reasons
        if record_day > self.as_of:
            return Fraction(1), ca.STATUS_NOT_REQUIRED, []
        result = self.table.adjustment_factor(order.code, record_day, self.as_of)
        if result.factor is None:
            return None, ca.STATUS_UNKNOWN, [f"CORPORATE_ACTIONS:{reason}" for reason in result.reasons] or [
                "CORPORATE_ACTIONS_UNKNOWN"
            ]
        return result.factor, result.status, []

    # -- 取引日 -------------------------------------------------------------

    def _latest_close_day(self, moment: datetime) -> date | None:
        """記録時刻に知りえた直近の終値の取引日。"""
        found = None
        for day in self.days:
            if _close_at(day) <= moment:
                found = day
            else:
                break
        return found

    # -- 実行 ---------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        records = self._records()
        start_record = None
        for record in records:
            if record["status"] != "OK":
                self._ignore(record, f"STATUS_{record['status']}")
                continue
            if record["type"] == "START" and start_record is None:
                start_record = record
        if start_record is None:
            return _empty_ledger(self.as_of, [REASON_NO_START], self.unit_size_source) | {"ignored": self.ignored}

        start_decision = start_record["decision"]
        start_date = date.fromisoformat(start_decision["start_date"])
        start_recorded = _parse_utc(start_record["recorded_at"])
        initial_cash = Decimal(start_decision["initial_cash_jpy"])
        start_days = [day for day in self.days if day >= start_date]
        start_day = start_days[0] if start_days else None

        orders: list[Order] = []
        cancels: list[Cancel] = []
        events: list[Order | Cancel] = []
        for record in records:
            if record["status"] != "OK" or record is start_record:
                continue
            kind = record["type"]
            if kind not in ("ORDER", "CANCEL"):
                self._ignore(record, "NOT_EXECUTION_TYPE" if kind != "START" else "START_NOT_FIRST")
                continue
            recorded_at = _parse_utc(record["recorded_at"])
            if recorded_at < start_recorded:
                self._ignore(record, "BEFORE_START")
                continue
            if recorded_at.astimezone(JST).date() > self.as_of:
                self._ignore(record, "AFTER_AS_OF")
                continue
            decision = record["decision"]
            if kind == "ORDER":
                spec = decision["order"]
                limit = spec.get("limit_price") if spec.get("order_type") == "LIMIT" else None
                valid_until = spec.get("valid_until") if spec.get("order_type") == "LIMIT" else None
                order = Order(
                    decision_id=record["decision_id"],
                    comment_id=record["comment_id"],
                    recorded_at=recorded_at,
                    side=spec["side"],
                    code=str(spec["code"]),
                    quantity=spec["quantity"],
                    order_type=spec["order_type"],
                    limit_price=Decimal(str(limit)) if limit is not None else None,
                    valid_until=date.fromisoformat(valid_until) if valid_until else None,
                )
                orders.append(order)
                events.append(order)
            else:
                cancel = Cancel(
                    decision_id=record["decision_id"],
                    comment_id=record["comment_id"],
                    recorded_at=recorded_at,
                    target_decision_id=decision["target_decision_id"],
                )
                cancels.append(cancel)
                events.append(cancel)

        by_id = {order.decision_id: order for order in orders}
        cash = initial_cash
        reserved = Decimal(0)
        unsettled = Decimal(0)
        holdings: dict[str, dict[str, Any]] = {}
        fills: list[dict[str, Any]] = []
        daily: list[dict[str, Any]] = []
        active: list[Order] = []
        # 結果を決められない注文（日足の欠けで止めたもの、それに依存して決められないもの）。
        # 予約は外さない: 欠けた日に約定していた可能性があり、外すと後の買いを甘く判定するため。
        undetermined: list[Order] = []
        pending_events = list(events)

        benchmark_info: dict[str, Any] | None = None
        bench_units: Decimal | None = None
        if start_day is not None:
            bench_bar = self.benchmark.get(start_day)
            if bench_bar is not None and bench_bar.open is not None:
                bench_units = initial_cash / (bench_bar.open * RESERVE_RATE)
            benchmark_info = {
                "code": BENCHMARK_CODE,
                "method": "運用開始の取引日の始値で初期資金の全額を入れた場合（片道 0.10% の費用込み、端数の口数を許す）",
                "start_day": start_day.isoformat(),
                "start_price": _price(bench_bar.open) if bench_bar is not None else None,
                "units": _units(bench_units),
                "status": "OK" if bench_units is not None else "UNKNOWN",
            }
            if bench_units is None:
                self.status_reasons.append(REASON_BENCHMARK_START_PRICE_MISSING)

        def release(order: Order) -> None:
            nonlocal reserved
            reserved -= order.reserved
            order.reserved = Decimal(0)

        def freeze(order: Order, reason: str, day: date | None) -> None:
            """日足の欠けで約定・失効を決められない。予約を残したまま以後の判定から外す。"""
            order.status = "PRICE_MISSING"
            order.reasons.append(reason)
            if order in active:
                active.remove(order)
            undetermined.append(order)

        def judge_buy(order: Order, need: Decimal, free: Decimal) -> tuple[str, list[str]]:
            """買いに必要な額 ``need`` が使える現金 ``free`` に収まるか（PASS / FAIL / UNKNOWN）。

            結果を決められない注文があるときは、そのすべての結果の組み合わせで判定が同じときだけ確定させる。
            - 最悪（使える現金が最も少ない）: 決められない買いがすべて約定した場合。止めた指値の買いは
              予約額で上から抑えられる（すでに予約に入っている）。UNKNOWN にした買いは必要額を引く。
              止めた成行の買い・必要額が分からない買いは上限が無い（始値は予約の終値より高いことがある）。
            - 最良: 止めた買いの予約がすべて外れた場合。決められない売りがあれば、その代金の上限は無い。
            """
            if need <= 0:
                return "PASS", []  # 確保済みの予約の範囲に収まる
            if not undetermined:
                return ("PASS" if need <= free else "FAIL"), []
            lower: Decimal | None = free
            upper: Decimal | None = free
            for other in undetermined:
                if other.side == "BUY":
                    if upper is not None:
                        upper += other.reserved
                    if other.status == "PRICE_MISSING" and other.order_type == "LIMIT" and other.reserved > 0:
                        continue  # 予約額が上限
                    if other.status == "UNKNOWN" and other.potential is not None and lower is not None:
                        lower -= other.potential
                    else:
                        lower = None
                else:
                    upper = None
            ids = sorted(other.decision_id for other in undetermined)
            if lower is not None and need <= lower:
                return "PASS", []
            if upper is not None and need > upper:
                return "FAIL", []
            return "UNKNOWN", ids

        def judge_sell(order: Order, quantity: int, held: int) -> tuple[str, list[str]]:
            """売りの株数が保有に収まるか。同じ銘柄の決められない注文の結果の組み合わせで判定が同じときだけ確定。"""
            related = [other for other in undetermined if other.code == order.code]
            worst: int | None = held
            best: int | None = held
            for other in related:
                if other.side == "SELL":
                    worst = None if worst is None or other.quantity_basis is None else worst - other.quantity_basis
                else:
                    best = None if best is None or other.quantity_basis is None else best + other.quantity_basis
            if worst is not None and quantity <= worst:
                return "PASS", []
            if best is not None and quantity > best:
                return "FAIL", []
            return "UNKNOWN", sorted(other.decision_id for other in related)

        def undecidable(order: Order, ids: list[str], day: date) -> None:
            order.status = "UNKNOWN"
            order.reasons.append("DEPENDS_ON_UNDETERMINED:" + ",".join(ids))
            order.closed_on = day
            if order in active:
                active.remove(order)
            undetermined.append(order)

        def unknown(order: Order, reasons: list[str]) -> None:
            """注文として有効だったかを決められない（約定していた可能性があるので、後の判定にも効かせる）。"""
            order.status = "UNKNOWN"
            order.reasons.extend(reasons)
            undetermined.append(order)

        def place(order: Order, day: date) -> None:
            nonlocal reserved
            order.effective_from = day
            unit = self._unit_size(order.code)
            if order.quantity % unit != 0:
                order.status = "INVALID_ORDER"
                order.reasons.append(f"UNIT_SIZE:{unit}")
                return
            if order.order_type == "LIMIT":
                assert order.valid_until is not None
                if order.valid_until < day:
                    order.status = "INVALID_ORDER"
                    order.reasons.append("VALID_UNTIL_BEFORE_EFFECTIVE")
                    return
                verdict = self._validity(day, order.valid_until)
                if verdict == "INVALID":
                    order.status = "INVALID_ORDER"
                    order.reasons.append(f"VALID_UNTIL_OVER_{MAX_VALID_TRADING_DAYS}_TRADING_DAYS")
                    return
                if verdict == "UNKNOWN":
                    unknown(order, ["VALID_UNTIL_UNVERIFIED"])
                    return
            factor, basis_status, basis_reasons = self._basis(order)
            order.basis_status = basis_status
            if factor is None:
                unknown(order, basis_reasons)
                return
            bars = self.prices.bars(order.code)
            if bars is not None:
                step = _has_step(bars, order.recorded_at.astimezone(JST).date(), self.as_of)
                if step is not None:
                    unknown(order, [f"PRICE_BASIS_STEP:{step.isoformat()}"])
                    return
            quantity_basis = Fraction(order.quantity) * factor
            if quantity_basis.denominator != 1:
                unknown(order, ["BASIS_FRACTIONAL_QUANTITY"])
                return
            order.basis_factor = factor
            order.quantity_basis = int(quantity_basis)
            if order.limit_price is not None:
                order.limit_basis = order.limit_price / _fraction_to_decimal(factor)
            if order.side == "BUY":
                if order.order_type == "LIMIT":
                    assert order.limit_basis is not None
                    reserve_price = order.limit_basis
                    order.reserve_price_date = None
                else:
                    close_day = self._latest_close_day(order.recorded_at)
                    bar = self.prices.bar(order.code, close_day) if close_day else None
                    if bar is None or bar.close is None:
                        freeze(order, "RESERVE_CLOSE_MISSING", day)
                        return
                    reserve_price = bar.close
                    order.reserve_price_date = close_day
                order.reserve_price = reserve_price
                amount = reserve_price * order.quantity_basis * RESERVE_RATE
                free = cash - unsettled - reserved
                if not undetermined:
                    order.usable_cash_before = free  # #1577: 記録だけ（判定・現金・予約は変えない）
                verdict, ids = judge_buy(order, amount, free)
                if verdict == "UNKNOWN":
                    # 予約は足さない。この買いの必要額は、後の買いの最悪の場合から引く（judge_buy）。
                    order.potential = amount
                    undecidable(order, ids, day)
                    return
                if verdict == "FAIL":
                    order.status = "INSUFFICIENT_CASH"
                    order.reasons.append("RESERVATION_EXCEEDS_USABLE_CASH")
                    return
                order.reserved = amount
                order.reservation = amount
                reserved += amount
            active.append(order)

        def apply_cancel(cancel: Cancel, day: date) -> None:
            target = by_id.get(cancel.target_decision_id)
            cancel.applied_on = day
            if target is None:
                cancel.status = "NOT_CANCELLABLE"
                cancel.reasons.append("TARGET_NOT_IN_LEDGER")
                return
            if target.status == "FILLED":
                cancel.status = "ALREADY_FILLED"
                return
            if target in undetermined:
                # 欠けた日に約定していた可能性があり、取り消せたかどうかを決められない。
                cancel.status = "UNKNOWN"
                cancel.reasons.append(f"TARGET_UNDETERMINED:{target.status}")
                return
            if target.status != "PENDING" or target.recorded_at > cancel.recorded_at:
                cancel.status = "NOT_CANCELLABLE"
                cancel.reasons.append(f"TARGET_{target.status}")
                return
            release(target)
            target.status = "CANCELLED"
            target.closed_on = day
            target.reasons.append(f"CANCELLED_BY:{cancel.decision_id}")
            if target in active:
                active.remove(target)
            cancel.status = "APPLIED"

        def try_fill(order: Order, day: date) -> None:
            nonlocal cash, unsettled
            if order.order_type == "LIMIT" and order.valid_until is not None and day > order.valid_until:
                expire(order, order.valid_until)
                return
            bars = self.prices.bars(order.code)
            bar = bars.get(day) if bars is not None else None
            if bar is None:
                # 保留（予約は外さない。推測で約定・失効させない）
                freeze(order, f"NO_ROW:{day.isoformat()}" if bars is not None else self.prices.error(order.code), day)
                return
            if bar.open is None:
                if bar.high is None and bar.low is None:
                    return  # 売買停止など。始値がつく日まで持ち越す（契約 §4.2）
                freeze(order, f"OPEN_MISSING:{day.isoformat()}", day)
                return
            assert order.quantity_basis is not None
            if order.order_type == "MARKET_NEXT_OPEN":
                price = bar.open
            else:
                assert order.limit_basis is not None
                if bar.high is None or bar.low is None:
                    freeze(order, f"HIGH_LOW_MISSING:{day.isoformat()}", day)
                    return
                if order.side == "BUY":
                    if bar.low > order.limit_basis:
                        if day == order.valid_until:
                            expire(order, day)
                        return
                    price = min(bar.open, order.limit_basis)  # 始値が有利なら始値
                else:
                    if bar.high < order.limit_basis:
                        if day == order.valid_until:
                            expire(order, day)
                        return
                    price = max(bar.open, order.limit_basis)
            quantity = order.quantity_basis
            notional = price * quantity
            cost = notional * COST_RATE
            if order.side == "BUY":
                total = notional + cost
                # 自分の予約の範囲は確保済み。はみ出す分だけを、予約されていない現金で判定する。
                verdict, ids = judge_buy(order, total - order.reserved, cash - unsettled - reserved)
                if verdict == "UNKNOWN":
                    release(order)
                    order.potential = total
                    undecidable(order, ids, day)
                    return
                release(order)
                active.remove(order)
                if verdict == "FAIL":
                    order.status = "INSUFFICIENT_CASH"
                    order.reasons.append("FILL_EXCEEDS_USABLE_CASH")
                    order.closed_on = day
                    return
                cash -= total
                position = holdings.setdefault(order.code, {"quantity": 0, "cost": Decimal(0)})
                position["quantity"] += quantity
                position["cost"] += total
            else:
                position = holdings.get(order.code)
                verdict, ids = judge_sell(order, quantity, position["quantity"] if position else 0)
                if verdict == "UNKNOWN":
                    undecidable(order, ids, day)
                    return
                active.remove(order)
                if verdict == "FAIL":
                    order.status = "NO_POSITION"
                    order.reasons.append(f"HELD:{position['quantity'] if position else 0}")
                    order.closed_on = day
                    return
                average = position["cost"] / position["quantity"]
                position["cost"] -= average * quantity
                position["quantity"] -= quantity
                if position["quantity"] == 0:
                    del holdings[order.code]
                proceeds = notional - cost
                cash += proceeds
                unsettled += proceeds
            order.status = "FILLED"
            order.closed_on = day
            order.fill = {
                "decision_id": order.decision_id,
                "date": day.isoformat(),
                "side": order.side,
                "code": order.code,
                "quantity": quantity,
                "price": _price(price),
                "notional_jpy": _money(notional),
                "cost_jpy": _money(cost),
                "cash_change_jpy": _money(-(notional + cost) if order.side == "BUY" else notional - cost),
                "price_source": "OPEN" if price == bar.open else "LIMIT",
                "fill_timing": "AT_OPEN" if price == bar.open else "INTRADAY",
                "post_fill_extreme": _post_fill_extreme(order.side, price, bar),
            }
            fills.append(order.fill)

        def expire(order: Order, day: date) -> None:
            release(order)
            if order in active:
                active.remove(order)
            order.status = "EXPIRED"
            order.closed_on = day

        if start_day is not None:
            for day in start_days:
                unsettled = Decimal(0)  # 前の取引日までの売却代金は、この取引日から使える
                # 契約 §4.1: この取引日の 09:00 JST より前に記録された注文・取り消しが、この日から有効。
                opening = _open_at(day)
                while pending_events and pending_events[0].recorded_at < opening:
                    event = pending_events.pop(0)
                    if isinstance(event, Order):
                        place(event, day)
                        if event.status != "PENDING":
                            event.closed_on = day
                    else:
                        apply_cancel(event, day)
                for order in sorted(active, key=lambda o: (o.recorded_at, o.comment_id)):
                    try_fill(order, day)
                daily.append(self._valuation(day, cash, reserved, unsettled, holdings, bench_units, undetermined))

            # 期限が as_of 以前で、期限の日が休場だった指値も失効させる（expire が active を変えるので先に選ぶ）。
            lapsed = [o for o in active if o.order_type == "LIMIT" and o.valid_until is not None and o.valid_until <= self.as_of]
            for order in lapsed:
                assert order.valid_until is not None
                expire(order, order.valid_until)
            # 止めた指値も期限は過ぎる。注文としては終わったが、約定したか失効したかは決められない。
            for order in undetermined:
                if (
                    order.status == "PRICE_MISSING"
                    and order.order_type == "LIMIT"
                    and order.valid_until is not None
                    and order.valid_until <= self.as_of
                ):
                    order.closed_on = order.valid_until
                    order.reasons.append("WINDOW_ENDED_OUTCOME_UNDETERMINED")
        else:
            self.status_reasons.append(REASON_NO_TRADING_DAY_SINCE_START)

        for order in orders:
            if order.status == "PRICE_MISSING" and REASON_PRICE_MISSING not in self.status_reasons:
                self.status_reasons.append(REASON_PRICE_MISSING)
            if order.status == "UNKNOWN" and REASON_ORDER_UNKNOWN not in self.status_reasons:
                self.status_reasons.append(REASON_ORDER_UNKNOWN)
        if any(o.status == "UNKNOWN" and any(r.startswith("DEPENDS_ON_UNDETERMINED") for r in o.reasons) for o in orders):
            self.status_reasons.append(REASON_DEPENDS_ON_UNDETERMINED)
        if any(row["status"] != "OK" for row in daily) and REASON_VALUATION_UNKNOWN not in self.status_reasons:
            self.status_reasons.append(REASON_VALUATION_UNKNOWN)

        holdings_out = []
        for code in sorted(holdings):
            position = holdings[code]
            bar = self.prices.bar(code, start_days[-1]) if start_days else None
            close = bar.close if bar is not None else None
            holdings_out.append(
                {
                    "code": code,
                    "quantity": position["quantity"],
                    "cost_jpy": _money(position["cost"]),
                    "average_cost": _price(position["cost"] / position["quantity"]),
                    "close": _price(close),
                    "value_jpy": _money(close * position["quantity"]) if close is not None else None,
                }
            )

        market_days = [day for day in self.prices.used_days() if day <= self.as_of] + list(self.benchmark)
        ledger = {
            "schema": OUTPUT_SCHEMA,
            "contract": CONTRACT,
            "status": "PARTIAL" if self.status_reasons else "OK",
            "status_reasons": sorted(set(self.status_reasons)),
            "as_of": self.as_of.isoformat(),
            "market_data_as_of": max(market_days).isoformat() if market_days else None,
            "assumptions": list(ASSUMPTIONS),
            "cost_rate": str(COST_RATE),
            "start": {
                "decision_id": start_record["decision_id"],
                "comment_id": start_record["comment_id"],
                "start_date": start_date.isoformat(),
                "start_trading_day": start_day.isoformat() if start_day else None,
                "initial_cash_jpy": _money(initial_cash),
            },
            "unit_size_source": dict(sorted(self.unit_size_source.items())),
            "orders": [order.to_dict() for order in orders],
            "cancels": [cancel.to_dict() for cancel in cancels],
            "fills": fills,
            "holdings": holdings_out,
            "cash": {
                "cash_jpy": _money(cash),
                "reserved_jpy": _money(reserved),
                "unsettled_jpy": _money(unsettled),
                "usable_jpy": _money(cash - unsettled - reserved),
            },
            "daily": daily,
            "benchmark": benchmark_info,
            "ignored": self.ignored,
        }
        return ledger

    def _validity(self, effective: date, valid_until: date) -> str:
        """``valid_until`` が有効日を1日目として 20 取引日以内か（VALID / INVALID / UNKNOWN）。"""
        if (valid_until - effective).days + 1 <= SAFE_VALID_CALENDAR_DAYS:
            return "VALID"
        count = sum(1 for day in self.days if effective <= day <= valid_until)
        if count > MAX_VALID_TRADING_DAYS:
            return "INVALID"
        if valid_until <= self.days[-1]:
            return "VALID"
        return "UNKNOWN"  # as_of より先の取引日は数えられない（推測の暦を作らない）

    def _valuation(
        self,
        day: date,
        cash: Decimal,
        reserved: Decimal,
        unsettled: Decimal,
        holdings: dict[str, dict[str, Any]],
        bench_units: Decimal | None,
        undetermined: list[Order],
    ) -> dict[str, Any]:
        value = Decimal(0)
        missing: list[str] = []
        for code in sorted(holdings):
            bar = self.prices.bar(code, day)
            if bar is None or bar.close is None:
                missing.append(code)
                continue
            value += bar.close * holdings[code]["quantity"]
        bench_bar = self.benchmark.get(day)
        bench_value = None
        if bench_units is not None and bench_bar is not None and bench_bar.close is not None:
            bench_value = bench_units * bench_bar.close
        total = None if missing else cash + value
        pending_ids = sorted(order.decision_id for order in undetermined)
        return {
            "date": day.isoformat(),
            # 結果を決められない注文があれば、この日の現金・保有は「その注文が約定していない」前提の値。
            "status": "OK" if not missing and not pending_ids else "UNKNOWN",
            "missing_close": missing,
            "undetermined_orders": pending_ids,
            "cash_jpy": _money(cash),
            "reserved_jpy": _money(reserved),
            "unsettled_jpy": _money(unsettled),
            "holdings_value_jpy": None if missing else _money(value),
            "total_jpy": _money(total),
            "benchmark_value_jpy": _money(bench_value),
            "excess_vs_benchmark_jpy": _money(total - bench_value) if total is not None and bench_value is not None else None,
        }


def build_ledger(
    decisions: Any,
    prices_dir: Path,
    benchmark_path: Path | None,
    as_of: date,
    corporate_actions: ca.CorporateActionTable | None = None,
    unit_sizes: dict[str, int] | None = None,
) -> dict[str, Any]:
    """E1 の出力と日足から ``yume-ledger-v1`` を作る。"""
    if not isinstance(decisions, dict) or decisions.get("schema") != DECISIONS_SCHEMA:
        raise InputError(f"decisions must have schema {DECISIONS_SCHEMA!r}")
    if benchmark_path is None:
        return _empty_ledger(as_of, [REASON_BENCHMARK_MISSING])
    benchmark = _read_bars(benchmark_path, as_of)
    if benchmark is None:
        return _empty_ledger(as_of, [REASON_BENCHMARK_UNREADABLE])
    if not benchmark:
        return _empty_ledger(as_of, [REASON_BENCHMARK_NO_ROWS])
    table = corporate_actions if corporate_actions is not None else ca.load_corporate_actions_file(ca.DEFAULT_PATH)
    engine = _Engine(
        decisions,
        PriceBook(prices_dir, as_of),
        sorted(benchmark),
        benchmark,
        as_of,
        table,
        unit_sizes or {},
    )
    return engine.run()


def dumps(ledger: dict[str, Any]) -> str:
    """決まった形で書き出す（キー順を固定、NaN 不可、末尾に改行）。"""
    return json.dumps(ledger, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--decisions", required=True, type=Path, help="E1 の出力（yume-decisions-v1）")
    parser.add_argument("--prices-dir", required=True, type=Path)
    parser.add_argument("--benchmark", type=Path, help="1306 の日足 CSV（取引日の暦）")
    parser.add_argument("--as-of", required=True, help="YYYY-MM-DD。これより後の日足は読まない")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--corporate-actions", type=Path, default=ca.DEFAULT_PATH)
    parser.add_argument("--unit-sizes", type=Path)
    args = parser.parse_args(argv)
    try:
        as_of = date.fromisoformat(args.as_of)
        decisions = json.loads(args.decisions.read_text(encoding="utf-8"))
        table = ca.load_corporate_actions_file(args.corporate_actions)
        ledger = build_ledger(
            decisions,
            args.prices_dir,
            args.benchmark,
            as_of,
            corporate_actions=table,
            unit_sizes=_load_unit_sizes(args.unit_sizes),
        )
    except (InputError, ValueError, OSError) as exc:
        print(f"yume ledger failed: {exc}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(dumps(ledger), encoding="utf-8")
    print(
        f"status={ledger['status']} orders={len(ledger['orders'])} fills={len(ledger['fills'])} "
        f"days={len(ledger['daily'])} market_data_as_of={ledger['market_data_as_of']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
