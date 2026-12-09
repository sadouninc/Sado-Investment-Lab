"""#1319 M2: per-security metrics of the full-market screener (synthetic prices only).

担当: 🪐ソラ（SORA_SCHEDULED）
"""
from __future__ import annotations

from datetime import date, timedelta
from statistics import median

import pytest

from scripts.full_market_screener.fetch_jquants import normalize_bar_row
from scripts.full_market_screener.metrics import (
    REASON_ADJUSTMENT_MISMATCH,
    REASON_FUTURE_DATED,
    REASON_INSUFFICIENT_HISTORY,
    REASON_LOW_LIQUIDITY,
    REASON_MALFORMED,
    REASON_METRIC_UNKNOWN,
    REASON_NO_DATA,
    REASON_NO_TRADE,
    SECTOR_BASIS_INDEX,
    SECTOR_BASIS_MEDIAN,
    STATUS_COMPUTED,
    STATUS_EXCLUDED,
    ScreenerParams,
    compute_all,
    compute_security_metrics,
)

AS_OF = date(2026, 12, 8)
N = 260


def weekdays(n: int, end: date = AS_OF) -> list[str]:
    days, day = [], end
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day -= timedelta(days=1)
    return days[::-1]


def make_bars(code: str, closes: list[float], *, volumes: list[float] | None = None,
              turnover: float | None = 1e9, opens: list[float] | None = None, end: date = AS_OF) -> list[dict]:
    dates = weekdays(len(closes), end)
    volumes = volumes or [1000.0] * len(closes)
    opens = opens or closes
    return [{"code": code, "date": d, "open": o, "high": max(o, c), "low": min(o, c), "close": c,
             "volume": v, "turnover": turnover, "adjustment_basis": "split_adjusted"}
            for d, c, v, o in zip(dates, closes, volumes, opens)]


def topix(n: int = N, end: date = AS_OF) -> list[dict]:
    return [{"date": d, "close": 2000.0 + i} for i, d in enumerate(weekdays(n, end))]


def rising(n: int = N, start: float = 100.0, step: float = 0.1) -> list[float]:
    return [start + step * i for i in range(n)]


def test_returns_drawdown_and_relative_match_hand_calculation():
    closes = rising(200, 100, 0.5) + [199.5 - 1.5 * i for i in range(60)]  # peak then 60-day fall
    rec = compute_security_metrics("Z0010", make_bars("Z0010", closes), as_of=AS_OF, topix_closes=topix())
    dd = rec["groups"]["drawdown"]
    assert dd["return_1d_pct"] == round((closes[-1] / closes[-2] - 1) * 100, 6)
    assert dd["return_60d_pct"] == round((closes[-1] / closes[-61] - 1) * 100, 6)
    high = max(closes[-250:])
    assert dd["below_52w_high_pct"] == round((1 - closes[-1] / high) * 100, 4)
    assert dd["high_52w_date"] == weekdays(N)[closes.index(high)]
    tpx = topix()
    t20 = (tpx[-1]["close"] / tpx[-21]["close"] - 1) * 100
    assert rec["groups"]["relative"]["vs_topix_20d_pct"] == pytest.approx(round((closes[-1] / closes[-21] - 1) * 100, 6) - round(t20, 6), abs=1e-6)


def test_decline_speed_and_acceleration():
    closes = rising(N)
    rec = compute_security_metrics("Z0010", make_bars("Z0010", closes), as_of=AS_OF, topix_closes=topix())
    r = lambda k: closes[-1 - k] / closes[-6 - k] - 1  # noqa: E731
    assert rec["groups"]["rebound"]["decline_speed_pct_pt"] == round((r(0) - r(5)) * 100, 4)
    assert rec["groups"]["rebound"]["decline_accel_pct_pt"] == round((r(0) - 2 * r(5) + r(10)) * 100, 4)


def test_volume_reversal_needs_up_day_and_volume_spike():
    closes = rising(N)
    volumes = [1000.0] * (N - 1) + [2000.0]
    opens = closes[:-1] + [closes[-1] - 1]
    rec = compute_security_metrics("Z0010", make_bars("Z0010", closes, volumes=volumes, opens=opens),
                                   as_of=AS_OF, topix_closes=topix())
    assert rec["groups"]["rebound"]["volume_reversal"] is True
    down = closes[:-1] + [closes[-1] + 1]
    rec = compute_security_metrics("Z0010", make_bars("Z0010", closes, volumes=volumes, opens=down),
                                   as_of=AS_OF, topix_closes=topix())
    assert rec["groups"]["rebound"]["volume_reversal"] is False


