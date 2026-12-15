"""#1595（#1545 S3a）: 材料イベントの発表後騰落・方向判定・集計を S1 v1 どおりに固定する。

合成データのみ。銘柄コード 9991・9992 と価格はすべて架空。1306 のコードは市場の役として使うが、
値は架空（実際の TOPIX 連動 ETF の値ではない）。期待値は実装の出力を写さず、式から手で決めた値。

基本の場面（`scenario()`）:
- 暦: 2030-01-07（月）からの平日 90 日（祝日なし）。添字 i で呼ぶ（i=69 が金曜、i=70 が月曜）。
- 1306: 履歴は始値・終値とも 1000（日次騰落 0）。D*（i=71）は始値 1000・終値 1010、i=72〜74 は終値 1010、
  i=75 は終値 1000。
- 9991: 履歴の終値は i が偶数なら 100、奇数なら 101（騰落は奇数日 +1/100、偶数日 −1/101）。
  i=71: 始値 105・終値 108.15、i=75: 終値 103.95。
- 公表 i=70 の 16:00 → C_pre=i70（終値 100）、D*=i71、D*+4=i75。
  gap = 105/100 − 1 = 0.05、R1 = 108.15/105 − 1 = 0.03、M1 = 1010/1000 − 1 = 0.01、X1 = 0.02、
  R5 = 103.95/105 − 1 = −0.01、M5 = 1000/1000 − 1 = 0、X5 = −0.01。
- σ_pre: i=11〜70 の60日。超過騰落 = 9991 の騰落（1306 は 0）。奇数30日 +1/100、偶数30日 −1/101。
  平均 = (1/100 − 1/101)/2 = 1/20200、偏差 = ±201/20200、
  分散（n−1）= 60·(201/20200)²/59、σ = (201/20200)·√(60/59) ≈ 0.0100344。
  band_1d = σ ≈ 0.0100344 → X1 = 0.02 は UP。band_5d = σ√5 ≈ 0.0224376 → X5 = −0.01 は FLAT。
"""
from __future__ import annotations

import csv
import json
import math
from datetime import date, time, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from scripts import corporate_actions as ca
from scripts import material_event_study as mes

FIXTURES = Path(__file__).parent / "fixtures" / "material_event_study"
CODE = "9991"
OTHER = "9992"
MARKET = "1306"
N_DAYS = 90
EVENT_I = 70


def weekdays(start: date, n: int) -> list[date]:
    days, d = [], start
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


DAYS = weekdays(date(2030, 1, 7), N_DAYS)


def F(x) -> Fraction:
    return Fraction(str(x))


def bar(o, h=None, low=None, c=None, v=1000) -> mes.Bar:
    o = None if o is None else F(o)
    c = o if c is None else F(c)
    h = (max(o or 0, c) + 1) if h is None else F(h)
    low = (min(o or c, c) - 1) if low is None else F(low)
    return mes.Bar(o, h, low, c, None if v is None else F(v))


def history_close(i: int) -> Fraction:
    return F(100) if i % 2 == 0 else F(101)


def scenario() -> dict[str, dict[date, mes.Bar]]:
    market = {d: bar(1000, 1001, 999, 1000) for d in DAYS}
    market[DAYS[71]] = bar(1000, 1011, 999, 1010)
    for i in (72, 73, 74):
        market[DAYS[i]] = bar(1010, 1011, 1009, 1010)
    market[DAYS[75]] = bar(1010, 1011, 999, 1000)
    stock = {}
    for i, d in enumerate(DAYS):
        c = history_close(i)
        stock[d] = bar(c, c + 1, c - 1, c)
    stock[DAYS[71]] = bar(105, 110, 104, "108.15")
    for i in (72, 73, 74):
        stock[DAYS[i]] = bar(106, 107, 105, 106)
    stock[DAYS[75]] = bar(104, 105, 103, "103.95")
    return {MARKET: market, CODE: stock, OTHER: dict(stock)}


def at(i: int, clock: str | None = None) -> str:
    d = DAYS[i].isoformat()
    return d if clock is None else f"{d} {clock}"


