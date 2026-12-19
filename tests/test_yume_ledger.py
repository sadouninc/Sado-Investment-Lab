"""#1530 E2: 💰ユメの約定エンジンと台帳（合成データのみ）。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1530 7656008913。
契約: docs/platform/yume-virtual-trading-v1.md §4。

日足・判断記録はすべて合成で、実在の銘柄・判断ではない（コード 9xxx は合成用）。
取引日は 2026-12-11（金）から平日だけを並べた合成のベンチマーク CSV で数える。
時刻は UTC で書く（JST = UTC+9。例: 2026-12-13T23:00:00Z = 12/14 08:00 JST）。
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import jsonschema
import pytest

from scripts import corporate_actions as ca
from scripts.yume import ledger as yl

REPO = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((REPO / "data" / "contracts" / "yume-ledger-v1.schema.json").read_text(encoding="utf-8"))
FIXTURE = REPO / "tests" / "fixtures" / "yume" / "ledger"

START_ID = "YD-20261213-01"
EMPTY_TABLE = ca.load_corporate_actions({"schema_version": 1, "actions": []})


def _weekdays(first: date, last: date) -> list[date]:
    days = []
    day = first
    while day <= last:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


DAYS = _weekdays(date(2026, 12, 11), date(2027, 2, 26))
D = {day.isoformat(): day for day in DAYS}


def _write_csv(path: Path, rows: list[tuple]) -> None:
    lines = ["Date,Open,High,Low,Close,AdjustedClose,Volume"]
    for day, o, h, low, c in rows:
        def cell(value):
            return "" if value is None else str(value)
        lines.append(f"{day},{cell(o)},{cell(h)},{cell(low)},{cell(c)},{cell(c)},1000")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _flat(price: float, days=DAYS, overrides: dict | None = None) -> list[tuple]:
    rows = []
    for day in days:
        key = day.isoformat()
        if overrides and key in overrides:
            value = overrides[key]
            if value is None:
                continue  # 行そのものが無い
            rows.append((key, *value))
        else:
            rows.append((key, price, price, price, price))
    return rows


class Market:
    def __init__(self, root: Path) -> None:
        self.dir = root / "prices"
        self.dir.mkdir()
        self.benchmark = root / "1306.csv"
        _write_csv(self.benchmark, _flat(2000))

    def stock(self, code: str, rows: list[tuple]) -> None:
        _write_csv(self.dir / f"{code}.csv", rows)


@pytest.fixture
def market(tmp_path) -> Market:
    return Market(tmp_path)


def _record(cid: int, recorded_at: str, decision: dict, status: str = "OK") -> dict:
    return {
        "comment_id": cid,
        "html_url": f"https://example.invalid/{cid}",
        "recorded_at": recorded_at,
        "updated_at": recorded_at,
        "body_sha256": "0" * 64,
        "decision_id": decision["decision_id"],
        "type": decision["type"],
        "decision": decision,
        "status": status,
        "status_reasons": [] if status == "OK" else [status],
    }


def _start(start_date: str = "2026-12-14") -> dict:
    return _record(
        1,
        "2026-12-13T01:00:00Z",
        {"schema": "yume-decision-v1", "decision_id": START_ID, "type": "START", "initial_cash_jpy": 4000000, "start_date": start_date},
    )


def _order(cid: int, recorded_at: str, side: str, code: str, quantity: int, *, limit=None, valid_until=None) -> dict:
    order = {"side": side, "code": code, "quantity": quantity, "order_type": "LIMIT" if limit is not None else "MARKET_NEXT_OPEN"}
    if limit is not None:
        order["limit_price"] = limit
        order["valid_until"] = valid_until
    return _record(cid, recorded_at, {"schema": "yume-decision-v1", "decision_id": f"YD-20261213-{cid:02d}", "type": "ORDER", "order": order})


def _cancel(cid: int, recorded_at: str, target_cid: int) -> dict:
    return _record(
        cid,
        recorded_at,
        {"schema": "yume-decision-v1", "decision_id": f"YD-20261213-{cid:02d}", "type": "CANCEL", "target_decision_id": f"YD-20261213-{target_cid:02d}", "reason": "合成"},
    )


def _decisions(*records: dict) -> dict:
    return {"schema": "yume-decisions-v1", "source_issue": 1531, "records": list(records), "rejected": []}


def _ledger(market: Market, *records: dict, as_of: str = "2026-12-22", table=EMPTY_TABLE, unit_sizes=None, benchmark="default") -> dict:
    ledger = yl.build_ledger(
        _decisions(*records),
        market.dir,
        market.benchmark if benchmark == "default" else benchmark,
        date.fromisoformat(as_of),
        corporate_actions=table,
        unit_sizes=unit_sizes,
    )
    jsonschema.validate(json.loads(yl.dumps(ledger)), SCHEMA)
    return ledger


def _orders(ledger: dict) -> dict[str, dict]:
    return {order["decision_id"]: order for order in ledger["orders"]}


def _oid(cid: int) -> str:
    return f"YD-20261213-{cid:02d}"


# 12/14 08:00 JST（寄り前）、12/14 10:00 JST（寄り後）
BEFORE_OPEN_1214 = "2026-12-13T23:00:00Z"
AFTER_OPEN_1214 = "2026-12-14T01:00:00Z"


# ---------------------------------------------------------------------------
# 成行
# ---------------------------------------------------------------------------

def test_market_order_fills_at_open_of_effective_day_with_cost(market):
    market.stock("9001", _flat(1000, overrides={"2026-12-14": (1010, 1030, 990, 1020)}))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100))
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "FILLED"
    assert order["effective_from"] == "2026-12-14"
    # 予約は記録時点の直近の終値（12/14 08:00 JST → 12/11 の終値 1000）× 100 × 1.001
    assert order["reserve_price"] == 1000 and order["reserve_price_date"] == "2026-12-11"
    assert order["reservation_jpy"] == 100100.0
    [fill] = ledger["fills"]
    assert fill == {
        "decision_id": _oid(2),
        "date": "2026-12-14",
        "side": "BUY",
        "code": "9001",
        "quantity": 100,
        "price": 1010.0,
        "notional_jpy": 101000.0,
        "cost_jpy": 101.0,
        "cash_change_jpy": -101101.0,
        "price_source": "OPEN",
        "fill_timing": "AT_OPEN",
        "post_fill_extreme": {"status": "OK", "value": 1030.0, "range_low": None, "range_high": None},
    }
    assert ledger["cash"] == {"cash_jpy": 3898899.0, "reserved_jpy": 0.0, "unsettled_jpy": 0.0, "usable_jpy": 3898899.0}


def test_order_after_0900_takes_effect_next_trading_day(market):
    market.stock("9001", _flat(1000, overrides={"2026-12-15": (1100, 1100, 1100, 1100)}))
    ledger = _ledger(market, _start(), _order(2, AFTER_OPEN_1214, "BUY", "9001", 100))
    order = _orders(ledger)[_oid(2)]
    assert order["effective_from"] == "2026-12-15"
    assert ledger["fills"][0]["date"] == "2026-12-15" and ledger["fills"][0]["price"] == 1100.0


def test_order_exactly_at_0900_is_next_day(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, "2026-12-14T00:00:00Z", "BUY", "9001", 100))
    assert _orders(ledger)[_oid(2)]["effective_from"] == "2026-12-15"


def test_market_order_without_open_is_carried_over(market):
    market.stock("9001", _flat(1000, overrides={"2026-12-14": (None, None, None, 1000), "2026-12-15": (1050, 1060, 1040, 1050)}))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100))
    assert _orders(ledger)[_oid(2)]["status"] == "FILLED"
    assert ledger["fills"][0]["date"] == "2026-12-15" and ledger["fills"][0]["price"] == 1050.0


def test_reserve_uses_same_day_close_only_after_1530(market):
    market.stock("9001", _flat(1000, overrides={"2026-12-14": (1000, 1000, 1000, 1200)}))
    # 12/14 16:00 JST: 12/14 の終値 1200 を知っている
    ledger = _ledger(market, _start(), _order(2, "2026-12-14T07:00:00Z", "BUY", "9001", 100))
    order = _orders(ledger)[_oid(2)]
    assert order["reserve_price"] == 1200.0 and order["reserve_price_date"] == "2026-12-14"
    # 12/14 15:00 JST: まだ 12/11 の終値
    ledger = _ledger(market, _start(), _order(2, "2026-12-14T06:00:00Z", "BUY", "9001", 100))
    assert _orders(ledger)[_oid(2)]["reserve_price_date"] == "2026-12-11"


# ---------------------------------------------------------------------------
# 指値
# ---------------------------------------------------------------------------

def test_limit_buy_fills_at_open_when_open_is_better(market):
    market.stock("9001", _flat(1000, overrides={"2026-12-14": (950, 960, 940, 955)}))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=980, valid_until="2026-12-18"))
    fill = ledger["fills"][0]
    assert fill["price"] == 950.0 and fill["price_source"] == "OPEN"


def test_limit_buy_fills_at_limit_when_low_reaches_it(market):
    market.stock("9001", _flat(1000, overrides={"2026-12-15": (1000, 1010, 970, 990)}))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=980, valid_until="2026-12-18"))
    fill = ledger["fills"][0]
    assert fill["date"] == "2026-12-15" and fill["price"] == 980.0 and fill["price_source"] == "LIMIT"
    order = _orders(ledger)[_oid(2)]
    assert order["reservation_jpy"] == 98098.0  # 指値 × 数量 × 1.001


def test_limit_sell_fills_at_limit_or_better_open(market):
    market.stock("9001", _flat(1000, overrides={"2026-12-16": (1000, 1060, 990, 1040), "2026-12-17": (1100, 1100, 1100, 1100)}))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 200),
        _order(3, AFTER_OPEN_1214, "SELL", "9001", 100, limit=1050, valid_until="2026-12-18"),
        _order(4, "2026-12-15T22:00:00Z", "SELL", "9001", 100, limit=1080, valid_until="2026-12-18"),
    ]
    ledger = _ledger(market, *records)
    fills = {fill["decision_id"]: fill for fill in ledger["fills"]}
    assert fills[_oid(3)]["date"] == "2026-12-16" and fills[_oid(3)]["price"] == 1050.0
    assert fills[_oid(4)]["date"] == "2026-12-17" and fills[_oid(4)]["price"] == 1100.0
    assert fills[_oid(4)]["price_source"] == "OPEN"


# ---------------------------------------------------------------------------
# 約定のタイミングと約定後の高値・安値（#1565、💰ユメ YR-20261215-01）
# ---------------------------------------------------------------------------

def _single_fill(market: Market, bar: tuple, *records: dict, day: str = "2026-12-14", base: float = 100) -> dict:
    # 前後の日は ``base`` の平らな日足（大きく離すと PRICE_BASIS_STEP で止まるため、例の値の近くに置く）
    market.stock("9001", _flat(base, overrides={day: bar}))
    ledger = _ledger(market, _start(), *records)
    [fill] = [fill for fill in ledger["fills"] if fill["date"] == day]
    return fill


def _limit_buy(limit: float) -> dict:
    return _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=limit, valid_until="2026-12-18")


def _sell_after_buy(limit: float) -> list[dict]:
    # 12/14 の寄りで成行買い（1000 の平らな日）、12/15 から売り指値
    buy = _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100)
    sell = _order(3, AFTER_OPEN_1214, "SELL", "9001", 100, limit=limit, valid_until="2026-12-18")
    return [buy, sell]


def test_intraday_limit_buy_has_only_a_range_for_post_fill_high(market):
    # 💰ユメの例: 買い指値 100、O105/H110/L98/C101。105→110→98→101 なら約定後の最高値は 101、
    # 105→98→110→101 なら 110。日足だけでは決まらないので値は出さず 101〜110 の範囲だけ。
    fill = _single_fill(market, (105, 110, 98, 101), _limit_buy(100))
    assert fill["price"] == 100.0 and fill["price_source"] == "LIMIT"
    assert fill["fill_timing"] == "INTRADAY"
    assert fill["post_fill_extreme"] == {"status": "UNKNOWN", "value": None, "range_low": 101.0, "range_high": 110.0}


def test_intraday_limit_buy_range_low_is_fill_price_when_close_is_below(market):
    fill = _single_fill(market, (105, 110, 95, 97), _limit_buy(100))
    assert fill["fill_timing"] == "INTRADAY"
    assert fill["post_fill_extreme"] == {"status": "UNKNOWN", "value": None, "range_low": 100.0, "range_high": 110.0}


def test_limit_buy_at_open_takes_day_high_as_post_fill_high(market):
    fill = _single_fill(market, (99, 110, 98, 101), _limit_buy(100))
    assert fill["price"] == 99.0 and fill["price_source"] == "OPEN"
    assert fill["fill_timing"] == "AT_OPEN"
    assert fill["post_fill_extreme"] == {"status": "OK", "value": 110.0, "range_low": None, "range_high": None}


def test_intraday_limit_sell_has_only_a_range_for_post_fill_low(market):
    fill = _single_fill(market, (995, 1060, 990, 1040), *_sell_after_buy(1050), day="2026-12-15", base=1000)
    assert fill["side"] == "SELL" and fill["price"] == 1050.0 and fill["price_source"] == "LIMIT"
    assert fill["fill_timing"] == "INTRADAY"
    assert fill["post_fill_extreme"] == {"status": "UNKNOWN", "value": None, "range_low": 990.0, "range_high": 1040.0}


def test_limit_sell_at_open_takes_day_low_as_post_fill_low(market):
    fill = _single_fill(market, (1100, 1120, 1070, 1090), *_sell_after_buy(1050), day="2026-12-15", base=1000)
    assert fill["price"] == 1100.0 and fill["price_source"] == "OPEN"
    assert fill["fill_timing"] == "AT_OPEN"
    assert fill["post_fill_extreme"] == {"status": "OK", "value": 1070.0, "range_low": None, "range_high": None}


def test_market_buy_without_high_is_unknown_not_guessed(market):
    # 成行は高値・安値が無くても始値で約定する（HIGH_LOW_MISSING で止まらない）。約定後の高値は分からない。
    fill = _single_fill(market, (1010, None, None, 1020), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100), base=1000)
    assert fill["price"] == 1010.0 and fill["fill_timing"] == "AT_OPEN"
    assert fill["post_fill_extreme"] == {"status": "UNKNOWN", "value": None, "range_low": None, "range_high": None}


def test_intraday_limit_buy_without_close_leaves_unknown_edge_null(market):
    fill = _single_fill(market, (105, 110, 98, None), _limit_buy(100))
    assert fill["fill_timing"] == "INTRADAY"
    assert fill["post_fill_extreme"] == {"status": "UNKNOWN", "value": None, "range_low": None, "range_high": 110.0}


def test_intraday_limit_buy_with_high_equal_to_close_has_post_fill_high(market):
    # #1567: 買い指値 100、O105/H110/L98/C110。約定後の最高値は 終値 110 以上・高値 110 以下で、
    # 両端が等しいので日足だけで 110 に決まる。約定値は従来どおり指値 100。
    fill = _single_fill(market, (105, 110, 98, 110), _limit_buy(100))
    assert fill["price"] == 100.0 and fill["price_source"] == "LIMIT"
    assert fill["fill_timing"] == "INTRADAY"
    assert fill["post_fill_extreme"] == {"status": "OK", "value": 110.0, "range_low": None, "range_high": None}


def test_intraday_limit_sell_with_low_equal_to_close_has_post_fill_low(market):
    # 売りの対称ケース: 売り指値 1050、O995/H1060/L990/C990。約定後の最安値は 安値 990 に決まる。
    fill = _single_fill(market, (995, 1060, 990, 990), *_sell_after_buy(1050), day="2026-12-15", base=1000)
    assert fill["side"] == "SELL" and fill["price"] == 1050.0 and fill["price_source"] == "LIMIT"
    assert fill["fill_timing"] == "INTRADAY"
    assert fill["post_fill_extreme"] == {"status": "OK", "value": 990.0, "range_low": None, "range_high": None}


@pytest.mark.parametrize(
    "extreme",
    [
        {"status": "OK", "value": None, "range_low": None, "range_high": None},
        {"status": "OK", "value": 110.0, "range_low": 101.0, "range_high": None},
        {"status": "OK", "value": 110.0, "range_low": None, "range_high": 110.0},
        {"status": "UNKNOWN", "value": 110.0, "range_low": 101.0, "range_high": 110.0},
    ],
)
def test_schema_rejects_inconsistent_post_fill_extreme(market, extreme):
    market.stock("9001", _flat(100, overrides={"2026-12-14": (105, 110, 98, 101)}))
    ledger = json.loads(yl.dumps(_ledger(market, _start(), _limit_buy(100))))
    [fill] = [fill for fill in ledger["fills"] if fill["date"] == "2026-12-14"]
    fill["post_fill_extreme"] = extreme
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(ledger, SCHEMA)


def test_unfilled_orders_have_no_post_fill_record(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2026-12-16"))
    assert _orders(ledger)[_oid(2)]["status"] == "EXPIRED"
    assert ledger["fills"] == []


def test_limit_order_expires_after_valid_until(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2026-12-16"))
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "EXPIRED" and order["closed_on"] == "2026-12-16"
    assert ledger["fills"] == []
    assert ledger["cash"]["reserved_jpy"] == 0.0
    # 期限前の日（as_of）ではまだ PENDING で予約が残る
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2026-12-16"), as_of="2026-12-15")
    assert _orders(ledger)[_oid(2)]["status"] == "PENDING"
    assert ledger["cash"]["reserved_jpy"] == 90090.0


def test_limit_order_expires_when_valid_until_is_a_holiday(market):
    # 12/18 を休場（ベンチマークに行なし）にする。期限 12/18 の指値は、12/17 の後に失効する。
    holiday = [day for day in DAYS if day != date(2026, 12, 18)]
    _write_csv(market.benchmark, _flat(2000, days=holiday))
    market.stock("9001", _flat(1000, days=holiday))
    record = _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2026-12-18")
    for as_of in ("2026-12-18", "2026-12-22"):
        ledger = _ledger(market, _start(), record, as_of=as_of)
        order = _orders(ledger)[_oid(2)]
        assert order["status"] == "EXPIRED" and order["closed_on"] == "2026-12-18"
        assert ledger["cash"]["reserved_jpy"] == 0.0


def test_valid_until_over_20_trading_days_is_invalid(market):
    market.stock("9001", _flat(1000))
    # 12/14 から平日を数えると 2027-01-11 が 21 日目（合成の暦は祝日なし）
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2027-01-11"), as_of="2027-01-29")
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "INVALID_ORDER" and "VALID_UNTIL_OVER_20_TRADING_DAYS" in order["reasons"]
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2027-01-08"), as_of="2027-01-29")
    assert _orders(ledger)[_oid(2)]["status"] == "EXPIRED"


def test_valid_until_beyond_data_and_over_28_days_is_unknown(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2027-01-11"), as_of="2026-12-22")
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "UNKNOWN" and order["reasons"] == ["VALID_UNTIL_UNVERIFIED"]
    assert ledger["status"] == "PARTIAL" and "ORDER_UNKNOWN" in ledger["status_reasons"]


def test_valid_until_before_effective_day_is_invalid(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, AFTER_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2026-12-14"))
    assert _orders(ledger)[_oid(2)]["status"] == "INVALID_ORDER"


# ---------------------------------------------------------------------------
# 資金と保有
# ---------------------------------------------------------------------------

def test_insufficient_cash_includes_reservations(market):
    market.stock("9001", _flat(5000))
    records = [
        _start(),
        _order(2, "2026-12-13T22:00:00Z", "BUY", "9001", 500),  # 予約 2,502,500
        _order(3, "2026-12-13T22:30:00Z", "BUY", "9001", 300),  # 予約 1,501,500 → 合計 4,004,000 > 4,000,000
        _order(4, "2026-12-13T23:00:00Z", "BUY", "9001", 1000),  # 単独でも 5,005,000
    ]
    ledger = _ledger(market, *records)
    orders = _orders(ledger)
    assert orders[_oid(2)]["status"] == "FILLED"
    assert orders[_oid(3)]["status"] == "INSUFFICIENT_CASH"
    assert orders[_oid(3)]["reasons"] == ["RESERVATION_EXCEEDS_USABLE_CASH"]
    assert orders[_oid(4)]["status"] == "INSUFFICIENT_CASH"


def test_fill_above_reservation_is_rejected_when_cash_runs_out(market):
    # 予約は 3,000 × 1300 × 1.001 = 3,903,900（通る）。寄りが 3,100 に上がると 4,034,030 で足りない。
    market.stock("9001", _flat(3000, overrides={"2026-12-14": (3100, 3100, 3100, 3100)}))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 1300))
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "INSUFFICIENT_CASH" and order["reasons"] == ["FILL_EXCEEDS_USABLE_CASH"]
    assert ledger["cash"]["cash_jpy"] == 4000000.0 and ledger["cash"]["reserved_jpy"] == 0.0


def test_sell_without_position_is_no_position(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "SELL", "9001", 100))
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "NO_POSITION" and order["reasons"] == ["HELD:0"]


def test_same_day_orders_are_processed_in_recorded_order(market):
    market.stock("9001", _flat(10000))
    records = [
        _start(),
        _order(3, "2026-12-13T22:00:00Z", "BUY", "9001", 300),  # 先に記録（comment_id は後）
        _order(2, "2026-12-13T22:30:00Z", "BUY", "9001", 200),
    ]
    random.Random(7).shuffle(records)
    ledger = _ledger(market, *records)
    orders = _orders(ledger)
    assert orders[_oid(3)]["status"] == "FILLED"
    assert orders[_oid(2)]["status"] == "INSUFFICIENT_CASH"
    assert [order["decision_id"] for order in ledger["orders"]] == [_oid(3), _oid(2)]


def test_sale_proceeds_not_usable_for_same_open(market):
    market.stock("9001", _flat(10000))
    market.stock("9002", _flat(1000))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 300),  # 3,003,000 使う
        _order(3, "2026-12-14T22:00:00Z", "SELL", "9001", 300),  # 12/15 の寄りで売る
        _order(4, "2026-12-14T22:30:00Z", "BUY", "9002", 1500),  # 同じ寄り。代金を使えば買えるが使えない
        _order(5, "2026-12-15T22:00:00Z", "BUY", "9002", 1500),  # 12/16 の寄りなら使える
    ]
    ledger = _ledger(market, *records)
    orders = _orders(ledger)
    assert orders[_oid(3)]["status"] == "FILLED"
    assert orders[_oid(4)]["status"] == "INSUFFICIENT_CASH"
    assert orders[_oid(5)]["status"] == "FILLED"
    day = {row["date"]: row for row in ledger["daily"]}
    assert day["2026-12-15"]["unsettled_jpy"] == 2997000.0
    assert day["2026-12-16"]["unsettled_jpy"] == 0.0


def test_partial_position_sell_is_no_position(market):
    market.stock("9001", _flat(1000))
    records = [_start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100), _order(3, "2026-12-14T22:00:00Z", "SELL", "9001", 200)]
    ledger = _ledger(market, *records)
    assert _orders(ledger)[_oid(3)]["reasons"] == ["HELD:100"]
    assert ledger["holdings"][0]["quantity"] == 100


# ---------------------------------------------------------------------------
# 取り消し
# ---------------------------------------------------------------------------

def test_cancel_before_0900_stops_the_open_fill(market):
    market.stock("9001", _flat(1000))
    records = [_start(), _order(2, "2026-12-13T22:00:00Z", "BUY", "9001", 100), _cancel(3, BEFORE_OPEN_1214, 2)]
    ledger = _ledger(market, *records)
    assert _orders(ledger)[_oid(2)]["status"] == "CANCELLED"
    assert ledger["cancels"][0]["status"] == "APPLIED" and ledger["cancels"][0]["applied_on"] == "2026-12-14"
    assert ledger["fills"] == [] and ledger["cash"]["reserved_jpy"] == 0.0


def test_cancel_after_0900_is_already_filled(market):
    market.stock("9001", _flat(1000))
    records = [_start(), _order(2, "2026-12-13T22:00:00Z", "BUY", "9001", 100), _cancel(3, AFTER_OPEN_1214, 2)]
    ledger = _ledger(market, *records)
    assert _orders(ledger)[_oid(2)]["status"] == "FILLED"
    assert ledger["cancels"][0]["status"] == "ALREADY_FILLED"


def test_cancel_of_open_limit_order_releases_reservation(market):
    market.stock("9001", _flat(1000))
    records = [_start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=900, valid_until="2026-12-18"), _cancel(3, AFTER_OPEN_1214, 2)]
    ledger = _ledger(market, *records)
    assert _orders(ledger)[_oid(2)]["status"] == "CANCELLED" and _orders(ledger)[_oid(2)]["closed_on"] == "2026-12-15"
    assert ledger["cash"]["reserved_jpy"] == 0.0


def test_cancel_of_unknown_target_is_not_cancellable(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _cancel(3, BEFORE_OPEN_1214, 2))
    assert ledger["cancels"][0]["status"] == "NOT_CANCELLABLE"
    assert ledger["cancels"][0]["reasons"] == ["TARGET_NOT_IN_LEDGER"]


# ---------------------------------------------------------------------------
# 単元
# ---------------------------------------------------------------------------

def test_unit_size_violation_is_invalid_order(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 150))
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "INVALID_ORDER" and order["reasons"] == ["UNIT_SIZE:100"]
    assert ledger["unit_size_source"] == {"9001": "DEFAULT_100"}
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 150), unit_sizes={"9001": 1})
    assert _orders(ledger)[_oid(2)]["status"] == "FILLED"
    assert ledger["unit_size_source"] == {"9001": "UNIT_SIZES_FILE"}


# ---------------------------------------------------------------------------
# 価格の欠け
# ---------------------------------------------------------------------------

def test_missing_price_file_is_price_missing(market):
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9009", 100))
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "PRICE_MISSING" and order["reasons"] == ["RESERVE_CLOSE_MISSING"]
    assert ledger["status"] == "PARTIAL" and "PRICE_MISSING" in ledger["status_reasons"]


def test_missing_row_holds_order_and_valuation_is_not_filled(market):
    market.stock("9001", _flat(1000, overrides={"2026-12-16": None}))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100),
        _order(3, "2026-12-15T07:00:00Z", "BUY", "9001", 100, limit=900, valid_until="2026-12-18"),
    ]
    ledger = _ledger(market, *records)
    order = _orders(ledger)[_oid(3)]
    assert order["status"] == "PRICE_MISSING"
    assert order["reasons"] == ["NO_ROW:2026-12-16", "WINDOW_ENDED_OUTCOME_UNDETERMINED"]
    # 予約は外さない（推測で約定・失効させない）
    assert ledger["cash"]["reserved_jpy"] == 90090.0
    day = {row["date"]: row for row in ledger["daily"]}
    assert day["2026-12-16"]["status"] == "UNKNOWN"
    assert day["2026-12-16"]["missing_close"] == ["9001"]
    assert day["2026-12-16"]["total_jpy"] is None and day["2026-12-16"]["holdings_value_jpy"] is None
    # 止めた注文がある間は、現金・保有が決まらないので UNKNOWN（値は「約定していない」前提）
    assert day["2026-12-15"]["status"] == "OK" and day["2026-12-15"]["undetermined_orders"] == []
    assert day["2026-12-17"]["status"] == "UNKNOWN" and day["2026-12-17"]["missing_close"] == []
    assert day["2026-12-17"]["undetermined_orders"] == [_oid(3)]
    assert day["2026-12-17"]["total_jpy"] is not None
    assert "VALUATION_UNKNOWN" in ledger["status_reasons"]


def _gap_market(market: Market) -> None:
    """9001 の 12/15 の行だけが無い（❤️レイ review 6314401462 P2-1 の再現と同じ形）。"""
    market.stock("9001", _flat(900, overrides={"2026-12-15": None}))


def test_frozen_limit_order_window_ends_but_outcome_stays_undetermined(market):
    _gap_market(market)
    records = [_start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 3000, limit=850, valid_until="2026-12-16")]
    ledger = _ledger(market, *records, as_of="2026-12-21")
    order = _orders(ledger)[_oid(2)]
    # 欠けた 12/15 に約定していた可能性があるので、失効（EXPIRED）とは書かない
    assert order["status"] == "PRICE_MISSING"
    assert order["reasons"] == ["NO_ROW:2026-12-15", "WINDOW_ENDED_OUTCOME_UNDETERMINED"]
    assert order["closed_on"] == "2026-12-16"
    assert ledger["cash"]["reserved_jpy"] == 2552550.0


def test_cancel_of_frozen_order_is_explicitly_undetermined(market):
    _gap_market(market)
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 3000, limit=850, valid_until="2026-12-16"),
        _cancel(3, "2026-12-16T03:00:00Z", 2),
    ]
    ledger = _ledger(market, *records, as_of="2026-12-21")
    # 取り消せたかどうかは、欠けた日に約定していたかしだい（❤️レイ 6314683456 P3-3）
    assert ledger["cancels"][0]["status"] == "UNKNOWN"
    assert ledger["cancels"][0]["reasons"] == ["TARGET_UNDETERMINED:PRICE_MISSING"]


def test_buy_that_depends_on_frozen_reservation_is_unknown_not_insufficient(market):
    _gap_market(market)
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 3000, limit=850, valid_until="2026-12-16"),  # 予約 2,552,550
        _order(4, "2026-12-17T03:00:00Z", "BUY", "9001", 1000),  # 900,900: 予約込みでも買える
        _order(3, "2026-12-17T04:00:00Z", "BUY", "9001", 2000),  # 1,801,800: 予約を外せば買える
        _order(5, "2026-12-17T05:00:00Z", "BUY", "9001", 5000),  # 4,504,500: 予約を外しても買えない
    ]
    ledger = _ledger(market, *records, as_of="2026-12-21")
    orders = _orders(ledger)
    assert orders[_oid(3)]["status"] == "UNKNOWN"
    assert orders[_oid(3)]["reasons"] == ["DEPENDS_ON_UNDETERMINED:" + _oid(2)]
    assert orders[_oid(3)]["reservation_jpy"] is None  # 予約は止めた注文の予約で上から抑えられる
    assert orders[_oid(4)]["status"] == "FILLED"
    assert orders[_oid(5)]["status"] == "INSUFFICIENT_CASH"
    assert "DEPENDS_ON_UNDETERMINED" in ledger["status_reasons"]
    assert ledger["cash"]["reserved_jpy"] == 2552550.0


def test_buy_fill_independent_of_frozen_orders_still_fills(market):
    _gap_market(market)
    market.stock("9002", _flat(1000))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 3000, limit=850, valid_until="2026-12-16"),
        _order(3, "2026-12-17T03:00:00Z", "BUY", "9002", 1000),  # 1,001,000 は予約込みでも足りる
    ]
    ledger = _ledger(market, *records, as_of="2026-12-21")
    assert _orders(ledger)[_oid(3)]["status"] == "FILLED"


def test_frozen_sell_makes_later_cash_shortfall_unknown(market):
    market.stock("9001", _flat(10000, overrides={"2026-12-15": None}))
    market.stock("9002", _flat(1000))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 300),  # 3,003,000
        _order(3, "2026-12-14T07:00:00Z", "SELL", "9001", 300),  # 12/15 は行なし → 止まる
        _order(4, "2026-12-16T03:00:00Z", "BUY", "9002", 1500),  # 売れていれば買えた
        _order(5, "2026-12-16T04:00:00Z", "SELL", "9001", 300),  # 前の売りしだいで保有が変わる
    ]
    ledger = _ledger(market, *records, as_of="2026-12-21")
    orders = _orders(ledger)
    assert orders[_oid(3)]["status"] == "PRICE_MISSING"
    assert orders[_oid(4)]["status"] == "UNKNOWN"
    assert orders[_oid(4)]["reasons"] == ["DEPENDS_ON_UNDETERMINED:" + _oid(3)]
    # 3 が欠けた日に約定していれば保有は 0 なので、5 の約定も確定できない（❤️レイ 6314683456 P2-2 再現1）
    assert orders[_oid(5)]["status"] == "UNKNOWN"
    assert orders[_oid(5)]["reasons"] == ["DEPENDS_ON_UNDETERMINED:" + _oid(3)]
    assert [fill["decision_id"] for fill in ledger["fills"]] == [_oid(2)]


def test_buy_that_fits_only_if_unknown_buy_did_not_happen_is_unknown(market):
    """❤️レイ 6314683456 P2-2 再現2: UNKNOWN にした買いを「起きなかった」と扱わない。"""
    _gap_market(market)
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 3000, limit=850, valid_until="2026-12-16"),  # 止まる、予約 2,552,550
        _order(4, "2026-12-17T03:00:00Z", "BUY", "9001", 1000),  # 900,900: 最悪でも買える
        _order(3, "2026-12-17T04:00:00Z", "BUY", "9001", 3000),  # 2,702,700: 2 の予約しだい → UNKNOWN
        _order(6, "2026-12-17T05:00:00Z", "BUY", "9001", 500),  # 450,450: 3 が約定していれば買えない
    ]
    ledger = _ledger(market, *records, as_of="2026-12-21")
    orders = _orders(ledger)
    assert orders[_oid(4)]["status"] == "FILLED"
    assert orders[_oid(3)]["status"] == "UNKNOWN"
    assert orders[_oid(6)]["status"] == "UNKNOWN"
    assert orders[_oid(6)]["reasons"] == ["DEPENDS_ON_UNDETERMINED:" + ",".join(sorted([_oid(2), _oid(3)]))]
    assert [fill["decision_id"] for fill in ledger["fills"]] == [_oid(4)]


def test_frozen_market_buy_has_no_upper_bound(market):
    """止めた成行の買いは、始値が予約の終値より高ければ予約を超えて現金を使う（❤️レイ P3-1）。"""
    market.stock("9001", _flat(900, overrides={"2026-12-14": None}))
    market.stock("9002", _flat(1000))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 1000),  # 12/14 の行なし → 止まる、予約 900,900
        _order(3, "2026-12-15T03:00:00Z", "BUY", "9002", 100),  # 100,100: 予約込みなら買えるが上限が無い
    ]
    ledger = _ledger(market, *records)
    orders = _orders(ledger)
    assert orders[_oid(2)]["status"] == "PRICE_MISSING"
    assert orders[_oid(3)]["status"] == "UNKNOWN"


def test_limit_order_reservation_already_secured_still_fills(market):
    """止まる前に予約を確保した指値の買いは、後で UNKNOWN の買いが出ても予約の範囲で約定する。"""
    market.stock("9001", _flat(900, overrides={"2026-12-16": None}))
    market.stock("9002", _flat(1000, overrides={"2026-12-17": (1000, 1000, 790, 1000)}))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9002", 1000, limit=800, valid_until="2026-12-18"),  # 予約 800,800
        _order(3, BEFORE_OPEN_1214, "BUY", "9001", 3000, limit=850, valid_until="2026-12-18"),  # 12/16 で止まる
    ]
    ledger = _ledger(market, *records)
    orders = _orders(ledger)
    assert orders[_oid(3)]["status"] == "PRICE_MISSING"
    assert orders[_oid(2)]["status"] == "FILLED" and ledger["fills"][0]["price"] == 800.0


def test_sell_shortfall_depending_on_frozen_buy_is_unknown(market):
    _gap_market(market)
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 1000, limit=850, valid_until="2026-12-16"),
        _order(3, "2026-12-17T03:00:00Z", "SELL", "9001", 1000),
    ]
    ledger = _ledger(market, *records, as_of="2026-12-21")
    order = _orders(ledger)[_oid(3)]
    assert order["status"] == "UNKNOWN" and order["reasons"] == ["DEPENDS_ON_UNDETERMINED:" + _oid(2)]


def test_unreadable_price_file_has_its_own_reason(market):
    (market.dir / "9001.csv").write_text("Date,Open,High,Low,Close\nnot-a-date,1,1,1,1\n", encoding="utf-8")
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "SELL", "9001", 100))
    assert _orders(ledger)[_oid(2)]["reasons"] == ["PRICE_FILE_UNREADABLE"]
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "SELL", "9009", 100))
    assert _orders(ledger)[_oid(2)]["reasons"] == ["NO_PRICE_FILE"]


# ---------------------------------------------------------------------------
# 評価と TOPIX 比較
# ---------------------------------------------------------------------------

def test_daily_valuation_and_topix_comparison(market):
    _write_csv(market.benchmark, _flat(2000, overrides={"2026-12-15": (2000, 2000, 2000, 2100)}))
    market.stock("9001", _flat(1000, overrides={"2026-12-15": (1000, 1000, 1000, 1200)}))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 1000), as_of="2026-12-15")
    bench = ledger["benchmark"]
    assert bench["start_day"] == "2026-12-14" and bench["start_price"] == 2000.0 and bench["status"] == "OK"
    # 4,000,000 / (2000 × 1.001)
    assert bench["units"] == pytest.approx(1998.001998, abs=1e-6)
    day = {row["date"]: row for row in ledger["daily"]}
    assert day["2026-12-14"]["cash_jpy"] == 2999000.0
    assert day["2026-12-14"]["total_jpy"] == 3999000.0
    assert day["2026-12-14"]["benchmark_value_jpy"] == 3996004.0
    assert day["2026-12-15"]["total_jpy"] == 4199000.0
    assert day["2026-12-15"]["benchmark_value_jpy"] == pytest.approx(4195804.2, abs=0.01)
    assert day["2026-12-15"]["excess_vs_benchmark_jpy"] == pytest.approx(4199000.0 - 4195804.2, abs=0.01)
    assert ledger["holdings"] == [
        {"code": "9001", "quantity": 1000, "cost_jpy": 1001000.0, "average_cost": 1001.0, "close": 1200.0, "value_jpy": 1200000.0}
    ]


def test_ledger_writes_market_data_time_and_assumptions(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100), as_of="2026-12-19")
    assert ledger["market_data_as_of"] == "2026-12-18"  # 12/19 は土曜（行なし）
    text = " ".join(ledger["assumptions"])
    assert "配当・税 未計上" in text
    assert "日足の高値・安値に指値が届いたことを約定とみなす仮定" in text
    assert ledger["cost_rate"] == "0.001"


# ---------------------------------------------------------------------------
# ベンチマーク・START の欠け
# ---------------------------------------------------------------------------

def test_benchmark_missing_makes_whole_ledger_unknown(market, tmp_path):
    market.stock("9001", _flat(1000))
    for benchmark, reason in (
        (None, "BENCHMARK_MISSING"),
        (tmp_path / "nope.csv", "BENCHMARK_UNREADABLE"),
    ):
        ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100), benchmark=benchmark)
        assert ledger["status"] == "UNKNOWN" and ledger["status_reasons"] == [reason]
        assert ledger["orders"] == [] and ledger["daily"] == [] and ledger["cash"] is None
    broken = tmp_path / "broken.csv"
    broken.write_text("Date,Close\n2026-12-14,1\n", encoding="utf-8")
    ledger = _ledger(market, _start(), benchmark=broken)
    assert ledger["status_reasons"] == ["BENCHMARK_UNREADABLE"]


def test_no_start_is_unknown_and_non_ok_records_are_ignored(market):
    market.stock("9001", _flat(1000))
    skip = _record(5, BEFORE_OPEN_1214, {"schema": "yume-decision-v1", "decision_id": "YD-20261213-05", "type": "SKIP"})
    edited = _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100)
    edited["status"] = "EDITED"
    ledger = _ledger(market, skip, edited)
    assert ledger["status"] == "UNKNOWN" and ledger["status_reasons"] == ["NO_START"]
    ledger = _ledger(market, _start(), skip, edited)
    assert ledger["orders"] == []
    assert {item["decision_id"]: item["reason"] for item in ledger["ignored"]} == {
        "YD-20261213-02": "STATUS_EDITED",
        "YD-20261213-05": "NOT_EXECUTION_TYPE",
    }


def test_orders_recorded_after_as_of_are_ignored(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, "2026-12-16T01:00:00Z", "BUY", "9001", 100), as_of="2026-12-15")
    assert ledger["orders"] == [] and ledger["ignored"][0]["reason"] == "AFTER_AS_OF"


# ---------------------------------------------------------------------------
# 分割（二重調整しない）
# ---------------------------------------------------------------------------

def _split_table(ex_date: str, ratio_to: int = 2) -> ca.CorporateActionTable:
    table = ca.load_corporate_actions(
        {
            "schema_version": 1,
            "actions": [
                {
                    "security_code": "9001",
                    "action_type": "SPLIT",
                    "effective_date": ex_date,
                    "ex_rights_date": ex_date,
                    "ratio_from": 1,
                    "ratio_to": ratio_to,
                    "evidence_type": "PRIMARY_SOURCE",
                    "evidence_url": "https://example.invalid/split",
                    "evidence_checked_at": "2026-12-01",
                    "recorded_by": "synthetic",
                }
            ],
        }
    )
    assert table.usable and not table.invalid
    return table


def test_split_converts_order_to_csv_basis_without_adjusting_prices_again(market):
    # CSV はさかのぼって 1:2 調整済み（実際の 2000 円が 1000 円で記録されている）。
    market.stock("9001", _flat(1000, overrides={"2026-12-16": (1000, 1000, 950, 1000)}))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100),  # 記録時点の基準で 100 株 → 200 株
        _order(3, BEFORE_OPEN_1214, "BUY", "9001", 100, limit=1900, valid_until="2026-12-18"),  # 実際の 1900 円 → 950 円
    ]
    ledger = _ledger(market, *records, table=_split_table("2026-12-16"))
    orders = _orders(ledger)
    assert orders[_oid(2)]["basis_factor"] == "2/1" and orders[_oid(2)]["basis_status"] == "ADJUSTED"
    assert orders[_oid(2)]["quantity_basis"] == 200
    assert orders[_oid(3)]["limit_price_basis"] == 950.0
    fills = {fill["decision_id"]: fill for fill in ledger["fills"]}
    assert fills[_oid(2)]["quantity"] == 200 and fills[_oid(2)]["price"] == 1000.0
    assert fills[_oid(3)]["date"] == "2026-12-16" and fills[_oid(3)]["price"] == 950.0
    assert ledger["holdings"][0]["quantity"] == 400
    # 代金は基準をそろえても同じ（200 × 1000 = 100 × 2000）
    assert fills[_oid(2)]["notional_jpy"] == 200000.0


def test_split_before_record_day_needs_no_conversion(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, "2026-12-15T22:00:00Z", "BUY", "9001", 100), table=_split_table("2026-12-14"))
    order = _orders(ledger)[_oid(2)]
    assert order["basis_factor"] == "1/1" and order["basis_status"] == "NOT_REQUIRED" and order["quantity_basis"] == 100


def test_split_after_as_of_makes_code_unknown(market):
    market.stock("9001", _flat(1000))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100), table=_split_table("2026-12-28"))
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "UNKNOWN" and order["reasons"] == ["CORPORATE_ACTION_AFTER_AS_OF:0"]
    assert ledger["fills"] == []


def test_price_step_in_csv_makes_code_unknown(market):
    # 12/15 に終値が半分になる段差 = 基準が混ざっている
    market.stock("9001", _flat(1000, overrides={day.isoformat(): (500, 500, 500, 500) for day in DAYS if day >= date(2026, 12, 15)}))
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100))
    order = _orders(ledger)[_oid(2)]
    assert order["status"] == "UNKNOWN" and order["reasons"] == ["PRICE_BASIS_STEP:2026-12-15"]


def test_unusable_corporate_actions_table_is_unknown(market):
    market.stock("9001", _flat(1000))
    table = ca.load_corporate_actions({"schema_version": 2, "actions": []})
    ledger = _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100), table=table)
    assert _orders(ledger)[_oid(2)]["reasons"] == ["CORPORATE_ACTIONS_UNUSABLE"]


# ---------------------------------------------------------------------------
# 再現性
# ---------------------------------------------------------------------------

def _rich_records() -> list[dict]:
    return [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 300),
        _order(3, AFTER_OPEN_1214, "BUY", "9002", 500, limit=480, valid_until="2026-12-22"),
        _order(4, "2026-12-15T22:00:00Z", "SELL", "9001", 100, limit=1050, valid_until="2026-12-24"),
        _cancel(5, "2026-12-16T22:00:00Z", 3),
    ]


def _rich_market(market: Market) -> None:
    market.stock("9001", _flat(1000, overrides={"2026-12-17": (1020, 1060, 1010, 1040)}))
    market.stock("9002", _flat(500))


def test_rows_after_as_of_do_not_change_the_ledger(market):
    _rich_market(market)
    before = yl.dumps(_ledger(market, *_rich_records(), as_of="2026-12-18"))
    # as_of より後の行を、約定・評価を変えるような値で足す
    for code in ("9001", "9002"):
        path = market.dir / f"{code}.csv"
        with path.open("a", encoding="utf-8") as handle:
            for day in _weekdays(date(2026, 12, 19), date(2027, 1, 8)):
                handle.write(f"{day.isoformat()},1,99999,1,1,1,1000\n")
    with market.benchmark.open("a", encoding="utf-8") as handle:
        handle.write("2026-12-19,1,1,1,1,1,1\n")
    after = yl.dumps(_ledger(market, *_rich_records(), as_of="2026-12-18"))
    assert before == after


def test_same_input_same_bytes_regardless_of_record_order(market):
    _rich_market(market)
    first = yl.dumps(_ledger(market, *_rich_records()))
    shuffled = _rich_records()
    random.Random(11).shuffle(shuffled)
    second = yl.dumps(_ledger(market, *shuffled))
    assert first == second
    assert first.endswith("}\n") and "NaN" not in first
    keys = list(json.loads(first))
    assert keys == sorted(keys)


# ---------------------------------------------------------------------------
# #1577: 予約判定の時点の使える現金（自分の予約を足す前）の記録
# ---------------------------------------------------------------------------

def test_usable_cash_before_is_recorded_before_own_reservation(market):
    # test_insufficient_cash_includes_reservations と同じ注文。判定・予約は変えず、記録だけ足す
    market.stock("9001", _flat(5000))
    records = [
        _start(),
        _order(2, "2026-12-13T22:00:00Z", "BUY", "9001", 500),  # 予約 2,502,500
        _order(3, "2026-12-13T22:30:00Z", "BUY", "9001", 300),  # 1,501,500 > 1,497,500 → 資金不足
        _order(4, "2026-12-13T23:00:00Z", "BUY", "9001", 1000),
    ]
    orders = _orders(_ledger(market, *records))
    assert orders[_oid(2)]["status"] == "FILLED"
    assert orders[_oid(2)]["usable_cash_before_jpy"] == 4000000.0
    # 資金不足の注文も、値が決まっていれば出す（資金不足の注文の予約は足されない）
    assert orders[_oid(3)]["status"] == "INSUFFICIENT_CASH"
    assert orders[_oid(3)]["usable_cash_before_jpy"] == 4000000.0 - 2502500.0
    assert orders[_oid(4)]["status"] == "INSUFFICIENT_CASH"
    assert orders[_oid(4)]["usable_cash_before_jpy"] == 4000000.0 - 2502500.0


def test_usable_cash_before_is_null_for_sells(market):
    market.stock("9001", _flat(1000))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100),
        _order(3, "2026-12-14T07:00:00Z", "SELL", "9001", 100),
    ]
    orders = _orders(_ledger(market, *records))
    assert orders[_oid(2)]["usable_cash_before_jpy"] == 4000000.0
    assert orders[_oid(3)]["status"] == "FILLED"
    assert orders[_oid(3)]["usable_cash_before_jpy"] is None


def test_usable_cash_before_is_null_while_any_order_is_undetermined(market):
    # 2 は欠けた日足で止まる（決められない）。3 は買えるが、その時点の余力は 2 の結果しだいなので null
    _gap_market(market)
    market.stock("9002", _flat(1000))
    records = [
        _start(),
        _order(2, BEFORE_OPEN_1214, "BUY", "9001", 3000, limit=850, valid_until="2026-12-16"),
        _order(3, "2026-12-17T03:00:00Z", "BUY", "9002", 1000),
    ]
    orders = _orders(_ledger(market, *records, as_of="2026-12-21"))
    assert orders[_oid(2)]["usable_cash_before_jpy"] == 4000000.0  # 判定の時点ではまだ決められない注文は無い
    assert orders[_oid(2)]["status"] == "PRICE_MISSING"
    assert orders[_oid(3)]["status"] == "FILLED"
    assert orders[_oid(3)]["usable_cash_before_jpy"] is None


def test_usable_cash_before_is_null_when_reservation_was_not_judged(market):
    # 単元違反（予約判定の前に INVALID_ORDER）と、予約の終値が無い成行（判定の前に止まる）
    market.stock("9001", _flat(1000))
    orders = _orders(
        _ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 150), _order(3, BEFORE_OPEN_1214, "BUY", "9009", 100))
    )
    assert orders[_oid(2)]["status"] == "INVALID_ORDER"
    assert orders[_oid(2)]["usable_cash_before_jpy"] is None
    assert orders[_oid(3)]["status"] == "PRICE_MISSING"
    assert orders[_oid(3)]["usable_cash_before_jpy"] is None


def test_schema_requires_usable_cash_before(market):
    market.stock("9001", _flat(1000))
    ledger = json.loads(yl.dumps(_ledger(market, _start(), _order(2, BEFORE_OPEN_1214, "BUY", "9001", 100))))
    del ledger["orders"][0]["usable_cash_before_jpy"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(ledger, SCHEMA)


# ---------------------------------------------------------------------------
# CLI と fixture（tests/fixtures/yume/ledger/）
# ---------------------------------------------------------------------------

def test_cli_matches_expected_fixture(tmp_path):
    output = tmp_path / "ledger.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.yume.ledger",
            "--decisions", str(FIXTURE / "decisions.json"),
            "--prices-dir", str(FIXTURE / "prices"),
            "--benchmark", str(FIXTURE / "benchmark-1306.csv"),
            "--as-of", "2026-12-18",
            "--corporate-actions", str(FIXTURE / "corporate-actions.json"),
            "--output", str(output),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    text = output.read_text(encoding="utf-8")
    jsonschema.validate(json.loads(text), SCHEMA)
    assert text == (FIXTURE / "expected-ledger.json").read_text(encoding="utf-8")


def test_cli_reports_bad_input(tmp_path):
    bad = tmp_path / "decisions.json"
    bad.write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "scripts.yume.ledger", "--decisions", str(bad), "--prices-dir", str(tmp_path), "--as-of", "2026-12-18", "--output", str(tmp_path / "out.json")],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2 and "yume-decisions-v1" in result.stderr


def test_schema_rejects_unknown_status():
    ledger = yl._empty_ledger(date(2026, 12, 18), ["BENCHMARK_MISSING"])
    jsonschema.validate(ledger, SCHEMA)
    ledger["status"] = "MAYBE"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(ledger, SCHEMA)


# ---------------------------------------------------------------------------
# #1667: 理由コード（status_reasons）の一覧を ledger.py の1か所に持つ
# ---------------------------------------------------------------------------

EXPECTED_STATUS_REASON_CODES = (
    "NO_START",
    "BENCHMARK_MISSING",
    "BENCHMARK_UNREADABLE",
    "BENCHMARK_NO_ROWS",
    "BENCHMARK_START_PRICE_MISSING",
    "NO_TRADING_DAY_SINCE_START",
    "PRICE_MISSING",
    "ORDER_UNKNOWN",
    "DEPENDS_ON_UNDETERMINED",
    "VALUATION_UNKNOWN",
)
LEDGER_SOURCE = REPO / "scripts" / "yume" / "ledger.py"


def _reason_constant_names() -> dict[str, str]:
    """ledger.py の ``REASON_*`` 定数（名前 → コード）。"""
    return {name: value for name, value in vars(yl).items() if name.startswith("REASON_") and isinstance(value, str)}


def test_status_reason_codes_match_the_contract_list():
    assert yl.STATUS_REASON_CODES == EXPECTED_STATUS_REASON_CODES
    assert len(set(yl.STATUS_REASON_CODES)) == len(yl.STATUS_REASON_CODES)
    # REASON_* の定数は一覧と1対1（一覧に無い定数・定数の無いコードを作らない）
    assert sorted(_reason_constant_names().values()) == sorted(EXPECTED_STATUS_REASON_CODES)


def _status_reasons_problems(source: str, allowed: set[str]) -> tuple[list[str], set[str]]:
    """ledger.py 形式のソースを読み、status_reasons に一覧外のコードが入りうる位置を列挙する（#1667, #1669）。

    ``self.status_reasons`` が現れる位置を**全部**列挙し、次の許した位置以外に1つでも現れたら問題にする（fail-closed）。
    別名（``sr = self.status_reasons``）・関数の引数・``extend``・``+=``・添字・``getattr`` などはすべて許していない位置になる。

    - ``self.status_reasons.append(REASON_X)`` の receiver（引数は ``REASON_*`` 定数1つだけ）
    - ``in`` / ``not in`` の右辺（読み取り）
    - 空リスト ``[]`` を代入する左辺（単独の代入先）
    - 出力 dict の ``"status_reasons": sorted(set(self.status_reasons))``（読み取り）
    - 条件式 ``X if self.status_reasons else Y`` の条件（読み取り。現行 ledger.py の ``"status"`` の決め方）

    あわせて ``_empty_ledger(as_of, [REASON_X, ...], ...)`` の引数、出力 dict の ``"status_reasons"`` の値、
    文字列 ``"status_reasons"`` が dict のキー以外（``getattr`` 等）に出ないことも確かめる。
    戻り値は (問題の一覧, 実際に使われた REASON_* 定数名)。
    """
    import ast

    tree = ast.parse(source)
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node

    used: set[str] = set()
    problems: list[str] = []

    def is_reason_name(node: ast.AST | None) -> bool:
        return isinstance(node, ast.Name) and node.id in allowed

    def is_self_status_reasons(node: ast.AST | None) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "status_reasons"
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
        )

    def allowed_position(node: ast.Attribute) -> bool:
        if not is_self_status_reasons(node):
            return False
        parent = parents.get(node)
        # self.status_reasons.append(REASON_X)
        if isinstance(parent, ast.Attribute) and parent.value is node and parent.attr == "append":
            call = parents.get(parent)
            if (
                isinstance(call, ast.Call)
                and call.func is parent
                and len(call.args) == 1
                and not call.keywords
                and is_reason_name(call.args[0])
            ):
                used.add(call.args[0].id)
                return True
            return False
        # REASON_X in / not in self.status_reasons
        if isinstance(parent, ast.Compare):
            for op, comparator in zip(parent.ops, parent.comparators):
                if comparator is node:
                    return isinstance(op, (ast.In, ast.NotIn))
            return False
        # self.status_reasons = [] / self.status_reasons: list[str] = []
        if isinstance(parent, ast.Assign):
            return (
                len(parent.targets) == 1
                and parent.targets[0] is node
                and isinstance(parent.value, ast.List)
                and not parent.value.elts
            )
        if isinstance(parent, ast.AnnAssign):
            return parent.target is node and isinstance(parent.value, ast.List) and not parent.value.elts
        # "status_reasons": sorted(set(self.status_reasons))
        if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id == "set":
            outer = parents.get(parent)
            holder = parents.get(outer)
            return (
                parent.args == [node]
                and not parent.keywords
                and isinstance(outer, ast.Call)
                and isinstance(outer.func, ast.Name)
                and outer.func.id == "sorted"
                and outer.args == [parent]
                and not outer.keywords
                and isinstance(holder, ast.Dict)
                and any(
                    isinstance(k, ast.Constant) and k.value == "status_reasons" and v is outer
                    for k, v in zip(holder.keys, holder.values)
                )
            )
        # "PARTIAL" if self.status_reasons else "OK"
        if isinstance(parent, ast.IfExp):
            return parent.test is node
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "status_reasons":
            if not allowed_position(node):
                shown = parents.get(node, node)
                problems.append(f"L{node.lineno}: {ast.unparse(shown)}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_empty_ledger":
            reasons = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "reasons"), None)
            if not isinstance(reasons, ast.List) or not reasons.elts or not all(is_reason_name(e) for e in reasons.elts):
                problems.append(f"L{node.lineno}: {ast.unparse(node)}")
            else:
                used.update(e.id for e in reasons.elts)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "status_reasons":
                    if ast.unparse(value) not in {"reasons", "sorted(set(self.status_reasons))"}:
                        problems.append(f"L{key.lineno}: 'status_reasons': {ast.unparse(value)}")
        elif isinstance(node, ast.Constant) and node.value == "status_reasons":
            parent = parents.get(node)
            if not (isinstance(parent, ast.Dict) and any(k is node for k in parent.keys)):
                problems.append(f"L{node.lineno}: {ast.unparse(parent or node)}")

    return problems, used


def test_status_reasons_are_only_filled_from_the_code_list():
    """ledger.py の status_reasons に入る経路がすべて REASON_* 定数経由で、許した位置以外に現れないこと。"""
    allowed = set(_reason_constant_names())
    problems, used = _status_reasons_problems(LEDGER_SOURCE.read_text(encoding="utf-8"), allowed)
    assert problems == [], "status_reasons に REASON_* 定数以外の経路がある: " + "; ".join(problems)
    # 一覧のコードはどれも実際に使われている（使われないコードを一覧に残さない）
    assert used == allowed


SYNTHETIC_REASONS = {"REASON_A", "REASON_B"}
SYNTHETIC_OK_SOURCE = '''
def _empty_ledger(as_of, reasons, unit_size_source=None):
    return {"status_reasons": reasons}

class Builder:
    def __init__(self):
        self.status_reasons: list[str] = []

    def run(self, as_of):
        if as_of is None:
            return _empty_ledger(as_of, [REASON_B])
        if REASON_A not in self.status_reasons:
            self.status_reasons.append(REASON_A)
        return {
            "status": "PARTIAL" if self.status_reasons else "OK",
            "status_reasons": sorted(set(self.status_reasons)),
        }
'''


def test_status_reasons_check_accepts_the_allowed_forms():
    problems, used = _status_reasons_problems(SYNTHETIC_OK_SOURCE, SYNTHETIC_REASONS)
    assert problems == []
    assert used == SYNTHETIC_REASONS


@pytest.mark.parametrize(
    "snippet",
    [
        # 別名経由の append（❤️レイ PR #1668 P3-1）
        "sr = self.status_reasons\nsr.append('NEW_CODE')",
        # 別名経由（注釈つき代入・タプル代入）
        "sr: list = self.status_reasons",
        "sr, other = self.status_reasons, None",
        # extend / insert / 文字列の直書き / 定数以外の変数
        "self.status_reasons.extend([REASON_A])",
        "self.status_reasons.insert(0, REASON_A)",
        "self.status_reasons.append('NEW_CODE')",
        "self.status_reasons.append(f'{REASON_A}_X')",
        "code = REASON_A\nself.status_reasons.append(code)",
        "self.status_reasons.append(REASON_A, REASON_B)",
        # += / 添字 / 空でないリストの代入 / スライス代入
        "self.status_reasons += ['NEW_CODE']",
        "self.status_reasons[0] = 'NEW_CODE'",
        "self.status_reasons[:] = ['NEW_CODE']",
        "self.status_reasons = ['NEW_CODE']",
        "self.status_reasons = list(other)",
        # 関数の引数として渡す（渡した先で書き換えられる）
        "fill(self.status_reasons)",
        "fill(reasons=self.status_reasons)",
        # 位置は許していても receiver が self 以外
        "other.status_reasons.append(REASON_A)",
        # 属性名を文字列で扱う（getattr / setattr）
        "getattr(self, 'status_reasons').append(REASON_A)",
        "setattr(self, 'status_reasons', ['NEW_CODE'])",
        # 出力 dict の値・_empty_ledger の引数
        "out = {'status_reasons': list(self.status_reasons)}",
        "_empty_ledger(as_of, ['NEW_CODE'])",
        "_empty_ledger(as_of, reasons)",
        # in の左辺・== の右辺（読み取りでも許した形ではない）
        "x = self.status_reasons == []",
    ],
)
def test_status_reasons_check_flags_paths_outside_the_allowed_positions(snippet):
    problems, _ = _status_reasons_problems(SYNTHETIC_OK_SOURCE + "\n" + snippet + "\n", SYNTHETIC_REASONS)
    assert problems, f"検出できなかった: {snippet!r}"


# ---------------------------------------------------------------------------
# #1671: REASON_* 名の再束縛を、モジュール直下の文字列定数の定義以外で失敗にする
# ---------------------------------------------------------------------------


def _reason_rebinding_problems(source: str) -> list[str]:
    """``REASON_`` で始まる名前が束縛される位置を全部列挙し、許した形以外を問題にする（#1671、fail-closed）。

    許すのは、モジュール直下の ``REASON_X = "<文字列リテラル>"``（単独の代入先、同じ名前は1回だけ）だけ。
    次はすべて問題になる: 関数・クラス・``if`` などの中の代入、文字列リテラル以外の値、連鎖・タプル代入、
    注釈つき代入、``+=``、``del``、``for`` / 内包表記の target、``with ... as``、walrus ``:=``、
    ``except ... as``、``match`` のパターン、``global`` / ``nonlocal``、関数・lambda の引数名、
    ``import`` / ``from ... import``（``as`` の有無を問わない）、``from ... import *``、
    ``def`` / ``class`` の名前、型引数名。
    ``_status_reasons_problems`` は ``REASON_*`` を名前だけで照合するので、この検査で名前が指す値を固定する。
    """
    import ast

    tree = ast.parse(source)
    problems: list[str] = []
    module_defined: set[str] = set()

    def is_reason(name: str | None) -> bool:
        return isinstance(name, str) and name.startswith("REASON_")

    def flag(node: ast.AST, what: str) -> None:
        problems.append(f"L{getattr(node, 'lineno', '?')}: {what}")

    # モジュール直下の許した定義（Assign ノード → 名前）
    allowed_targets: set[int] = set()
    for stmt in tree.body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and is_reason(stmt.targets[0].id)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            name = stmt.targets[0].id
            if name in module_defined:
                flag(stmt, f"{name} の2回目の定義: {ast.unparse(stmt)}")
            module_defined.add(name)
            allowed_targets.add(id(stmt.targets[0]))

    type_param_types = tuple(
        getattr(ast, n) for n in ("TypeVar", "ParamSpec", "TypeVarTuple") if hasattr(ast, n)
    )
    match_types = tuple(getattr(ast, n) for n in ("MatchAs", "MatchStar") if hasattr(ast, n))

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            if is_reason(node.id) and id(node) not in allowed_targets:
                kind = "del" if isinstance(node.ctx, ast.Del) else "束縛"
                flag(node, f"{node.id} の{kind}")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                if is_reason(name):
                    flag(node, f"{type(node).__name__.lower()} {name}")
        elif isinstance(node, ast.arg):
            if is_reason(node.arg):
                flag(node, f"引数名 {node.arg}")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    flag(node, f"import *: {ast.unparse(node)}")
                    continue
                bound = alias.asname or alias.name.split(".")[0]
                if is_reason(bound):
                    flag(node, f"import で {bound} を束縛: {ast.unparse(node)}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if is_reason(node.name):
                flag(node, f"def/class の名前 {node.name}")
        elif isinstance(node, ast.ExceptHandler):
            if is_reason(node.name):
                flag(node, f"except ... as {node.name}")
        elif match_types and isinstance(node, match_types):
            if is_reason(node.name):
                flag(node, f"match パターンの名前 {node.name}")
        elif hasattr(ast, "MatchMapping") and isinstance(node, ast.MatchMapping):
            if is_reason(node.rest):
                flag(node, f"match パターンの名前 **{node.rest}")
        elif type_param_types and isinstance(node, type_param_types) and is_reason(node.name):
            flag(node, f"型引数名 {node.name}")

    return problems


def test_reason_names_are_bound_only_by_module_level_string_constants():
    """現行の ledger.py では REASON_* 名の束縛はモジュール直下の文字列定数の定義だけ（#1671）。"""
    problems = _reason_rebinding_problems(LEDGER_SOURCE.read_text(encoding="utf-8"))
    assert problems == [], "REASON_* 名がモジュール直下の文字列定数以外で束縛されている: " + "; ".join(problems)


