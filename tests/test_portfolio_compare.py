"""#1250（#1243 A1）保有ユニバースの比較データのテスト（合成 fixture のみ）。"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import corporate_actions as ca
from scripts import portfolio_compare as pc

FIXTURE = Path(__file__).parent / "fixtures" / "portfolio_compare"
HOLIDAYS = {date(2026, 11, 3), date(2026, 11, 23)}


def _sessions(start: date = date(2026, 10, 26), end: date = date(2026, 12, 2)) -> list[date]:
    out, day = [], start
    while day <= end:
        if day.weekday() < 5 and day not in HOLIDAYS:
            out.append(day)
        day += timedelta(days=1)
    return out


DAYS = _sessions()


def _rows(closes, days=DAYS, highs=None):
    return [
        {"date": d.isoformat(), "close": c, "high": (highs[i] if highs else c)}
        for i, (d, c) in enumerate(zip(days, closes))
    ]


def _linear(start, step, days=DAYS):
    return [start + step * i for i in range(len(days))]


EMPTY_TABLE = ca.load_corporate_actions({"schema_version": 1, "actions": []})
SECTOR_SYMBOL = {"sector:electric-appliances-precision": "1625", "sector:raw-materials-chemicals": "1620"}


def _build(prices, *, benchmarks=None, sector_of=None, table=EMPTY_TABLE, as_of="2026-12-02",
           session_state="CLOSED", universe=None):
    if benchmarks is None:
        benchmarks = {"1306": _rows(_linear(3000, 3)), "1321": _rows(_linear(40000, 20)),
                      "1625": _rows(_linear(800, 2))}
    if universe is None:
        universe = [{"security_code": code, "security_name": f"名{code}"} for code in sorted(prices)]
    return pc.build_portfolio_compare(
        universe=universe, prices=prices, benchmark_prices=benchmarks,
        sector_of=sector_of if sector_of is not None else {"9001": "電気機器"},
        sector_symbol=SECTOR_SYMBOL, corporate_actions=table, as_of=as_of,
        session_state=session_state, generated_at="2026-12-02T07:00:00Z",
    )


def _sec(result, code):
    return next(s for s in result["securities"] if s["security_code"] == code)


# ---------------------------------------------------------------------------
# ユニバース（公開投影 → コードと名前だけ、重複は1行）
# ---------------------------------------------------------------------------

def test_universe_dedupes_and_keeps_only_code_and_name():
    margin = json.loads((FIXTURE / "margin-positions.json").read_text(encoding="utf-8"))
    current = json.loads((FIXTURE / "current.json").read_text(encoding="utf-8"))
    universe, meta = pc.universe_from_projections([("margin-positions", margin), ("current", current)])
    assert universe == [
        {"security_code": "9001", "security_name": "合成電機"},  # 先に渡した source の名前を優先
        {"security_code": "9002", "security_name": "合成化学"},
        {"security_code": "9003", "security_name": "合成価格なし"},
        {"security_code": "9004", "security_name": "合成古い値"},
    ]
    assert meta == [{"source": "margin-positions", "as_of": "2026-12-01T08:03:00+09:00"},
                    {"source": "current", "as_of": "2026-08-08"}]


def test_universe_rejects_malformed_projection():
    with pytest.raises(pc.PortfolioCompareError):
        pc.universe_from_projections([("x", {"positions": [{"security_code": ""}]})])
    with pytest.raises(pc.PortfolioCompareError):
        pc.universe_from_projections([("x", {"positions": None})])


def test_cli_output_has_no_quantity_side_or_money_fields(tmp_path):
    out = tmp_path / "out.json"
    _run_cli(out)
    text = out.read_text(encoding="utf-8")
    for forbidden in ("quantity", "side", "repayment_deadline", "position_type", "avg_open_price",
                      "unrealized_pnl", "BUY", "SELL", "HOLD"):
        assert forbidden not in text
    payload = json.loads(text)
    assert [s["security_code"] for s in payload["securities"]] == ["9001", "9002", "9003", "9004"]


# ---------------------------------------------------------------------------
# CLI（fixture ファイル一式）
# ---------------------------------------------------------------------------

def _run_cli(out: Path, *extra: str) -> dict:
    args = [
        "--margin", str(FIXTURE / "margin-positions.json"),
        "--current", str(FIXTURE / "current.json"),
        "--prices-dir", str(FIXTURE / "prices"),
        "--stocks-master", str(FIXTURE / "stocks.json"),
        "--sector-config", str(FIXTURE / "sector-config.json"),
        "--corporate-actions", str(FIXTURE / "corporate-actions.json"),
        "--generated-at", "2026-12-02T07:00:00Z",
        "--output", str(out),
        *extra,
    ]
    if "--as-of" not in extra:
        args += ["--as-of", "2026-12-02"]
    if "--session-state" not in extra:
        args += ["--session-state", "CLOSED"]
    assert pc.main(args) == 0
    return json.loads(out.read_text(encoding="utf-8"))


def test_cli_fixture_end_to_end(tmp_path):
    payload = _run_cli(tmp_path / "out.json")
    assert payload["schema"] == "portfolio_compare_v1"
    assert payload["display_only"] is True
    assert payload["observation_at"] == "2026-12-02T15:30:00+09:00"
    assert payload["freshness_counts"] == {"FRESH": 2, "INTRADAY_PARTIAL": 0, "STALE": 1, "MISSING": 1}
    assert payload["benchmarks"]["topix"]["freshness"] == "FRESH"

    s9001 = _sec(payload, "9001")
    day = s9001["windows"]["day"]
    assert day["status"] == "OK"
    assert (day["base_date"], day["end_date"]) == ("2026-12-01", "2026-12-02")
    assert day["return_pct"] == pytest.approx((1250 / 1240 - 1) * 100, abs=1e-6)
    topix = day["relative"]["topix"]
    assert topix["vs_pct"] == pytest.approx(day["return_pct"] - topix["benchmark_return_pct"], abs=1e-6)
    # 当日高値 1290・終値 1250
    assert s9001["day_high_pullback"]["pullback_pct"] == pytest.approx((1 - 1250 / 1290) * 100, abs=1e-6)
    assert s9001["sector"] == {"tse33": "電気機器", "topix17": "sector:electric-appliances-precision",
                               "benchmark_symbol": "1625", "status": "OK"}

    # 9002: 化学 → 1620 の価格がない → 対セクターだけ UNKNOWN、他は計算する
    s9002 = _sec(payload, "9002")
    assert s9002["windows"]["5d_completed"]["status"] == "OK"
    assert s9002["windows"]["5d_completed"]["relative"]["sector"]["reason"] == pc.REASON_BENCHMARK_MISSING
    assert s9002["windows"]["5d_completed"]["relative"]["topix"]["status"] == "OK"


def test_cli_default_as_of_is_latest_universe_date(tmp_path):
    out = tmp_path / "out.json"
    args = [
        "--margin", str(FIXTURE / "margin-positions.json"), "--current", str(FIXTURE / "current.json"),
        "--prices-dir", str(FIXTURE / "prices"), "--stocks-master", str(FIXTURE / "stocks.json"),
        "--sector-config", str(FIXTURE / "sector-config.json"),
        "--corporate-actions", str(FIXTURE / "corporate-actions.json"),
        "--session-state", "CLOSED", "--generated-at", "2026-12-02T07:00:00Z", "--output", str(out),
    ]
    assert pc.main(args) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["as_of"] == "2026-12-02"


# ---------------------------------------------------------------------------
# 欠損・古い値・休場・分割・重複
# ---------------------------------------------------------------------------

def test_missing_and_stale_securities_are_unknown_not_zero():
    stale_days = [d for d in DAYS if d <= date(2026, 11, 27)]
    result = _build({"9001": _rows(_linear(1000, 10)), "9004": _rows(_linear(500, 1), stale_days)},
                    universe=[{"security_code": c, "security_name": c} for c in ("9001", "9003", "9004")])
    for code, freshness, reason in (("9003", "MISSING", pc.REASON_SECURITY_MISSING),
                                    ("9004", "STALE", pc.REASON_SECURITY_STALE)):
        sec = _sec(result, code)
        assert sec["freshness"] == freshness
        for window in sec["windows"].values():
            assert window["status"] == "UNKNOWN" and window["reason"] == reason
            assert window["return_pct"] is None
            assert all(r["vs_pct"] is None for r in window["relative"].values())
        assert sec["day_high_pullback"]["pullback_pct"] is None
        assert sec["window_high_20d"]["below_high_pct"] is None
    assert _sec(result, "9004")["last_observation_date"] == "2026-11-27"


def test_holiday_gap_counts_sessions_not_calendar_days():
    result = _build({"9001": _rows(_linear(1000, 10))})
    w20 = _sec(result, "9001")["windows"]["20d_completed"]
    # 11/3・11/23 の休場をまたいでも 20 立会日前の終値が基準
    assert w20["status"] == "OK"
    assert (w20["base_date"], w20["end_date"]) == (DAYS[-21].isoformat(), "2026-12-02")
    assert w20["base_date"] == "2026-11-02"
    high = _sec(result, "9001")["window_high_20d"]
    assert high["window_start"] == w20["base_date"]


def test_as_of_on_holiday_marks_everything_stale():
    result = _build({"9001": _rows(_linear(1000, 10))}, as_of="2026-12-03",
                    benchmarks={"1306": _rows(_linear(3000, 3))})
    assert _sec(result, "9001")["freshness"] == "STALE"
    assert result["benchmarks"]["topix"]["freshness"] == "STALE"


def test_split_in_window_makes_only_that_window_unknown():
    table = ca.load_corporate_actions_file(FIXTURE / "corporate-actions.json")
    result = _build({"9002": _rows([2000 + (i % 3) * 20 for i in range(len(DAYS))])},
                    sector_of={"9002": "化学"}, table=table)
    sec = _sec(result, "9002")
    assert sec["windows"]["20d_completed"]["status"] == "UNKNOWN"
    assert sec["windows"]["20d_completed"]["reason"] == pc.REASON_SPLIT_IN_WINDOW
    assert sec["windows"]["20d_completed"]["return_pct"] is None
    assert sec["window_high_20d"]["reason"] == pc.REASON_SPLIT_IN_WINDOW
    assert sec["windows"]["5d_completed"]["status"] == "OK"
    assert "企業行動表に載っていない分割は検出できない" in result["price_basis"]["split_adjustment"]


def test_unknown_corporate_action_fails_closed():
    table = ca.load_corporate_actions({"schema_version": 1, "actions": [{
        "security_code": "9001", "action_type": "MERGER", "effective_date": "2026-11-30",
        "evidence_type": "PRIMARY_SOURCE", "evidence_checked_at": "2026-12-01T00:00:00Z",
        "recorded_by": "synthetic", "evidence_url": "https://example.invalid/x"}]})
    result = _build({"9001": _rows(_linear(1000, 10))}, table=table)
    windows = _sec(result, "9001")["windows"]
    assert windows["day"]["status"] == "OK"
    assert windows["3d_completed"]["reason"] == pc.REASON_CORPORATE_ACTION_UNKNOWN


def test_duplicate_date_in_security_prices_is_unknown():
    rows = _rows(_linear(1000, 10))
    rows.append(dict(rows[-1]))
    sec = _sec(_build({"9001": rows}), "9001")
    assert sec["windows"]["day"]["status"] == "UNKNOWN"
    assert sec["windows"]["day"]["reason"] == "DUPLICATE_DATE"
    assert sec["day_high_pullback"] == {"status": "UNKNOWN", "reason": "DUPLICATE_DATE", "pullback_pct": None}


def test_rows_after_as_of_are_ignored_and_missing_as_of_row_is_stale():
    rows = _rows(_linear(1000, 10))
    # as_of より後の行があっても、as_of 時点の値として計算する
    past = _build({"9001": rows}, as_of="2026-11-30")
    sec = _sec(past, "9001")
    assert sec["freshness"] == "FRESH"
    assert sec["last_observation_date"] == "2026-11-30"
    assert sec["last_completed_session"] == "2026-11-30"
    assert sec["windows"]["5d_completed"]["end_date"] == "2026-11-30"
    assert sec["windows"]["5d_completed"]["status"] == "OK"
    assert past["benchmarks"]["topix"]["freshness"] == "FRESH"
    # as_of（休場 11/23）の行がなく、後の行だけある → STALE（FRESH にしない）
    holiday = _sec(_build({"9001": rows}, as_of="2026-11-23"), "9001")
    assert holiday["freshness"] == "STALE"
    assert holiday["last_observation_date"] == "2026-11-20"
    assert all(w["status"] == "UNKNOWN" for w in holiday["windows"].values())


def test_invalid_close_value_is_unknown():
    rows = _rows(_linear(1000, 10))
    rows[3]["close"] = None
    sec = _sec(_build({"9001": rows}), "9001")
    assert sec["windows"]["day"]["status"] == "UNKNOWN"
    assert sec["windows"]["day"]["reason"] == "INVALID_VALUE"


def test_benchmark_missing_a_session_is_not_synchronized():
    bench_days = [d for d in DAYS if d != date(2026, 11, 30)]
    result = _build({"9001": _rows(_linear(1000, 10))},
                    benchmarks={"1306": _rows(_linear(3000, 3), bench_days),
                                "1321": _rows(_linear(40000, 20)), "1625": _rows(_linear(800, 2))})
    w5 = _sec(result, "9001")["windows"]["5d_completed"]
    assert w5["status"] == "OK"  # 銘柄自身の騰落は出す
    assert w5["relative"]["topix"]["reason"] == "SERIES_NOT_SYNCHRONIZED"
    assert w5["relative"]["nikkei225"]["status"] == "OK"


def test_unmapped_sector():
    sec = _sec(_build({"9001": _rows(_linear(1000, 10))}, sector_of={}), "9001")
    assert sec["sector"]["status"] == "UNKNOWN"
    assert sec["windows"]["day"]["relative"]["sector"]["reason"] == pc.REASON_SECTOR_UNMAPPED


def test_day_high_below_close_is_invalid():
    closes = _linear(1000, 10)
    highs = list(closes)
    highs[-1] = closes[-1] - 1
    sec = _sec(_build({"9001": _rows(closes, highs=highs)}), "9001")
    assert sec["day_high_pullback"] == {"status": "UNKNOWN", "reason": pc.REASON_INVALID_DAY_RANGE,
                                        "pullback_pct": None}


# ---------------------------------------------------------------------------
# 場中（当日込み / 直近完了の区別）
# ---------------------------------------------------------------------------

def test_open_session_separates_completed_windows_from_today():
    result = _build({"9001": _rows(_linear(1000, 10))}, session_state="OPEN")
    sec = _sec(result, "9001")
    assert result["observation_at"] is None
    assert sec["freshness"] == "INTRADAY_PARTIAL"
    assert sec["last_completed_session"] == "2026-12-01"
    assert sec["windows"]["3d_completed"]["end_date"] == "2026-12-01"
    assert sec["windows"]["3d_completed"]["end_basis"] == "LAST_COMPLETED_SESSION"
    assert sec["windows"]["3d_including_today"]["end_date"] == "2026-12-02"
    assert sec["windows"]["3d_including_today"]["end_basis"] == "AS_OF"
    assert sec["windows"]["3d_completed"]["return_pct"] != sec["windows"]["3d_including_today"]["return_pct"]
    assert sec["window_high_20d"]["status"] == "OK"


def test_session_state_auto():
    as_of = date(2026, 12, 2)
    jst = timezone(timedelta(hours=9))
    assert pc._session_state_auto(as_of, datetime(2026, 12, 2, 10, 0, tzinfo=jst)) == "OPEN"
    assert pc._session_state_auto(as_of, datetime(2026, 12, 2, 15, 30, tzinfo=jst)) == "CLOSED"
    assert pc._session_state_auto(as_of, datetime(2026, 12, 3, 1, 0, tzinfo=jst)) == "CLOSED"
    with pytest.raises(pc.PortfolioCompareError):
        pc._session_state_auto(as_of, datetime(2026, 12, 1, 23, 0, tzinfo=jst))


# ---------------------------------------------------------------------------
# 契約
# ---------------------------------------------------------------------------

def test_no_judgement_labels_or_rankings():
    result = _build({"9001": _rows(_linear(1000, 10))})
    text = json.dumps(result, ensure_ascii=False)
    for word in ("過熱", "出遅れ", "rank", "signal", "recommend", "threshold\":"):
        assert word not in text.replace("判定ラベル（過熱・出遅れ等）", "")


def test_invalid_arguments_raise():
    with pytest.raises(pc.PortfolioCompareError):
        _build({}, as_of="2026/12/02")
    with pytest.raises(pc.PortfolioCompareError):
        _build({}, session_state="AUTO")


def test_topix17_mapping_covers_all_33_and_matches_sector_config():
    config = json.loads(Path("data/config/money-flow-sector-v1.json").read_text(encoding="utf-8"))
    ids = {s["id"] for s in config["sectors"]}
    assert len(pc.TSE33_TO_TOPIX17) == 33
    assert set(pc.TSE33_TO_TOPIX17.values()) == ids
    assert pc.topix17_for("情報・通信") == "sector:it-services"  # 「業」を省く表記
    assert pc.topix17_for("不明") is None
    assert pc.sector_symbols(config)["sector:it-services"] == "1626"


def test_read_price_csv_keeps_bad_numbers_as_none(tmp_path):
    path = tmp_path / "9999.csv"
    path.write_text("Date,Open,High,Low,Close,AdjustedClose,Volume\n"
                    "2026-12-01,1,2,1,nan,1,1\n2026-12-02,1,2,1,1.5,1,1\n", encoding="utf-8")
    assert pc.read_price_csv(path) == [{"date": "2026-12-01", "high": 2.0, "close": None},
                                       {"date": "2026-12-02", "high": 2.0, "close": 1.5}]