def event(event_id="E1", code=CODE, disclosed_at=None, **extra) -> dict[str, str]:
    row = {
        "event_id": event_id,
        "code": code,
        "disclosed_at": disclosed_at or at(EVENT_I, "16:00"),
        "time_known": "true",
        "source_url": "https://example.invalid/disclosure",
        "source_tier": "PRIMARY",
        "category": "EARNINGS",
        "other_detail": "",
        "novelty": "NEW",
        "novelty_checked": "fictional",
        "prior_source": "",
        "gap_basis": "progress_vs_prior_year",
        "expectation_gap": "6",
        "gap_sign": "POSITIVE",
        "meets_disclosure_threshold": "",
        "pilot": "false",
        "spec_version": mes.SPEC_VERSION,
    }
    row.update(extra)
    return row


def run(records, prices=None, **kwargs):
    rows, summary = mes.run_study(records, prices=prices or scenario(), market_code=MARKET, **kwargs)
    return rows, summary


def only(records, prices=None, **kwargs) -> dict[str, str]:
    rows, _ = run(records, prices, **kwargs)
    return rows[0].out


SIGMA = Fraction(201, 20200) * math.sqrt(Fraction(60, 59))


# ---------------------------------------------------------------------------
# D* と C_pre（S1 §4-1・§4-2）


@pytest.fixture
def cal() -> mes.Calendar:
    return mes.Calendar(DAYS)


@pytest.mark.parametrize(
    ("clock", "d_star_i", "c_pre_i", "intraday"),
    [
        ("08:59", 70, 69, False),  # 寄り前: その日の寄り、前日の終値
        ("09:00", 71, 69, True),  # ちょうど 09:00 は 09:00 以降
        ("12:00", 71, 69, True),  # 場中
        ("15:29", 71, 69, True),
        ("15:30", 71, 70, False),  # 15:30 ちょうどは引け後: その日の終値
        ("18:00", 71, 70, False),
        (None, 71, 69, None),  # 時刻不明: 09:00 以降とみなし、前日の終値
    ],
)
def test_d_star_and_c_pre_boundaries(cal, clock, d_star_i, c_pre_i, intraday):
    disc = mes.parse_disclosed_at(at(EVENT_I, clock))
    assert mes.first_tradable_day(disc, cal) == DAYS[d_star_i]
    assert mes.pre_close_day(disc, cal) == DAYS[c_pre_i]
    assert mes.is_intraday(disc, cal) is intraday


def test_non_trading_day_uses_next_open_and_previous_close(cal):
    friday = DAYS[69]
    assert friday.weekday() == 4
    saturday = friday + timedelta(days=1)
    for clock in ("08:00", "16:00", None):
        text = saturday.isoformat() + (f" {clock}" if clock else "")
        disc = mes.parse_disclosed_at(text)
        assert mes.first_tradable_day(disc, cal) == DAYS[70]
        assert mes.pre_close_day(disc, cal) == friday
    assert mes.is_intraday(mes.parse_disclosed_at(saturday.isoformat() + " 10:00"), cal) is False


def test_time_known_false_treats_time_as_unknown(cal):
    disc = mes.parse_disclosed_at(at(EVENT_I, "08:00"), "false")
    assert disc.time is None
    assert mes.first_tradable_day(disc, cal) == DAYS[71]
    assert mes.pre_close_day(disc, cal) == DAYS[69]


def test_offset_timestamp_is_converted_to_jst(cal):
    # 2030-xx 前日 23:30Z = 当日 08:30 JST → 寄り前
    utc = (DAYS[EVENT_I] - timedelta(days=1)).isoformat() + "T23:30:00Z"
    disc = mes.parse_disclosed_at(utc)
    assert (disc.day, disc.time) == (DAYS[EVENT_I], time(8, 30))
    assert mes.first_tradable_day(disc, cal) == DAYS[EVENT_I]
    jst = at(EVENT_I).replace(" ", "") + "T09:00:00+09:00"
    assert mes.parse_disclosed_at(jst).time == time(9, 0)


# ---------------------------------------------------------------------------
# 基本の場面（手計算の値）