@pytest.mark.parametrize("mutate, reason", [
    (lambda b: b + [{**b[-1], "date": "2026-12-09"}], REASON_FUTURE_DATED),
    (lambda b: b[:-1] + [{**b[-1], "adjustment_basis": "raw"}], REASON_ADJUSTMENT_MISMATCH),
    (lambda b: b[:-1] + [{**b[-1], "close": None}], REASON_NO_TRADE),
    (lambda b: b[:-1], REASON_NO_TRADE),
    (lambda b: b[:-1] + [{**b[-1], "close": -1.0}], REASON_MALFORMED),
    (lambda b: b + [{**b[-1], "close": 1.0}], REASON_MALFORMED),
    (lambda b: b[-100:], REASON_INSUFFICIENT_HISTORY),
    (lambda b: [], REASON_NO_DATA),
])
def test_bad_input_is_excluded_with_one_reason_and_no_values(mutate, reason):
    bars = mutate(make_bars("Z0010", rising()))
    rec = compute_security_metrics("Z0010", bars, as_of=AS_OF, topix_closes=topix())
    assert rec["status"] == STATUS_EXCLUDED and rec["exclusion_reason"] == reason
    assert all(v is None for group in rec["groups"].values() for v in group.values())


def _members(*codes_sectors):
    return [{"code": c, "sector33": s} for c, s in codes_sectors]


def test_sector_median_excludes_self_and_basis_label():
    members = _members(("Z0010", "X"), ("Z0020", "X"), ("Z0030", "X"), ("Z0110", "X"))
    series = {"Z0010": rising(N, 100, 0.1), "Z0020": rising(N, 100, 0.3), "Z0030": rising(N, 100, 0.5),
              "Z0110": rising(N, 100, 0.7)}
    bars = [b for code, c in series.items() for b in make_bars(code, c)]
    records, outside = compute_all(members, bars, as_of=AS_OF, topix_closes=topix())
    assert outside == 0
    by = {r["code"]: r for r in records}
    assert all(r["status"] == STATUS_COMPUTED for r in records)
    rets = [by[c]["groups"]["drawdown"]["return_20d_pct"] for c in series]
    assert by["Z0010"]["groups"]["relative"]["vs_sector_20d_pct"] == pytest.approx(rets[0] - median(rets[1:]))
    assert by["Z0110"]["groups"]["relative"]["vs_sector_20d_pct"] == pytest.approx(rets[3] - median(rets[:3]))
    assert {r["groups"]["relative"]["sector_basis"] for r in records} == {SECTOR_BASIS_MEDIAN}


def test_too_few_sector_peers_is_unknown_not_zero():
    # three securities = two others each, below the default of three other peers
    members = _members(("Z0040", "Y"), ("Z0050", "Y"), ("Z0060", "Y"))
    bars = (make_bars("Z0040", rising()) + make_bars("Z0050", rising(step=0.2))
            + make_bars("Z0060", rising(step=0.3)) + make_bars("Z9990", rising()))
    records, outside = compute_all(members, bars, as_of=AS_OF, topix_closes=topix())
    assert outside == N
    for rec in records:
        assert rec["status"] == STATUS_EXCLUDED and rec["exclusion_reason"] == REASON_METRIC_UNKNOWN
        assert rec["groups"]["relative"]["vs_sector_20d_pct"] is None
        assert rec["unknown_reasons"]["vs_sector_20d_pct"].startswith("SECTOR_PEERS_INSUFFICIENT")


def test_sector_index_when_supplied():
    members = _members(("Z0040", "Y"))
    records, _ = compute_all(members, make_bars("Z0040", rising()), as_of=AS_OF, topix_closes=topix(),
                             sector_index_closes={"Y": topix()})
    assert records[0]["status"] == STATUS_COMPUTED
    assert records[0]["groups"]["relative"]["sector_basis"] == SECTOR_BASIS_INDEX


