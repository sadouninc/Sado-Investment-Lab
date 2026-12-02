"""#1254（#1243 B2）毎時の場中表のテスト（合成 fixture のみ、ネットワークに依存しない）。"""
from __future__ import annotations

import copy
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import corporate_actions as ca
from scripts import intraday_holdings_compare as ihc
from scripts import portfolio_compare as pc

FIXTURE = Path(__file__).parent / "fixtures" / "intraday_holdings_compare"
JST = timezone(timedelta(hours=9))
RUN_AT = datetime(2026, 12, 2, 10, 15, tzinfo=JST)  # 水曜の前場
CHARTS = json.loads((FIXTURE / "charts-2026-12-02-1015.json").read_text(encoding="utf-8"))
EMPTY_TABLE = ca.load_corporate_actions({"schema_version": 1, "actions": []})


def _fetcher(charts=None, *, fail=()):
    charts = CHARTS if charts is None else charts
    calls: list[str] = []

    def fetch(symbol: str):
        calls.append(symbol)
        if symbol in fail or symbol not in charts:
            raise OSError("synthetic network failure")
        return copy.deepcopy(charts[symbol])

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


def _universe():
    entries = ihc.parse_codes((FIXTURE / "codes.txt").read_text(encoding="utf-8"), suffix=".txt")
    return ihc.normalize_universe(entries)


def _build(fetched_at=RUN_AT, charts=None, daily=None, fail=()):
    universe, notes = _universe()
    return ihc.build_intraday_compare(
        universe=universe, input_notes=notes, fetcher=_fetcher(charts, fail=fail),
        fetched_at=fetched_at, daily=daily,
    )


def _by_code(result):
    return {s["security_code"]: s for s in result["securities"]}


def _shift_observation(charts, symbol, new_time: datetime):
    charts[symbol]["chart"]["result"][0]["meta"]["regularMarketTime"] = int(new_time.timestamp())


# ---------------------------------------------------------------------------
# 入力
# ---------------------------------------------------------------------------

def test_duplicate_and_invalid_codes_are_reported_not_repeated():
    universe, notes = _universe()
    assert [u["security_code"] for u in universe] == ["9001", "9002", "9004"]
    assert universe[0]["security_name"] == "合成デンキ"
    issues = {(n["security_code"], n["issue"]) for n in notes}
    assert ("9001", "DUPLICATE_CODE") in issues
    assert ("ABC", ihc.REASON_INVALID_CODE) in issues


def test_json_codes_and_suffix_normalization():
    entries = ihc.parse_codes(json.dumps({"codes": ["7203.T", {"security_code": "285a", "security_name": "X"}]}),
                              suffix=".json")
    universe, notes = ihc.normalize_universe(entries)
    assert [u["security_code"] for u in universe] == ["7203", "285A"]
    assert notes == []
    with pytest.raises(ihc.IntradayCompareError):
        ihc.parse_codes("{not json", suffix=".json")


def test_cli_requires_codes_and_output_dir_without_public_defaults():
    with pytest.raises(SystemExit):
        ihc.run([], fetcher=_fetcher(), now=RUN_AT)
    with pytest.raises(SystemExit):
        ihc.run(["--codes", str(FIXTURE / "codes.txt")], fetcher=_fetcher(), now=RUN_AT)


# ---------------------------------------------------------------------------
# 計算（前場の正常系）
# ---------------------------------------------------------------------------

def test_intraday_change_pullback_and_relative():
    result = _build()
    assert result["session_phase"] == ihc.PHASE_MORNING
    assert result["market_day"] == ihc.MARKET_DAY_OBSERVED
    assert result["benchmarks"]["topix"]["change_pct"] == pytest.approx(1.0)
    assert result["benchmarks"]["nikkei225"]["change_pct"] == pytest.approx(0.5)
    sec = _by_code(result)["9001"]
    quote = sec["quote"]
    assert quote["status"] == ihc.STATUS_OK
    assert quote["value"] == 1030
    assert quote["previous_close"] == 1000
    assert quote["previous_close_date"] == "2026-12-01"
    assert quote["observed_at"] == "2026-12-02T09:55:00+09:00"
    assert quote["change_pct"] == pytest.approx(3.0)
    assert sec["day_high_pullback"]["pullback_pct"] == pytest.approx((1 - 1030 / 1050) * 100)
    assert sec["relative"]["topix"]["vs_pct"] == pytest.approx(2.0)
    assert sec["relative"]["nikkei225"]["vs_pct"] == pytest.approx(2.5)
    assert sec["delay"] == {"minutes": 20.0, "status": ihc.DELAY_AS_EXPECTED}
    assert result["fetched_at"] == "2026-12-02T10:15:00+09:00"
    assert result["source"]["name"] == ihc.SOURCE_NAME
    assert "遅れ" in result["source"]["delay_note"]