def test_basic_scenario_hand_computed_values():
    out = only([event()])
    assert out["d_star"] == DAYS[71].isoformat()
    assert out["c_pre_date"] == DAYS[70].isoformat()
    assert out["intraday"] == "false"
    assert out["d_star_shift"] == "0"
    assert float(out["gap"]) == pytest.approx(0.05, abs=1e-12)
    assert float(out["R1"]) == pytest.approx(0.03, abs=1e-12)
    assert float(out["M1"]) == pytest.approx(0.01, abs=1e-12)
    assert float(out["X1"]) == pytest.approx(0.02, abs=1e-12)
    # R5 は D* を1日目と数えた5日目（i=75）の終値
    assert float(out["R5"]) == pytest.approx(-0.01, abs=1e-12)
    assert float(out["M5"]) == pytest.approx(0.0, abs=1e-12)
    assert float(out["X5"]) == pytest.approx(-0.01, abs=1e-12)
    assert float(out["gap_m"]) == pytest.approx(0.0, abs=1e-12)
    assert float(out["sigma_pre"]) == pytest.approx(0.0100344, abs=1e-7)
    assert float(out["sigma_pre"]) == pytest.approx(SIGMA, rel=1e-9)
    assert float(out["band_1d"]) == pytest.approx(SIGMA, rel=1e-9)
    assert float(out["band_5d"]) == pytest.approx(SIGMA * math.sqrt(5), rel=1e-9)
    assert out["direction_1d"] == "UP"
    assert out["direction_5d"] == "FLAT"
    assert out["raw_sign_1d"] == "POSITIVE"
    assert out["raw_sign_5d"] == "NEGATIVE"
    assert out["undetermined_reason"] == ""
    assert out["ex_div_in_window"] == ""  # 配当落ちの情報源が無いので不明（false にしない）
    assert out["pilot"] == "false"
    assert out["spec_version"] == "rei-1545-s1-v1"
    assert out["time_known"] == "true"


def test_r5_uses_fifth_trading_day_counting_d_star_as_first():
    prices = scenario()
    # i=76 の終値を動かしても R5 は変わらない。i=75 を動かすと変わる。
    prices[CODE][DAYS[76]] = bar(500, 501, 499, 500)
    assert float(only([event()], prices)["R5"]) == pytest.approx(-0.01, abs=1e-12)
    prices[CODE][DAYS[75]] = bar(104, 120, 103, "115.5")
    assert float(only([event()], prices)["R5"]) == pytest.approx(0.10, abs=1e-12)


# ---------------------------------------------------------------------------
# band の境界と σ_pre


def test_classify_direction_exact_band_is_flat():
    variance = Fraction(1, 10000)  # σ = 0.01
    assert mes.classify_direction(Fraction(1, 100), variance, 1) == "FLAT"
    assert mes.classify_direction(Fraction(-1, 100), variance, 1) == "FLAT"
    assert mes.classify_direction(Fraction(10001, 1000000), variance, 1) == "UP"
    assert mes.classify_direction(Fraction(-10001, 1000000), variance, 1) == "DOWN"
    # h=5: σ² = 1/500 → band_5d = √(5/500) = 0.1
    variance5 = Fraction(1, 500)
    assert mes.classify_direction(Fraction(1, 10), variance5, 5) == "FLAT"
    assert mes.classify_direction(Fraction(-1, 10), variance5, 5) == "FLAT"
    assert mes.classify_direction(Fraction(1001, 10000), variance5, 5) == "UP"
    assert mes.classify_direction(Fraction(0), Fraction(0), 1) == "FLAT"


def test_x1_just_below_and_above_band_end_to_end():
    # band_1d ≈ 0.0100344。X1 = R1 − M1 で M1 = 0.01 → R1 = 0.02 なら X1 = 0.01 < band → FLAT
    prices = scenario()
    prices[CODE][DAYS[71]] = bar(105, 110, 104, "107.1")  # R1 = 0.02
    assert only([event()], prices)["direction_1d"] == "FLAT"
    prices[CODE][DAYS[71]] = bar(105, 110, 100, "103.95")  # R1 = −0.01 → X1 = −0.02
    assert only([event()], prices)["direction_1d"] == "DOWN"


def _short_history(start_i: int) -> dict[str, dict[date, mes.Bar]]:
    """暦（1306 の日付）を start_i 以降に切る。C_pre=i70 の前に何日あるかで有効日数が決まる。"""
    prices = scenario()
    keep = set(DAYS[start_i:])
    prices[MARKET] = {d: b for d, b in prices[MARKET].items() if d in keep}
    return prices


