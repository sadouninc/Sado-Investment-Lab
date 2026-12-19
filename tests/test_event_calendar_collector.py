from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from scripts.event_calendar_collector import (
    EVENT_KEYS,
    PERIOD_END_SOON_DAYS,
    PERIOD_ENDED,
    PERIOD_ENDING_SOON,
    SourceSpec,
    collect,
)


class EventCalendarCollectorTest(unittest.TestCase):
    def source(self, root: str, name: str, payload: dict) -> Path:
        path = Path(root) / name
        payload = {"as_of": "2026-08-08", **payload}
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_collects_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            one = self.source(tmp, "a.json", {"coverage_confirmed": True, "events": [{"title": "BOJ meeting", "date": "2026-08-08", "source_url": "official-a"}]})
            two = self.source(tmp, "b.json", {"coverage_confirmed": True, "events": [{"title": "BOJ meeting", "date": "2026-08-08", "source_url": "official-b"}]})
            result = collect([SourceSpec("policy", one, "a"), SourceSpec("policy", two, "b")], as_of="2026-08-08")
            self.assertEqual(1, len(result["events"]["policy"]))
            self.assertTrue(result["coverage"]["policy"])

    def test_partial_source_availability_never_confirms_missing_categories(self):
        with tempfile.TemporaryDirectory() as tmp:
            earnings = self.source(tmp, "earnings.json", {"coverage_confirmed": True, "events": [{"title": "Example earnings", "scheduled_at": "2026-08-08T15:00:00+09:00"}]})
            missing = Path(tmp) / "missing.json"
            result = collect([SourceSpec("earnings", earnings, "official"), SourceSpec("economic", missing, "official")], as_of="2026-08-08")
            self.assertTrue(result["coverage"]["earnings"])
            self.assertFalse(result["coverage"]["economic"])
            self.assertNotIn("empty_confirmed", result)

    def test_malformed_event_is_ignored_without_false_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.source(tmp, "company.json", {"coverage_confirmed": False, "events": [{"title": "No date"}]})
            result = collect([SourceSpec("company", path, "ir")], as_of="2026-08-08")
            self.assertEqual([], result["events"]["company"])
            self.assertFalse(result["coverage"]["company"])
            self.assertIn("malformed", result["collector_diagnostics"][0]["error"])

    def test_malformed_source_cannot_claim_confirmed_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.source(tmp, "company.json", {
                "coverage_confirmed": True,
                "events": [
                    {"title": "Verified company event", "date": "2026-08-08"},
                    {"title": "No date"},
                ],
            })
            result = collect([SourceSpec("company", path, "ir")], as_of="2026-08-08")
            self.assertFalse(result["coverage"]["company"])
            self.assertEqual(1, len(result["events"]["company"]))
            self.assertIn("malformed", result["collector_diagnostics"][0]["error"])
            self.assertFalse(result["collector_diagnostics"][0]["coverage_confirmed"])

    def test_valid_source_does_not_mask_malformed_peer_category(self):
        with tempfile.TemporaryDirectory() as tmp:
            valid = self.source(tmp, "clean.json", {
                "coverage_confirmed": True,
                "events": [{"title": "BOJ meeting", "date": "2026-08-08"}],
            })
            malformed = self.source(tmp, "bad.json", {
                "coverage_confirmed": True,
                "events": [{"title": "Missing date"}],
            })
            result = collect([
                SourceSpec("policy", valid, "official"),
                SourceSpec("policy", malformed, "reviewed"),
            ], as_of="2026-08-08")
            self.assertEqual(1, len(result["events"]["policy"]))
            self.assertFalse(result["coverage"]["policy"])
            self.assertIn("malformed", result["collector_diagnostics"][1]["error"])

    def test_malformed_confirmed_inputs_never_produce_verified_empty_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            specs = []
            for category in ("earnings", "economic", "policy", "market_calendar", "company"):
                events = [{"title": "Missing date"}] if category == "company" else []
                path = self.source(tmp, f"{category}.json", {
                    "coverage_confirmed": True, "events": events,
                })
                specs.append(SourceSpec(category, path, category))
            result = collect(specs, as_of="2026-08-08")
            self.assertFalse(result["coverage"]["company"])
            self.assertNotIn("empty_confirmed", result)

    def test_old_source_as_of_cannot_confirm_current_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.source(tmp, "economic.json", {
                "as_of": "2026-08-07",
                "coverage_confirmed": True,
                "events": [{"title": "CPI", "date": "2026-08-08"}],
            })
            result = collect([SourceSpec("economic", path, "official")], as_of="2026-08-08")
            self.assertFalse(result["coverage"]["economic"])
            self.assertEqual(1, len(result["events"]["economic"]))
            self.assertIn("as_of", result["collector_diagnostics"][0]["error"])

    def test_missing_source_as_of_never_confirms_empty_calendar(self):
        with tempfile.TemporaryDirectory() as tmp:
            specs = []
            for category in ("earnings", "economic", "policy", "market_calendar", "company"):
                path = self.source(tmp, f"{category}.json", {
                    "coverage_confirmed": True,
                    "events": [],
                })
                if category == "company":
                    data = json.loads(path.read_text(encoding="utf-8"))
                    data.pop("as_of")
                    path.write_text(json.dumps(data), encoding="utf-8")
                specs.append(SourceSpec(category, path, category))
            result = collect(specs, as_of="2026-08-08")
            self.assertFalse(result["coverage"]["company"])
            self.assertNotIn("empty_confirmed", result)

    def test_current_source_does_not_mask_stale_peer_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            fresh = self.source(tmp, "fresh.json", {
                "coverage_confirmed": True,
                "events": [{"title": "BOJ", "date": "2026-08-08"}],
            })
            old = self.source(tmp, "old.json", {
                "as_of": "2026-08-07",
                "coverage_confirmed": True,
                "events": [],
            })
            result = collect([
                SourceSpec("policy", fresh, "official"),
                SourceSpec("policy", old, "stale"),
            ], as_of="2026-08-08")
            self.assertFalse(result["coverage"]["policy"])
            self.assertEqual(1, len(result["events"]["policy"]))

    def test_empty_confirmed_requires_all_categories(self):
        with tempfile.TemporaryDirectory() as tmp:
            specs = []
            for category in ("earnings", "economic", "policy", "market_calendar", "company"):
                path = self.source(tmp, f"{category}.json", {"coverage_confirmed": True, "events": []})
                specs.append(SourceSpec(category, path, category))
            result = collect(specs, as_of="2026-08-08")
            self.assertTrue(result["empty_confirmed"])

    def test_preserves_timezone_and_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.source(tmp, "economic.json", {"coverage_confirmed": True, "events": [{"name": "US CPI", "timestamp": "2026-08-08T21:30:00+09:00", "timezone": "Asia/Tokyo", "source_url": "https://example.invalid/official"}]})
            result = collect([SourceSpec("economic", path, "government")], as_of="2026-08-08")
            event = result["events"]["economic"][0]
            self.assertEqual("Asia/Tokyo", event["timezone"])
            self.assertEqual("government", event["source"])
            self.assertIn("source_url", event)


