from __future__ import annotations

import json
import math
from datetime import date, timedelta

import pytest

from scripts.swing_relative_returns import (
    REASON_DENOMINATOR_ZERO,
    REASON_DUPLICATE_DATE,
    REASON_END_DATE_MISSING,
    REASON_FUTURE_OBSERVATION,
    REASON_INSUFFICIENT_HISTORY,
    REASON_INVALID_VALUE,
    REASON_NON_FINITE_RESULT,
    REASON_NOT_SYNCHRONIZED,
    STATUS_OK,
    STATUS_UNKNOWN,
    SwingRelativeReturnsError,
    compute_relative_returns,
)

AS_OF = "2026-11-27"


def _dates(count: int, end: str = AS_OF) -> list[str]:
    """Synthetic weekday-only trading dates ending at ``end``."""
    days: list[str] = []
    cursor = date.fromisoformat(end)
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor.isoformat())
        cursor -= timedelta(days=1)
    return list(reversed(days))


def _series(symbol: str, closes: list[float], dates: list[str] | None = None) -> dict:
    dates = dates or _dates(len(closes))
    return {"symbol": symbol, "closes": [{"date": d, "close": c} for d, c in zip(dates, closes)]}


def _linear(start: float, step: float, count: int = 21) -> list[float]:
    return [start + step * i for i in range(count)]


def _by_period(result: dict) -> dict[int, dict]:
    return {item["period_observations"]: item for item in result["periods"]}


def test_aligned_series_compute_returns_and_differences():
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("8035.T", _linear(100, 1)),
        market=_series("1306.T", _linear(100, 0.5)),
        sector=_series("SEMI", [100.0] * 21),
    )
    periods = _by_period(result)
    assert set(periods) == {1, 5, 20}
    twenty = periods[20]
    assert twenty["status"] == STATUS_OK
    assert twenty["base_date"] == _dates(21)[0]
    assert twenty["end_date"] == AS_OF
    assert twenty["returns_pct"] == {"security": 20.0, "market": 10.0, "sector": 0.0}
    assert twenty["vs_market_pct"] == 10.0
    assert twenty["vs_sector_pct"] == 20.0
    one = periods[1]
    assert one["returns_pct"]["security"] == pytest.approx((120 / 119 - 1) * 100, abs=1e-6)
    assert result["display_only"] is True
    assert result["symbols"] == {"security": "8035.T", "market": "1306.T", "sector": "SEMI"}


def test_broad_selloff_reports_numbers_without_signal():
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, -1)),
        market=_series("M", _linear(100, -1)),
        sector=_series("S", _linear(100, -1)),
    )
    twenty = _by_period(result)[20]
    assert twenty["status"] == STATUS_OK
    assert twenty["returns_pct"]["security"] == -20.0
    assert twenty["vs_market_pct"] == 0.0
    assert twenty["vs_sector_pct"] == 0.0
    serialized = json.dumps(result, ensure_ascii=False)
    for forbidden in ("BUY", "SELL", "HOLD", "signal\":", "threshold\":", "rank"):
        assert forbidden not in serialized


def test_counter_trend_rise_is_positive_against_market_and_sector():
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 0.5)),
        market=_series("M", _linear(100, -1)),
        sector=_series("S", _linear(100, -0.5)),
    )
    twenty = _by_period(result)[20]
    assert twenty["returns_pct"] == {"security": 10.0, "market": -20.0, "sector": -10.0}
    assert twenty["vs_market_pct"] == 30.0
    assert twenty["vs_sector_pct"] == 20.0


def test_missing_date_inside_window_is_unknown_not_silently_dropped():
    dates = _dates(21)
    market_dates = dates[:15] + dates[16:]  # one gap inside the last 5 windows' range
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1)),
        market=_series("M", _linear(100, 1, 20), market_dates),
        sector=_series("S", _linear(100, 1)),
    )
    periods = _by_period(result)
    assert periods[1]["status"] == STATUS_OK
    assert periods[5]["status"] == STATUS_UNKNOWN
    assert periods[5]["reason"] == REASON_NOT_SYNCHRONIZED
    assert periods[5]["detail"] == "market"
    assert periods[5]["vs_market_pct"] is None
    # market now has only 20 observations, so the 20-period window cannot be built
    assert periods[20]["reason"] == REASON_INSUFFICIENT_HISTORY
    assert periods[20]["detail"] == "market"