def test_sigma_valid_39_is_insufficient_40_is_enough():
    # 暦の先頭を i=31 にすると C_pre=i70 まで 40 日、騰落は 39 日（先頭の日は前日が無い）
    out39 = only([event()], _short_history(31))
    assert out39["direction_1d"] == "UNDETERMINED"
    assert out39["direction_5d"] == "UNDETERMINED"
    assert out39["undetermined_reason"] == "INSUFFICIENT_HISTORY"
    assert out39["sigma_pre"] == ""
    assert float(out39["X1"]) == pytest.approx(0.02, abs=1e-12)  # 値は残る
    out40 = only([event()], _short_history(30))
    assert out40["undetermined_reason"] == ""
    # 40 日: 奇数 i=31..69 が 20 日（+1/100）、偶数 i=32..70 が 20 日（−1/101）→ 平均・偏差は同じ
    expected = Fraction(201, 20200) * math.sqrt(Fraction(40, 39))
    assert float(out40["sigma_pre"]) == pytest.approx(expected, rel=1e-9)


def test_sigma_uses_only_last_60_days():
    prices = scenario()
    prices[CODE][DAYS[3]] = bar(500, 501, 499, 500)  # i=3・4 の騰落が極端（窓 i=11〜70 の外）
    assert float(only([event()], prices)["sigma_pre"]) == pytest.approx(SIGMA, rel=1e-9)
    prices[CODE][DAYS[40]] = bar(500, 501, 499, 500)  # 窓の中なら変わる
    assert float(only([event()], prices)["sigma_pre"]) > 0.1


def test_sigma_skips_days_without_both_closes_no_interpolation():
    prices = scenario()
    # i=40 の行を消す → i=40・41 の騰落が数えられず 58 日。補間しない。
    del prices[CODE][DAYS[40]]
    returns = [(+Fraction(1, 100) if i % 2 else -Fraction(1, 101)) for i in range(11, 71) if i not in (40, 41)]
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    assert len(returns) == 58
    assert float(only([event()], prices)["sigma_pre"]) == pytest.approx(math.sqrt(var), rel=1e-9)


# ---------------------------------------------------------------------------
# UNDETERMINED の理由


def test_no_open_shifts_d_star_and_is_undetermined():
    prices = scenario()
    prices[CODE][DAYS[71]] = mes.Bar(None, None, None, F(100), F(0))
    out = only([event()], prices)
    assert out["d_star"] == DAYS[72].isoformat()
    assert out["d_star_shift"] == "1"
    assert out["direction_1d"] == out["direction_5d"] == "UNDETERMINED"
    assert out["undetermined_reason"] == "NO_OPEN"
    assert out["R1"] != ""  # 送った先の日で値は参考として残す


def test_zero_volume_counts_as_no_open():
    prices = scenario()
    prices[CODE][DAYS[71]] = bar(100, 101, 99, 100, v=0)
    out = only([event()], prices)
    assert out["d_star_shift"] == "1"
    assert "NO_OPEN" in out["undetermined_reason"]


def test_limit_suspect_keeps_values():
    prices = scenario()
    prices[CODE][DAYS[71]] = bar(130, 130, 130, 130)
    out = only([event()], prices)
    assert out["undetermined_reason"] == "LIMIT_SUSPECT"
    assert out["direction_1d"] == out["direction_5d"] == "UNDETERMINED"
    assert float(out["R1"]) == pytest.approx(0.0, abs=1e-12)
    assert float(out["gap"]) == pytest.approx(0.30, abs=1e-12)


def _split_table(code: str, ex_day: date) -> ca.CorporateActionTable:
    return ca.load_corporate_actions(
        {
            "schema_version": 1,
            "actions": [
                {
                    "security_code": code,
                    "action_type": "SPLIT",
                    "effective_date": (ex_day + timedelta(days=1)).isoformat(),
                    "ex_rights_date": ex_day.isoformat(),
                    "ratio_from": 1,
                    "ratio_to": 2,
                    "evidence_type": "PRIMARY_SOURCE",
                    "evidence_url": "https://example.invalid/split",
                    "evidence_checked_at": "2030-01-01T00:00:00+09:00",
                    "recorded_by": "test",
                }
            ],
        }
    )


