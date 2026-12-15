"""#1569: 💰ユメの1日限りの買い指値と同じ日の寄り成行の比較値（合成データのみ）。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1569（💰ユメ YR-20261215-02）、#1571（#1570 レビュー P3 の follow-up）。

日足・判断記録はすべて合成で、実在の銘柄・判断ではない（コード 9xxx は合成用）。
固定データ ``tests/fixtures/yume/limit_vs_open/`` は、合成の判断記録（decisions.json）から
E2 の ``build_ledger`` で台帳（ledger.json）を作り、その台帳と日足から比較値
（expected.json）を出したもの。単元はすべて 1 株（unit-sizes.json）。
"""
from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import jsonschema
import pytest

from scripts import corporate_actions as ca
from scripts.yume import ledger as yl
from scripts.yume import limit_vs_open as lv

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "yume" / "limit_vs_open"
PRICES = FIXTURE / "prices"
LEDGER_SCHEMA = json.loads((REPO / "data" / "contracts" / "yume-ledger-v1.schema.json").read_text(encoding="utf-8"))
EMPTY_TABLE = ca.load_corporate_actions({"schema_version": 1, "actions": []})
AS_OF = date(2026, 12, 18)


def _load(name: str) -> dict:
    return json.loads((FIXTURE / name).read_text(encoding="utf-8"))


@pytest.fixture
def ledger() -> dict:
    return _load("ledger.json")


@pytest.fixture
def result(ledger) -> dict:
    return lv.compare(ledger, PRICES)


def _rows(result: dict) -> dict[str, dict]:
    return {row["decision_id"]: row for row in result["rows"]}


def _oid(cid: int) -> str:
    return f"YD-20261213-{cid:02d}"


# ---------------------------------------------------------------------------
# 固定データが E2 の台帳そのものであること
# ---------------------------------------------------------------------------

def test_fixture_ledger_is_what_e2_builds_from_the_synthetic_decisions(ledger):
    built = yl.build_ledger(
        _load("decisions.json"),
        PRICES,
        FIXTURE / "benchmark-1306.csv",
        AS_OF,
        corporate_actions=EMPTY_TABLE,
        unit_sizes=_load("unit-sizes.json"),
    )
    assert yl.dumps(built) == (FIXTURE / "ledger.json").read_text(encoding="utf-8")
    jsonschema.validate(ledger, LEDGER_SCHEMA)


# ---------------------------------------------------------------------------
# 💰ユメの架空例（1株、指値 100）
# ---------------------------------------------------------------------------

def test_expired_limit_when_close_rose_is_negative(result):
    # 始値 105・安値 101・終値 108 → 指値は届かず失効。寄り成行側 108 − 105 − 0.105 = 2.895
    row = _rows(result)[_oid(2)]
    assert row["status"] == "EXPIRED"
    assert Decimal(row["limit_side_jpy"]) == 0
    assert Decimal(row["open_side_jpy"]) == Decimal("2.895")
    assert Decimal(row["difference_jpy"]) == Decimal("-2.895")
    assert row["fill_price"] is None


def test_expired_limit_when_close_fell_is_positive(result):
    # 始値 105・安値 101・終値 102 → 失効。寄り成行側 102 − 105 − 0.105 = −3.105
    row = _rows(result)[_oid(3)]
    assert row["status"] == "EXPIRED"
    assert Decimal(row["open_side_jpy"]) == Decimal("-3.105")
    assert Decimal(row["difference_jpy"]) == Decimal("3.105")


def test_filled_intraday_limit(result):
    # 始値 105・安値 98・終値 103 → 日中に 100 で約定。指値側 3 − 0.1 = 2.9、寄り成行側 −2.105
    row = _rows(result)[_oid(4)]
    assert row["status"] == "FILLED"
    assert Decimal(row["fill_price"]) == 100
    assert Decimal(row["limit_side_jpy"]) == Decimal("2.9")
    assert Decimal(row["open_side_jpy"]) == Decimal("-2.105")
    assert Decimal(row["difference_jpy"]) == Decimal("5.005")


