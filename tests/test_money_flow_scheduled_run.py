from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from scripts.money_flow_scheduled_run import (
    JST,
    SESSION_FINALIZED_AT_JST,
    market_session_guard,
    run_scheduled,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
THEME_ID = "theme:ai-data-center-power-infrastructure"
# Fixed "now" well after the session of the 2026-08 fixtures below, so the
# existing data-freshness tests are independent of the wall clock.
AFTER_FIXTURE_SESSIONS = datetime(2026, 9, 1, 12, 0, tzinfo=JST)


THEME_CONFIG = {
    "benchmark": {"name": "TOPIX", "symbol": "^TOPX"},
    "history_range": "6mo",
    "interval": "1d",
    "themes": [
        {
            "id": "theme:ai-data-center-power-infrastructure",
            "name": "AI Data Center / Power Infrastructure",
            "membership_as_of": "2026-08-09",
            "members": [
                {"security_code": "6622", "company_name": "ダイヘン", "symbol": "6622.T"},
                {"security_code": "6504", "company_name": "富士電機", "symbol": "6504.T"},
                {"security_code": "6508", "company_name": "明電舎", "symbol": "6508.T"},
            ],
        }
    ],
}


def chart(last_day: date) -> dict:
    start = datetime.combine(last_day - timedelta(days=79), datetime.min.time(), tzinfo=timezone.utc)
    timestamps = [int((start + timedelta(days=i)).timestamp()) for i in range(80)]
    return {
        "chart": {
            "result": [
                {
                    "timestamp": timestamps,
                    "indicators": {"quote": [{"close": [100 + i for i in range(80)], "volume": [100] * 80}]},
                }
            ],
            "error": None,
        }
    }


class MoneyFlowScheduledRunTests(unittest.TestCase):
    def test_current_session_is_ready(self):
        as_of = date(2026, 8, 10)

        def fetcher(symbol: str, range_: str, interval: str) -> dict:
            return chart(as_of)

        result = market_session_guard(
            as_of=as_of,
            theme_id="theme:ai-data-center-power-infrastructure",
            theme_config=THEME_CONFIG,
            fetcher=fetcher,
            now=AFTER_FIXTURE_SESSIONS,
        )
        self.assertTrue(result["ready"])
        self.assertEqual(result["reason"], "CURRENT_MARKET_SESSION")

    def test_exchange_holiday_does_not_persist_previous_session_as_today(self):
        as_of = date(2026, 8, 11)
        previous_session = date(2026, 8, 10)

        def fetcher(symbol: str, range_: str, interval: str) -> dict:
            return chart(previous_session)

        result = market_session_guard(
            as_of=as_of,
            theme_id="theme:ai-data-center-power-infrastructure",
            theme_config=THEME_CONFIG,
            fetcher=fetcher,
            now=AFTER_FIXTURE_SESSIONS,
        )
        self.assertFalse(result["ready"])
        self.assertEqual(result["reason"], "MARKET_SESSION_NOT_CURRENT")
        self.assertEqual(result["benchmark_as_of"], previous_session.isoformat())

    def test_stale_member_fails_closed_instead_of_mixing_dates(self):
        as_of = date(2026, 8, 10)

        def fetcher(symbol: str, range_: str, interval: str) -> dict:
            if symbol == "6508.T":
                return chart(date(2026, 8, 9))
            return chart(as_of)

        result = market_session_guard(
            as_of=as_of,
            theme_id="theme:ai-data-center-power-infrastructure",
            theme_config=THEME_CONFIG,
            fetcher=fetcher,
            now=AFTER_FIXTURE_SESSIONS,
        )
        self.assertFalse(result["ready"])
        self.assertEqual(result["reason"], "MEMBER_MARKET_DATA_STALE")
        self.assertEqual(result["stale_members"], ["6508"])

    def test_unavailable_one_member_can_remain_explicit_partial_input(self):
        as_of = date(2026, 8, 10)

        def fetcher(symbol: str, range_: str, interval: str) -> dict:
            if symbol == "6508.T":
                raise RuntimeError("unavailable")
            return chart(as_of)

        result = market_session_guard(
            as_of=as_of,
            theme_id="theme:ai-data-center-power-infrastructure",
            theme_config=THEME_CONFIG,
            fetcher=fetcher,
            now=AFTER_FIXTURE_SESSIONS,
        )
        self.assertTrue(result["ready"])
        self.assertEqual(result["unavailable_members"], ["6508"])


class MoneyFlowSessionCloseGateTests(unittest.TestCase):
    """#1237: never record a day's snapshot before that day's session is final."""

    AS_OF = date(2026, 12, 2)

    def _guard(self, now: datetime, as_of: date | None = None) -> tuple[dict, list[str]]:
        calls: list[str] = []
        as_of = as_of or self.AS_OF

        def fetcher(symbol: str, range_: str, interval: str) -> dict:
            calls.append(symbol)
            # Yahoo already returns a bar dated "today" during the session.
            return chart(as_of)

        result = market_session_guard(
            as_of=as_of,
            theme_id=THEME_ID,
            theme_config=THEME_CONFIG,
            fetcher=fetcher,
            now=now,
        )
        return result, calls

    def test_finalized_time_keeps_margin_after_1530_close(self):
        self.assertGreater(SESSION_FINALIZED_AT_JST, datetime(2026, 1, 1, 15, 30).time())
        # The 17:30 JST cron must remain after the finalized time.
        self.assertLess(SESSION_FINALIZED_AT_JST, datetime(2026, 1, 1, 17, 30).time())

    def test_intraday_push_run_is_skipped_without_fetching(self):
        # The 2026-12-02 14:54 JST push run that recorded intraday values.
        result, calls = self._guard(datetime(2026, 12, 2, 14, 54, tzinfo=JST))
        self.assertFalse(result["ready"])
        self.assertEqual(result["reason"], "MARKET_SESSION_NOT_CLOSED")
        self.assertEqual(result["requested_as_of"], "2026-12-02")
        self.assertEqual(calls, [])

    def test_utc_now_is_converted_to_jst(self):
        # 05:54 UTC == 14:54 JST on the same day.
        result, _ = self._guard(datetime(2026, 12, 2, 5, 54, tzinfo=timezone.utc))
        self.assertEqual(result["reason"], "MARKET_SESSION_NOT_CLOSED")
        self.assertEqual(result["now_jst"], "2026-12-02T14:54+09:00")

    def test_just_before_and_at_finalized_time(self):
        before, _ = self._guard(datetime(2026, 12, 2, 15, 59, tzinfo=JST))
        self.assertEqual(before["reason"], "MARKET_SESSION_NOT_CLOSED")
        at, _ = self._guard(datetime(2026, 12, 2, 16, 0, tzinfo=JST))
        self.assertTrue(at["ready"])
        self.assertEqual(at["reason"], "CURRENT_MARKET_SESSION")

    def test_scheduled_1730_run_is_unchanged(self):
        result, calls = self._guard(datetime(2026, 12, 2, 17, 30, tzinfo=JST))
        self.assertTrue(result["ready"])
        self.assertEqual(result["reason"], "CURRENT_MARKET_SESSION")
        self.assertTrue(calls)

    def test_schedule_run_delayed_past_jst_midnight_keeps_previous_session(self):
        # Cron 08:30 UTC delayed to 15:10 UTC: as_of is the UTC date (12-02),
        # now is 00:10 JST on 12-03. 12-02 is a completed session.
        result, _ = self._guard(datetime(2026, 12, 2, 15, 10, tzinfo=timezone.utc))
        self.assertTrue(result["ready"])
        self.assertEqual(result["reason"], "CURRENT_MARKET_SESSION")

    def test_run_resolving_to_next_day_before_its_session_closes_is_skipped(self):
        # Delayed past UTC midnight: as_of resolves to 12-03 at 09:10 JST, while
        # the 12-03 session is still open. It must not record 12-03 yet.
        result, calls = self._guard(
            datetime(2026, 12, 3, 0, 10, tzinfo=timezone.utc), as_of=date(2026, 12, 3)
        )
        self.assertEqual(result["reason"], "MARKET_SESSION_NOT_CLOSED")
        self.assertEqual(calls, [])

    def test_past_date_is_unchanged_even_during_today_session(self):
        result, _ = self._guard(
            datetime(2026, 12, 2, 10, 0, tzinfo=JST), as_of=date(2026, 12, 1)
        )
        self.assertTrue(result["ready"])
        self.assertEqual(result["reason"], "CURRENT_MARKET_SESSION")

    def test_future_date_is_not_closed(self):
        result, _ = self._guard(
            datetime(2026, 12, 2, 18, 0, tzinfo=JST), as_of=date(2026, 12, 3)
        )
        self.assertEqual(result["reason"], "MARKET_SESSION_NOT_CLOSED")

    def test_naive_now_is_rejected(self):
        with self.assertRaises(ValueError):
            self._guard(datetime(2026, 12, 2, 14, 54))

    def test_holiday_rule_still_applies_after_close(self):
        def fetcher(symbol: str, range_: str, interval: str) -> dict:
            return chart(date(2026, 12, 1))

        result = market_session_guard(
            as_of=self.AS_OF,
            theme_id=THEME_ID,
            theme_config=THEME_CONFIG,
            fetcher=fetcher,
            now=datetime(2026, 12, 2, 17, 30, tzinfo=JST),
        )
        self.assertEqual(result["reason"], "MARKET_SESSION_NOT_CURRENT")

    def test_run_scheduled_skip_writes_no_history(self):
        def fetcher(symbol: str, range_: str, interval: str) -> dict:
            raise AssertionError("no market data may be fetched before the close")

        with tempfile.TemporaryDirectory() as tmp:
            history = Path(tmp) / "history.jsonl"
            history.write_text("", encoding="utf-8")
            output = run_scheduled(
                as_of=self.AS_OF,
                history_path=history,
                theme_config_path=REPO_ROOT / "data/config/money-flow-themes-v1.json",
                sector_config_path=REPO_ROOT / "data/config/money-flow-sector-v1.json",
                detector_config_path=REPO_ROOT / "data/config/money-flow-detector-v1.json",
                theme_id=THEME_ID,
                fetcher=fetcher,
                now=datetime(2026, 12, 2, 14, 54, tzinfo=JST),
            )
            self.assertEqual(history.read_text(encoding="utf-8"), "")
        # The workflow reads exactly payload['status'] and payload['guard']['reason'];
        # SKIPPED is the existing non-failing, non-persisting status.
        self.assertEqual(output["status"], "SKIPPED")
        self.assertEqual(output["guard"]["reason"], "MARKET_SESSION_NOT_CLOSED")
        self.assertIsNone(output["result"])


if __name__ == "__main__":
    unittest.main()