def test_reuses_market_provider_fetch_and_symbols():
    assert ihc.BENCHMARKS[0][1] == "1306.T"
    assert ihc.BENCHMARKS[1][1] == "^N225"
    universe, notes = _universe()
    fetch = _fetcher()
    ihc.build_intraday_compare(universe=universe, input_notes=notes, fetcher=fetch, fetched_at=RUN_AT)
    assert fetch.calls == ["1306.T", "^N225", "9001.T", "9002.T", "9004.T"]


# ---------------------------------------------------------------------------
# fail-closed
# ---------------------------------------------------------------------------

def test_fetch_failure_is_unknown_not_zero():
    sec = _by_code(_build())["9004"]  # chart.result が null
    assert sec["quote"]["status"] == ihc.STATUS_UNKNOWN
    assert sec["quote"]["reason"] == ihc.REASON_INVALID_PAYLOAD
    assert sec["quote"]["value"] is None and sec["quote"]["change_pct"] is None
    assert sec["relative"]["topix"]["status"] == ihc.STATUS_UNKNOWN
    raised = _by_code(_build(fail={"9001.T"}))["9001"]
    assert raised["quote"]["reason"] == ihc.REASON_FETCH_FAILED
    assert raised["quote"]["value"] is None


def test_benchmark_failure_makes_only_relative_unknown():
    sec = _by_code(_build(fail={"1306.T"}))["9001"]
    assert sec["quote"]["change_pct"] == pytest.approx(3.0)
    assert sec["relative"]["topix"] == {"status": ihc.STATUS_UNKNOWN, "reason": ihc.REASON_BENCHMARK_UNKNOWN,
                                        "vs_pct": None}
    assert sec["relative"]["nikkei225"]["status"] == ihc.STATUS_OK


def test_delayed_value_is_flagged_and_not_compared_across_times():
    result = _build()
    sec = _by_code(result)["9002"]
    assert sec["quote"]["change_pct"] == pytest.approx(-1.0)
    assert sec["delay"] == {"minutes": 55.0, "status": ihc.DELAY_DELAYED}
    assert sec["relative"]["topix"]["reason"] == ihc.REASON_OBSERVATION_TIME_MISMATCH
    assert sec["relative"]["topix"]["vs_pct"] is None
    markdown = ihc.render_markdown(result)
    assert "9002 合成テツドウ※遅延" in markdown
    assert "9002 対TOPIX: OBSERVATION_TIME_MISMATCH" in markdown


def test_missing_observation_time_is_unknown():
    charts = copy.deepcopy(CHARTS)
    del charts["9001.T"]["chart"]["result"][0]["meta"]["regularMarketTime"]
    sec = _by_code(_build(charts=charts))["9001"]
    assert sec["quote"]["reason"] == ihc.REASON_OBSERVATION_TIME_MISSING
    assert sec["quote"]["value"] is None


def test_future_observation_is_unknown():
    charts = copy.deepcopy(CHARTS)
    _shift_observation(charts, "9001.T", RUN_AT + timedelta(hours=1))
    assert _by_code(_build(charts=charts))["9001"]["quote"]["reason"] == ihc.REASON_OBSERVATION_IN_FUTURE


def test_slightly_future_observation_has_zero_delay():
    charts = copy.deepcopy(CHARTS)
    _shift_observation(charts, "9001.T", RUN_AT + timedelta(minutes=3))
    sec = _by_code(_build(charts=charts))["9001"]
    assert sec["quote"]["status"] == ihc.STATUS_OK
    assert sec["delay"] == {"minutes": 0.0, "status": ihc.DELAY_AS_EXPECTED}


def test_empty_detail_is_kept():
    assert ihc._unknown_quote("X", ihc.REASON_FETCH_FAILED, "")["detail"] == ""