def test_missing_topix_or_turnover_stays_unknown():
    rec = compute_security_metrics("Z0010", make_bars("Z0010", rising()), as_of=AS_OF, topix_closes=None)
    assert rec["unknown_reasons"]["vs_topix_20d_pct"] == "TOPIX_UNAVAILABLE"
    rec = compute_security_metrics("Z0010", make_bars("Z0010", rising(), turnover=None), as_of=AS_OF,
                                   topix_closes=topix())
    assert rec["groups"]["liquidity"]["turnover_median_20d"] is None
    assert "turnover_median_20d" in rec["unknown_fields"]


def test_mid_series_no_trade_day_is_dropped_not_zeroed():
    bars = make_bars("Z0010", rising())
    bars[-3] = {**bars[-3], "close": None}
    rec = compute_security_metrics("Z0010", bars, as_of=AS_OF, topix_closes=topix())
    # the 1-day return skips the untraded day; TOPIX windows over it cannot be synchronised
    assert rec["groups"]["drawdown"]["return_1d_pct"] is not None
    assert rec["groups"]["relative"]["vs_topix_20d_pct"] is None
    assert rec["unknown_reasons"]["vs_topix_20d_pct"].startswith("SERIES_NOT_SYNCHRONIZED")


def test_low_liquidity_is_excluded_after_metrics():
    members = _members(("Z0010", "X"), ("Z0020", "X"), ("Z0030", "X"), ("Z0110", "X"))
    bars = (make_bars("Z0010", rising(), turnover=1.0) + make_bars("Z0020", rising())
            + make_bars("Z0030", rising()) + make_bars("Z0110", rising()))
    records, _ = compute_all(members, bars, as_of=AS_OF, topix_closes=topix(), params=ScreenerParams())
    by = {r["code"]: r for r in records}
    assert by["Z0010"]["exclusion_reason"] == REASON_LOW_LIQUIDITY
    assert by["Z0020"]["status"] == STATUS_COMPUTED


def jquants_rows(code: str, closes: list[float], no_trade_dates: set[str]) -> list[dict]:
    """J-Quants-shaped synthetic rows; a no-trade day has null raw and adjusted prices."""
    rows = []
    for d, c in zip(weekdays(len(closes)), closes):
        if d in no_trade_dates:
            rows.append({"Code": code, "Date": d, "O": None, "H": None, "L": None, "C": None, "Vo": 0,
                         "AdjFactor": 1.0, "AdjO": None, "AdjH": None, "AdjL": None, "AdjC": None,
                         "AdjVo": 0, "Va": 0})
        else:
            rows.append({"Code": code, "Date": d, "O": c, "H": c, "L": c, "C": c, "Vo": 1000, "AdjFactor": 1.0,
                         "AdjO": c, "AdjH": c, "AdjL": c, "AdjC": c, "AdjVo": 1000, "Va": 1e9})
    return [normalize_bar_row(r) for r in rows]


def test_no_trade_day_mid_series_via_normalization_is_dropped_not_mismatch():
    mid = weekdays(300)[150]
    bars = jquants_rows("Z0010", rising(300), {mid})
    rec = compute_security_metrics("Z0010", bars, as_of=AS_OF, topix_closes=topix(300))
    assert rec["exclusion_reason"] != REASON_ADJUSTMENT_MISMATCH
    assert rec["status"] == "PENDING" and rec["groups"]["drawdown"]["return_1d_pct"] is not None


def test_no_trade_on_as_of_via_normalization_is_no_trade():
    bars = jquants_rows("Z0010", rising(300), {AS_OF.isoformat()})
    rec = compute_security_metrics("Z0010", bars, as_of=AS_OF, topix_closes=topix(300))
    assert rec["status"] == STATUS_EXCLUDED and rec["exclusion_reason"] == REASON_NO_TRADE


def test_raw_close_without_adjusted_close_is_still_a_mismatch():
    bars = jquants_rows("Z0010", rising(300), set())
    bars[-2] = normalize_bar_row({"Code": "Z0010", "Date": bars[-2]["date"], "O": 1, "H": 1, "L": 1, "C": 1,
                                  "Vo": 1, "Va": 1e9})
    rec = compute_security_metrics("Z0010", bars, as_of=AS_OF, topix_closes=topix(300))
    assert rec["exclusion_reason"] == REASON_ADJUSTMENT_MISMATCH
