"""Tests for the read-only U1-U5 investment-utility metrics (#1207 M3, #1211).

All inputs are synthetic (tests/fixtures/dev_metrics_utility/base) copied to a
temporary directory and mutated per test.  No network access is used.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path

from scripts import dev_metrics_utility as du

BASE = Path(__file__).parent / "fixtures" / "dev_metrics_utility" / "base"
TARGET = date(2026, 12, 1)
NOW = datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc)
DATASET = "data/generated/public/morning-dataset.json"


class Root:
    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "repo"
        shutil.copytree(BASE, self.path)

    def close(self) -> None:
        self._tmp.cleanup()

    def read(self, rel: str):
        return json.loads((self.path / rel).read_text(encoding="utf-8"))

    def write(self, rel: str, data) -> None:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        target.write_text(text, encoding="utf-8")

    def edit(self, rel: str, fn) -> None:
        data = self.read(rel)
        fn(data)
        self.write(rel, data)

    def report(self, *, site: bool = True, target: date = TARGET):
        site_dir = self.path / "site" if site else None
        return du.build_report(self.path, target, now=NOW, site_dir=site_dir)


def _source_status(data, name):
    return next(row for row in data["source_status"] if row["name"] == name)


class DevMetricsUtilityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Root()

    def tearDown(self) -> None:
        self.root.close()

    # -- envelope ---------------------------------------------------------

    def test_envelope_follows_contract(self):
        report = self.root.report()
        self.assertEqual("dev_metrics_v1", report["schema"])
        self.assertEqual(1, report["schema_version"])
        self.assertEqual("2026-12-01", report["date"])
        self.assertEqual({"start": "2026-12-01T00:00:00+09:00", "end": "2026-12-02T00:00:00+09:00"}, report["window"])
        self.assertEqual("provisional", report["status"])
        self.assertEqual("2026-12-01T08:00:00+09:00", report["generated_at"])
        self.assertEqual({"U1", "U2", "U3", "U4", "U5"}, set(report["metrics"]))
        for metric in report["metrics"].values():
            self.assertIn(metric["status"], {"MEASURED", "UNKNOWN", "NOT_APPLICABLE", "PENDING"})
        json.dumps(report, allow_nan=False)
        for source in report["sources"]:
            self.assertIn(source["coverage"], {"complete", "partial", "unknown"})

    # -- U1 ---------------------------------------------------------------

    def test_u1_reclassifies_every_source_against_its_contract(self):
        u1 = self.root.report()["metrics"]["U1"]
        states = {row["source"]: row["state"] for row in u1["sources"]}
        self.assertEqual(list(du.SOURCE_ORDER), [row["source"] for row in u1["sources"]])
        self.assertEqual({
            "market": "CURRENT",
            "portfolio": "CURRENT",
            "capital": "MISSING",
            "candidates": "CURRENT",
            "investor_dna": "UNKNOWN",   # OK but no freshness limit in its contract
            "events": "PARTIAL",
            "watchlist": "STALE",        # reported OK, 11 days old (limit 3)
            "sector_rotation": "CURRENT",
        }, states)
        self.assertEqual(8, u1["denominator"])
        self.assertEqual(4, u1["numerator"])
        self.assertEqual(sum(u1["breakdown"].values()), 8)
        self.assertEqual(["investor_dna", "watchlist"], u1["reported_ok_but_not_current"])
        # generation time and observation time are kept apart
        self.assertEqual("2026-11-30T21:00:00+00:00", u1["dataset"]["generated_at"])
        self.assertEqual("2026-11-30", next(r for r in u1["sources"] if r["source"] == "portfolio")["observed"])

    def test_u1_market_uses_previous_jp_business_day(self):
        def stale_jp(data):
            data["market"]["indices"]["jp_index"]["as_of"] = "2026-11-27T00:00:00+00:00"
        self.root.edit(DATASET, stale_jp)
        market = next(r for r in self.root.report()["metrics"]["U1"]["sources"] if r["source"] == "market")
        self.assertEqual("PARTIAL", market["state"])
        self.assertIn("jp_index", market["reason"])
        # Monday's report: the previous business day is the Friday before.
        self.root.edit(DATASET, lambda d: d.update(as_of="2026-11-30"))
        report = du.build_report(self.root.path, date(2026, 11, 30), now=NOW)
        market = next(r for r in report["metrics"]["U1"]["sources"] if r["source"] == "market")
        self.assertNotEqual("STALE", next(i for i in market["indices"] if i["index"] == "jp_index")["state"])

    def test_u1_market_all_stale_and_foreign_holiday_unknown(self):
        def old(data):
            for entry in data["market"]["indices"].values():
                entry["as_of"] = "2026-11-20T00:00:00+00:00"
        self.root.edit(DATASET, old)
        market = next(r for r in self.root.report()["metrics"]["U1"]["sources"] if r["source"] == "market")
        self.assertEqual("STALE", market["state"])

        self.root.edit(DATASET, lambda d: d["market"]["indices"].update(
            jp_index={"symbol": "^N225", "as_of": "2026-11-30T00:00:00+00:00"},
            jp_etf={"symbol": "1306.T", "as_of": "2026-11-30T00:00:00+00:00"},
            us_index={"symbol": "^GSPC", "as_of": "2026-11-27T14:30:00+00:00"}))
        market = next(r for r in self.root.report()["metrics"]["U1"]["sources"] if r["source"] == "market")
        self.assertEqual("UNKNOWN", market["state"])  # possibly a US holiday: not CURRENT, not STALE

    def test_u1_missing_future_and_undated_inputs_are_not_normal(self):
        def mutate(data):
            data["source_status"] = [r for r in data["source_status"] if r["name"] != "watchlist"]
            _source_status(data, "portfolio")["as_of"] = "2026-12-05"
            _source_status(data, "candidates")["as_of"] = "2026-12-01T09:00:00"  # no timezone
            _source_status(data, "sector_rotation")["status"] = "GREEN"
            data["market"]["indices"]["us_index"]["as_of"] = None
        self.root.edit(DATASET, mutate)
        states = {r["source"]: r["state"] for r in self.root.report()["metrics"]["U1"]["sources"]}
        self.assertEqual("MISSING", states["watchlist"])
        self.assertEqual("UNKNOWN", states["portfolio"])
        self.assertEqual("UNKNOWN", states["candidates"])
        self.assertEqual("UNKNOWN", states["sector_rotation"])
        self.assertEqual("UNKNOWN", states["market"])

    def test_u1_never_upgrades_reported_stale_or_sector_behind_schedule(self):
        def mutate(data):
            _source_status(data, "portfolio")["status"] = "STALE"
            _source_status(data, "sector_rotation")["as_of"] = "2026-11-27"
        self.root.edit(DATASET, mutate)
        states = {r["source"]: r["state"] for r in self.root.report()["metrics"]["U1"]["sources"]}
        self.assertEqual("STALE", states["portfolio"])
        self.assertEqual("STALE", states["sector_rotation"])

    def test_u1_unknown_when_dataset_absent_or_for_another_day(self):
        self.root.edit(DATASET, lambda d: d.update(as_of="2026-11-30"))
        u1 = self.root.report()["metrics"]["U1"]
        self.assertEqual("UNKNOWN", u1["status"])
        self.assertNotIn("value", u1)
        (self.root.path / DATASET).unlink()
        self.assertEqual("UNKNOWN", self.root.report()["metrics"]["U1"]["status"])
        self.root.write(DATASET, '{"as_of": "2026-12-01", "x": NaN}')
        self.assertEqual("UNKNOWN", self.root.report()["metrics"]["U1"]["status"])

    # -- U2 ---------------------------------------------------------------

    def test_u2_item_coverage_keeps_confirmed_and_unconfirmed_apart(self):
        u2 = self.root.report()["metrics"]["U2"]
        self.assertEqual("MEASURED", u2["status"])
        self.assertEqual(3, u2["holdings_count"])  # 9001 appears twice; deduplicated by code
        margin = u2["items"]["margin_deadline"]
        self.assertEqual((2, 3), (margin["numerator"], margin["denominator"]))
        self.assertEqual(["9003"], margin["unconfirmed_codes"])
        earnings = u2["items"]["earnings_schedule"]
        self.assertEqual((1, 3, 0), (earnings["confirmed_present"], earnings["denominator"], earnings["confirmed_none"]))
        self.assertEqual(["9002", "9003"], earnings["unconfirmed_codes"])  # 9002's event is in the past
        revision = u2["items"]["earnings_revision"]
        self.assertEqual((1, 3), (revision["numerator"], revision["denominator"]))  # 9999 is not held
        self.assertEqual("2026-12-01", revision["observed"])
        self.assertEqual((4, 9), (u2["numerator"], u2["denominator"]))
        self.assertEqual("3/3", u2["measured_items"])

    def test_u2_confirmed_coverage_turns_rest_into_confirmed_none(self):
        self.root.edit("data/events/sources/earnings.json", lambda d: d.update(coverage_confirmed=True))
        earnings = self.root.report()["metrics"]["U2"]["items"]["earnings_schedule"]
        self.assertEqual(2, earnings["confirmed_none"])
        self.assertEqual(0, earnings["unconfirmed"])
        # confirmation for another day does not count
        self.root.edit("data/events/sources/earnings.json", lambda d: d.update(as_of="2026-11-30"))
        earnings = self.root.report()["metrics"]["U2"]["items"]["earnings_schedule"]
        self.assertEqual(0, earnings["confirmed_none"])

    def test_u2_unknown_items_and_stale_margin_projection(self):
        self.root.edit("data/candidates/earnings-change.json", lambda d: d.pop("updated_at"))
        self.root.edit("data/portfolio/margin-positions.json", lambda d: d.update(observed_at="2026-11-20T08:00:00+09:00"))
        u2 = self.root.report()["metrics"]["U2"]
        self.assertEqual("UNKNOWN", u2["items"]["earnings_revision"]["status"])
        self.assertEqual("UNKNOWN", u2["items"]["margin_deadline"]["status"])
        self.assertEqual(["earnings_revision", "margin_deadline"], u2["unknown_items"])
        # only earnings_schedule measured: no combined rate, the item keeps its own numbers
        self.assertEqual("UNKNOWN", u2["status"])
        self.assertEqual((None, None, None), (u2["value"], u2["numerator"], u2["denominator"]))
        self.assertEqual("1/3", u2["measured_items"])
        self.assertEqual((1, 3), (u2["items"]["earnings_schedule"]["numerator"],
                                  u2["items"]["earnings_schedule"]["denominator"]))

    def test_u2_unknown_without_public_holdings(self):
        self.root.edit("data/portfolio/margin-positions.json", lambda d: d.update(observed_at="2026-12-01T08:00:00"))
        self.assertEqual("UNKNOWN", self.root.report()["metrics"]["U2"]["status"])
        (self.root.path / "data/portfolio/margin-positions.json").unlink()
        report = self.root.report()
        self.assertEqual("UNKNOWN", report["metrics"]["U2"]["status"])
        self.assertEqual("UNKNOWN", report["metrics"]["U5"]["status"])

    def test_u2_combined_rate_withheld_when_one_item_unknown(self):
        # #1216 P3: a 2-of-3 rate must not read like the whole coverage.
        self.root.edit("data/candidates/earnings-change.json", lambda d: d.pop("updated_at"))
        u2 = self.root.report()["metrics"]["U2"]
        self.assertEqual(["earnings_revision"], u2["unknown_items"])
        self.assertIsNone(u2["value"])
        self.assertEqual("UNKNOWN", u2["status"])
        self.assertEqual("2/3", u2["measured_items"])
        self.assertIsNone(u2["numerator"])
        self.assertIsNone(u2["denominator"])
        self.assertIn("earnings_revision", u2["reason"])
        # per-item numerators/denominators are still reported
        self.assertEqual((2, 3), (u2["items"]["margin_deadline"]["numerator"],
                                  u2["items"]["margin_deadline"]["denominator"]))
        self.assertEqual((1, 3), (u2["items"]["earnings_schedule"]["numerator"],
                                  u2["items"]["earnings_schedule"]["denominator"]))

    def test_earnings_status_other_than_confirmed_or_scheduled_is_unconfirmed(self):
        # #1216 P3: TENTATIVE / CANCELLED / unknown values are not "scheduled" in U2 or U5.
        def statuses(data):
            data["coverage_confirmed"] = True
            data["events"][0]["status"] = "TENTATIVE"
            data["events"].append({"title": "Synthetic C", "security_code": "9003", "date": "2026-12-12",
                                   "source_checked_at": "2026-12-01T00:00:00Z", "status": "CANCELLED"})
            data["events"].append({"title": "Synthetic B", "security_code": "9002", "date": "2026-12-14",
                                   "source_checked_at": "2026-12-01T00:00:00Z", "status": ["odd"]})
        self.root.edit("data/events/sources/earnings.json", statuses)
        report = self.root.report()
        earnings = report["metrics"]["U2"]["items"]["earnings_schedule"]
        self.assertEqual(0, earnings["confirmed_present"])
        self.assertEqual(0, earnings["confirmed_none"])  # coverage_confirmed does not turn them into "none"
        self.assertEqual(["9001", "9002", "9003"], earnings["unconfirmed_codes"])
        self.assertEqual((0, 3), (earnings["numerator"], earnings["denominator"]))
        self.assertEqual({("9001", "TENTATIVE"), ("9002", "['odd']"), ("9003", "CANCELLED")},
                         {(row["security_code"], row["status"]) for row in earnings["unconfirmed_status"]})
        u5 = report["metrics"]["U5"]
        self.assertEqual([], [e for e in u5["events"] if e["kind"] == "earnings"])
        self.assertIsNone(u5["min_lead_days"])
        undetected = u5["undetected_known_targets"]["earnings"]
        self.assertEqual(["9001", "9002", "9003"], undetected["codes"])
        self.assertEqual(3, len(undetected["unconfirmed_status"]))
        # SCHEDULED is counted like CONFIRMED
        self.root.edit("data/events/sources/earnings.json",
                       lambda d: d["events"][0].update(status="SCHEDULED"))
        report = self.root.report()
        self.assertEqual(1, report["metrics"]["U2"]["items"]["earnings_schedule"]["confirmed_present"])
        self.assertEqual(9, report["metrics"]["U5"]["min_lead_days"])

    # -- U3 ---------------------------------------------------------------

    def test_u3_counts_stale_pages_without_age_separately_from_stale_data(self):
        self.root.edit("data/portfolio/current.json", lambda d: d.update(as_of="2026-08-08"))
        self.root.write("site/index.md", "# home\n\n保有 2026/8/8 時点\n")
        u3 = self.root.report()["metrics"]["U3"]
        self.assertEqual("MEASURED", u3["status"])
        pages = {row["route"]: row for row in u3["pages"]}
        self.assertEqual("STALE_DISCLOSED", pages["index"]["state"])
        self.assertEqual("STALE_UNDISCLOSED", pages["research/market-compass"]["state"])
        self.assertEqual((1, 6), (u3["numerator"], u3["denominator"]))
        self.assertEqual(1, u3["stale_data_count"])  # one stale source, shared by two pages
        self.assertEqual("generated_source_static", pages["index"]["method"])

    def test_u3_unknown_freshness_and_missing_pages(self):
        (self.root.path / "site/trade-analysis/index.md").unlink()
        self.root.write("site/risk-preflight/index.html", "<p>2026-12-01</p>")
        (self.root.path / "site/risk-preflight/index.md").unlink()
        u3 = self.root.report()["metrics"]["U3"]
        pages = {row["route"]: row for row in u3["pages"]}
        self.assertEqual("NOT_FOUND", pages["trade-analysis"]["state"])
        self.assertEqual("generated_html_static", pages["risk-preflight"]["method"])
        self.assertEqual("UNKNOWN", pages["research/market-compass"]["state"])  # reentry watch has no limit
        self.assertEqual(5, u3["denominator"])
        self.assertEqual(1, u3["breakdown"]["NOT_FOUND"])

    def test_u3_unknown_without_site_but_still_counts_stale_data(self):
        self.root.edit("data/portfolio/current.json", lambda d: d.update(as_of="2026-08-08"))
        u3 = self.root.report(site=False)["metrics"]["U3"]
        self.assertEqual("UNKNOWN", u3["status"])
        self.assertEqual(1, u3["stale_data_count"])
        self.assertNotIn("numerator", u3)

    def test_u3_unreadable_report_dir_and_page_do_not_crash(self):
        from unittest import mock

        real_iterdir, real_read = Path.iterdir, Path.read_text

        def iterdir(path):
            if path.name == "Morning":
                raise PermissionError("synthetic")
            return real_iterdir(path)

        def read_text(path, *args, **kwargs):
            if path.parent.name == "risk-preflight":
                raise PermissionError("synthetic")
            return real_read(path, *args, **kwargs)

        with mock.patch.object(Path, "iterdir", iterdir), mock.patch.object(Path, "read_text", read_text):
            u3 = self.root.report()["metrics"]["U3"]
        sources = {row["source"]: row for row in u3["data_sources"]}
        self.assertEqual("UNKNOWN", sources["morning_report"]["state"])
        self.assertIn("unreadable", sources["morning_report"]["reason"])
        pages = {row["route"]: row for row in u3["pages"]}
        self.assertEqual("NOT_FOUND", pages["risk-preflight"]["state"])
        self.assertEqual("UNKNOWN", pages["reports/morning"]["state"])

    def test_u3_archive_pages_are_not_in_the_fixed_list(self):
        self.assertTrue(all("market-analysis/20" not in page.route and "archive" not in page.route for page in du.PAGES))

    # -- U4 ---------------------------------------------------------------

    def test_u4_evidence_rate_and_previous_day_diff(self):
        u4 = self.root.report()["metrics"]["U4"]
        self.assertEqual((1, 3), (u4["numerator"], u4["denominator"]))
        self.assertEqual({"latest_evidence": 1, "stale_evidence": 1, "no_evidence_date": 1}, u4["breakdown"])
        self.assertEqual({"status": "MEASURED", "previous_as_of": "2026-11-30", "added": ["9002", "9101"],
                          "removed": ["9102"], "unchanged": 1}, u4["previous_day_diff"])
        self.assertEqual("UNKNOWN", u4["persistence"]["status"])

    def test_u4_malformed_previous_row_does_not_prove_removal(self):
        self.root.edit(DATASET, lambda d: d["previous_snapshot"]["candidates"].append("broken"))
        diff = self.root.report()["metrics"]["U4"]["previous_day_diff"]
        self.assertEqual("UNKNOWN", diff["status"])

    def test_u4_confirmed_zero_differs_from_unknown(self):
        self.root.edit(DATASET, lambda d: d.update(candidates=[]))
        u4 = self.root.report()["metrics"]["U4"]
        self.assertEqual(("MEASURED", "CONFIRMED_ZERO"), (u4["status"], u4["zero_state"]))
        self.root.edit(DATASET, lambda d: _source_status(d, "candidates").update(status="PARTIAL"))
        u4 = self.root.report()["metrics"]["U4"]
        self.assertEqual("UNKNOWN", u4["status"])
        self.root.edit(DATASET, lambda d: _source_status(d, "candidates").update(status="MISSING"))
        self.assertEqual("UNKNOWN", self.root.report()["metrics"]["U4"]["status"])

    # -- U5 ---------------------------------------------------------------

    def test_u5_lead_times_and_undetected_targets(self):
        u5 = self.root.report()["metrics"]["U5"]
        keys = [(e["kind"], e["security_code"], e["deadline"]) for e in u5["events"]]
        self.assertEqual([
            ("earnings", "9001", "2026-12-10"),
            ("margin_deadline", "9001", "2026-12-20"),  # duplicate line deduplicated
            ("margin_deadline", "9002", "2027-03-01"),
        ], keys)
        self.assertEqual(9, u5["events"][0]["lead_days"])
        self.assertEqual("source_checked_at", u5["events"][0]["known_by_basis"])
        self.assertIsNone(u5["events"][1]["lead_days"])  # margin: first-known time unknown
        self.assertEqual(19, u5["events"][1]["days_to_deadline"])
        self.assertEqual(9, u5["min_lead_days"])
        self.assertEqual(9, u5["min_days_to_deadline"])
        self.assertEqual(["9002", "9003"], u5["undetected_known_targets"]["earnings"]["codes"])
        self.assertIsNone(u5["events"][0]["available_at"])

    def test_u5_event_without_known_time_has_no_lead(self):
        self.root.edit("data/events/sources/earnings.json",
                       lambda d: d["events"][0].pop("source_checked_at"))
        u5 = self.root.report()["metrics"]["U5"]
        earnings = next(e for e in u5["events"] if e["kind"] == "earnings")
        self.assertIsNone(earnings["lead_days"])
        self.assertIsNone(earnings["known_by_basis"])
        self.assertEqual(9, earnings["days_to_deadline"])
        self.assertEqual(3, u5["undated_known_at"])  # the earnings event and both margin deadlines

    def test_u5_margin_deadline_lead_is_unknown_not_days_left(self):
        # #1216 P2: today's projection time is not when the deadline first became known.
        self.root.edit("data/events/sources/earnings.json",
                       lambda d: d["events"][0].pop("source_checked_at"))
        u5 = self.root.report()["metrics"]["U5"]
        margin = [e for e in u5["events"] if e["kind"] == "margin_deadline"]
        self.assertEqual(2, len(margin))
        for event in margin:
            self.assertIsNone(event["lead_days"])
            self.assertEqual("current_observation", event["known_by_basis"])
        self.assertEqual([19, 90], [e["days_to_deadline"] for e in margin])
        # days left is never mixed into the lead minimum
        self.assertIsNone(u5["min_lead_days"])
        self.assertEqual(9, u5["min_days_to_deadline"])
        # a later report shows fewer days left but no change in lead
        later = du.build_report(self.root.path, date(2026, 12, 5), now=NOW)["metrics"]["U5"]
        self.assertEqual([15, 86], [e["days_to_deadline"] for e in later["events"] if e["kind"] == "margin_deadline"])
        self.assertIsNone(later["min_lead_days"])

    # -- boundaries -------------------------------------------------------

    def test_read_only_and_no_private_values(self):
        self.root.edit("data/portfolio/margin-positions.json", lambda d: [
            p.update(quantity=100, avg_open_price=1234.5, unrealized_pnl=-999) for p in d["positions"]])
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.path.rglob("*") if p.is_file()}
        text = json.dumps(self.root.report(), ensure_ascii=False)
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.path.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        for forbidden in ("1234.5", "-999", "avg_open_price", "unrealized_pnl", "quantity", "Synthetic A"):
            self.assertNotIn(forbidden, text)

    def test_cli_writes_output_file(self):
        out = self.root.path.parent / "out.json"
        code = du.main(["--date", "2026-12-01", "--root", str(self.root.path), "--site-dir",
                        str(self.root.path / "site"), "--output", str(out), "--now", "2026-12-01T08:00:00+09:00",
                        "--status", "final"])
        self.assertEqual(0, code)
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual("final", report["status"])
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(0, du.main(["--date", "2026-12-01", "--root", str(self.root.path)]))
        self.assertEqual("dev_metrics_v1", json.loads(buffer.getvalue())["schema"])

    def test_cli_rejects_naive_now(self):
        with redirect_stdout(io.StringIO()):
            import contextlib
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(2, du.main(["--date", "2026-12-01", "--root", str(self.root.path),
                                             "--now", "2026-12-01T08:00:00"]))


if __name__ == "__main__":
    unittest.main()