@pytest.mark.parametrize(("ex_i", "hit"), [(70, False), (71, True), (75, True), (76, False)])
def test_split_in_window_from_corporate_actions(ex_i, hit):
    # 区間は C_pre（i70）の後〜D*+4（i75）
    out = only([event()], corporate_actions=_split_table(CODE, DAYS[ex_i]))
    assert ("SPLIT_IN_WINDOW" in out["undetermined_reason"]) is hit
    assert (out["direction_1d"] == "UNDETERMINED") is hit


def test_market_split_also_marks_window():
    out = only([event()], corporate_actions=_split_table(MARKET, DAYS[73]))
    assert out["undetermined_reason"] == "SPLIT_IN_WINDOW"


def test_unusable_corporate_actions_is_fail_closed():
    table = ca.load_corporate_actions({"schema_version": 99})
    rows, summary = run([event()], corporate_actions=table)
    assert rows[0].out["undetermined_reason"] == "SPLIT_IN_WINDOW"
    assert "corporate_actions_unusable" in summary["warnings"]


def test_market_missing_close_only_affects_5d():
    prices = scenario()
    prices[MARKET][DAYS[75]] = mes.Bar(F(1010), F(1011), F(999), None, F(1000))
    out = only([event()], prices)
    assert out["direction_1d"] == "UP"
    assert out["direction_5d"] == "UNDETERMINED"
    assert out["undetermined_reason"] == "PRICE_MISSING:5d"
    assert out["M5"] == "" and out["X5"] == ""
    assert float(out["R5"]) == pytest.approx(-0.01, abs=1e-12)


def test_market_file_missing_is_price_missing_for_all_rows():
    prices = scenario()
    del prices[MARKET]
    rows, summary = run([event(), event("E2", OTHER)], prices)
    for row in rows:
        assert row.out["undetermined_reason"] == "PRICE_MISSING"
        assert row.out["direction_1d"] == row.out["direction_5d"] == "UNDETERMINED"
    assert "market_prices_missing:1306" in summary["warnings"]


def test_market_no_open_on_d_star_is_price_missing():
    prices = scenario()
    prices[MARKET][DAYS[71]] = mes.Bar(None, None, None, F(1010), F(1000))
    assert only([event()], prices)["undetermined_reason"] == "PRICE_MISSING"


def test_stock_missing_rows_and_out_of_calendar():
    prices = scenario()
    del prices[CODE][DAYS[71]]
    assert only([event()], prices)["undetermined_reason"] == "PRICE_MISSING"
    # 銘柄の日足ファイルが無い
    assert only([event(code="9999")])["undetermined_reason"] == "PRICE_MISSING"
    # 暦の外（最後の日の引け後 → D* が暦に無い）
    out = only([event(disclosed_at=at(N_DAYS - 1, "16:00"))])
    assert out["undetermined_reason"] == "PRICE_MISSING"
    assert out["d_star"] == ""
    # D*+4 が暦の外 → 5日だけ欠け
    out = only([event(disclosed_at=at(N_DAYS - 3, "16:00"))])
    assert out["direction_5d"] == "UNDETERMINED"
    assert out["undetermined_reason"] == "PRICE_MISSING:5d"


@pytest.mark.parametrize("text", ["", "2030/04/01", "不明", "2030-02-30", "2030-01-01 25:00"])
def test_time_ambiguous_rows_are_kept(text):
    out = only([event(disclosed_at=None) | {"disclosed_at": text}])
    assert out["undetermined_reason"] == "TIME_AMBIGUOUS"
    assert out["direction_1d"] == out["direction_5d"] == "UNDETERMINED"
    assert out["time_known"] == "false"
    assert out["event_id"] == "E1"


# ---------------------------------------------------------------------------
# 重なり（S1 §6）


def test_same_event_from_multiple_categories():
    out = only([event(category="EARNINGS;FORECAST_REVISION")])
    assert out["overlap"] == "SAME_EVENT"