SYNTHETIC_REASON_DEFS = 'REASON_A = "A"\nREASON_B = "B"\n'


def test_reason_rebinding_check_accepts_module_level_string_constants():
    source = SYNTHETIC_REASON_DEFS + SYNTHETIC_OK_SOURCE
    assert _reason_rebinding_problems(source) == []
    # 読み取り（参照・属性・in の左辺）は束縛ではない
    assert _reason_rebinding_problems(source + "\nx = [REASON_A, mod.REASON_B]\ny = REASON_A in z\n") == []
    # 同じ名前で始まらない名前は対象外
    assert _reason_rebinding_problems(source + "\nNOT_REASON_A = 1\ndef f(reason_a):\n    pass\n") == []


@pytest.mark.parametrize(
    "snippet",
    [
        # 関数内の再束縛 → append（❤️レイ PR #1670 P3-1）
        "def f(self):\n    REASON_A = 'NEW_CODE'\n    self.status_reasons.append(REASON_A)",
        # 関数の引数名（位置・キーワード専用・*args・**kwargs・既定値つき・lambda）
        "def f(self, REASON_A):\n    self.status_reasons.append(REASON_A)",
        "def f(self, *, REASON_A='NEW_CODE'):\n    pass",
        "def f(*REASON_A):\n    pass",
        "def f(**REASON_A):\n    pass",
        "g = lambda REASON_A: REASON_A",
        # for の target・内包表記の target
        "def f(self, xs):\n    for REASON_A in xs:\n        self.status_reasons.append(REASON_A)",
        "codes = [REASON_A for REASON_A in xs]",
        # walrus
        "def f(self):\n    if (REASON_A := 'NEW_CODE'):\n        self.status_reasons.append(REASON_A)",
        # モジュール直下でも文字列リテラル以外の値
        "REASON_A = some_call()",
        "REASON_A = 'NEW' + '_CODE'",
        "REASON_A = f'{x}'",
        "REASON_A = REASON_B",
        # モジュール直下の同じ名前の2回目の定義
        "REASON_A = 'NEW_CODE'",
        # 連鎖・タプル・注釈つき・累算代入・del
        "REASON_C = REASON_D = 'C'",
        "REASON_C, REASON_D = 'C', 'D'",
        "REASON_C: str = 'C'",
        "REASON_A += '_X'",
        "del REASON_A",
        # モジュール直下でも if などのブロックの中
        "if flag:\n    REASON_A = 'NEW_CODE'",
        # クラスの中
        "class K:\n    REASON_A = 'NEW_CODE'",
        # with ... as / except ... as
        "with open(p) as REASON_A:\n    pass",
        "try:\n    pass\nexcept Exception as REASON_A:\n    pass",
        # global / nonlocal
        "def f():\n    global REASON_A\n    REASON_A = 'NEW_CODE'",
        "def f():\n    global REASON_A",
        "def f():\n    REASON_C = 'C'\n    def g():\n        nonlocal REASON_C",
        # import（as の有無・from・*）
        "from other import REASON_A",
        "from other import x as REASON_A",
        "import REASON_A",
        "import other as REASON_A",
        "from other import *",
        # def / class の名前
        "def REASON_A():\n    return 'NEW_CODE'",
        "class REASON_A:\n    pass",
        # match のパターン
        "match x:\n    case REASON_A:\n        pass",
        "match x:\n    case [*REASON_A]:\n        pass",
        "match x:\n    case {**REASON_A}:\n        pass",
        "match x:\n    case str() as REASON_A:\n        pass",
    ],
)
def test_reason_rebinding_check_flags_bindings_outside_module_string_constants(snippet):
    source = SYNTHETIC_REASON_DEFS + SYNTHETIC_OK_SOURCE + "\n" + snippet + "\n"
    assert _reason_rebinding_problems(source), f"検出できなかった: {snippet!r}"
    # 合成ソースから snippet を除くと問題0件（検出が snippet に由来することの確認）
    assert _reason_rebinding_problems(SYNTHETIC_REASON_DEFS + SYNTHETIC_OK_SOURCE) == []