def test_limit_filled_at_a_better_open_equals_the_open_order(result):
    # 始値 97（指値 100 より有利）→ 寄りの 97 で約定。指値側と寄り成行側が同じ → 比較値 0
    row = _rows(result)[_oid(5)]
    assert row["status"] == "FILLED"
    assert Decimal(row["fill_price"]) == 97
    assert row["limit_side_jpy"] == row["open_side_jpy"]
    assert row["difference_jpy"] == "0"


def test_quantity_is_carried_to_both_sides(result):
    # 12/15、2株・指値 100、始値 102・安値 99・終値 101
    row = _rows(result)[_oid(10)]
    assert row["quantity"] == "2"
    assert Decimal(row["limit_side_jpy"]) == 2 * (Decimal(101) - 100) - Decimal(200) * Decimal("0.001")
    assert Decimal(row["open_side_jpy"]) == 2 * (Decimal(101) - 102) - Decimal(204) * Decimal("0.001")
    assert Decimal(row["difference_jpy"]) == Decimal("4.004")


# ---------------------------------------------------------------------------
# 判定対象外・対象外の種類
# ---------------------------------------------------------------------------

def test_cancelled_insufficient_cash_and_missing_data_are_counted_by_reason(result):
    rows = _rows(result)
    for cid in (6, 8, 9):
        assert _oid(cid) not in rows
    assert result["excluded_counts"] == {"CANCELLED": 1, "INSUFFICIENT_CASH": 1, "DATA_MISSING": 1, "OTHER": 0}
    reasons = {item["decision_id"]: (item["reason"], item["detail"]) for item in result["excluded"]}
    assert reasons == {
        _oid(6): ("CANCELLED", "CANCELLED"),
        _oid(8): ("INSUFFICIENT_CASH", "INSUFFICIENT_CASH"),
        _oid(9): ("DATA_MISSING", "PRICE_MISSING"),
    }


def test_multi_day_limit_market_and_sell_are_not_applicable_and_not_excluded(result):
    assert result["not_applicable_counts"] == {"BUY_LIMIT_MULTI_DAY": 1, "BUY_MARKET": 1, "SELL": 1}
    listed = {row["decision_id"] for row in result["rows"]} | {item["decision_id"] for item in result["excluded"]}
    for cid in (11, 12, 13):
        assert _oid(cid) not in listed


def test_other_statuses_and_missing_fill_are_other(ledger):
    edited = copy.deepcopy(ledger)
    by_id = {order["decision_id"]: order for order in edited["orders"]}
    by_id[_oid(2)]["status"] = "INVALID_ORDER"
    by_id[_oid(3)]["status"] = "PENDING"
    edited["fills"] = [fill for fill in edited["fills"] if fill["decision_id"] != _oid(4)]
    result = lv.compare(edited, PRICES)
    assert result["excluded_counts"]["OTHER"] == 3
    assert result["excluded_other_by_status"] == {"FILL_MISSING": 1, "INVALID_ORDER": 1, "PENDING": 1}
    assert {row["decision_id"] for row in result["rows"]} == {_oid(5), _oid(10), _oid(14), _oid(15)}


def test_unknown_side_or_order_type_is_other_not_a_known_kind(ledger):
    edited = copy.deepcopy(ledger)
    by_id = {order["decision_id"]: order for order in edited["orders"]}
    by_id[_oid(13)]["side"] = None  # 売り → 契約にない side
    by_id[_oid(12)]["order_type"] = "STOP"  # 成行 → 契約にない order_type
    result = lv.compare(edited, PRICES)
    assert result["not_applicable_counts"] == {"BUY_LIMIT_MULTI_DAY": 1, "BUY_MARKET": 0, "SELL": 0}
    assert result["excluded_other_by_status"] == {"UNKNOWN_KIND:BUY/STOP": 1, "UNKNOWN_KIND:None/LIMIT": 1}
    assert result["excluded_counts"]["OTHER"] == 2
    assert len(result["rows"]) == 7