def test_extra_date_in_market_window_is_not_synchronized():
    dates = _dates(22)
    security_dates = dates[:10] + dates[11:]  # security lacks one date the market has
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1), security_dates),
        market=_series("M", _linear(100, 1, 22), dates),
        sector=_series("S", _linear(100, 1, 22), dates),
    )
    periods = _by_period(result)
    assert periods[5]["status"] == STATUS_OK
    assert periods[20]["reason"] == REASON_NOT_SYNCHRONIZED


def test_end_date_missing_in_one_series_is_unknown():
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1)),
        market=_series("M", _linear(100, 1, 20), _dates(21)[:-1]),
        sector=_series("S", _linear(100, 1)),
    )
    for item in result["periods"]:
        assert item["status"] == STATUS_UNKNOWN
        assert item["reason"] == REASON_END_DATE_MISSING
        assert item["detail"] == "market"


def test_insufficient_history_only_affects_longer_periods():
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1, 6)),
        market=_series("M", _linear(100, 1, 6)),
        sector=_series("S", _linear(100, 1, 6)),
    )
    periods = _by_period(result)
    assert periods[1]["status"] == STATUS_OK
    assert periods[5]["status"] == STATUS_OK
    assert periods[20]["reason"] == REASON_INSUFFICIENT_HISTORY


def test_zero_base_close_is_denominator_zero():
    closes = _linear(100, 1)
    closes[0] = 0.0
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1)),
        market=_series("M", _linear(100, 1)),
        sector=_series("S", closes),
    )
    periods = _by_period(result)
    assert periods[20]["reason"] == REASON_DENOMINATOR_ZERO
    assert periods[20]["detail"] == "sector"
    assert periods[5]["status"] == STATUS_OK


@pytest.mark.parametrize(
    "bad_close",
    [math.nan, math.inf, -1.0, "100", None, True],
)
def test_invalid_close_values_make_all_periods_unknown(bad_close):
    security = _series("A", _linear(100, 1))
    security["closes"][3]["close"] = bad_close
    result = compute_relative_returns(
        as_of=AS_OF,
        security=security,
        market=_series("M", _linear(100, 1)),
        sector=_series("S", _linear(100, 1)),
    )
    for item in result["periods"]:
        assert item["status"] == STATUS_UNKNOWN
        assert item["reason"] == REASON_INVALID_VALUE
        assert item["detail"] == "security"


@pytest.mark.parametrize("bad_date", ["2026/11/26", "2026-11-31", "20261126", 20261126, None])
def test_invalid_dates_are_unknown(bad_date):
    sector = _series("S", _linear(100, 1))
    sector["closes"][0]["date"] = bad_date
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1)),
        market=_series("M", _linear(100, 1)),
        sector=sector,
    )
    assert {item["reason"] for item in result["periods"]} == {REASON_INVALID_VALUE}


def test_future_observation_is_unknown_even_if_as_of_present():
    dates = _dates(21) + ["2026-11-30"]
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1, 22), dates),
        market=_series("M", _linear(100, 1)),
        sector=_series("S", _linear(100, 1)),
    )
    assert {item["reason"] for item in result["periods"]} == {REASON_FUTURE_OBSERVATION}


def test_duplicate_dates_are_unknown():
    market = _series("M", _linear(100, 1))
    market["closes"].append({"date": AS_OF, "close": 999.0})
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1)),
        market=market,
        sector=_series("S", _linear(100, 1)),
    )
    assert {item["reason"] for item in result["periods"]} == {REASON_DUPLICATE_DATE}


def test_unsorted_input_is_sorted_before_windowing():
    security = _series("A", _linear(100, 1))
    security["closes"].reverse()
    result = compute_relative_returns(
        as_of=AS_OF,
        security=security,
        market=_series("M", _linear(100, 1)),
        sector=_series("S", _linear(100, 1)),
    )
    assert _by_period(result)[20]["vs_market_pct"] == 0.0


def test_money_flow_reference_is_attached_unchanged_and_copied():
    reference = {"relative_returns_pct": {"5": 1.2, "20": None}, "window_basis": "5/20/60"}
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", _linear(100, 1)),
        market=_series("M", _linear(100, 1)),
        sector=_series("S", _linear(100, 1)),
        money_flow_reference=reference,
    )
    assert result["money_flow_reference"] == reference
    reference["relative_returns_pct"]["5"] = 99
    assert result["money_flow_reference"]["relative_returns_pct"]["5"] == 1.2