def test_pre_open_does_not_reuse_previous_day_values():
    charts = copy.deepcopy(CHARTS)
    yesterday_close = datetime(2026, 12, 1, 15, 30, tzinfo=JST)
    for symbol in charts:
        if charts[symbol]["chart"]["result"]:
            _shift_observation(charts, symbol, yesterday_close)
    result = _build(fetched_at=datetime(2026, 12, 2, 8, 30, tzinfo=JST), charts=charts)
    assert result["session_phase"] == ihc.PHASE_PRE_OPEN
    assert result["market_day"] == ihc.MARKET_DAY_NO_DATA
    for sec in result["securities"]:
        assert sec["quote"]["value"] is None
        assert sec["quote"]["change_pct"] is None
    sec = _by_code(result)["9001"]
    assert sec["quote"]["reason"] == ihc.REASON_NO_OBSERVATION_TODAY
    assert sec["quote"]["latest_observed_at"] == "2026-12-01T15:30:00+09:00"


def test_market_holiday_weekday_is_no_session_data():
    # 2026-11-23（勤労感謝の日、月曜）: 平日だが当日の観測がない。
    charts = copy.deepcopy(CHARTS)
    friday_close = datetime(2026, 11, 20, 15, 30, tzinfo=JST)
    for symbol in charts:
        if charts[symbol]["chart"]["result"]:
            _shift_observation(charts, symbol, friday_close)
    result = _build(fetched_at=datetime(2026, 11, 23, 10, 15, tzinfo=JST), charts=charts)
    assert result["session_phase"] == ihc.PHASE_MORNING
    assert result["market_day"] == ihc.MARKET_DAY_NO_DATA
    assert all(s["quote"]["change_pct"] is None for s in result["securities"])
    assert "休場日の可能性" in ihc.render_markdown(result)


def test_weekend_is_labelled():
    charts = copy.deepcopy(CHARTS)
    for symbol in charts:
        if charts[symbol]["chart"]["result"]:
            _shift_observation(charts, symbol, datetime(2026, 12, 4, 15, 30, tzinfo=JST))
    result = _build(fetched_at=datetime(2026, 12, 5, 10, 15, tzinfo=JST), charts=charts)
    assert result["session_phase"] == ihc.PHASE_WEEKEND
    assert result["market_day"] == ihc.MARKET_DAY_WEEKEND
    assert all(s["quote"]["value"] is None for s in result["securities"])


def test_after_close_delay_is_not_applicable():
    charts = copy.deepcopy(CHARTS)
    close = datetime(2026, 12, 2, 15, 30, tzinfo=JST)
    for symbol in charts:
        if charts[symbol]["chart"]["result"]:
            _shift_observation(charts, symbol, close)
    result = _build(fetched_at=datetime(2026, 12, 2, 17, 0, tzinfo=JST), charts=charts)
    assert result["session_phase"] == ihc.PHASE_AFTER_CLOSE
    sec = _by_code(result)["9002"]
    assert sec["delay"]["status"] == ihc.DELAY_NOT_APPLICABLE
    assert sec["relative"]["topix"]["vs_pct"] == pytest.approx(-2.0)


@pytest.mark.parametrize(
    ("hour", "minute", "phase"),
    [(8, 59, ihc.PHASE_PRE_OPEN), (9, 0, ihc.PHASE_MORNING), (11, 30, ihc.PHASE_LUNCH),
     (12, 30, ihc.PHASE_AFTERNOON), (15, 29, ihc.PHASE_AFTERNOON), (15, 30, ihc.PHASE_AFTER_CLOSE)],
)
def test_session_phase_boundaries(hour, minute, phase):
    assert ihc.session_phase(datetime(2026, 12, 2, hour, minute, tzinfo=JST)) == phase


def test_invalid_day_range_and_missing_high():
    charts = copy.deepcopy(CHARTS)
    charts["9001.T"]["chart"]["result"][0]["meta"]["regularMarketDayHigh"] = 1000  # 現在値 1030 より低い
    assert _by_code(_build(charts=charts))["9001"]["day_high_pullback"]["reason"] == ihc.REASON_INVALID_DAY_RANGE
    charts = copy.deepcopy(CHARTS)
    meta = charts["9001.T"]["chart"]["result"][0]
    del meta["meta"]["regularMarketDayHigh"]
    meta["indicators"]["quote"][0]["high"][-1] = None
    assert _by_code(_build(charts=charts))["9001"]["day_high_pullback"]["reason"] == ihc.REASON_DAY_HIGH_MISSING
    # meta に高値がなければ当日の日足の高値を使う。
    charts = copy.deepcopy(CHARTS)
    del charts["9001.T"]["chart"]["result"][0]["meta"]["regularMarketDayHigh"]
    assert _by_code(_build(charts=charts))["9001"]["quote"]["day_high"] == 1050


