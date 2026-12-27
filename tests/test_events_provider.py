from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from scripts.morning_dataset.providers.events import EventsProvider


class EventsProviderTest(unittest.TestCase):
    def write(self, root: Path, payload: dict) -> Path:
        path = root / "calendar.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def complete_payload(self, as_of: str = "2026-08-08") -> dict:
        return {
            "as_of": as_of,
            "source": "official/manual-reviewed aggregation",
            "coverage": {
                "earnings": True,
                "economic": True,
                "policy": True,
                "market_calendar": True,
                "company": True,
            },
            "events": {
                "earnings": [
                    {"title": "Example earnings", "date": "2026-08-08", "security_code": "9999", "source": "https://example.invalid/ir"}
                ],
                "economic": [
                    {"title": "Example economic indicator", "scheduled_at": "2026-08-08T21:30:00+09:00", "source": "official"}
                ],
                "policy": [],
                "market_calendar": [],
                "company": [],
            },
        }

    def test_ok_for_fresh_complete_calendar(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), self.complete_payload())
            result = EventsProvider(path, today=date(2026, 8, 8)).collect()
            self.assertEqual("OK", result.status)
            self.assertEqual("2026-08-08", result.as_of)
            self.assertEqual(1, len(result.data["earnings"]))
            self.assertEqual(1, len(result.data["economic"]))

    def test_stale_calendar_preserves_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), self.complete_payload("2026-08-05"))
            result = EventsProvider(path, today=date(2026, 8, 8)).collect()
            self.assertEqual("STALE", result.status)
            self.assertTrue(result.data["earnings"])

    def test_future_dated_complete_calendar_is_partial_not_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), self.complete_payload("2026-08-09"))
            result = EventsProvider(path, today=date(2026, 8, 8)).collect()
            self.assertEqual("PARTIAL", result.status)
            self.assertEqual("2026-08-09", result.as_of)
            self.assertIn("future", result.reason)
            self.assertIsNotNone(result.data)
            self.assertEqual(1, len(result.data["earnings"]))
            self.assertEqual(1, len(result.data["economic"]))

    def test_future_dated_explicit_empty_calendar_is_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = self.complete_payload("2026-08-09")
            for key in payload["events"]:
                payload["events"][key] = []
            payload["empty_confirmed"] = True
            path = self.write(Path(tmp), payload)
            result = EventsProvider(path, today=date(2026, 8, 8)).collect()
            self.assertEqual("PARTIAL", result.status)
            self.assertEqual("2026-08-09", result.as_of)
            self.assertIn("future", result.reason)
            self.assertIsNotNone(result.data)
            self.assertEqual([], result.data["earnings"])

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = EventsProvider(Path(tmp) / "missing.json", today=date(2026, 8, 8)).collect()
            self.assertEqual("MISSING", result.status)

    def test_partial_when_coverage_not_explicitly_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = self.complete_payload()
            payload["coverage"]["policy"] = False
            path = self.write(Path(tmp), payload)
            result = EventsProvider(path, today=date(2026, 8, 8)).collect()
            self.assertEqual("PARTIAL", result.status)
            self.assertIn("coverage", result.reason)

    def test_partial_when_event_item_is_malformed(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = self.complete_payload()
            payload["events"]["company"] = [{"title": "missing date"}]
            path = self.write(Path(tmp), payload)
            result = EventsProvider(path, today=date(2026, 8, 8)).collect()
            self.assertEqual("PARTIAL", result.status)
            self.assertEqual([], result.data["company"])

    def test_empty_calendar_requires_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = self.complete_payload()
            for key in payload["events"]:
                payload["events"][key] = []
            path = self.write(Path(tmp), payload)
            result = EventsProvider(path, today=date(2026, 8, 8)).collect()
            self.assertEqual("MISSING", result.status)

            payload["empty_confirmed"] = True
            path = self.write(Path(tmp), payload)
            result = EventsProvider(path, today=date(2026, 8, 8)).collect()
            self.assertEqual("OK", result.status)

    # --- #970: strict dates, containers, verified-empty and read errors ---

    def empty_payload(self, as_of: str = "2026-08-08") -> dict:
        payload = self.complete_payload(as_of)
        for key in payload["events"]:
            payload["events"][key] = []
        payload["empty_confirmed"] = True
        return payload

    def collect(self, payload: dict, today: date = date(2026, 8, 8)):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), payload)
            return EventsProvider(path, today=today).collect()

    def collect_text(self, text: str | bytes):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.json"
            if isinstance(text, bytes):
                path.write_bytes(text)
            else:
                path.write_text(text, encoding="utf-8")
            return EventsProvider(path, today=date(2026, 8, 8)).collect()

    def test_as_of_with_arbitrary_suffix_is_not_truncated(self):
        for bad in ("2026-08-08garbage", "2026-08-08X10:00", "2026-08-08T25:00:00", " 2026-08-08"):
            with self.subTest(as_of=bad):
                result = self.collect(self.complete_payload(bad))
                self.assertNotEqual("OK", result.status)
                self.assertEqual("PARTIAL", result.status)
                self.assertIsNone(result.as_of)
                self.assertIn("explicit calendar as_of is invalid", result.reason)
                # Valid rows are preserved, only the date is unusable.
                self.assertEqual(1, len(result.data["earnings"]))

    def test_impossible_or_wrong_typed_as_of_is_invalid(self):
        for bad in ("2026-02-30", "2026-13-01", "20260808", "", 20260808, True, ["2026-08-08"]):
            with self.subTest(as_of=bad):
                result = self.collect(self.complete_payload(bad))
                self.assertEqual("PARTIAL", result.status)
                self.assertIsNone(result.as_of)

    def test_iso_timestamp_as_of_is_accepted(self):
        for good in ("2026-08-08T06:00:00+09:00", "2026-08-08 06:00:00", "2026-08-08T06:00:00Z"):
            with self.subTest(as_of=good):
                result = self.collect(self.complete_payload(good))
                self.assertEqual("OK", result.status)
                self.assertEqual("2026-08-08", result.as_of)

    def test_invalid_explicit_as_of_is_not_rescued_by_generated_at(self):
        payload = self.complete_payload("not-a-date")
        payload["generated_at"] = "2026-08-08T06:00:00+09:00"
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertIsNone(result.as_of)
        self.assertIn("explicit calendar as_of is invalid", result.reason)

    def test_empty_string_explicit_as_of_is_not_rescued_by_generated_at(self):
        payload = self.complete_payload("")
        payload["generated_at"] = "2026-08-08T06:00:00+09:00"
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertIsNone(result.as_of)

    def test_generated_at_is_used_only_when_as_of_is_absent(self):
        payload = self.complete_payload()
        del payload["as_of"]
        payload["generated_at"] = "2026-08-08T06:00:00+09:00"
        result = self.collect(payload)
        self.assertEqual("OK", result.status)
        self.assertEqual("2026-08-08", result.as_of)

        payload["generated_at"] = "2026-08-08nonsense"
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertIsNone(result.as_of)

    def test_event_with_invalid_date_is_excluded_and_not_ok(self):
        payload = self.complete_payload()
        payload["events"]["company"] = [
            {"title": "suffix date", "date": "2026-08-08 sometime"},
            {"title": "impossible date", "date": "2026-02-30"},
            {"title": "bad timestamp", "scheduled_at": "2026-08-08T99:00"},
            {"title": "non-string date", "date": 20260808},
            {"title": "valid date with bad timestamp", "date": "2026-08-08", "scheduled_at": "tomorrow"},
            {"title": "valid company event", "date": "2026-08-08"},
        ]
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertIn("ignored 5 malformed event item(s)", result.reason)
        self.assertEqual(["valid company event"], [e["title"] for e in result.data["company"]])
        # Other valid categories are retained.
        self.assertEqual(1, len(result.data["earnings"]))
        self.assertEqual(1, len(result.data["economic"]))

    def test_wrong_events_container_does_not_fall_back_to_top_level(self):
        for container in ([], "events", 1, None):
            with self.subTest(container=container):
                payload = self.empty_payload()
                payload["events"] = container
                # Top-level categories must not be read when "events" is present.
                for key in ("earnings", "economic", "policy", "market_calendar", "company"):
                    payload[key] = []
                result = self.collect(payload)
                self.assertEqual("MISSING", result.status)
                self.assertIn("'events' must be a JSON object", result.reason)

    def test_legacy_flat_calendar_without_events_key_still_reads(self):
        payload = self.complete_payload()
        events = payload.pop("events")
        payload.update(events)
        result = self.collect(payload)
        self.assertEqual("OK", result.status)
        self.assertEqual(1, len(result.data["earnings"]))

    def test_empty_confirmed_with_missing_category_is_not_verified_empty(self):
        payload = self.empty_payload()
        del payload["events"]["policy"]
        result = self.collect(payload)
        self.assertEqual("MISSING", result.status)
        self.assertIn("missing categories: policy", result.reason)

    def test_empty_confirmed_with_malformed_category_is_not_verified_empty(self):
        payload = self.empty_payload()
        payload["events"]["policy"] = {"not": "a list"}
        result = self.collect(payload)
        self.assertEqual("MISSING", result.status)
        self.assertIn("malformed", result.reason)

    def test_empty_confirmed_with_only_malformed_items_is_not_verified_empty(self):
        payload = self.empty_payload()
        payload["events"]["company"] = [{"title": "no date"}, "prose"]
        result = self.collect(payload)
        self.assertEqual("MISSING", result.status)
        self.assertIn("ignored 2 malformed event item(s)", result.reason)

    def test_empty_confirmed_without_complete_coverage_is_not_verified_empty(self):
        for coverage in ({"earnings": True}, None, "complete", {key: "true" for key in ("earnings", "economic", "policy", "market_calendar", "company")}):
            with self.subTest(coverage=coverage):
                payload = self.empty_payload()
                payload["coverage"] = coverage
                result = self.collect(payload)
                self.assertEqual("MISSING", result.status)
                self.assertIn("coverage", result.reason)

    def test_empty_confirmed_must_be_boolean_true(self):
        for flag in ("true", 1, False, None):
            with self.subTest(flag=flag):
                payload = self.empty_payload()
                payload["empty_confirmed"] = flag
                result = self.collect(payload)
                self.assertEqual("MISSING", result.status)
                self.assertIn("empty_confirmed", result.reason)

    def test_empty_confirmed_with_invalid_date_is_not_verified_empty(self):
        for bad in ("2026-08-08garbage", "2026-02-30", None):
            with self.subTest(as_of=bad):
                payload = self.empty_payload()
                payload["as_of"] = bad
                result = self.collect(payload)
                self.assertEqual("MISSING", result.status)
                self.assertIsNone(result.as_of)
                self.assertIn("as_of", result.reason)

    def test_valid_verified_empty_day_is_ok_and_stale_stays_stale(self):
        result = self.collect(self.empty_payload())
        self.assertEqual("OK", result.status)
        self.assertEqual("2026-08-08", result.as_of)
        self.assertTrue(all(result.data[key] == [] for key in ("earnings", "economic", "policy", "market_calendar", "company")))

        stale = self.collect(self.empty_payload("2026-08-05"))
        self.assertEqual("STALE", stale.status)

    def test_invalid_utf8_is_missing_not_exception(self):
        result = self.collect_text(b'{"as_of": "2026-08-08", "source": "\xff\xfe"}')
        self.assertEqual("MISSING", result.status)
        self.assertIn("failed to read", result.reason)

    def test_malformed_json_is_missing(self):
        result = self.collect_text('{"as_of": "2026-08-08", "events": {')
        self.assertEqual("MISSING", result.status)
        self.assertIn("failed to read", result.reason)

    def test_non_object_json_is_missing(self):
        result = self.collect_text('["2026-08-08"]')
        self.assertEqual("MISSING", result.status)
        self.assertIn("must be a JSON object", result.reason)

    def test_non_standard_constants_and_oversized_integers_are_missing(self):
        for literal in ("NaN", "Infinity", "-Infinity", "9" * 70, "9" * 5000):
            with self.subTest(literal=literal[:12]):
                payload = json.dumps(self.complete_payload())
                text = payload[:-1] + f', "importance": {literal}}}'
                result = self.collect_text(text)
                self.assertEqual("MISSING", result.status)
                self.assertIn("failed to read", result.reason)

    def test_ordinary_integer_fields_are_preserved(self):
        payload = self.complete_payload()
        payload["events"]["earnings"][0]["importance"] = 3
        result = self.collect(payload)
        self.assertEqual("OK", result.status)
        self.assertEqual(3, result.data["earnings"][0]["importance"])


    # --- #974 review 6097792047: explicit null as_of, exponent overflow, strict JSON ---

    def test_explicit_null_as_of_is_not_rescued_by_generated_at(self):
        payload = self.complete_payload()
        payload["as_of"] = None
        payload["generated_at"] = "2026-08-08T06:00:00+09:00"
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertIsNone(result.as_of)
        self.assertIn("explicit calendar as_of is invalid", result.reason)

    def test_missing_as_of_key_with_valid_generated_at_is_ok(self):
        payload = self.complete_payload()
        del payload["as_of"]
        payload["generated_at"] = "2026-08-08"
        result = self.collect(payload)
        self.assertEqual("OK", result.status)
        self.assertEqual("2026-08-08", result.as_of)

    def test_missing_as_of_and_explicit_null_generated_at_is_not_dated(self):
        payload = self.complete_payload()
        del payload["as_of"]
        payload["generated_at"] = None
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertIsNone(result.as_of)
        self.assertIn("generated_at is invalid", result.reason)

    def test_number_literals_that_overflow_to_infinity_are_missing(self):
        base = json.dumps(self.complete_payload(), ensure_ascii=False)
        cases = {
            "event field": base.replace('"security_code": "9999"', '"security_code": "9999", "importance": 1e400'),
            "negative event field": base.replace('"security_code": "9999"', '"security_code": "9999", "importance": -1e400'),
            "coverage": base.replace('"policy": true', '"policy": true, "weight": 1E+999'),
            "top-level": base[:-1] + ', "score": 9.9e9999}',
        }
        for label, text in cases.items():
            with self.subTest(case=label):
                self.assertNotEqual(base, text)
                result = self.collect_text(text)
                self.assertEqual("MISSING", result.status)
                self.assertIn("failed to read", result.reason)
                self.assertIsNone(result.data)

    def test_ordinary_float_fields_are_preserved(self):
        payload = self.complete_payload()
        payload["events"]["earnings"][0]["importance"] = 0.75
        payload["events"]["earnings"][0]["tiny"] = 1e-300
        result = self.collect(payload)
        self.assertEqual("OK", result.status)
        self.assertEqual(0.75, result.data["earnings"][0]["importance"])

    def test_provider_output_serializes_as_strict_json_in_dataset(self):
        from scripts.morning_dataset.generator import build_dataset_from_providers

        payload = self.complete_payload()
        payload["events"]["earnings"][0]["importance"] = 2.5
        payload["events"]["economic"][0]["nested"] = {"values": [1, 2.0, {"deep": -3.25}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), payload)
            provider = EventsProvider(path, today=date(2026, 8, 8))
            result = provider.collect()
            self.assertEqual("OK", result.status)
            json.dumps(result.data, ensure_ascii=False, allow_nan=False)
            dataset = build_dataset_from_providers([provider], as_of=date(2026, 8, 8))
        json.dumps(dataset, ensure_ascii=False, allow_nan=False)
        row = next(item for item in dataset["source_status"] if item["name"] == "events")
        self.assertEqual("OK", row["status"])
        self.assertEqual(2.5, dataset["events"]["earnings"][0]["importance"])

    def test_rejected_overflow_calendar_still_builds_a_strict_dataset(self):
        from scripts.morning_dataset.generator import build_dataset_from_providers

        text = json.dumps(self.complete_payload())[:-1] + ', "score": 1e400}'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.json"
            path.write_text(text, encoding="utf-8")
            dataset = build_dataset_from_providers(
                [EventsProvider(path, today=date(2026, 8, 8))], as_of=date(2026, 8, 8)
            )
        json.dumps(dataset, ensure_ascii=False, allow_nan=False)
        row = next(item for item in dataset["source_status"] if item["name"] == "events")
        self.assertEqual("MISSING", row["status"])