def test_in_window_marks_both_rows_and_same_d_star_rows():
    records = [
        event("A"),  # i70 16:00 → 区間 (i70 15:30, i75 15:30]
        event("B", disclosed_at=at(73, "10:00")),  # 区間内
        event("C", disclosed_at=at(76, "10:00")),  # A の区間外。C の区間 (i75 15:30, ...] に A は入らない
        event("D", disclosed_at=at(70, "15:00")),  # A と同じ D*=i71
        event("E", code=OTHER, disclosed_at=at(73, "10:00")),  # 別銘柄
    ]
    rows, _ = run(records)
    by_id = {r.event_id: r.out["overlap"].split(";") for r in rows}
    assert "IN_WINDOW:B" in by_id["A"] and "IN_WINDOW:A" in by_id["B"]
    assert "SAME_EVENT:D" in by_id["A"] and "SAME_EVENT:A" in by_id["D"]
    assert not any(tag.endswith(":C") for tag in by_id["A"])
    assert not any(tag.endswith(":A") for tag in by_id["C"])
    assert by_id["E"] == [""]


def test_in_window_with_unknown_time_uses_whole_day():
    # C_pre の日（i70）に時刻不明の別材料 → 引け後かもしれないので重なりとして印を付ける
    rows, _ = run([event("A"), event("B", disclosed_at=at(70), time_known="false")])
    # B は時刻不明なので D*=i71（A と同じ）→ SAME_EVENT
    assert "SAME_EVENT:B" in rows[0].out["overlap"]
    rows, _ = run([event("A"), event("B", disclosed_at=at(75))])
    assert "IN_WINDOW:B" in rows[0].out["overlap"]


def test_missing_stock_bar_on_d_star_keeps_window_from_calendar():
    # ❤️レイ review 6355597999 P2-1: D* の日足が欠けても区間の終わりは暦の D*+4。
    # 40 取引日後の別イベントを IN_WINDOW にしない。
    prices = scenario()
    del prices[CODE][DAYS[30]]
    rows, summary = run([event("A", disclosed_at=at(29, "16:00")), event("B")], prices)
    a, b = rows
    assert a.out["undetermined_reason"] == "PRICE_MISSING"
    assert a.d_end == DAYS[34]
    assert a.out["overlap"] == "" and b.out["overlap"] == ""
    assert b.out["direction_1d"] == "UP"
    assert [s["overlap"] for s in summary["sections"]] == ["none"]
    # 区間（i29 15:30 後〜i34 15:30）に入る別イベントは従来どおり IN_WINDOW
    rows, _ = run([event("A", disclosed_at=at(29, "16:00")), event("C", disclosed_at=at(33, "10:00"))], prices)
    assert "IN_WINDOW:C" in rows[0].out["overlap"]


def test_no_open_shift_moves_window_end():
    prices = scenario()
    prices[CODE][DAYS[71]] = mes.Bar(None, None, None, F(100), F(0))
    rows, _ = run([event("A"), event("B", disclosed_at=at(76, "10:00"))], prices)
    assert rows[0].d_end == DAYS[76]  # 送った先 i72 から数えて5日目
    assert "IN_WINDOW:B" in rows[0].out["overlap"]


def test_market_day_from_economic_json():
    # 米国 08:30 ET（-05:00）= 日本時間 22:30 → 翌営業日（i71）が A の D* と同じ
    economic = {
        "events": [
            {"date": DAYS[70].isoformat(), "scheduled_at": DAYS[70].isoformat() + "T08:30:00-05:00"},
            {"date": DAYS[80].isoformat(), "scheduled_at": DAYS[80].isoformat() + "T08:50:00+09:00"},
        ]
    }
    rows, _ = run([event("A"), event("B", disclosed_at=at(80, "08:00"))], economic=economic)
    assert rows[0].out["overlap"] == "MARKET_DAY"
    assert rows[1].out["overlap"] == "MARKET_DAY"  # 日銀 8:50 はその日の寄り（i80）
    rows, _ = run([event("A")], economic={"events": [{"date": DAYS[60].isoformat()}]})
    assert rows[0].out["overlap"] == ""


# ---------------------------------------------------------------------------
# 集計（S1 §7）


def _row(direction1="UP", direction5="UP", gap_sign="POSITIVE", **kw) -> mes.EventRow:
    out = {
        "direction_1d": direction1,
        "direction_5d": direction5,
        "gap_sign": gap_sign,
        "novelty": kw.pop("novelty", "NEW"),
        "source_tier": kw.pop("tier", "PRIMARY"),
    }
    return mes.EventRow(
        source={"event_id": kw.pop("event_id", "x")},
        categories=tuple(kw.pop("categories", ("EARNINGS",))),
        pilot=kw.pop("pilot", False),
        disclosure=None,
        out=out,
        overlap=kw.pop("overlap", []),
    )