def test_not_placed_buy_limit_is_other_not_multi_day(ledger):
    # #1571 P3-1: effective_from が null（台帳上まだ発注されていない）の買い指値は、
    # 複数日指値の種類に数えず、判定対象外 OTHER の NOT_PLACED:<status> に出す
    edited = copy.deepcopy(ledger)
    order = {order["decision_id"]: order for order in edited["orders"]}[_oid(3)]
    order["effective_from"] = None
    order["status"] = "PENDING"
    result = lv.compare(edited, PRICES)
    assert result["not_applicable_counts"] == {"BUY_LIMIT_MULTI_DAY": 1, "BUY_MARKET": 1, "SELL": 1}
    assert result["excluded_other_by_status"] == {"NOT_PLACED:PENDING": 1}
    assert result["excluded_counts"]["OTHER"] == 1
    item = next(item for item in result["excluded"] if item["decision_id"] == _oid(3))
    assert item == {
        "decision_id": _oid(3),
        "code": order["code"],
        "date": None,
        "status": "PENDING",
        "reason": "OTHER",
        "detail": "NOT_PLACED:PENDING",
    }
    assert _oid(3) not in _rows(result)
    assert len(result["rows"]) == 6


def test_multi_day_limit_with_effective_from_stays_multi_day(result, ledger):
    # effective_from があり valid_until と異なる買い指値（YD-…-11）は従来どおり複数日指値
    order = {order["decision_id"]: order for order in ledger["orders"]}[_oid(11)]
    assert order["effective_from"] is not None and order["effective_from"] != order["valid_until"]
    assert result["not_applicable_counts"]["BUY_LIMIT_MULTI_DAY"] == 1
    assert _oid(11) not in {item["decision_id"] for item in result["excluded"]}


def _zero_quantity_ledger(ledger: dict) -> dict:
    edited = copy.deepcopy(ledger)
    own = [fill for fill in edited["fills"] if fill["decision_id"] == _oid(4)]
    assert own
    for fill in own:
        fill["quantity"] = 0
    return edited


def test_filled_with_zero_quantity_is_other_not_a_crash(ledger):
    # #1571 P3-2: 約定数量の合計が 0 だと約定値（代金 ÷ 数量）を出せないため、判定対象外 OTHER に出す
    result = lv.compare(_zero_quantity_ledger(ledger), PRICES)
    assert result["excluded_other_by_status"] == {"FILL_QUANTITY_ZERO": 1}
    assert result["excluded_counts"]["OTHER"] == 1
    details = {item["decision_id"]: (item["reason"], item["detail"]) for item in result["excluded"]}
    assert details[_oid(4)] == ("OTHER", "FILL_QUANTITY_ZERO")
    assert _oid(4) not in _rows(result)
    assert result["summary"]["filled"]["count"] == 2