class EventsProviderPeriodEndTest(unittest.TestCase):
    """#1644: the collector's period_end facts reach the Morning Dataset events."""

    def payload(self, *, as_of: str = "2026-08-08", coverage: bool = True, **extra) -> dict:
        payload = EventsProviderTest().complete_payload(as_of)
        if not coverage:
            payload["coverage"]["company"] = False
        payload.update(extra)
        return payload

    def collect(self, payload: dict, today: date = date(2026, 8, 8)):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return EventsProvider(path, today=today).collect()

    SOON = [{"category": "economic", "kind": "PERIOD_ENDING_SOON", "period_end": "2026-08-20", "days_left": 12}]
    ENDED = [{"category": "policy", "kind": "PERIOD_ENDED", "period_end": "2026-08-01"}]
    BY_CATEGORY = {"earnings": None, "economic": "2026-08-20", "policy": "2026-08-01", "market_calendar": None, "company": None}

    def test_passes_period_end_keys_through_unchanged(self):
        result = self.collect(self.payload(period_end_by_category=self.BY_CATEGORY, period_end_warnings=[]))
        self.assertEqual("OK", result.status)
        self.assertIsNone(result.reason)  # no warnings -> no sentence
        self.assertEqual(self.BY_CATEGORY, result.data["period_end_by_category"])
        self.assertEqual([], result.data["period_end_warnings"])

    def test_soon_warning_adds_one_japanese_sentence_and_keeps_ok(self):
        result = self.collect(self.payload(period_end_by_category=self.BY_CATEGORY, period_end_warnings=self.SOON))
        self.assertEqual("OK", result.status)
        self.assertEqual("公式日程の収録期間の終わりが近い: economic 2026-08-20（残り 12 日）", result.reason)
        self.assertEqual(self.SOON, result.data["period_end_warnings"])

    def test_ended_and_soon_warnings_on_partial_keep_status_and_existing_reason(self):
        result = self.collect(self.payload(coverage=False, period_end_warnings=self.ENDED + self.SOON))
        self.assertEqual("PARTIAL", result.status)
        self.assertEqual(
            "coverage is not explicitly complete（未確認の区分: company）; "
            "公式日程の収録期間が終わっている（この日より後の予定はファイルに無い）: policy 2026-08-01; "
            "公式日程の収録期間の終わりが近い: economic 2026-08-20（残り 12 日）",
            result.reason,
        )

    def test_stale_status_is_not_changed_by_warnings(self):
        result = self.collect(self.payload(as_of="2026-08-05", period_end_warnings=self.SOON))
        self.assertEqual("STALE", result.status)
        self.assertTrue(result.reason.startswith("event calendar is 3 days old"))
        self.assertTrue(result.reason.endswith("（残り 12 日）"))
        self.assertEqual("age_exceeds_limit", result.reason_code)

    def test_malformed_warnings_are_passed_through_without_a_sentence(self):
        for warnings in ("soon", [1, "x", {"kind": "PERIOD_ENDING_SOON"}, {"category": "economic", "kind": "PERIOD_ENDING_SOON", "period_end": "2026-08-20", "days_left": True}]):
            with self.subTest(warnings=warnings):
                result = self.collect(self.payload(period_end_warnings=warnings))
                self.assertEqual("OK", result.status)
                self.assertIsNone(result.reason)
                self.assertEqual(warnings, result.data["period_end_warnings"])

    def test_calendars_without_period_end_keys_are_unchanged(self):
        """Regression guard: pre-#1644 calendars keep status, reason and data keys."""
        cases = [
            (self.payload(), "OK", None),
            (self.payload(coverage=False), "PARTIAL", "coverage is not explicitly complete（未確認の区分: company）"),
            (self.payload(as_of="2026-08-05"), "STALE", "event calendar is 3 days old (freshness limit 1)"),
        ]
        for payload, status, reason in cases:
            with self.subTest(status=status):
                result = self.collect(payload)
                self.assertEqual(status, result.status)
                self.assertEqual(reason, result.reason)
                self.assertEqual(
                    {"earnings", "economic", "policy", "market_calendar", "company", "coverage", "source"},
                    set(result.data),
                )
                self.assertEqual(payload["coverage"], result.data["coverage"])

    def test_dataset_row_keeps_ok_and_carries_the_sentence(self):
        from scripts.morning_dataset.generator import build_dataset_from_providers

        payload = self.payload(period_end_by_category=self.BY_CATEGORY, period_end_warnings=self.SOON)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            dataset = build_dataset_from_providers(
                [EventsProvider(path, today=date(2026, 8, 8))], as_of=date(2026, 8, 8)
            )
        json.dumps(dataset, ensure_ascii=False, allow_nan=False)
        row = next(item for item in dataset["source_status"] if item["name"] == "events")
        self.assertEqual("OK", row["status"])
        self.assertIn("残り 12 日", row["reason"])
        self.assertEqual(self.BY_CATEGORY, dataset["events"]["period_end_by_category"])