def test_cells_under_five_have_counts_but_no_share():
    four = mes.summarize_group([_row() for _ in range(4)])
    cell = four["cells"][0]
    assert cell["n"] == 4
    assert cell["direction_1d"] == {"UP": 4, "DOWN": 0, "FLAT": 0, "UNDETERMINED": 0}
    assert cell["share_1d"] is None and cell["share_5d"] is None
    five = mes.summarize_group([_row() for _ in range(4)] + [_row("FLAT", "DOWN")])
    cell = five["cells"][0]
    assert cell["share_1d"] == {"UP": 0.8, "DOWN": 0.0, "FLAT": 0.2, "UNDETERMINED": 0.0}
    assert cell["share_5d"] == {"UP": 0.8, "DOWN": 0.2, "FLAT": 0.0, "UNDETERMINED": 0.0}


def test_category_combination_is_order_independent():
    group = mes.summarize_group(
        [_row(categories=("FORECAST_REVISION", "EARNINGS")), _row(categories=("EARNINGS", "FORECAST_REVISION"))]
    )
    assert [c["category"] for c in group["cells"]] == ["EARNINGS+FORECAST_REVISION"]


def test_agreement_denominator_excludes_flat_and_undetermined():
    rows = [
        _row("UP", gap_sign="POSITIVE"),  # 一致
        _row("DOWN", gap_sign="POSITIVE"),  # 不一致
        _row("DOWN", gap_sign="NEGATIVE"),  # 一致
        _row("FLAT", gap_sign="POSITIVE"),  # 母数外
        _row("UNDETERMINED", gap_sign="NEGATIVE"),  # 母数外
        _row("UP", gap_sign="NEUTRAL"),  # 母数外
        _row("UP", gap_sign="UNKNOWN"),  # 母数外
    ]
    result = mes.agreement(rows, 1)
    assert (result["numerator"], result["denominator"]) == (2, 3)
    assert result["rate"] is None  # 母数5未満は率を出さない
    assert result["excluded"] == {"gap_sign_not_signed": 2, "FLAT": 1, "UNDETERMINED": 1}
    five = mes.agreement(rows[:3] + [_row("UP"), _row("DOWN", gap_sign="NEGATIVE")], 1)
    assert (five["numerator"], five["denominator"], five["rate"]) == (4, 5, 0.8)


def test_sections_split_pilot_tier_and_overlap():
    rows = [
        _row(),
        _row(pilot=True),
        _row(tier="SECONDARY"),
        _row(overlap=["SAME_EVENT"]),
        _row(overlap=["SAME_EVENT", "IN_WINDOW:y"]),
        _row(overlap=["MARKET_DAY"]),
    ]
    keys = [(s["pilot"], s["source_tier"], s["overlap"], s["n"]) for s in mes.summarize(rows)]
    assert keys == [
        (False, "PRIMARY", "none", 2),  # MARKET_DAY は印だけで「重なりなし」に入る
        (False, "PRIMARY", "same_event", 1),
        (False, "PRIMARY", "in_window", 1),
        (False, "SECONDARY", "none", 1),
        (True, "PRIMARY", "none", 1),
    ]


def test_pilot_rows_are_separate_end_to_end():
    _, summary = run([event("A"), event("P", code=OTHER, pilot="true")])
    pilots = [s for s in summary["sections"] if s["pilot"]]
    mains = [s for s in summary["sections"] if not s["pilot"]]
    assert [s["n"] for s in pilots] == [1] and [s["n"] for s in mains] == [1]
    assert summary["pilot_count"] == 1


# ---------------------------------------------------------------------------
# 入力の欠け・形式違い