def test_missing_previous_close_is_unknown():
    charts = copy.deepcopy(CHARTS)
    result = charts["9001.T"]["chart"]["result"][0]
    result["timestamp"] = result["timestamp"][-1:]
    result["indicators"]["quote"][0] = {"close": [1030], "high": [1050]}
    sec = _by_code(_build(charts=charts))["9001"]
    assert sec["quote"]["status"] == ihc.STATUS_UNKNOWN
    assert sec["quote"]["reason"] == ihc.REASON_PREVIOUS_CLOSE_MISSING
    assert sec["quote"]["value"] == 1030  # 観測値は残すが騰落は出さない
    assert sec["quote"]["change_pct"] is None


def test_no_recommendation_labels_in_output():
    result = _build()
    # 「出さない」と書いた注記そのものは除いて調べる。
    text = (json.dumps(result, ensure_ascii=False) + ihc.render_markdown(result)).replace(ihc.DISPLAY_NOTE, "")
    for word in ("BUY", "SELL", "HOLD", "買い", "売り", "過熱", "出遅れ", "rank"):
        assert word not in text


# ---------------------------------------------------------------------------
# 日足（#1250）の重ね合わせ
# ---------------------------------------------------------------------------

def _sessions(end: date, count: int) -> list[date]:
    out, day = [], end
    while len(out) < count:
        if day.weekday() < 5 and day != date(2026, 11, 23):
            out.append(day)
        day -= timedelta(days=1)
    return sorted(out)


def _rows(days, start, step):
    return [{"date": d.isoformat(), "close": start + step * i, "high": start + step * i} for i, d in enumerate(days)]


def _daily(run_date=date(2026, 12, 2), stale_code=None):
    days = _sessions(date(2026, 12, 1), 25)
    prices = {"9001": _rows(days, 1000, 2), "9002": _rows(days, 2000, -2)}
    if stale_code:
        prices[stale_code] = prices[stale_code][:-1]
    bench = {"1306": _rows(days, 3000, 1), "1321": _rows(days, 30000, 0)}
    universe, _ = _universe()
    return ihc.build_daily_layer(
        universe=universe, prices=prices, benchmark_prices=bench, sector_of={}, sector_symbol={},
        corporate_actions=EMPTY_TABLE, run_date=run_date, generated_at="2026-12-02T01:15:00+00:00",
    )


def test_daily_layer_reuses_portfolio_compare_completed_windows():
    daily = _daily()
    assert daily["as_of"] == "2026-12-01"
    assert daily["module"].startswith("scripts.portfolio_compare")
    assert "カレンダー" in daily["note"]
    layer = daily["securities"]["9001"]
    five = layer["windows"]["5d_completed"]
    assert five["end_date"] == "2026-12-01"
    assert five["return_pct"] == pytest.approx(((1000 + 2 * 24) / (1000 + 2 * 19) - 1) * 100)
    assert five["vs_topix_pct"] is not None
    assert daily["securities"]["9004"]["freshness"] == pc.MISSING

    result = _build(daily=daily)
    sec = _by_code(result)["9001"]
    assert sec["daily"]["aligned_with_previous_close"] is True
    assert result["daily"]["as_of"] == "2026-12-01"
    assert "securities" not in result["daily"]
    markdown = ihc.render_markdown(result)
    assert f"{five['return_pct']:+.2f}%" in markdown


def test_daily_layer_stale_security_is_unknown_not_filled():
    daily = _daily(stale_code="9002")
    layer = daily["securities"]["9002"]
    assert layer["freshness"] == pc.STALE
    assert layer["windows"]["20d_completed"]["return_pct"] is None


def test_daily_layer_without_rows_before_today():
    universe, _ = _universe()
    daily = ihc.build_daily_layer(
        universe=universe, prices={"9001": [{"date": "2026-12-02", "close": 1, "high": 1}]},
        benchmark_prices={}, sector_of={}, sector_symbol={}, corporate_actions=EMPTY_TABLE,
        run_date=date(2026, 12, 2), generated_at="x",
    )
    assert daily["status"] == ihc.STATUS_UNKNOWN
    assert daily["reason"] == ihc.REASON_NO_DAILY_BEFORE_TODAY
    sec = _by_code(_build(daily=daily))["9001"]
    assert sec["daily"]["status"] == ihc.STATUS_UNKNOWN


