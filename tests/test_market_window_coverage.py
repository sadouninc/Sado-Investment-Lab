"""#1087: 騰落率観測窓（1/5/20営業日）の営業日完全性確認（読み取り専用）の回帰。

合成 fixture のみ。正常・欠損・矛盾・境界を確かめる。

担当: 🪐ソラ（SORA_SCHEDULED）
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.market_session_coverage import compute_session_coverage  # noqa: E402
from scripts.market_window_coverage import compute_window_coverage  # noqa: E402
from scripts.swing_relative_returns import DEFAULT_PERIODS, compute_relative_returns  # noqa: E402

# 合成の営業日（11/23 月 は休場扱いで含めない。曜日から推測はしない）。
SESSIONS = [
    "2026-10-29", "2026-10-30",
    "2026-11-02", "2026-11-04", "2026-11-05", "2026-11-06",
    "2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13",
    "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20",
    "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27",
    "2026-11-30",
]
AS_OF = "2026-11-30"


def _closes(dates, start=100.0):
    return [{"date": d, "close": start + i} for i, d in enumerate(dates)]


def _series(dates=SESSIONS, symbol="6723"):
    return {"symbol": symbol, "closes": _closes(dates)}


_DEFAULT = object()


def _all(security=_DEFAULT, market=_DEFAULT, sector=_DEFAULT):
    return {
        "security": _series(symbol="6723") if security is _DEFAULT else security,
        "market": _series(symbol="TOPIX") if market is _DEFAULT else market,
        "sector": _series(symbol="SEMI") if sector is _DEFAULT else sector,
    }


def _run(series=None, *, as_of=AS_OF, sessions=SESSIONS):
    return compute_window_coverage(as_of=as_of, expected_sessions=sessions, series=series or _all())


def _window(result, period):
    (window,) = [w for w in result["periods"] if w["period_observations"] == period]
    return window


class NormalTests(unittest.TestCase):
    def test_periods_come_from_the_relative_return_contract(self):
        result = _run()
        self.assertEqual(tuple(w["period_observations"] for w in result["periods"]), DEFAULT_PERIODS)
        self.assertEqual(DEFAULT_PERIODS, (1, 5, 20))

    def test_complete_series_give_required_start_and_end(self):
        result = _run()
        self.assertEqual(result["status"], "COMPLETE")
        self.assertIsNone(result["unknown_reason"])
        expected = {1: "2026-11-27", 5: "2026-11-20", 20: "2026-10-29"}
        for period, start in expected.items():
            window = _window(result, period)
            self.assertEqual(window["status"], "COMPLETE", period)
            self.assertEqual(window["required_start"], start, period)
            self.assertEqual(window["required_end"], AS_OF, period)
            self.assertEqual(len(window["required_sessions"]), period + 1, period)
            for item in window["series"].values():
                self.assertTrue(item["start_observed"])
                self.assertTrue(item["end_observed"])
                self.assertEqual(item["missing_sessions"], [])

    def test_holiday_is_not_inferred_or_counted_as_missing(self):
        # 11/23 は供給された営業日に含まれないので、5日窓は 11/20 から。欠損にもならない。
        window = _window(_run(), 5)
        self.assertNotIn("2026-11-23", window["required_sessions"])
        self.assertEqual(window["required_sessions"][:2], ["2026-11-20", "2026-11-24"])

    def test_window_start_matches_the_relative_return_base_date_when_complete(self):
        returns = compute_relative_returns(as_of=AS_OF, **_all())
        result = _run()
        for item in returns["periods"]:
            self.assertEqual(item["status"], "OK")
            window = _window(result, item["period_observations"])
            self.assertEqual(window["required_start"], item["base_date"])
            self.assertEqual(window["required_end"], item["end_date"])

    def test_session_coverage_result_is_attached_unchanged(self):
        result = _run()
        for name, raw in _all().items():
            direct = compute_session_coverage(as_of=AS_OF, expected_sessions=SESSIONS, observations=raw["closes"])
            self.assertEqual(result["series"][name]["coverage"], direct)
            self.assertEqual(result["series"][name]["symbol"], raw["symbol"])


class MissingTests(unittest.TestCase):
    def test_missing_middle_session_is_listed_per_window(self):
        gap = [d for d in SESSIONS if d != "2026-11-25"]
        result = _run(_all(security=_series(gap)))
        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertEqual(_window(result, 1)["status"], "COMPLETE")
        five = _window(result, 5)
        self.assertEqual(five["status"], "INCOMPLETE")
        self.assertEqual(five["series"]["security"]["missing_sessions"], ["2026-11-25"])
        self.assertEqual(five["series"]["market"]["status"], "COMPLETE")
        self.assertEqual(_window(result, 20)["series"]["security"]["missing_sessions"], ["2026-11-25"])

    def test_missing_start_or_end_is_flagged(self):
        no_start = [d for d in SESSIONS if d != "2026-11-20"]
        window = _window(_run(_all(market=_series(no_start))), 5)
        self.assertFalse(window["series"]["market"]["start_observed"])
        self.assertTrue(window["series"]["market"]["end_observed"])
        no_end = SESSIONS[:-1]
        result = _run(_all(sector=_series(no_end)))
        for period in DEFAULT_PERIODS:
            item = _window(result, period)["series"]["sector"]
            self.assertFalse(item["end_observed"], period)
            self.assertIn(AS_OF, item["missing_sessions"], period)

    def test_missing_before_the_window_does_not_affect_short_windows(self):
        early_gap = [d for d in SESSIONS if d != "2026-11-04"]
        result = _run(_all(security=_series(early_gap)))
        self.assertEqual(_window(result, 1)["status"], "COMPLETE")
        self.assertEqual(_window(result, 5)["status"], "COMPLETE")
        self.assertEqual(_window(result, 20)["series"]["security"]["missing_sessions"], ["2026-11-04"])

    def test_empty_series_lists_every_required_session(self):
        result = _run(_all(security={"symbol": "6723", "closes": []}))
        self.assertEqual(_window(result, 1)["series"]["security"]["missing_sessions"], ["2026-11-27", AS_OF])

    def test_series_without_closes_is_unknown_not_complete(self):
        for bad in ({"symbol": "6723"}, {"symbol": "6723", "closes": "x"}, None, 5):
            result = _run(_all(security=bad))
            self.assertEqual(result["series"]["security"]["coverage_status"], "UNKNOWN", repr(bad))
            for window in result["periods"]:
                self.assertEqual(window["series"]["security"]["status"], "UNKNOWN", repr(bad))
                self.assertEqual(window["status"], "UNKNOWN", repr(bad))
            self.assertEqual(result["status"], "UNKNOWN", repr(bad))

    def test_no_series_is_unknown(self):
        for bad in ({}, None, [], "x"):
            result = compute_window_coverage(as_of=AS_OF, expected_sessions=SESSIONS, series=bad)
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["unknown_reason"], "NO_SERIES")


class ContradictionTests(unittest.TestCase):
    def test_duplicate_and_conflicting_sessions(self):
        dup = _series()
        dup["closes"].append(dict(dup["closes"][-2]))  # 11/27 を同じ内容で重複
        conflict = _series()
        conflict["closes"].append({"date": "2026-11-26", "close": 999.0})
        result = _run(_all(security=dup, market=conflict))
        five = _window(result, 5)
        self.assertEqual(five["series"]["security"]["duplicate_sessions"], ["2026-11-27"])
        self.assertEqual(five["series"]["market"]["conflict_sessions"], ["2026-11-26"])
        self.assertEqual(five["status"], "INCOMPLETE")

    def test_observation_on_a_non_session_inside_the_window(self):
        # 休場日 11/23 の行があると、本数で数える窓がずれる。窓の問題として示す。
        extra = _series(SESSIONS + ["2026-11-23"])
        result = _run(_all(security=extra))
        self.assertEqual(_window(result, 1)["status"], "COMPLETE")
        five = _window(result, 5)
        self.assertEqual(five["series"]["security"]["non_session_dates_in_window"], ["2026-11-23"])
        self.assertEqual(five["series"]["security"]["missing_sessions"], [])
        self.assertEqual(five["status"], "INCOMPLETE")

    def test_future_or_invalid_observation_blocks_every_window_of_that_series(self):
        future = _series(SESSIONS + ["2026-12-01"])
        invalid = _series()
        invalid["closes"].append({"date": "2026/11/27", "close": 1.0})
        result = _run(_all(security=future, sector=invalid))
        self.assertEqual(result["series"]["security"]["blocking_issues"], ["FUTURE_OBSERVATION"])
        self.assertEqual(result["series"]["sector"]["blocking_issues"], ["INVALID_OBSERVATION"])
        for window in result["periods"]:
            self.assertEqual(window["series"]["security"]["status"], "INCOMPLETE")
            self.assertEqual(window["series"]["sector"]["status"], "INCOMPLETE")
            self.assertEqual(window["series"]["market"]["status"], "COMPLETE")


class BoundaryTests(unittest.TestCase):
    def test_as_of_not_a_supplied_session_is_unknown_not_shifted(self):
        # 11/23 は供給された営業日ではない。前の営業日へずらさない。
        result = _run(as_of="2026-11-23")
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["unknown_reason"], "AS_OF_NOT_A_SESSION")
        for window in result["periods"]:
            self.assertIsNone(window["required_start"])
            self.assertEqual(window["status"], "UNKNOWN")

    def test_exactly_enough_calendar_and_one_short(self):
        exact = SESSIONS[-21:]
        self.assertEqual(_window(_run(sessions=exact), 20)["status"], "COMPLETE")
        short = SESSIONS[-20:]
        result = _run(sessions=short)
        twenty = _window(result, 20)
        self.assertEqual(twenty["status"], "UNKNOWN")
        self.assertEqual(twenty["reason"], "INSUFFICIENT_CALENDAR")
        self.assertEqual(twenty["available_sessions"], 20)
        self.assertEqual(_window(result, 5)["status"], "COMPLETE")
        self.assertEqual(result["status"], "UNKNOWN")

    def test_earlier_as_of_uses_sessions_up_to_that_day_only(self):
        result = _run(as_of="2026-11-20")
        five = _window(result, 5)
        self.assertEqual(five["required_end"], "2026-11-20")
        self.assertEqual(five["required_start"], "2026-11-13")
        # as_of より後の行は未来の観測として系列全体の問題になる。
        self.assertEqual(result["series"]["security"]["blocking_issues"], ["FUTURE_OBSERVATION"])

    def test_invalid_as_of_or_calendar_is_unknown(self):
        for as_of in (None, "2026-11-30T00:00:00", "2026/11/30", 20261130):
            result = _run(as_of=as_of)
            self.assertEqual(result["unknown_reason"], "AS_OF_INVALID", repr(as_of))
            self.assertEqual(result["status"], "UNKNOWN")
        for sessions in (None, [], ["2026-11-30", "2026-11-30"], ["2026-11-31"], "2026-11-30"):
            result = _run(sessions=sessions)
            self.assertEqual(result["unknown_reason"], "EXPECTED_SESSIONS_INVALID", repr(sessions))
            self.assertEqual(result["status"], "UNKNOWN")

    def test_unexpected_upstream_reason_is_passed_through(self):
        from unittest import mock

        fake = {"status": "UNKNOWN", "unknown_reason": "NEW_UPSTREAM_REASON", "as_of": None, "sessions": []}
        with mock.patch("scripts.market_window_coverage.compute_session_coverage", return_value=fake):
            result = _run()
        self.assertEqual(result["unknown_reason"], "NEW_UPSTREAM_REASON")
        self.assertEqual(result["status"], "UNKNOWN")

    def test_unordered_inputs_give_the_same_result(self):
        shuffled = list(reversed(SESSIONS))
        series = _all(security={"symbol": "6723", "closes": list(reversed(_closes(SESSIONS)))})
        self.assertEqual(_run(series, sessions=shuffled), _run(series))


class ReviewRegressionTests(unittest.TestCase):
    """❤️レイ review 6113038316 の指摘の回帰。"""

    def test_generator_calendar_is_consumed_once_and_matches_list_input(self):
        result = compute_window_coverage(as_of=AS_OF, expected_sessions=(d for d in SESSIONS), series=_all())
        self.assertEqual(result, _run())
        self.assertEqual(result["status"], "COMPLETE")
        # 系列側の集計も同じ暦を見ている（2回目以降が空の暦にならない）。
        for item in result["series"].values():
            self.assertEqual(len(item["coverage"]["sessions"]), len(SESSIONS))

    def test_generator_calendar_still_reports_missing_sessions(self):
        gap = [d for d in SESSIONS if d != "2026-11-25"]
        result = compute_window_coverage(
            as_of=AS_OF, expected_sessions=iter(SESSIONS), series=_all(security=_series(gap))
        )
        self.assertEqual(_window(result, 5)["series"]["security"]["missing_sessions"], ["2026-11-25"])
        self.assertEqual(result["status"], "INCOMPLETE")

    def test_upstream_unknown_for_a_series_is_not_complete(self):
        from unittest import mock

        import scripts.market_window_coverage as module

        real = module.compute_session_coverage

        def fake(*, as_of, expected_sessions, observations):
            if observations == []:
                return real(as_of=as_of, expected_sessions=expected_sessions, observations=observations)
            return {
                "status": "UNKNOWN",
                "unknown_reason": "OBSERVATIONS_INVALID",
                "as_of": AS_OF,
                "sessions": [],
                "extra_observations": [],
            }

        with mock.patch("scripts.market_window_coverage.compute_session_coverage", side_effect=fake):
            result = _run()
        for window in result["periods"]:
            self.assertEqual(window["status"], "UNKNOWN")
            for item in window["series"].values():
                self.assertEqual(item["status"], "UNKNOWN")
                self.assertEqual(item["reason"], "SERIES_COVERAGE_UNKNOWN")
        self.assertEqual(result["status"], "UNKNOWN")

    def test_missing_state_for_a_required_session_is_unknown(self):
        from unittest import mock

        import scripts.market_window_coverage as module

        real = module.compute_session_coverage

        def fake(*, as_of, expected_sessions, observations):
            out = real(as_of=as_of, expected_sessions=expected_sessions, observations=observations)
            if observations != []:
                out["sessions"] = [s for s in out["sessions"] if s["session"] != "2026-11-27"]
            return out

        with mock.patch("scripts.market_window_coverage.compute_session_coverage", side_effect=fake):
            result = _run()
        one = _window(result, 1)
        self.assertEqual(one["status"], "UNKNOWN")
        for item in one["series"].values():
            self.assertEqual(item["status"], "UNKNOWN")
            self.assertEqual(item["reason"], "SESSION_STATE_MISSING")
            self.assertEqual(item["sessions_without_state"], ["2026-11-27"])
        self.assertEqual(result["status"], "UNKNOWN")

    def test_non_string_series_keys_are_rejected_not_coerced(self):
        for series in (
            {1: _series(), "1": _series()},
            {1: _series()},
            {None: _series(), "market": _series()},
        ):
            result = compute_window_coverage(as_of=AS_OF, expected_sessions=SESSIONS, series=series)
            self.assertEqual(result["status"], "UNKNOWN", repr(series.keys()))
            self.assertEqual(result["unknown_reason"], "SERIES_KEY_INVALID")
            self.assertEqual(result["series"], {})
            for window in result["periods"]:
                self.assertEqual(window["status"], "UNKNOWN")
            json.dumps(result, ensure_ascii=False, allow_nan=False)
        result = compute_window_coverage(
            as_of=AS_OF, expected_sessions=SESSIONS, series={1: _series(), "1": _series()}
        )
        self.assertEqual(result["invalid_series_keys"], ["1"])


class ReadOnlyTests(unittest.TestCase):
    def test_inputs_are_not_modified_and_output_is_json(self):
        series = _all()
        sessions = list(SESSIONS)
        before = copy.deepcopy((series, sessions))
        result = compute_window_coverage(as_of=AS_OF, expected_sessions=sessions, series=series)
        self.assertEqual((series, sessions), before)
        self.assertTrue(result["display_only"])
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_no_return_values_are_emitted(self):
        text = json.dumps(_run())
        for key in ("returns_pct", "vs_market_pct", "vs_sector_pct"):
            self.assertNotIn(key, text)


if __name__ == "__main__":
    unittest.main()