def test_malformed_price_values_are_not_interpolated(tmp_path):
    path = tmp_path / "9991.csv"
    path.write_text(
        "Date,Open,High,Low,Close,AdjustedClose,Volume\n"
        "2030-01-07,100,101,99,100,1,10\n"
        "2030-01-08,abc,101,99,nan,1,10\n"
        "2030-01-09,,,,,,\n"
        "bad-date,1,1,1,1,1,1\n"
        "2030-01-10,-5,1,1,inf,1,1\n"
        "2030-01-11,100,101,99,100,1,10\n"
        "2030-01-11,100,101,99,101,1,10\n"
        "2030-01-11,100,101,99,102,1,10\n",
        encoding="utf-8",
    )
    bars = mes.load_price_csv(path)
    assert bars[date(2030, 1, 7)].close == 100
    assert bars[date(2030, 1, 8)].open is None and bars[date(2030, 1, 8)].close is None
    assert bars[date(2030, 1, 9)] == mes.Bar(None, None, None, None, None)
    assert bars[date(2030, 1, 10)].open is None and bars[date(2030, 1, 10)].close is None
    assert bars[date(2030, 1, 11)] == mes.Bar(None, None, None, None, None)  # 同じ日付が2行以上なら欠け
    assert len(bars) == 5
    assert mes.load_price_csv(tmp_path / "missing.csv") is None


def test_adjusted_close_is_not_used(tmp_path):
    path = tmp_path / "9991.csv"
    path.write_text(
        "Date,Open,High,Low,Close,AdjustedClose,Volume\n2030-01-07,100,101,99,100,50,10\n",
        encoding="utf-8",
    )
    assert mes.load_price_csv(path)[date(2030, 1, 7)].close == 100


def test_missing_columns_and_bad_flags_warn_without_exception():
    records = [{"event_id": "Z", "code": CODE, "disclosed_at": at(EVENT_I, "16:00"), "pilot": "maybe"}]
    rows, summary = run(records)
    assert rows[0].out["direction_1d"] == "UP"
    assert rows[0].pilot is False
    assert "pilot_not_boolean:row1" in summary["warnings"]
    rows, summary = run([event(spec_version="other-v9")])
    assert "spec_version_mismatch:row1" in summary["warnings"]
    assert rows[0].out["spec_version"] == "rei-1545-s1-v1"


# ---------------------------------------------------------------------------
# CLI（合成のファイル）


def test_cli_writes_all_columns_and_input_hashes(tmp_path):
    out_csv = tmp_path / "rows.csv"
    out_json = tmp_path / "summary.json"
    code = mes.main(
        [
            "--events",
            str(FIXTURES / "events.csv"),
            "--prices-dir",
            str(FIXTURES / "prices"),
            "--market-code",
            MARKET,
            "--economic",
            str(FIXTURES / "economic.json"),
            "--corporate-actions",
            str(FIXTURES / "corporate-actions.json"),
            "--output",
            str(out_csv),
            "--summary",
            str(out_json),
        ]
    )
    assert code == 0
    with out_csv.open(encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames) == mes.OUTPUT_COLUMNS + mes.EXTRA_COLUMNS
        rows = {r["event_id"]: r for r in reader}
    assert rows["FX-001"]["direction_1d"] == "UP"
    assert rows["FX-001"]["direction_5d"] == "FLAT"
    assert rows["FX-001"]["category"] == "EARNINGS;FORECAST_REVISION"
    assert rows["FX-001"]["overlap"].split(";")[0] == "SAME_EVENT"
    assert "MARKET_DAY" in rows["FX-001"]["overlap"]
    assert rows["FX-002"]["undetermined_reason"] == "TIME_AMBIGUOUS"
    assert rows["FX-003"]["undetermined_reason"] == "PRICE_MISSING"
    assert rows["FX-004"]["pilot"] == "true"
    summary = json.loads(out_json.read_text(encoding="utf-8"))
    assert summary["spec_version"] == "rei-1545-s1-v1"
    assert summary["parameters"]["sigma_ddof"] == 1
    assert len(summary["inputs"]["events"]["sha256"]) == 64
    assert summary["inputs"]["prices"]["1306"]["sha256"] is not None
    assert summary["inputs"]["prices"]["9993"]["sha256"] is None  # 日足ファイルが無い
    assert summary["row_count"] == 4 and summary["pilot_count"] == 1


def test_cli_missing_events_file_returns_error(tmp_path):
    code = mes.main(
        [
            "--events",
            str(tmp_path / "none.csv"),
            "--output",
            str(tmp_path / "o.csv"),
            "--summary",
            str(tmp_path / "s.json"),
        ]
    )
    assert code == 2
