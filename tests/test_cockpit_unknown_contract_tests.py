"""#1092: Morning Cockpit UNKNOWN propagation contract (synthetic only).

担当: 🪐ソラ（SORA_SCHEDULED）

The per-case tests of the merged calculations (#1040 ``swing_relative_returns``,
#1041 ``swing_recovery_context``) assert the reason of each failure. This file
fixes one cross-cutting contract over a sweep of missing / contradictory /
boundary inputs instead:

- an UNKNOWN result keeps its reason and carries ``None`` for every derived
  number and fact: nothing is replaced by ``0``, a previous value or a default;
- breaking one input never turns an UNKNOWN period into OK, and never produces
  more OK periods than the clean input;
- a real ``0.0`` appears only inside an OK result;
- no output contains a trading signal word.

No existing function or UI is changed.
"""
from __future__ import annotations

import json
import math
from datetime import date, timedelta

import pytest

from scripts.swing_recovery_context import STATUS_OK as RECOVERY_OK
from scripts.swing_recovery_context import STATUS_UNKNOWN as RECOVERY_UNKNOWN
from scripts.swing_recovery_context import build_swing_recovery_context
from scripts.swing_relative_returns import STATUS_OK, STATUS_UNKNOWN, compute_relative_returns

AS_OF = "2026-11-27"
SIGNAL_WORDS = ('"BUY"', '"SELL"', '"HOLD"', '"buy"', '"sell"', '"hold"', "order_", "signal_", "recommend_")


# --- synthetic relative-return inputs -------------------------------------


def _dates(count: int, end: str = AS_OF) -> list[str]:
    days: list[str] = []
    cursor = date.fromisoformat(end)
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor.isoformat())
        cursor -= timedelta(days=1)
    return list(reversed(days))


DATES = _dates(21)


def _closes(start: float = 100.0, step: float = 1.0) -> list[dict]:
    return [{"date": d, "close": start + step * i} for i, d in enumerate(DATES)]


def _clean() -> dict:
    return {
        "security": {"symbol": "SYN-A", "closes": _closes(100, 1)},
        "market": {"symbol": "SYN-M", "closes": _closes(200, 1)},
        "sector": {"symbol": "SYN-S", "closes": _closes(50, 0.5)},
    }


def _replace_last(rows: list[dict], close) -> list[dict]:
    return rows[:-1] + [{"date": rows[-1]["date"], "close": close}]


def _relative(series: dict) -> dict:
    return compute_relative_returns(as_of=AS_OF, **series)


def _broken(role: str, closes: list[dict]) -> dict:
    series = _clean()
    series[role] = {"symbol": series[role]["symbol"], "closes": closes}
    return series


RELATIVE_BROKEN = {
    # missing
    "end_close_none": _broken("market", _replace_last(_closes(200, 1), None)),
    "end_date_missing": _broken("sector", _closes(50, 0.5)[:-1]),
    "empty_series": _broken("security", []),
    "gap_inside_window": _broken("market", _closes(200, 1)[:10] + _closes(200, 1)[11:]),
    # invalid
    "nan_close": _broken("sector", _replace_last(_closes(50, 0.5), float("nan"))),
    "inf_close": _broken("security", _replace_last(_closes(100, 1), float("inf"))),
    "text_close": _broken("market", _replace_last(_closes(200, 1), "220")),
    "bool_close": _broken("sector", _replace_last(_closes(50, 0.5), True)),
    # contradiction
    "conflicting_duplicate_date": _broken("market", _closes(200, 1) + [{"date": AS_OF, "close": 999.0}]),
    "future_observation": _broken("security", _closes(100, 1) + [{"date": "2026-11-30", "close": 1.0}]),
    # boundary
    "zero_base_close": _broken("market", [{"date": DATES[0], "close": 0.0}] + _closes(200, 1)[1:]),
}

PERIOD_NUMBERS = ("vs_market_pct", "vs_sector_pct")


def _assert_unknown_period_is_empty(period: dict) -> None:
    assert period["status"] == STATUS_UNKNOWN
    assert isinstance(period["reason"], str) and period["reason"]
    assert period["returns_pct"] is None
    for key in PERIOD_NUMBERS:
        assert period[key] is None, key


def _assert_ok_period_is_finite(period: dict) -> None:
    assert period["status"] == STATUS_OK
    assert period["reason"] is None
    values = list(period["returns_pct"].values()) + [period[key] for key in PERIOD_NUMBERS]
    assert all(isinstance(v, float) and math.isfinite(v) for v in values)


def test_clean_relative_input_is_ok_for_every_period():
    result = _relative(_clean())
    assert [p["status"] for p in result["periods"]] == [STATUS_OK] * 3
    for period in result["periods"]:
        _assert_ok_period_is_finite(period)


@pytest.mark.parametrize("name", sorted(RELATIVE_BROKEN))
def test_relative_unknown_keeps_reason_and_no_substituted_number(name):
    result = _relative(RELATIVE_BROKEN[name])
    statuses = [p["status"] for p in result["periods"]]
    assert STATUS_UNKNOWN in statuses, name
    for period in result["periods"]:
        if period["status"] == STATUS_UNKNOWN:
            _assert_unknown_period_is_empty(period)
        else:
            _assert_ok_period_is_finite(period)