def test_daily_not_requested_by_default():
    sec = _by_code(_build())["9001"]
    assert sec["daily"] == {"status": ihc.STATUS_UNKNOWN, "reason": ihc.REASON_DAILY_NOT_REQUESTED}


# ---------------------------------------------------------------------------
# 出力（Markdown / JSON、出力先は repo の外）
# ---------------------------------------------------------------------------

def test_markdown_is_phone_sized_and_starts_with_observation_time():
    markdown = ihc.render_markdown(_build())
    lines = markdown.splitlines()
    assert lines[0].startswith("# 場中表 2026-12-02（前場）")
    assert lines[2].startswith("- 観測時刻: 09:20〜09:55 JST")
    header = next(line for line in lines if line.startswith("| 銘柄"))
    assert header.count("|") - 1 == 6
    assert "| 9004 合成取得失敗 | UNKNOWN |" in markdown
    assert "入力 9001: DUPLICATE_CODE" in markdown


def test_output_inside_repository_is_refused(tmp_path):
    with pytest.raises(ihc.IntradayCompareError):
        ihc.ensure_outside_repo(ihc.REPO_ROOT / "data" / "intraday")
    with pytest.raises(ihc.IntradayCompareError):
        ihc.ensure_outside_repo(ihc.REPO_ROOT)
    fetch = _fetcher()
    with pytest.raises(ihc.IntradayCompareError):
        ihc.run(["--codes", str(FIXTURE / "codes.txt"), "--output-dir", str(ihc.REPO_ROOT / "out")],
                fetcher=fetch, now=RUN_AT)
    assert fetch.calls == []  # 取得の前に止める
    assert ihc.main(["--codes", str(FIXTURE / "codes.txt"), "--output-dir", str(ihc.REPO_ROOT / "out")]) == 2
    assert not (ihc.REPO_ROOT / "out").exists()


def test_run_writes_json_and_markdown_outside_repo(tmp_path):
    out = tmp_path / "private-out"
    json_path, md_path = ihc.run(
        ["--codes", str(FIXTURE / "codes.txt"), "--output-dir", str(out)], fetcher=_fetcher(), now=RUN_AT,
    )
    assert ihc.REPO_ROOT.resolve() not in json_path.resolve().parents
    assert json_path.name == "intraday-holdings-compare-20261202-1015.json"
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["schema"] == ihc.SCHEMA
    assert data["display_only"] is True
    assert md_path.read_text(encoding="utf-8").startswith("# 場中表")