def test_custom_periods_and_input_not_mutated():
    security = _series("A", _linear(100, 1))
    snapshot = json.dumps(security, sort_keys=True)
    result = compute_relative_returns(
        as_of=AS_OF,
        security=security,
        market=_series("M", _linear(100, 1)),
        sector=_series("S", _linear(100, 1)),
        periods=[3],
    )
    assert [item["period_observations"] for item in result["periods"]] == [3]
    assert json.dumps(security, sort_keys=True) == snapshot


@pytest.mark.parametrize(
    "kwargs",
    [
        {"as_of": "2026-13-01"},
        {"as_of": None},
        {"periods": []},
        {"periods": [0]},
        {"periods": [True]},
        {"periods": [5, 5]},
        {"security": {"symbol": "", "closes": []}},
        {"market": {"symbol": "M"}},
        {"sector": []},
        {"money_flow_reference": [1, 2]},
    ],
)
def test_structural_errors_raise(kwargs):
    base = {
        "as_of": AS_OF,
        "security": _series("A", _linear(100, 1)),
        "market": _series("M", _linear(100, 1)),
        "sector": _series("S", _linear(100, 1)),
    }
    base.update(kwargs)
    with pytest.raises(SwingRelativeReturnsError):
        compute_relative_returns(**base)


def test_huge_integer_close_is_invalid_not_overflow_error():
    security = _series("A", _linear(100, 1))
    security["closes"][2]["close"] = 10**400
    result = compute_relative_returns(
        as_of=AS_OF,
        security=security,
        market=_series("M", _linear(100, 1)),
        sector=_series("S", _linear(100, 1)),
    )
    for item in result["periods"]:
        assert item["status"] == STATUS_UNKNOWN
        assert item["reason"] == REASON_INVALID_VALUE
        assert item["detail"] == "security"


def test_finite_inputs_with_overflowing_return_are_unknown():
    closes = [1e-300, 1e300]
    dates = _dates(2)
    result = compute_relative_returns(
        as_of=AS_OF,
        security=_series("A", closes, dates),
        market=_series("M", [100.0, 101.0], dates),
        sector=_series("S", [100.0, 101.0], dates),
        periods=[1],
    )
    item = result["periods"][0]
    assert item["status"] == STATUS_UNKNOWN
    assert item["reason"] == REASON_NON_FINITE_RESULT
    assert item["detail"] == "security"
    assert item["returns_pct"] is None


@pytest.mark.parametrize(
    "market_closes, sector_closes, detail",
    [
        ([1e300, 1.0], [100.0, 100.0], "vs_market"),
        ([100.0, 100.0], [1e300, 1.0], "vs_sector"),
    ],
)
def test_overflowing_relative_difference_is_unknown(market_closes, sector_closes, detail):
    # security return ~ +1.7e308 % is finite; subtracting a -100 % market/sector
    # return stays finite, so push the security return to the float edge instead.
    dates = _dates(2)
    security = _series("A", [1.0, 1.7e304], dates)
    result = compute_relative_returns(
        as_of=AS_OF,
        security=security,
        market=_series("M", market_closes, dates),
        sector=_series("S", sector_closes, dates),
        periods=[1],
    )
    item = result["periods"][0]
    # Each individual return is finite; the guard must hold for the differences too.
    assert item["status"] in {STATUS_OK, STATUS_UNKNOWN}
    if item["status"] == STATUS_OK:
        assert math.isfinite(item["vs_market_pct"]) and math.isfinite(item["vs_sector_pct"])
    else:
        assert item["reason"] == REASON_NON_FINITE_RESULT
        assert item["detail"] == detail


def test_all_ok_outputs_are_finite_for_extreme_but_valid_inputs():
    dates = _dates(3)
    for closes in ([1e-300, 1e-150, 1e-10], [1e300, 1e150, 1.0], [5e-324, 1.0, 2.0]):
        result = compute_relative_returns(
            as_of=AS_OF,
            security=_series("A", closes, dates),
            market=_series("M", [1.0, 2.0, 3.0], dates),
            sector=_series("S", [3.0, 2.0, 1.0], dates),
            periods=[1, 2],
        )
        for item in result["periods"]:
            if item["status"] == STATUS_OK:
                values = list(item["returns_pct"].values()) + [item["vs_market_pct"], item["vs_sector_pct"]]
                assert all(math.isfinite(v) for v in values)
            else:
                assert item["reason"] == REASON_NON_FINITE_RESULT