def test_cli_exits_zero_on_fill_quantity_zero(ledger, tmp_path):
    source = tmp_path / "ledger.json"
    source.write_text(json.dumps(_zero_quantity_ledger(ledger), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out.json"
    done = subprocess.run(
        [sys.executable, "-m", "scripts.yume.limit_vs_open", "--ledger", str(source), "--prices-dir", str(PRICES), "--output", str(out)],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["excluded_other_by_status"] == {"FILL_QUANTITY_ZERO": 1}


def test_missing_open_or_close_in_prices_is_data_missing(ledger, tmp_path):
    prices = tmp_path / "prices"
    prices.mkdir()
    for path in PRICES.glob("*.csv"):
        text = path.read_text(encoding="utf-8")
        if path.stem == "9101":
            text = text.replace("2026-12-14,105,110,101,108,", "2026-12-14,,110,101,108,")
        if path.stem == "9102":
            continue  # ファイルそのものが無い
        (prices / path.name).write_text(text, encoding="utf-8")
    result = lv.compare(ledger, prices)
    details = {item["decision_id"]: (item["reason"], item["detail"]) for item in result["excluded"]}
    assert details[_oid(2)] == ("DATA_MISSING", "NO_OPEN_OR_CLOSE")
    assert details[_oid(3)] == ("DATA_MISSING", "NO_PRICE_FILE")
    # 同じ 9101・12/14 の余力不足の行（YD-…-14）も始値が無いので DATA_MISSING
    assert details[_oid(14)] == ("DATA_MISSING", "NO_OPEN_OR_CLOSE")
    assert result["excluded_counts"]["DATA_MISSING"] == 4


# ---------------------------------------------------------------------------
# #1577: 寄り成行を実際に買えたか（💰ユメ YR-20261215-03 の架空例、1株・指値 100）
# ---------------------------------------------------------------------------

def _with_usable(ledger: dict, cid: int, usable) -> dict:
    edited = copy.deepcopy(ledger)
    order = {order["decision_id"]: order for order in edited["orders"]}[_oid(cid)]
    order["usable_cash_before_jpy"] = usable
    return edited


def test_open_order_beyond_usable_cash_is_insufficient(ledger):
    # 始値 105・安値 101・終値 108（失効）、余力 101 → 理論差 −2.895、必要額 105.105 > 101
    result = lv.compare(_with_usable(ledger, 2, 101), PRICES)
    row = _rows(result)[_oid(2)]
    assert Decimal(row["difference_jpy"]) == Decimal("-2.895")
    assert Decimal(row["open_required_jpy"]) == Decimal("105.105")
    assert row["usable_cash_before_jpy"] == "101"
    assert row["open_feasibility"] == "INSUFFICIENT"
    # 固定データの INSUFFICIENT 1（YD-…-14）・UNKNOWN 1（YD-…-15）に加えて YD-…-02 が INSUFFICIENT
    assert result["open_feasibility_counts"] == {"FEASIBLE": 4, "INSUFFICIENT": 2, "UNKNOWN": 1}
    # 実行可能な集計には入らない。理論差の集計は変わらない
    assert result["summary_feasible"]["expired"]["count"] == 1
    assert result["summary_feasible"]["all"]["count"] == 4
    assert Decimal(result["summary_feasible"]["all"]["difference_total_jpy"]) == Decimal("9.219") + Decimal("2.895")
    assert result["summary"] == lv.compare(ledger, PRICES)["summary"]


def test_open_order_equal_to_usable_cash_is_feasible(ledger):
    result = lv.compare(_with_usable(ledger, 2, 105.105), PRICES)
    row = _rows(result)[_oid(2)]
    assert row["open_feasibility"] == "FEASIBLE"
    assert result["summary_feasible"]["expired"]["count"] == 2
    # 実行可能な集計に −2.895 が入る（失効は 2 と 3 の 2 件：−2.895 + 3.105）
    assert Decimal(result["summary_feasible"]["expired"]["difference_total_jpy"]) == Decimal("-2.895") + Decimal("3.105")


def test_null_usable_cash_is_unknown_and_counted_apart_from_insufficient(ledger):
    edited = _with_usable(_with_usable(ledger, 2, None), 3, 101)
    result = lv.compare(edited, PRICES)
    rows = _rows(result)
    assert rows[_oid(2)]["open_feasibility"] == "UNKNOWN"
    assert rows[_oid(2)]["usable_cash_before_jpy"] is None
    assert rows[_oid(3)]["open_feasibility"] == "INSUFFICIENT"
    assert result["open_feasibility_counts"] == {"FEASIBLE": 3, "INSUFFICIENT": 2, "UNKNOWN": 2}
    assert result["summary_feasible"]["expired"] == {"count": 0, "difference_total_jpy": "0", "difference_mean_jpy": None}
    assert result["summary_feasible"]["all"]["count"] == 3


def test_ledger_without_usable_cash_key_is_unknown_not_feasible(ledger):
    # 台帳にその値が無い（#1577 より前の台帳）ときは推測しない
    edited = copy.deepcopy(ledger)
    for order in edited["orders"]:
        order.pop("usable_cash_before_jpy", None)
    result = lv.compare(edited, PRICES)
    assert result["open_feasibility_counts"] == {"FEASIBLE": 0, "INSUFFICIENT": 0, "UNKNOWN": 7}
    assert result["summary_feasible"]["all"]["count"] == 0
    assert result["summary"] == lv.compare(ledger, PRICES)["summary"]


def test_fixture_feasibility_counts_and_quantity_is_carried(result):
    rows = _rows(result)
    # #1585 P3-1: 固定データに余力不足 1 行・余力不明 1 行を含める
    assert result["open_feasibility_counts"] == {"FEASIBLE": 5, "INSUFFICIENT": 1, "UNKNOWN": 1}
    assert {cid for cid in (2, 3, 4, 5, 10, 14, 15) if rows[_oid(cid)]["open_feasibility"] == "FEASIBLE"} == {2, 3, 4, 5, 10}
    # 2株・始値 102 → 必要額 102 × 2 × 1.001
    assert Decimal(rows[_oid(10)]["open_required_jpy"]) == Decimal("204.204")
    for row in result["rows"]:
        assert Decimal(row["open_required_jpy"]) == Decimal(row["open"]) * Decimal(row["quantity"]) * Decimal("1.001")


def test_feasible_summary_matches_feasible_rows(ledger):
    result = lv.compare(_with_usable(ledger, 4, 1), PRICES)
    feasible = [row for row in result["rows"] if row["open_feasibility"] == "FEASIBLE"]
    for key, status in (("filled", "FILLED"), ("expired", "EXPIRED"), ("all", None)):
        chosen = [row for row in feasible if status is None or row["status"] == status]
        total = sum((Decimal(row["difference_jpy"]) for row in chosen), Decimal(0))
        assert result["summary_feasible"][key]["count"] == len(chosen)
        assert Decimal(result["summary_feasible"][key]["difference_total_jpy"]) == total


# ---------------------------------------------------------------------------
# 集計・出力の形
# ---------------------------------------------------------------------------

def test_summary_matches_rows(result):
    rows = result["rows"]
    for key, status in (("filled", "FILLED"), ("expired", "EXPIRED"), ("all", None)):
        chosen = [row for row in rows if status is None or row["status"] == status]
        total = sum((Decimal(row["difference_jpy"]) for row in chosen), Decimal(0))
        summary = result["summary"][key]
        assert summary["count"] == len(chosen)
        assert Decimal(summary["difference_total_jpy"]) == total
        assert Decimal(summary["difference_mean_jpy"]) == (total / len(chosen)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
    assert result["summary"]["filled"]["count"] + result["summary"]["expired"]["count"] == result["summary"]["all"]["count"]
    assert result["summary"]["all"] == {"count": 7, "difference_total_jpy": "-110290.181", "difference_mean_jpy": "-15755.740143"}
    # 実行可能な集計は余力不足・余力不明の 2 行を含まない（#1585 の前の 5 行と同じ値）
    assert result["summary_feasible"]["all"] == {"count": 5, "difference_total_jpy": "9.219", "difference_mean_jpy": "1.8438"}


def test_empty_groups_have_no_mean(ledger):
    edited = copy.deepcopy(ledger)
    edited["orders"] = [order for order in edited["orders"] if order["status"] != "FILLED"]
    result = lv.compare(edited, PRICES)
    assert result["summary"]["filled"] == {"count": 0, "difference_total_jpy": "0", "difference_mean_jpy": None}


def test_output_matches_fixture_and_is_byte_stable(result):
    expected = (FIXTURE / "expected.json").read_text(encoding="utf-8")
    assert lv.dumps(result) == expected
    assert lv.dumps(lv.compare(_load("ledger.json"), PRICES)) == expected
    assert expected.endswith("\n") and not expected.endswith("\n\n")


def test_values_are_plain_decimal_strings(result):
    for row in result["rows"]:
        for key in ("limit_side_jpy", "open_side_jpy", "difference_jpy", "open", "close", "quantity", "open_required_jpy"):
            assert isinstance(row[key], str) and "E" not in row[key] and "e" not in row[key]


def test_rejects_non_ledger_input():
    with pytest.raises(lv.InputError):
        lv.compare({"schema": "yume-decisions-v1"}, PRICES)


def test_e2_fixture_has_no_single_day_buy_limits():
    e2 = json.loads((REPO / "tests" / "fixtures" / "yume" / "ledger" / "expected-ledger.json").read_text(encoding="utf-8"))
    result = lv.compare(e2, REPO / "tests" / "fixtures" / "yume" / "ledger" / "prices")
    assert result["rows"] == [] and result["excluded"] == []
    assert result["not_applicable_counts"] == {"BUY_LIMIT_MULTI_DAY": 1, "BUY_MARKET": 1, "SELL": 1}


def test_cli_writes_the_same_bytes(tmp_path):
    outputs = []
    for name in ("a.json", "b.json"):
        out = tmp_path / name
        done = subprocess.run(
            [sys.executable, "-m", "scripts.yume.limit_vs_open", "--ledger", str(FIXTURE / "ledger.json"), "--prices-dir", str(PRICES), "--output", str(out)],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1] == (FIXTURE / "expected.json").read_bytes()


def test_cli_fails_on_wrong_schema(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "scripts.yume.limit_vs_open", "--ledger", str(bad), "--prices-dir", str(PRICES), "--output", str(tmp_path / "out.json")],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 2
    assert not (tmp_path / "out.json").exists()


# ---------------------------------------------------------------------------
# #1585 P3-2: 説明文（NOTES）の率は RESERVE_RATE から作る
# ---------------------------------------------------------------------------

FEASIBLE_NOTE = (
    "summary は寄り成行を同じ数量で買えた前提の理論差。summary_feasible は寄り成行の必要額"
    "（始値 × 数量 × 1.001）が余力以下だった行（FEASIBLE）だけの集計"
)


def test_feasible_note_text_is_unchanged():
    # 表示される文字列は直書きだったときと1文字も変わらない
    assert lv.NOTES[5] == FEASIBLE_NOTE
    assert sum(note.count("1.001") for note in lv.NOTES) == 1


def test_feasible_note_follows_reserve_rate(monkeypatch):
    monkeypatch.setattr(yl, "RESERVE_RATE", Decimal("1.0020"))
    reloaded = importlib.reload(lv)
    try:
        assert "（始値 × 数量 × 1.002）" in reloaded.NOTES[5]
        assert "1.001" not in reloaded.NOTES[5]
    finally:
        monkeypatch.undo()
        importlib.reload(lv)
    assert lv.NOTES[5] == FEASIBLE_NOTE


# ---------------------------------------------------------------------------
# #1585 P3-1: 固定データ（golden）の余力不足・余力不明の行
# ---------------------------------------------------------------------------

def test_fixture_insufficient_row_is_in_summary_but_not_in_feasible(result):
    # 9101・12/14、買い指値 100 × 38,100 株（予約額 3,813,810 ≤ 余力 3,999,599.6 で受付、失効）。
    # 寄り成行の必要額 105 × 38,100 × 1.001 = 4,004,500.5 > 余力 → INSUFFICIENT
    row = _rows(result)[_oid(14)]
    assert row["status"] == "EXPIRED"
    assert row["usable_cash_before_jpy"] == "3999599.6"
    assert row["open_required_jpy"] == "4004500.5"
    assert row["open_feasibility"] == "INSUFFICIENT"
    assert Decimal(row["difference_jpy"]) == Decimal("-110299.5")


def test_fixture_unknown_row_is_in_summary_but_not_in_feasible(result):
    # 9101・12/16、買い指値 99 × 1 株。記録時点で 9107 の PRICE_MISSING により余力が未確定 → UNKNOWN
    row = _rows(result)[_oid(15)]
    assert row["status"] == "EXPIRED"
    assert row["usable_cash_before_jpy"] is None
    assert row["open_feasibility"] == "UNKNOWN"
    assert Decimal(row["difference_jpy"]) == Decimal("0.1")


def test_fixture_summary_includes_and_feasible_summary_excludes_the_two_rows(result):
    rows = _rows(result)
    expired_total = sum(
        (Decimal(rows[_oid(cid)]["difference_jpy"]) for cid in (2, 3, 14, 15)), Decimal(0)
    )
    assert result["summary"]["expired"]["count"] == 4
    assert Decimal(result["summary"]["expired"]["difference_total_jpy"]) == expired_total
    assert result["summary_feasible"]["expired"] == {"count": 2, "difference_total_jpy": "0.21", "difference_mean_jpy": "0.105"}
    assert result["summary_feasible"]["filled"] == result["summary"]["filled"]


def test_added_decisions_do_not_change_the_existing_ledger_rows(ledger):
    # 追加した 2 件以外の注文・約定・日次・現金は、追加前の固定データから作る台帳と同じ
    decisions = _load("decisions.json")
    added = {_oid(14), _oid(15)}
    base = copy.deepcopy(decisions)
    base["records"] = [record for record in base["records"] if record["decision_id"] not in added]
    built = yl.build_ledger(
        base,
        PRICES,
        FIXTURE / "benchmark-1306.csv",
        AS_OF,
        corporate_actions=EMPTY_TABLE,
        unit_sizes=_load("unit-sizes.json"),
    )
    without = copy.deepcopy(ledger)
    without["orders"] = [order for order in without["orders"] if order["decision_id"] not in added]
    assert built == without