@pytest.mark.parametrize("name", sorted(RELATIVE_BROKEN))
def test_breaking_an_input_never_adds_ok_periods(name):
    clean = {p["period_observations"]: p["status"] for p in _relative(_clean())["periods"]}
    broken = {p["period_observations"]: p["status"] for p in _relative(RELATIVE_BROKEN[name])["periods"]}
    assert set(clean) == set(broken)
    for period, status in broken.items():
        if status == STATUS_OK:
            assert clean[period] == STATUS_OK
    assert sum(s == STATUS_OK for s in broken.values()) < sum(s == STATUS_OK for s in clean.values())


def test_relative_zero_difference_is_only_reported_when_ok():
    same = _clean()
    same["market"] = {"symbol": "SYN-M", "closes": _closes(100, 1)}
    result = _relative(same)
    for period in result["periods"]:
        _assert_ok_period_is_finite(period)
        assert period["vs_market_pct"] == 0.0
    for name, series in RELATIVE_BROKEN.items():
        for period in _relative(series)["periods"]:
            if period["status"] != STATUS_OK:
                assert period["vs_market_pct"] != 0.0 and period["vs_sector_pct"] != 0.0, name


# --- synthetic recovery inputs --------------------------------------------

BASIS = "split_adjusted"


def _obs(day: str, close, basis=BASIS) -> dict:
    return {"date": day, "close": close, "adjustment_basis": basis}


def _rows() -> list[dict]:
    return [_obs("2026-11-02", 1000), _obs("2026-11-04", 800), _obs("2026-11-05", 700),
            _obs("2026-11-06", 760), _obs("2026-11-09", 840)]


def _recovery(rows, **kw) -> dict:
    kw.setdefault("as_of", "2026-11-09")
    kw.setdefault("window_start", "2026-11-01")
    return build_swing_recovery_context(rows, **kw)


RECOVERY_BROKEN = {
    # missing
    "empty_window": ([], {}),
    "not_a_list": (None, {}),
    "close_none": (_rows()[:-1] + [_obs("2026-11-09", None)], {}),
    "basis_missing": (_rows()[:-1] + [{"date": "2026-11-09", "close": 840}], {}),
    # invalid
    "close_nan": (_rows()[:-1] + [_obs("2026-11-09", float("nan"))], {}),
    "close_zero": (_rows()[:-1] + [_obs("2026-11-09", 0)], {}),
    "close_bool": (_rows()[:-1] + [_obs("2026-11-09", True)], {}),
    # contradiction
    "conflicting_duplicate": (_rows() + [_obs("2026-11-09", 900)], {}),
    "mixed_basis": (_rows()[:-1] + [_obs("2026-11-09", 840, "unadjusted")], {}),
    "expected_basis_mismatch": (_rows(), {"expected_adjustment_basis": "unadjusted"}),
    "future_observation": (_rows() + [_obs("2026-11-10", 1200)], {}),
}


@pytest.mark.parametrize("name", sorted(RECOVERY_BROKEN))
def test_recovery_unknown_keeps_reason_and_no_substituted_fact(name):
    rows, kw = RECOVERY_BROKEN[name]
    result = _recovery(rows, **kw)
    assert result["status"] == RECOVERY_UNKNOWN, name
    assert result["unknown_reasons"] and all(isinstance(r, str) and r for r in result["unknown_reasons"])
    assert all(value is None for value in result["ratios"].values()), result["ratios"]
    assert all(value is None for value in result["facts"].values()), result["facts"]
    assert result["trend_recovery"] == "NOT_ASSESSED"


def test_recovery_zero_rebound_is_a_real_ok_value_at_the_low():
    result = _recovery(_rows()[:-1] + [_obs("2026-11-09", 700)], expected_adjustment_basis=BASIS)
    assert result["status"] == RECOVERY_OK
    assert result["ratios"]["rebound_from_low"] == 0.0
    assert result["facts"]["rebound_observed"] is False
    assert result["trend_recovery"] == "NOT_ASSESSED"


def test_recovery_as_of_boundary_includes_same_day_and_excludes_next_day():
    on_boundary = _recovery(_rows(), as_of="2026-11-09")
    assert on_boundary["status"] == RECOVERY_OK
    assert on_boundary["facts"]["current"] == {"date": "2026-11-09", "close": 840.0}
    earlier = _recovery(_rows(), as_of="2026-11-06")
    assert earlier["status"] == RECOVERY_UNKNOWN  # 11-09 is future data for as_of 11-06
    assert all(value is None for value in earlier["ratios"].values())


# --- shared --------------------------------------------------------------


def _all_outputs() -> list[dict]:
    outputs = [_relative(_clean())] + [_relative(s) for s in RELATIVE_BROKEN.values()]
    outputs += [_recovery(_rows())] + [_recovery(rows, **kw) for rows, kw in RECOVERY_BROKEN.values()]
    return outputs


def test_no_output_carries_a_trading_signal():
    for result in _all_outputs():
        try:
            text = json.dumps(result, ensure_ascii=False, allow_nan=False)
        except ValueError:
            pytest.fail(f"non-finite number leaked into output: {result.get('schema')}")
        for word in SIGNAL_WORDS:
            assert word not in text


def test_outputs_are_deterministic():
    first = json.dumps(_all_outputs(), sort_keys=True, ensure_ascii=False)
    assert first == json.dumps(_all_outputs(), sort_keys=True, ensure_ascii=False)