class EventsProviderCoverageReasonTest(unittest.TestCase):
    """#1812: the reason names the categories whose coverage is not confirmed."""

    def collect(self, payload: dict):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return EventsProvider(path, today=date(2026, 8, 8)).collect()

    def test_single_unconfirmed_category_is_named(self):
        payload = EventsProviderTest().complete_payload()
        payload["coverage"]["policy"] = False
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertEqual("coverage is not explicitly complete（未確認の区分: policy）", result.reason)

    def test_multiple_unconfirmed_categories_follow_event_keys_order(self):
        payload = EventsProviderTest().complete_payload()
        # Insertion order differs from EVENT_KEYS; a missing key and a non-True
        # truthy value both count as unconfirmed.
        payload["coverage"] = {"company": False, "economic": "true", "earnings": True, "policy": None}
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertEqual(
            "coverage is not explicitly complete（未確認の区分: economic, policy, market_calendar, company）",
            result.reason,
        )
        self.assertEqual(payload["coverage"], result.data["coverage"])

    def test_non_dict_coverage_keeps_the_previous_sentence(self):
        for coverage in (None, "complete", ["earnings"], True):
            with self.subTest(coverage=coverage):
                payload = EventsProviderTest().complete_payload()
                payload["coverage"] = coverage
                result = self.collect(payload)
                self.assertEqual("PARTIAL", result.status)
                self.assertEqual("coverage is not explicitly complete", result.reason)

    def test_missing_coverage_key_keeps_the_previous_sentence(self):
        payload = EventsProviderTest().complete_payload()
        del payload["coverage"]
        result = self.collect(payload)
        self.assertEqual("PARTIAL", result.status)
        self.assertEqual("coverage is not explicitly complete", result.reason)

    def test_missing_empty_day_reason_names_unconfirmed_categories(self):
        payload = EventsProviderTest().complete_payload()
        payload["events"] = {key: [] for key in ("earnings", "economic", "policy", "market_calendar", "company")}
        payload["empty_confirmed"] = True
        payload["coverage"]["earnings"] = False
        payload["coverage"]["company"] = False
        result = self.collect(payload)
        self.assertEqual("MISSING", result.status)
        self.assertEqual(
            "event calendar contains no valid events and is not a verified empty day: "
            "coverage is not explicitly complete（未確認の区分: earnings, company）",
            result.reason,
        )


if __name__ == "__main__":
    unittest.main()