class PeriodEndCollectorTest(unittest.TestCase):
    """#1644: optional source `period_end` reaches the calendar without changing coverage."""

    AS_OF = "2026-12-19"

    def source(self, root: str, name: str, extra: dict | None = None) -> Path:
        payload = {"as_of": self.AS_OF, "coverage_confirmed": False, "events": [{"title": "BOJ meeting", "date": "2027-01-22"}]}
        payload.update(extra or {})
        path = Path(root) / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def run_one(self, period_end, *, as_of: str = AS_OF, present: bool = True) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            extra = {"period_end": period_end} if present else {}
            path = self.source(tmp, "economic.json", extra)
            return collect([SourceSpec("economic", path, "official")], as_of=as_of)

    def test_period_end_reaches_diagnostics_and_category(self):
        result = self.run_one("2027-03-31")
        diag = result["collector_diagnostics"][0]
        self.assertEqual("2027-03-31", diag["period_end"])
        self.assertIsNone(diag["period_end_error"])
        self.assertEqual("2027-03-31", result["period_end_by_category"]["economic"])
        # Categories without any source stay unknown, never "no end".
        self.assertIsNone(result["period_end_by_category"]["policy"])
        self.assertEqual(set(EVENT_KEYS), set(result["period_end_by_category"]))
        self.assertEqual([], result["period_end_warnings"])  # 102 days left

    def test_warning_boundaries(self):
        cases = {
            # period_end relative to as_of 2026-12-19
            "2027-01-19": None,  # 31 days: outside the soon window
            "2027-01-18": (PERIOD_ENDING_SOON, 30),  # exactly 30 days
            "2026-12-20": (PERIOD_ENDING_SOON, 1),
            "2026-12-19": (PERIOD_ENDING_SOON, 0),  # as_of itself
            "2026-12-18": (PERIOD_ENDED, None),  # the day before as_of
            "2026-01-01": (PERIOD_ENDED, None),
        }
        for period_end, expected in cases.items():
            with self.subTest(period_end=period_end):
                warnings = self.run_one(period_end)["period_end_warnings"]
                if expected is None:
                    self.assertEqual([], warnings)
                    continue
                kind, days_left = expected
                self.assertEqual(1, len(warnings))
                self.assertEqual("economic", warnings[0]["category"])
                self.assertEqual(kind, warnings[0]["kind"])
                self.assertEqual(period_end, warnings[0]["period_end"])
                if days_left is None:
                    self.assertNotIn("days_left", warnings[0])
                else:
                    self.assertEqual(days_left, warnings[0]["days_left"])

    def test_threshold_is_thirty_days(self):
        self.assertEqual(30, PERIOD_END_SOON_DAYS)

    def test_malformed_period_end_is_null_with_reason_and_never_raises(self):
        for value in ("2027-3-31", "20270331", "2027-02-30", "2027-03-31T00:00:00", 20270331, None, True, ["2027-03-31"]):
            with self.subTest(value=value):
                result = self.run_one(value)
                diag = result["collector_diagnostics"][0]
                self.assertIsNone(diag["period_end"])
                self.assertIn("period_end must be a YYYY-MM-DD", diag["period_end_error"])
                self.assertIsNone(result["period_end_by_category"]["economic"])
                self.assertEqual([], result["period_end_warnings"])
                # The malformed period_end never becomes a source error / coverage change.
                self.assertIsNone(diag["error"])
                self.assertEqual(1, diag["accepted"])

    def test_missing_period_end_is_unknown_without_reason(self):
        result = self.run_one(None, present=False)
        diag = result["collector_diagnostics"][0]
        self.assertIsNone(diag["period_end"])
        self.assertIsNone(diag["period_end_error"])
        self.assertIsNone(result["period_end_by_category"]["economic"])
        self.assertEqual([], result["period_end_warnings"])

    def test_two_files_in_one_category_take_the_earliest(self):
        with tempfile.TemporaryDirectory() as tmp:
            late = self.source(tmp, "late.json", {"period_end": "2027-06-30"})
            early = self.source(tmp, "early.json", {"period_end": "2027-01-10", "events": [{"title": "FOMC", "date": "2027-01-27"}]})
            result = collect([SourceSpec("policy", late, "a"), SourceSpec("policy", early, "b")], as_of=self.AS_OF)
        self.assertEqual("2027-01-10", result["period_end_by_category"]["policy"])
        self.assertEqual(
            [{"category": "policy", "kind": PERIOD_ENDING_SOON, "period_end": "2027-01-10", "days_left": 22}],
            result["period_end_warnings"],
        )

    def test_two_files_one_without_period_end_make_the_category_unknown(self):
        for second in ({}, {"period_end": "2027-3-31"}):
            with self.subTest(second=second), tempfile.TemporaryDirectory() as tmp:
                one = self.source(tmp, "one.json", {"period_end": "2026-12-20"})
                two = self.source(tmp, "two.json", {**second, "events": [{"title": "FOMC", "date": "2027-01-27"}]})
                result = collect([SourceSpec("policy", one, "a"), SourceSpec("policy", two, "b")], as_of=self.AS_OF)
                self.assertIsNone(result["period_end_by_category"]["policy"])
                self.assertEqual([], result["period_end_warnings"])

    def test_missing_or_unreadable_source_has_unknown_period_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            broken = Path(tmp) / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            result = collect([SourceSpec("economic", missing, "a"), SourceSpec("policy", broken, "b")], as_of=self.AS_OF)
        for diag in result["collector_diagnostics"]:
            self.assertIsNone(diag["period_end"])
        self.assertIsNone(result["period_end_by_category"]["economic"])
        self.assertIsNone(result["period_end_by_category"]["policy"])

    def test_period_end_never_changes_coverage_or_empty_confirmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            specs = []
            for category in EVENT_KEYS:
                path = Path(tmp) / f"{category}.json"
                path.write_text(json.dumps({"as_of": self.AS_OF, "coverage_confirmed": True, "period_end": "2026-01-01", "events": []}), encoding="utf-8")
                specs.append(SourceSpec(category, path, category))
            ended = collect(specs, as_of=self.AS_OF)
        self.assertTrue(all(ended["coverage"].values()))
        self.assertTrue(ended["empty_confirmed"])
        self.assertEqual(len(EVENT_KEYS), len(ended["period_end_warnings"]))

    def test_inputs_without_period_end_keep_every_existing_key_unchanged(self):
        """Regression guard: pre-#1644 inputs produce the same existing keys/values."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps({
                "as_of": self.AS_OF,
                "coverage_confirmed": True,
                "events": [{"title": "BOJ meeting", "date": "2027-01-22"}, {"title": "No date"}],
            }), encoding="utf-8")
            result = collect([SourceSpec("policy", path, "boj")], as_of=self.AS_OF)
            expected_existing = {
                "as_of": self.AS_OF,
                "source": "deterministic repository event aggregation",
                "coverage": {key: False for key in EVENT_KEYS},
                "events": {
                    "earnings": [],
                    "economic": [],
                    "policy": [{"title": "BOJ meeting", "date": "2027-01-22", "category": "policy", "source": "boj"}],
                    "market_calendar": [],
                    "company": [],
                },
                "collector_diagnostics": [{
                    "category": "policy",
                    "source": "boj",
                    "path": str(path),
                    "coverage_confirmed": False,
                    "accepted": 1,
                    "error": "ignored 1 malformed event(s)",
                }],
            }
        new_keys = {"period_end_by_category", "period_end_warnings"}
        self.assertEqual(set(expected_existing) | new_keys, set(result))
        existing = {key: value for key, value in result.items() if key not in new_keys}
        existing["collector_diagnostics"] = [
            {k: v for k, v in item.items() if k not in {"period_end", "period_end_error"}}
            for item in existing["collector_diagnostics"]
        ]
        self.assertEqual(expected_existing, existing)
        self.assertEqual({key: None for key in EVENT_KEYS}, result["period_end_by_category"])
        self.assertEqual([], result["period_end_warnings"])


if __name__ == "__main__":
    unittest.main()