@pytest.mark.skipif(sys.version_info < (3, 12), reason="型引数の構文は Python 3.12 以降")
@pytest.mark.parametrize("snippet", ["def f[REASON_A](): pass", "class K[REASON_A]: pass", "type T[REASON_A] = list"])
def test_reason_rebinding_check_flags_type_parameter_names(snippet):
    assert _reason_rebinding_problems(SYNTHETIC_REASON_DEFS + snippet + "\n")


def test_reason_rebinding_closes_the_gap_left_by_the_status_reasons_check():
    """❤️レイ PR #1670 P3-1 の経路: #1669 の検査は通るが、#1671 の検査で失敗する。"""
    snippet = "\nclass Other:\n    def g(self):\n        REASON_A = 'NEW_CODE'\n        self.status_reasons.append(REASON_A)\n"
    source = SYNTHETIC_REASON_DEFS + SYNTHETIC_OK_SOURCE + snippet
    problems, _ = _status_reasons_problems(source, SYNTHETIC_REASONS)
    assert problems == []  # 名前だけの照合では見逃す
    assert _reason_rebinding_problems(source)


def test_emitted_status_reasons_are_in_the_code_list(market):
    ledgers = [
        yl.build_ledger(_decisions(_start()), market.dir, None, date(2026, 12, 18), corporate_actions=EMPTY_TABLE),
        _ledger(market, as_of="2026-12-18"),
        _ledger(market, _start()),
    ]
    for ledger in ledgers:
        assert set(ledger["status_reasons"]) <= set(yl.STATUS_REASON_CODES)