def test_run_with_prices_dir(tmp_path):
    prices_dir = tmp_path / "prices"
    prices_dir.mkdir()
    days = _sessions(date(2026, 12, 1), 25)
    for symbol, start in (("9001", 1000), ("1306", 3000), ("1321", 30000)):
        lines = ["Date,Open,High,Low,Close,Volume"] + [
            f"{d.isoformat()},{start + i},{start + i},{start + i},{start + i},1" for i, d in enumerate(days)
        ]
        (prices_dir / f"{symbol}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (tmp_path / "stocks.json").write_text(json.dumps({"stocks": []}), encoding="utf-8")
    (tmp_path / "sectors.json").write_text(json.dumps({"sectors": []}), encoding="utf-8")
    (tmp_path / "ca.json").write_text(json.dumps({"schema_version": 1, "actions": []}), encoding="utf-8")
    json_path, _ = ihc.run(
        ["--codes", str(FIXTURE / "codes.txt"), "--output-dir", str(tmp_path / "out"),
         "--prices-dir", str(prices_dir), "--stocks-master", str(tmp_path / "stocks.json"),
         "--sector-config", str(tmp_path / "sectors.json"), "--corporate-actions", str(tmp_path / "ca.json")],
        fetcher=_fetcher(), now=RUN_AT,
    )
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["daily"]["as_of"] == "2026-12-01"
    sec = _by_code(data)["9001"]
    assert sec["daily"]["windows"]["20d_completed"]["status"] == "OK"
    assert _by_code(data)["9002"]["daily"]["freshness"] == pc.MISSING


# ---------------------------------------------------------------------------
# #1259（#1258 レビュー P3-1〜P3-3）: 場中表の誤読防止
# ---------------------------------------------------------------------------

def _all_observed_at(moment: datetime):
    charts = copy.deepcopy(CHARTS)
    for symbol in charts:
        if charts[symbol]["chart"]["result"]:
            _shift_observation(charts, symbol, moment)
    return charts


def test_lunch_break_morning_close_value_is_not_delayed():
    # 12:15 取得・11:30 観測（前場引け）: 45 分前の値だが遅延ではない。
    charts = _all_observed_at(datetime(2026, 12, 2, 11, 30, tzinfo=JST))
    result = _build(fetched_at=datetime(2026, 12, 2, 12, 15, tzinfo=JST), charts=charts)
    assert result["session_phase"] == ihc.PHASE_LUNCH
    sec = _by_code(result)["9001"]
    assert sec["delay"] == {"minutes": 45.0, "status": ihc.DELAY_MORNING_CLOSE}
    assert result["benchmarks"]["topix"]["delay"]["status"] == ihc.DELAY_MORNING_CLOSE
    assert sec["quote"]["change_pct"] == pytest.approx(3.0)  # 値の計算は変えない
    markdown = ihc.render_markdown(result)
    assert "※遅延" not in markdown
    assert "前場引けの値" in markdown


def test_lunch_break_older_observation_is_still_delayed():
    # 昼休みでも前場引けより前（10:00）の値は従来どおり遅延。
    charts = _all_observed_at(datetime(2026, 12, 2, 11, 30, tzinfo=JST))
    _shift_observation(charts, "9002.T", datetime(2026, 12, 2, 10, 0, tzinfo=JST))
    result = _build(fetched_at=datetime(2026, 12, 2, 12, 15, tzinfo=JST), charts=charts)
    assert _by_code(result)["9002"]["delay"]["status"] == ihc.DELAY_DELAYED
    assert _by_code(result)["9001"]["delay"]["status"] == ihc.DELAY_MORNING_CLOSE
    assert "9002 合成テツドウ※遅延" in ihc.render_markdown(result)


def test_afternoon_open_with_morning_values_is_delayed():
    # 12:30 以降に取得元がまだ前場の値を返すなら従来どおり DELAYED。
    charts = _all_observed_at(datetime(2026, 12, 2, 11, 30, tzinfo=JST))
    result = _build(fetched_at=datetime(2026, 12, 2, 12, 40, tzinfo=JST), charts=charts)
    assert result["session_phase"] == ihc.PHASE_AFTERNOON
    assert _by_code(result)["9001"]["delay"]["status"] == ihc.DELAY_DELAYED
    markdown = ihc.render_markdown(result)
    assert "9001 合成デンキ※遅延" in markdown
    assert "前場引けの値" not in markdown


def test_pre_open_weekday_wording_is_not_holiday():
    # 8:30 実行（平日・寄り前）: 休場日の可能性とは書かない。
    charts = _all_observed_at(datetime(2026, 12, 1, 15, 30, tzinfo=JST))
    result = _build(fetched_at=datetime(2026, 12, 2, 8, 30, tzinfo=JST), charts=charts)
    assert result["session_phase"] == ihc.PHASE_PRE_OPEN
    assert result["market_day"] == ihc.MARKET_DAY_NO_DATA  # データの分類は変えない
    markdown = ihc.render_markdown(result)
    assert "寄り前のため当日の値はまだありません" in markdown
    assert "休場日の可能性" not in markdown


def test_security_name_control_characters_do_not_break_table():
    entries = ihc.parse_codes((FIXTURE / "codes-control-chars.json").read_text(encoding="utf-8"), suffix=".json")
    universe, notes = ihc.normalize_universe(entries)
    result = ihc.build_intraday_compare(universe=universe, input_notes=notes, fetcher=_fetcher(), fetched_at=RUN_AT)
    markdown = ihc.render_markdown(result)
    rows = [line for line in markdown.splitlines() if line.startswith("| 900")]
    assert len(rows) == 2
    for row in rows:
        assert row.count("|") == 7  # 6 列のまま
    assert "| 9001 合成 デンキ 本社｜東京 第一 |" in markdown
    assert "9002 合成テツドウ 二部" in markdown
    assert "入力 AB C: INVALID_CODE" in markdown
    assert "\r" not in markdown and "\t" not in markdown and " " not in markdown
    # JSON 側の名前はそのまま残す（表示だけ整える）。
    assert _by_code(result)["9001"]["security_name"] == "合成\nデンキ\r\n本社|東京\t第一"
