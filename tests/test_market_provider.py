from __future__ import annotations

from datetime import date, datetime, timezone
import unittest

from scripts.morning_dataset.providers.market import MARKET_SYMBOLS, MarketProvider


# #1233: the dataset date the freshness check uses. chart() bars fall on 2026-08-06 and
# 2026-08-07 (00:00 UTC), which are the latest sessions for every market on 2026-08-07.
TODAY = date(2026, 8, 7)


def chart(close_values: list[float]) -> dict:
    base = int(datetime(2026, 8, 6, tzinfo=timezone.utc).timestamp())
    return {
        "chart": {
            "result": [{
                "timestamp": [base + 86400 * i for i in range(len(close_values))],
                "indicators": {"quote": [{"close": close_values}]},
            }],
            "error": None,
        }
    }


class MarketProviderTest(unittest.TestCase):
    def test_complete_snapshot_is_ok(self) -> None:
        def fetcher(symbol: str) -> dict:
            return chart([100.0, 102.0])

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        self.assertEqual("OK", result.status)
        self.assertEqual(len(MARKET_SYMBOLS), result.data["coverage"]["available"])
        self.assertIn("nikkei_225", result.data["indices"])
        self.assertEqual("1306.T", result.data["indices"]["topix"]["symbol"])
        self.assertEqual("TOPIX", result.data["indices"]["topix"]["proxy_for"])
        self.assertEqual("etf_proxy", result.data["indices"]["topix"]["kind"])
        self.assertIn("usdjpy", result.data["macro"])
        self.assertAlmostEqual(2.0, result.data["indices"]["nikkei_225"]["change_pct"])
        # #1993/#1999: 102.0 is the shared index-style fixture value passed through unscaled,
        # not a realistic yield. The yield-like check is test_us_10y_keeps_the_chart_percent_value.
        self.assertAlmostEqual(102.0, result.data["macro"]["us_10y"]["value"])
        self.assertTrue(result.as_of)
        self.assertTrue(result.source_reference)

    def test_individual_failure_returns_partial_with_preserved_data(self) -> None:
        failed_symbol = MARKET_SYMBOLS["vix"]["symbol"]

        def fetcher(symbol: str) -> dict:
            if symbol == failed_symbol:
                raise TimeoutError("simulated")
            return chart([100.0, 101.0])

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        self.assertEqual("PARTIAL", result.status)
        self.assertEqual(len(MARKET_SYMBOLS) - 1, result.data["coverage"]["available"])
        self.assertEqual(1, len(result.data["coverage"]["missing"]))
        self.assertIn("1 of", result.reason)

    def test_all_failures_are_missing(self) -> None:
        def fetcher(symbol: str) -> dict:
            raise TimeoutError("simulated")

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        self.assertEqual("MISSING", result.status)
        self.assertIsNone(result.data)
        self.assertIn("all public market quote requests failed", result.reason)

    # --- #973: series integrity, finite values, ordering ---

    def collect_with_bad(self, bad_symbol_key: str, bad_payload: dict):
        bad_symbol = MARKET_SYMBOLS[bad_symbol_key]["symbol"]

        def fetcher(symbol: str) -> dict:
            if symbol == bad_symbol:
                return bad_payload
            return chart([100.0, 101.0])

        return MarketProvider(fetcher=fetcher, today=TODAY).collect()

    def assert_symbol_failed(self, result, key: str) -> None:
        self.assertEqual("PARTIAL", result.status)
        self.assertNotIn(key, result.data["indices"])
        self.assertNotIn(key, result.data["macro"])
        self.assertEqual(len(MARKET_SYMBOLS) - 1, result.data["coverage"]["available"])
        self.assertEqual(1, len(result.data["coverage"]["missing"]))
        self.assertTrue(result.data["coverage"]["missing"][0].startswith(f"{key}("))
        # Other valid symbols are retained.
        healthy = "nasdaq" if key == "sp500" else "sp500"
        self.assertAlmostEqual(1.0, result.data["indices"][healthy]["change_pct"])

    def test_length_mismatch_is_symbol_failure(self) -> None:
        payload = chart([100.0, 101.0])
        payload["chart"]["result"][0]["timestamp"].append(
            payload["chart"]["result"][0]["timestamp"][-1] + 86400
        )
        self.assert_symbol_failed(self.collect_with_bad("nikkei_225", payload), "nikkei_225")

        payload = chart([100.0, 101.0, 102.0])
        payload["chart"]["result"][0]["timestamp"].pop()
        self.assert_symbol_failed(self.collect_with_bad("nikkei_225", payload), "nikkei_225")

    def test_non_finite_or_bool_close_is_symbol_failure(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf"), True, "101.0"):
            with self.subTest(close=bad):
                result = self.collect_with_bad("vix", chart([100.0, bad]))
                self.assert_symbol_failed(result, "vix")

    def test_invalid_timestamp_is_symbol_failure(self) -> None:
        for bad in (None, "1786060800", float("nan"), True):
            with self.subTest(timestamp=bad):
                payload = chart([100.0, 101.0])
                payload["chart"]["result"][0]["timestamp"][1] = bad
                self.assert_symbol_failed(self.collect_with_bad("dow", payload), "dow")

    def test_unordered_or_duplicate_timestamps_are_symbol_failure(self) -> None:
        payload = chart([100.0, 101.0, 102.0])
        ts = payload["chart"]["result"][0]["timestamp"]
        ts[1], ts[2] = ts[2], ts[1]
        self.assert_symbol_failed(self.collect_with_bad("sox", payload), "sox")

        payload = chart([100.0, 101.0])
        ts = payload["chart"]["result"][0]["timestamp"]
        ts[1] = ts[0]
        self.assert_symbol_failed(self.collect_with_bad("sox", payload), "sox")

    def test_wrongly_typed_series_are_symbol_failure(self) -> None:
        payload = chart([100.0, 101.0])
        payload["chart"]["result"][0]["timestamp"] = "not a list"
        self.assert_symbol_failed(self.collect_with_bad("wti", payload), "wti")

        payload = chart([100.0, 101.0])
        payload["chart"]["result"][0]["indicators"]["quote"][0]["close"] = {"0": 100.0}
        self.assert_symbol_failed(self.collect_with_bad("wti", payload), "wti")

        payload = {"chart": {"result": ["not an object"], "error": None}}
        self.assert_symbol_failed(self.collect_with_bad("wti", payload), "wti")

    def test_overflowing_change_is_symbol_failure(self) -> None:
        result = self.collect_with_bad("nasdaq", chart([-1.7e308, 1.7e308]))
        self.assert_symbol_failed(result, "nasdaq")

    def test_overflowing_change_pct_is_symbol_failure(self) -> None:
        result = self.collect_with_bad("nasdaq", chart([1e-320, 1e308]))
        self.assert_symbol_failed(result, "nasdaq")

    def test_missing_close_handling_is_preserved(self) -> None:
        # A trailing null close is skipped; the latest real close and its
        # timestamp are used, as before.
        payload = chart([100.0, 102.0, None])

        def fetcher(symbol: str) -> dict:
            return payload

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        self.assertEqual("OK", result.status)
        nikkei = result.data["indices"]["nikkei_225"]
        self.assertEqual(102.0, nikkei["value"])
        self.assertEqual(100.0, nikkei["previous_close"])
        self.assertEqual("2026-08-07T00:00:00+00:00", nikkei["as_of"])

    def test_all_null_closes_is_symbol_failure(self) -> None:
        result = self.collect_with_bad("usdjpy", chart([None, None]))
        self.assert_symbol_failed(result, "usdjpy")

    def test_true_zero_previous_close_does_not_fabricate_change(self) -> None:
        def fetcher(symbol: str) -> dict:
            return chart([0.0, 5.0])

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        self.assertEqual("OK", result.status)
        quote = result.data["indices"]["nikkei_225"]
        self.assertEqual(5.0, quote["value"])
        self.assertEqual(0.0, quote["previous_close"])
        self.assertIsNone(quote["change"])
        self.assertIsNone(quote["change_pct"])

    def test_true_zero_change_is_reported_as_zero(self) -> None:
        def fetcher(symbol: str) -> dict:
            return chart([100.0, 100.0])

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        quote = result.data["indices"]["nikkei_225"]
        self.assertEqual(0.0, quote["change"])
        self.assertEqual(0.0, quote["change_pct"])

    def test_yield_value_and_proxy_labels_are_preserved_with_validation(self) -> None:
        def fetcher(symbol: str) -> dict:
            return chart([4.0, 4.1])

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        us_10y = result.data["macro"]["us_10y"]
        self.assertAlmostEqual(4.1, us_10y["value"])
        self.assertAlmostEqual(4.0, us_10y["previous_close"])
        self.assertAlmostEqual(0.1, us_10y["change"])
        self.assertNotIn("scale", us_10y)
        self.assertEqual("TSE Growth Market 250", result.data["indices"]["growth_250_proxy"]["proxy_for"])

    # --- #1280: latest bar with a null close, filled only from the same session's meta ---

    @staticmethod
    def jp_chart(close_values: list, meta: dict | None = None, first_session: date = date(2026, 8, 5)) -> dict:
        """Tokyo daily bars stamped at 00:00 JST (15:00 UTC the day before), as Yahoo returns them."""
        start = int(datetime(first_session.year, first_session.month, first_session.day, tzinfo=timezone.utc).timestamp()) - 9 * 3600
        result: dict = {
            "timestamp": [start + 86400 * i for i in range(len(close_values))],
            "indicators": {"quote": [{"close": close_values}]},
        }
        if meta is not None:
            result["meta"] = meta
        return {"chart": {"result": [result], "error": None}}

    @staticmethod
    def jp_close_time(session: date) -> int:
        """regularMarketTime of the Tokyo close (15:30 JST) on ``session``."""
        return int(datetime(session.year, session.month, session.day, 6, 30, tzinfo=timezone.utc).timestamp())

    def collect_nikkei(self, payload: dict):
        def fetcher(symbol: str) -> dict:
            return payload if symbol == "^N225" else chart([100.0, 101.0])

        return MarketProvider(fetcher=fetcher, today=TODAY).collect()

    def test_null_latest_close_is_filled_from_same_session_meta(self) -> None:
        # TODAY's expected Tokyo session is 2026-08-06; its bar exists but its close is null.
        payload = self.jp_chart(
            [100.0, None],
            meta={"regularMarketPrice": 104.0, "regularMarketTime": self.jp_close_time(date(2026, 8, 6))},
        )
        result = self.collect_nikkei(payload)
        self.assertEqual("OK", result.status)
        nikkei = result.data["indices"]["nikkei_225"]
        self.assertEqual(104.0, nikkei["value"])
        self.assertEqual("meta.regularMarketPrice", nikkei["value_source"])
        self.assertEqual("2026-08-05T15:00:00+00:00", nikkei["as_of"])  # the null bar's own timestamp
        self.assertEqual(
            {"session_date": "2026-08-06", "close_missing": True, "meta_session_date": "2026-08-06"},
            nikkei["latest_bar"],
        )

    def test_meta_from_another_session_is_not_used(self) -> None:
        payload = self.jp_chart(
            [100.0, None],
            meta={"regularMarketPrice": 104.0, "regularMarketTime": self.jp_close_time(date(2026, 8, 5))},
        )
        result = self.collect_nikkei(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertIn("nikkei_225 (2026-08-05 < expected 2026-08-06)", result.reason)
        nikkei = result.data["indices"]["nikkei_225"]
        self.assertEqual(100.0, nikkei["value"])
        self.assertEqual("chart.close", nikkei["value_source"])
        self.assertEqual(
            {"session_date": "2026-08-06", "close_missing": True, "meta_session_date": "2026-08-05"},
            nikkei["latest_bar"],
        )

    def test_missing_or_invalid_meta_is_not_used(self) -> None:
        same_session = self.jp_close_time(date(2026, 8, 6))
        cases = {
            "no meta": None,
            "meta not an object": "104.0",
            "no price": {"regularMarketTime": same_session},
            "price not a number": {"regularMarketPrice": "104.0", "regularMarketTime": same_session},
            "price NaN": {"regularMarketPrice": float("nan"), "regularMarketTime": same_session},
            "price inf": {"regularMarketPrice": float("inf"), "regularMarketTime": same_session},
            "price bool": {"regularMarketPrice": True, "regularMarketTime": same_session},
            "no time": {"regularMarketPrice": 104.0},
            "time not a number": {"regularMarketPrice": 104.0, "regularMarketTime": str(same_session)},
            "time NaN": {"regularMarketPrice": 104.0, "regularMarketTime": float("nan")},
            "time out of range": {"regularMarketPrice": 104.0, "regularMarketTime": 1e300},
        }
        for label, meta in cases.items():
            with self.subTest(label):
                payload = self.jp_chart([100.0, None])
                if meta is not None:
                    payload["chart"]["result"][0]["meta"] = meta
                result = self.collect_nikkei(payload)
                self.assertEqual("PARTIAL", result.status)
                nikkei = result.data["indices"]["nikkei_225"]
                self.assertEqual(100.0, nikkei["value"])
                self.assertEqual("chart.close", nikkei["value_source"])
                self.assertTrue(nikkei["latest_bar"]["close_missing"])

    def test_present_latest_close_is_unchanged_and_ignores_meta(self) -> None:
        payload = self.jp_chart(
            [100.0, 102.0],
            meta={"regularMarketPrice": 999.0, "regularMarketTime": self.jp_close_time(date(2026, 8, 6))},
        )
        result = self.collect_nikkei(payload)
        self.assertEqual("OK", result.status)
        nikkei = result.data["indices"]["nikkei_225"]
        self.assertEqual(102.0, nikkei["value"])
        self.assertEqual(100.0, nikkei["previous_close"])
        self.assertAlmostEqual(2.0, nikkei["change_pct"])
        self.assertEqual("chart.close", nikkei["value_source"])
        self.assertEqual(
            {"session_date": "2026-08-06", "close_missing": False, "meta_session_date": "2026-08-06"},
            nikkei["latest_bar"],
        )
        # Every other series (TOPIX proxy, US indices) keeps the plain chart close.
        self.assertEqual(101.0, result.data["indices"]["topix"]["value"])
        self.assertEqual("chart.close", result.data["indices"]["topix"]["value_source"])
        self.assertAlmostEqual(1.0, result.data["indices"]["sp500"]["change_pct"])
        self.assertFalse(result.data["indices"]["sp500"]["latest_bar"]["close_missing"])

    def test_filled_value_uses_previous_non_null_close_for_change(self) -> None:
        payload = self.jp_chart(
            [100.0, 200.0, None],
            meta={"regularMarketPrice": 210.0, "regularMarketTime": self.jp_close_time(date(2026, 8, 6))},
            first_session=date(2026, 8, 4),
        )
        nikkei = self.collect_nikkei(payload).data["indices"]["nikkei_225"]
        self.assertEqual(210.0, nikkei["value"])
        self.assertEqual(200.0, nikkei["previous_close"])
        self.assertAlmostEqual(10.0, nikkei["change"])
        self.assertAlmostEqual(5.0, nikkei["change_pct"])

    def test_meta_does_not_create_a_missing_bar(self) -> None:
        # The chart has no bar for 2026-08-06 at all; meta for that session is recorded only.
        payload = self.jp_chart(
            [99.0, 100.0],
            meta={"regularMarketPrice": 104.0, "regularMarketTime": self.jp_close_time(date(2026, 8, 6))},
            first_session=date(2026, 8, 4),
        )
        result = self.collect_nikkei(payload)
        self.assertEqual("PARTIAL", result.status)
        nikkei = result.data["indices"]["nikkei_225"]
        self.assertEqual(100.0, nikkei["value"])
        self.assertEqual("chart.close", nikkei["value_source"])
        self.assertEqual(
            {"session_date": "2026-08-05", "close_missing": False, "meta_session_date": "2026-08-06"},
            nikkei["latest_bar"],
        )

    def test_us_10y_keeps_the_chart_percent_value(self) -> None:
        # #1993: chart ^TNX closes are already percent yields (about 5.05 in late 2026).
        def fetcher(symbol: str) -> dict:
            return chart([5.0056, 5.054]) if symbol == "^TNX" else chart([100.0, 101.0])

        us_10y = MarketProvider(fetcher=fetcher, today=TODAY).collect().data["macro"]["us_10y"]
        self.assertAlmostEqual(5.054, us_10y["value"], delta=1e-9)
        self.assertAlmostEqual(5.0056, us_10y["previous_close"], delta=1e-9)
        self.assertNotIn("scale", us_10y)

    def test_filled_value_is_checked_like_a_chart_close(self) -> None:
        # ^TNX: US session 2026-08-06 (bar at 00:00 UTC on 08-07 is 08-06 in New York).
        tnx_bar = int(datetime(2026, 8, 6, 4, tzinfo=timezone.utc).timestamp())
        tnx_close_time = int(datetime(2026, 8, 6, 20, tzinfo=timezone.utc).timestamp())
        payload = {"chart": {"result": [{
            "timestamp": [tnx_bar - 86400, tnx_bar],
            "indicators": {"quote": [{"close": [4.0, None]}]},
            "meta": {"regularMarketPrice": 4.2, "regularMarketTime": tnx_close_time},
        }], "error": None}}

        def fetcher(symbol: str) -> dict:
            return payload if symbol == "^TNX" else chart([100.0, 101.0])

        us_10y = MarketProvider(fetcher=fetcher, today=TODAY).collect().data["macro"]["us_10y"]
        self.assertAlmostEqual(4.2, us_10y["value"])
        self.assertAlmostEqual(4.0, us_10y["previous_close"])
        self.assertAlmostEqual(0.2, us_10y["change"])
        self.assertEqual("meta.regularMarketPrice", us_10y["value_source"])

        payload["chart"]["result"][0]["indicators"]["quote"][0]["close"] = [-1.7e308, None]
        payload["chart"]["result"][0]["meta"]["regularMarketPrice"] = 1.7e308
        self.assert_symbol_failed(self.collect_with_bad("us_10y", payload), "us_10y")

    def test_every_symbol_malformed_is_missing(self) -> None:
        def fetcher(symbol: str) -> dict:
            return chart([100.0, float("nan")])

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        self.assertEqual("MISSING", result.status)
        self.assertIsNone(result.data)


class FailureReasonTest(unittest.TestCase):
    """#1933: ``coverage.missing`` keeps a safely trimmed exception message, not only the type."""

    def missing_for(self, exc_or_payload) -> str:
        wti = MARKET_SYMBOLS["wti"]["symbol"]

        def fetcher(symbol: str) -> dict:
            if symbol == wti:
                if isinstance(exc_or_payload, BaseException):
                    raise exc_or_payload
                return exc_or_payload
            return chart([100.0, 101.0])

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        self.assertEqual("PARTIAL", result.status)
        self.assertEqual(len(MARKET_SYMBOLS) - 1, result.data["coverage"]["available"])
        self.assertEqual(len(MARKET_SYMBOLS), result.data["coverage"]["requested"])
        self.assertIn(f"1 of {len(MARKET_SYMBOLS)} market series unavailable", result.reason)
        missing = result.data["coverage"]["missing"]
        self.assertEqual(1, len(missing))
        return missing[0]

    def test_validation_message_is_kept(self) -> None:
        base = int(datetime(2026, 8, 6, tzinfo=timezone.utc).timestamp())
        payload = {"chart": {"result": [{"timestamp": [base, base + 86400],
                                         "indicators": {"quote": [{"close": [None, None]}]}}], "error": None}}
        self.assertEqual("wti(CL=F): ValueError: no close values for CL=F", self.missing_for(payload))

    def test_unordered_timestamp_message_is_kept(self) -> None:
        base = int(datetime(2026, 8, 6, tzinfo=timezone.utc).timestamp())
        payload = {"chart": {"result": [{"timestamp": [base + 86400, base],
                                         "indicators": {"quote": [{"close": [1.0, 2.0]}]}}], "error": None}}
        self.assertEqual(
            "wti(CL=F): ValueError: timestamps for CL=F are not strictly increasing", self.missing_for(payload)
        )

    def test_url_in_message_is_replaced(self) -> None:
        exc = OSError("failed https://query1.finance.yahoo.com/v8/finance/chart/CL%3DF?range=5d&token=abc then HTTP://x.example/y")
        reason = self.missing_for(exc)
        self.assertEqual("wti(CL=F): OSError: failed <url> then <url>", reason)
        self.assertNotIn("http://", reason.lower())
        self.assertNotIn("https://", reason.lower())
        self.assertNotIn("token", reason)

    def test_trailing_punctuation_after_url_is_kept(self) -> None:
        reason = self.missing_for(OSError("see https://example.com/a?b=c, retry (https://x.example/y). done"))
        self.assertEqual("wti(CL=F): OSError: see <url>, retry (<url>). done", reason)

    def test_punctuation_inside_url_does_not_leak_the_rest(self) -> None:
        reason = self.missing_for(OSError("at https://example.com/a?b=1,token=abc'secret) end"))
        self.assertEqual("wti(CL=F): OSError: at <url>) end", reason)
        self.assertNotIn("token", reason)
        self.assertNotIn("secret", reason)

    def test_newlines_and_runs_of_whitespace_collapse(self) -> None:
        reason = self.missing_for(ValueError("line one\n\tline\r\n  two\x00end"))
        self.assertEqual("wti(CL=F): ValueError: line one line two end", reason)
        self.assertNotIn("\n", reason)

    def test_long_message_is_cut_at_120_characters(self) -> None:
        reason = self.missing_for(ValueError("x" * 500))
        prefix = "wti(CL=F): ValueError: "
        self.assertTrue(reason.startswith(prefix))
        message = reason[len(prefix):]
        self.assertEqual("x" * 120 + "…", message)

    def test_message_of_exactly_120_characters_is_not_marked(self) -> None:
        reason = self.missing_for(ValueError("y" * 120))
        self.assertEqual("wti(CL=F): ValueError: " + "y" * 120, reason)

    def test_empty_message_keeps_type_only(self) -> None:
        self.assertEqual("wti(CL=F): TimeoutError", self.missing_for(TimeoutError()))
        self.assertEqual("wti(CL=F): ValueError", self.missing_for(ValueError("  \n ")))

    def test_message_that_is_only_a_url(self) -> None:
        self.assertEqual("wti(CL=F): OSError: <url>", self.missing_for(OSError("https://example.com/a?b=c")))

    def test_unprintable_exception_keeps_type_only(self) -> None:
        class Broken(Exception):
            def __str__(self) -> str:
                raise RuntimeError("cannot render")

        self.assertEqual("wti(CL=F): Broken", self.missing_for(Broken()))

    def test_input_is_cut_before_the_regex_so_long_punctuation_stays_fast(self) -> None:
        # #1941 (#1939 review P3-1): "https://" + a long run of punctuation was quadratic
        # (about 2.5 s for 20000 dots). The input is now cut first, so it stays bounded.
        from scripts.morning_dataset.providers import market
        import time

        self.assertEqual(4096, market.FAILURE_MESSAGE_INPUT_LIMIT)
        started = time.perf_counter()
        reason = self.missing_for(ValueError("https://" + "." * 20000 + "x"))
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 1.0)
        message = reason[len("wti(CL=F): ValueError: "):]
        self.assertTrue(message.startswith("<url>"))
        self.assertLessEqual(len(message), market.FAILURE_MESSAGE_LIMIT + 1)

    def test_text_past_the_input_limit_never_reaches_the_record(self) -> None:
        reason = self.missing_for(ValueError(" " * 4096 + "secret-tail"))
        self.assertEqual("wti(CL=F): ValueError", reason)

    def test_unicode_format_characters_are_removed(self) -> None:
        # #1943 (#1942 review P3-1): category Cf (RLO, zero width space, BOM, ...) is removed,
        # not turned into a space, so it never reaches the record and never splits a URL.
        reason = self.missing_for(ValueError("\ufeffbad\u202e\u200bvalue\u2066 end\u200d"))
        self.assertEqual("wti(CL=F): ValueError: badvalue end", reason)

    def test_message_of_only_format_characters_keeps_type_only(self) -> None:
        self.assertEqual("wti(CL=F): ValueError", self.missing_for(ValueError("\u200b\u202e\ufeff")))

    def test_format_character_inside_a_url_does_not_let_the_query_through(self) -> None:
        reason = self.missing_for(OSError("see https://example.com/a?token=ab\u200bcd now"))
        self.assertEqual("wti(CL=F): OSError: see <url> now", reason)

    def test_format_character_inside_the_scheme_does_not_let_the_query_through(self) -> None:
        # #1943 (#1942 review P3-1): before, "ht\u200btps://" missed the URL pattern and the
        # query came out as "ht tps://example.com/?token=SECRET".
        for scheme in ("ht\u200btps", "h\ufefft\u200dtp", "https\u2060"):
            with self.subTest(scheme=scheme):
                reason = self.missing_for(OSError(f"see {scheme}://example.com/?token=SECRET now"))
                self.assertEqual("wti(CL=F): OSError: see <url> now", reason)
                self.assertNotIn("SECRET", reason)

    def test_format_character_after_the_slashes_does_not_let_the_query_through(self) -> None:
        reason = self.missing_for(OSError("https:/\u200b/example.com/a?token=SECRET"))
        self.assertEqual("wti(CL=F): OSError: <url>", reason)

    def test_scheme_split_by_whitespace_or_control_does_not_let_the_query_through(self) -> None:
        # #1946 (#1945 review P3-1): before, these came out as "ht tps://e.com/?token=SECRET".
        cases = {
            "ht\u3000tps://e.com/?token=SECRET": "ht <url>",
            "ht\x00tps://e.com/?token=SECRET": "<url>",
            "ht tps://e.com/?token=SECRET": "ht <url>",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                reason = self.missing_for(OSError(f"see {text} now"))
                self.assertEqual(f"wti(CL=F): OSError: see {expected} now", reason)
                self.assertNotIn("SECRET", reason)

    def test_any_scheme_is_replaced(self) -> None:
        reason = self.missing_for(OSError("open ftp://u:p@h/x failed"))
        self.assertEqual("wti(CL=F): OSError: open <url> failed", reason)
        self.assertNotIn("u:p", reason)

    def test_query_without_scheme_is_replaced(self) -> None:
        reason = self.missing_for(OSError("see ?token=SECRET now"))
        self.assertEqual("wti(CL=F): OSError: see <query> now", reason)
        reason = self.missing_for(OSError("bad /v8/chart?range=5d&token=SECRET, retry"))
        self.assertEqual("wti(CL=F): OSError: bad /v8/chart<query>, retry", reason)
        self.assertNotIn("SECRET", reason)

    def test_text_without_url_or_query_is_unchanged(self) -> None:
        reason = self.missing_for(ValueError("why? a=b & c (d) e:f, done."))
        self.assertEqual("wti(CL=F): ValueError: why? a=b & c (d) e:f, done.", reason)

    def test_long_punctuation_without_scheme_stays_fast(self) -> None:
        import time

        for text in ("." * 20000, "x" + "?" * 20000 + "=", "a:" * 10000 + "//b", "&" * 20000):
            with self.subTest(head=text[:8]):
                started = time.perf_counter()
                self.missing_for(ValueError(text))
                self.assertLess(time.perf_counter() - started, 1.0)

    def test_redact_urls_stays_fast_on_input_past_the_limit(self) -> None:
        # #1948 (#1947 review P3-2): the test above goes through _failure_message, whose 4096
        # character cut runs first, so it never shows that _redact_urls itself is linear. Here
        # _redact_urls is called directly with 200000 characters (far past the cut). A quadratic
        # pass took about 2.5 s for 20000 characters (#1941), so it would need minutes here; a
        # linear one takes a few milliseconds. The 2 s bound leaves room for a slow CI runner.
        from scripts.morning_dataset.providers import market
        import time

        size = 200_000
        cases = {
            "scheme+dots": ("https://" + "." * size, "<url>" + "." * size),
            "question marks": ("?" * size, "?" * size),
            "a?": ("a?" * (size // 2), "a?" * (size // 2)),
            "&a": ("&a" * (size // 2), "&a" * (size // 2)),
            "x+?+=": ("x" + "?" * size + "=", "x" + "?" * (size - 1) + "<query>"),
        }
        for name, (text, expected) in cases.items():
            with self.subTest(case=name):
                self.assertGreater(len(text), market.FAILURE_MESSAGE_INPUT_LIMIT)
                started = time.perf_counter()
                result = market._redact_urls(text)
                elapsed = time.perf_counter() - started
                self.assertLess(elapsed, 2.0)
                self.assertEqual(expected, result)


class FailureDetailsTest(unittest.TestCase):
    """#1976: ``coverage.failure_details`` keeps the shape of a series that had no close."""

    KEYS = {"key", "symbol", "series_points", "non_null_closes", "latest_bar"}

    def collect_with_wti(self, exc_or_payload):
        wti = MARKET_SYMBOLS["wti"]["symbol"]

        def fetcher(symbol: str) -> dict:
            if symbol == wti:
                if isinstance(exc_or_payload, BaseException):
                    raise exc_or_payload
                return exc_or_payload
            return chart([100.0, 101.0])

        result = MarketProvider(fetcher=fetcher, today=TODAY).collect()
        self.assertEqual("PARTIAL", result.status)
        return result.data["coverage"]

    def test_all_null_closes_record_the_fetched_shape(self) -> None:  # (a)
        coverage = self.collect_with_wti(chart([None, None, None]))
        self.assertEqual(["wti(CL=F): ValueError: no close values for CL=F"], coverage["missing"])
        self.assertEqual(
            [{
                "key": "wti",
                "symbol": "CL=F",
                "series_points": 3,
                "non_null_closes": 0,
                # chart() bars are 00:00 UTC on 08-06..08-08, i.e. the previous New York day.
                "latest_bar": {"session_date": "2026-08-07", "close_missing": True, "meta_session_date": None},
            }],
            coverage["failure_details"],
        )

    def test_meta_session_date_is_recorded_when_meta_cannot_fill(self) -> None:  # (a)
        payload = chart([None, None])
        # A meta from another session does not fill the bar, so the symbol still fails.
        payload["chart"]["result"][0]["meta"] = {
            "regularMarketPrice": 70.0,
            "regularMarketTime": int(datetime(2026, 8, 1, 20, tzinfo=timezone.utc).timestamp()),
        }
        coverage = self.collect_with_wti(payload)
        self.assertEqual(["wti(CL=F): ValueError: no close values for CL=F"], coverage["missing"])
        self.assertEqual(
            {"session_date": "2026-08-06", "close_missing": True, "meta_session_date": "2026-08-01"},
            coverage["failure_details"][0]["latest_bar"],
        )

    def test_empty_series_has_zero_points_and_no_latest_bar(self) -> None:  # (b)
        payload = {"chart": {"result": [{"timestamp": [], "indicators": {"quote": [{"close": []}]}}], "error": None}}
        coverage = self.collect_with_wti(payload)
        self.assertEqual(["wti(CL=F): ValueError: no close values for CL=F"], coverage["missing"])
        self.assertEqual(
            [{"key": "wti", "symbol": "CL=F", "series_points": 0, "non_null_closes": 0, "latest_bar": None}],
            coverage["failure_details"],
        )

    def test_missing_timestamp_key_has_zero_points(self) -> None:  # (b)
        payload = {"chart": {"result": [{"indicators": {"quote": [{}]}}], "error": None}}
        coverage = self.collect_with_wti(payload)
        self.assertEqual(0, coverage["failure_details"][0]["series_points"])
        self.assertIsNone(coverage["failure_details"][0]["latest_bar"])

    def test_complete_snapshot_has_empty_failure_details(self) -> None:  # (c)
        result = MarketProvider(fetcher=lambda symbol: chart([100.0, 102.0]), today=TODAY).collect()
        self.assertEqual("OK", result.status)
        self.assertEqual([], result.data["coverage"]["missing"])
        self.assertEqual([], result.data["coverage"]["failure_details"])

    def test_failures_without_detail_are_not_listed(self) -> None:  # (d)
        base = int(datetime(2026, 8, 6, tzinfo=timezone.utc).timestamp())
        cases = {
            "network": TimeoutError("simulated"),
            "no chart result": {"chart": {"result": [], "error": {"code": "Not Found"}}},
            "length mismatch": {"chart": {"result": [{"timestamp": [base],
                                                      "indicators": {"quote": [{"close": [1.0, 2.0]}]}}]}},
            "non-finite close": chart([100.0, float("nan")]),
        }
        for name, case in cases.items():
            with self.subTest(case=name):
                coverage = self.collect_with_wti(case)
                self.assertEqual(1, len(coverage["missing"]))
                self.assertTrue(coverage["missing"][0].startswith("wti(CL=F): "))
                self.assertEqual([], coverage["failure_details"])

    def test_detail_holds_only_counts_flags_and_dates(self) -> None:  # (e)
        payload = chart([None, None])
        payload["chart"]["result"][0]["meta"] = {
            "regularMarketPrice": 71.234,
            "regularMarketTime": int(datetime(2026, 8, 1, 20, tzinfo=timezone.utc).timestamp()),
        }
        coverage = self.collect_with_wti(payload)
        detail = coverage["failure_details"][0]
        self.assertEqual(self.KEYS, set(detail))
        self.assertEqual({"session_date", "close_missing", "meta_session_date"}, set(detail["latest_bar"]))
        self.assertIsInstance(detail["series_points"], int)
        self.assertIsInstance(detail["non_null_closes"], int)
        self.assertIsInstance(detail["latest_bar"]["close_missing"], bool)
        text = repr(detail)
        self.assertNotIn("://", text)
        self.assertNotIn("yahoo", text.lower())
        self.assertNotIn("71.234", text)

    def test_details_follow_the_order_of_missing(self) -> None:
        failing = {MARKET_SYMBOLS["sox"]["symbol"]: TimeoutError("simulated"),
                   MARKET_SYMBOLS["vix"]["symbol"]: chart([None]),
                   MARKET_SYMBOLS["wti"]["symbol"]: chart([None, None])}

        def fetcher(symbol: str) -> dict:
            case = failing.get(symbol)
            if isinstance(case, BaseException):
                raise case
            return case if case is not None else chart([100.0, 101.0])

        coverage = MarketProvider(fetcher=fetcher, today=TODAY).collect().data["coverage"]
        self.assertEqual(["sox", "vix", "wti"], [m.split("(")[0] for m in coverage["missing"]])
        self.assertEqual(["vix", "wti"], [d["key"] for d in coverage["failure_details"]])
        self.assertEqual([1, 2], [d["series_points"] for d in coverage["failure_details"]])


if __name__ == "__main__":
    unittest.main()
