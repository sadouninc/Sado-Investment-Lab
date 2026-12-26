from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timezone

from scripts import dev_metrics_github as dm
from scripts import review_bot_coverage as rbc

REPO = "example/lab"
P = f"/repos/{REPO}"
BOT = "amazon-q-developer[bot]"


class FakeTransport:
    """Network-free GET transport.  ``routes[path]`` is a list of pages, or {"error": status}."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, path, params):
        self.calls.append((path, dict(params)))
        route = self.routes.get(path)
        if route is None:
            raise dm.ApiError(404, path, "not in fixture")
        if isinstance(route, dict) and "error" in route:
            raise dm.ApiError(route["error"], path, "fixture error")
        page = params.get("page", 1)
        return route[page - 1] if page - 1 < len(route) else []


def pr(number, merged_at, sha, updated_at=None, base="main"):
    return {
        "number": number,
        "html_url": f"https://github.com/{REPO}/pull/{number}",
        "merged_at": merged_at,
        "updated_at": updated_at or merged_at,
        "head": {"sha": sha},
        "base": {"ref": base},
    }


def review(rid, login, commit):
    return {"id": rid, "user": {"login": login}, "commit_id": commit, "state": "COMMENTED"}


def comment(cid, login):
    return {"id": cid, "user": {"login": login}}


NOW = datetime(2026, 12, 27, 0, 0, tzinfo=timezone.utc)
SEARCH = "/search/issues"


def search(total, incomplete=False):
    return [{"total_count": total, "incomplete_results": incomplete, "items": []}]


def base_routes():
    # JST range 2026-12-10 .. 2026-12-11 == [12-09T15:00Z, 12-11T15:00Z)
    return {
        f"{P}/pulls": [[
            pr(5, "2026-12-11T15:00:00Z", "e5"),  # 12-12 00:00 JST: after the range
            pr(4, "2026-12-11T14:59:59Z", "d4"),  # 12-11 23:59:59 JST: in
            pr(3, "2026-12-10T03:00:00Z", "c3"),  # in, bot reviewed an older head only
            {**pr(2, None, "b2"), "updated_at": "2026-12-10T02:00:00Z"},  # closed, not merged
            pr(1, "2026-12-09T15:00:00Z", "a1"),  # 12-10 00:00 JST: in
            pr(0, "2026-12-09T14:59:59Z", "z0"),  # before the range
        ]],
        f"{P}/pulls/4/reviews": [[review(41, BOT, "d4"), review(42, "someone", "d4")]],
        f"{P}/pulls/4/comments": [[comment(401, BOT), comment(402, BOT), comment(403, "someone")]],
        f"{P}/pulls/3/reviews": [[review(31, BOT, "old")]],
        f"{P}/pulls/3/comments": [[]],
        f"{P}/pulls/1/reviews": [[review(11, "someone", "a1")]],
        f"{P}/pulls/1/comments": [[comment(101, "someone")]],
        SEARCH: search(3),  # PRs 1, 3, 4
    }


def run(routes, since=date(2026, 12, 10), until=date(2026, 12, 11), bot=BOT):
    reader = dm.Reader(FakeTransport(routes), REPO)
    return rbc.build_report(reader, since, until, bot, now=NOW)


class RangeTest(unittest.TestCase):
    def test_range_is_jst_inclusive_on_merged_at(self):
        report = run(base_routes())
        self.assertEqual(report["status"], rbc.COMPLETE)
        self.assertEqual(sorted(int(n) for n in report["per_pr"]), [1, 3, 4])
        self.assertEqual(report["prs_total"], 3)
        self.assertEqual(report["period"]["start"], "2026-12-10T00:00:00+09:00")
        self.assertEqual(report["period"]["end_exclusive"], "2026-12-12T00:00:00+09:00")

    def test_non_main_base_is_excluded(self):
        routes = base_routes()
        routes[f"{P}/pulls"][0].append(pr(9, "2026-12-10T05:00:00Z", "x9", updated_at="2026-12-10T05:00:00Z", base="dev"))
        self.assertNotIn("9", run(routes)["per_pr"])

    def test_missing_base_ref_is_excluded(self):
        routes = base_routes()
        routes[f"{P}/pulls"][0][1]["base"] = {}
        report = run(routes)
        self.assertNotIn("4", report["per_pr"])
        self.assertEqual(report["prs_total"], 2)

    def test_main_without_token_exits_2_before_any_request(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(rbc, "UrllibTransport") as transport:
            self.assertEqual(rbc.main(["--since", "2026-12-01", "--until", "2026-12-01"]), 2)
        transport.assert_not_called()

    def test_listing_filters_base_main(self):
        transport = FakeTransport(base_routes())
        rbc.build_report(dm.Reader(transport, REPO), date(2026, 12, 10), date(2026, 12, 11), BOT, now=NOW)
        self.assertEqual(transport.calls[0][1]["base"], "main")
        self.assertEqual(transport.calls[0][1]["state"], "closed")

    def test_default_range_is_30_days_ending_yesterday_jst(self):
        # 2026-12-27 00:00Z is 09:00 JST on 12-27 -> until 12-26, since 11-27
        self.assertEqual(rbc.default_range(NOW), (date(2026, 11, 27), date(2026, 12, 26)))

    def test_main_uses_default_range_and_rejects_reversed_dates(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = rbc.main(["--repo", REPO, "--now", "2026-12-27T00:00:00Z"], transport=FakeTransport({f"{P}/pulls": [[]], SEARCH: search(0)}))
        self.assertEqual(code, 0)
        report = json.loads(out.getvalue())
        self.assertEqual((report["period"]["since"], report["period"]["until"]), ("2026-11-27", "2026-12-26"))
        self.assertEqual(report["schema"], "review_bot_coverage_v1")
        self.assertEqual(report["status"], rbc.COMPLETE)
        self.assertEqual(report["prs_with_bot_review"], {"numerator": 0, "denominator": 0, "value": None})
        self.assertEqual(rbc.main(["--since", "2026-12-02", "--until", "2026-12-01"], transport=FakeTransport({})), 2)


class CoverageTest(unittest.TestCase):
    def test_review_presence_count_and_rate_with_numerator_denominator(self):
        report = run(base_routes())
        self.assertEqual(report["prs_with_bot_review"], {"numerator": 2, "denominator": 3, "value": 0.6667})
        self.assertEqual(report["prs_without_bot_review"], [1])
        self.assertEqual(report["per_pr"]["4"]["bot_reviews"], 1)
        self.assertEqual(report["per_pr"]["1"]["bot_reviews"], 0)
        self.assertEqual(report["bot"], BOT)

    def test_final_head(self):
        report = run(base_routes())
        self.assertTrue(report["per_pr"]["4"]["bot_review_on_final_head"])
        self.assertFalse(report["per_pr"]["3"]["bot_review_on_final_head"])
        self.assertFalse(report["per_pr"]["1"]["bot_review_on_final_head"])
        self.assertEqual(report["prs_with_bot_review_on_final_head"]["numerator"], 1)
        self.assertEqual(report["prs_with_bot_review_on_final_head"]["denominator"], 3)

    def test_missing_head_sha_is_unknown_not_false(self):
        routes = base_routes()
        routes[f"{P}/pulls"][0][1]["head"] = {}
        report = run(routes)
        self.assertIsNone(report["per_pr"]["4"]["bot_review_on_final_head"])
        self.assertEqual(report["prs_final_head_unknown"], [4])
        self.assertEqual(report["prs_with_bot_review_on_final_head"]["numerator"], 0)

    def test_inline_comment_count_only_bot_and_deduplicated(self):
        routes = base_routes()
        routes[f"{P}/pulls/4/comments"][0].append(comment(401, BOT))  # duplicate id
        report = run(routes)
        self.assertEqual(report["per_pr"]["4"]["bot_inline_comments"], 2)
        self.assertEqual(report["bot_inline_comments_total"], 2)

    def test_other_bot_name(self):
        report = run(base_routes(), bot="someone")
        self.assertEqual(report["prs_with_bot_review"]["numerator"], 2)  # PR 4 and PR 1
        self.assertEqual(report["prs_without_bot_review"], [3])


class FailClosedTest(unittest.TestCase):
    def test_429_on_a_pr_is_partial_and_unread_prs_are_not_counted(self):
        for status in (403, 429, 0):
            with self.subTest(status=status):
                routes = base_routes()
                routes[f"{P}/pulls/3/comments"] = {"error": status}
                transport = FakeTransport(routes)
                report = rbc.build_report(dm.Reader(transport, REPO), date(2026, 12, 10), date(2026, 12, 11), BOT, now=NOW)
                self.assertEqual(report["status"], rbc.PARTIAL)
                self.assertEqual(report["stopped"]["pr"], 3)
                self.assertEqual(report["stopped"]["http_status"], status)
                # Sorted by merge: 1 was read; 3 failed; 4 was never tried (no retry, no continue).
                self.assertEqual(report["prs_unread"], [3, 4])
                self.assertEqual(list(report["per_pr"]), ["1"])
                self.assertEqual(report["prs_read"], 1)
                self.assertEqual(report["prs_total"], 3)
                self.assertEqual(report["prs_with_bot_review"], {"numerator": 0, "denominator": 1, "value": 0.0})
                self.assertEqual(report["prs_without_bot_review"], [1])
                self.assertNotIn(3, report["prs_without_bot_review"])
                self.assertNotIn(4, report["prs_without_bot_review"])
                failed_calls = [c for c in transport.calls if c[0] == f"{P}/pulls/3/comments"]
                self.assertEqual(len(failed_calls), 1)
                self.assertFalse(any(c[0].startswith(f"{P}/pulls/4/") for c in transport.calls))

    def test_listing_failure_is_partial_without_zero_fill(self):
        report = run({f"{P}/pulls": {"error": 403}})
        self.assertEqual(report["status"], rbc.PARTIAL)
        self.assertEqual(report["stopped"]["stage"], "list_merged_prs")
        self.assertIsNone(report["prs_total"])
        self.assertNotIn("prs_with_bot_review", report)
        self.assertNotIn("bot_inline_comments_total", report)

    def test_complete_has_no_unread(self):
        report = run(base_routes())
        self.assertEqual(report["prs_unread"], [])
        self.assertNotIn("stopped", report)


class ListCheckTest(unittest.TestCase):
    """#1804: the listing count is checked once against Search; only MATCH is COMPLETE."""

    def test_match_is_complete(self):
        report = run(base_routes())
        self.assertEqual(report["status"], rbc.COMPLETE)
        self.assertEqual(report["list_check"]["status"], rbc.MATCH)
        self.assertEqual((report["list_check"]["search_total"], report["list_check"]["listed"]), (3, 3))
        self.assertNotIn("stopped", report)

    def test_search_query_uses_jst_inclusive_bounds_and_is_read_once(self):
        transport = FakeTransport(base_routes())
        rbc.build_report(dm.Reader(transport, REPO), date(2026, 12, 10), date(2026, 12, 11), BOT, now=NOW)
        calls = [c for c in transport.calls if c[0] == SEARCH]
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0][1]["q"],
            f"repo:{REPO} is:pr is:merged base:main merged:2026-12-10T00:00:00+09:00..2026-12-11T23:59:59+09:00",
        )

    def test_mismatch_is_partial_with_list_check_stage_and_numbers_kept(self):
        routes = base_routes()
        routes[SEARCH] = search(4)
        report = run(routes)
        self.assertEqual(report["status"], rbc.PARTIAL)
        self.assertEqual(report["list_check"], {**report["list_check"], "status": rbc.MISMATCH, "search_total": 4, "listed": 3})
        self.assertEqual(report["stopped"]["stage"], "list_check")
        self.assertIn("4", report["stopped"]["reason"])
        # Numbers that were read are still given.
        self.assertEqual(report["prs_read"], 3)
        self.assertEqual(report["prs_with_bot_review"], {"numerator": 2, "denominator": 3, "value": 0.6667})
        self.assertIn("COMPLETE としない", report["note"])

    def test_search_failure_is_unavailable_partial_without_retry(self):
        for status in (403, 429, 0):
            with self.subTest(status=status):
                routes = base_routes()
                routes[SEARCH] = {"error": status}
                transport = FakeTransport(routes)
                report = rbc.build_report(dm.Reader(transport, REPO), date(2026, 12, 10), date(2026, 12, 11), BOT, now=NOW)
                self.assertEqual(report["status"], rbc.PARTIAL)
                self.assertEqual(report["list_check"]["status"], rbc.UNAVAILABLE)
                self.assertIsNone(report["list_check"]["search_total"])
                self.assertEqual(report["stopped"]["stage"], "list_check")
                self.assertEqual(report["stopped"]["http_status"], status)
                self.assertEqual(len([c for c in transport.calls if c[0] == SEARCH]), 1)
                # The PRs are still read and counted.
                self.assertEqual(report["prs_read"], 3)
                self.assertEqual(report["prs_with_bot_review"]["numerator"], 2)

    def test_unexpected_search_shape_is_unavailable(self):
        for body in ([{"items": []}], [{"total_count": "3", "incomplete_results": False}],
                     [{"total_count": True, "incomplete_results": False}], [[]], search(3, incomplete=True)):
            with self.subTest(body=body):
                routes = base_routes()
                routes[SEARCH] = body
                report = run(routes)
                self.assertEqual(report["list_check"]["status"], rbc.UNAVAILABLE)
                self.assertEqual(report["status"], rbc.PARTIAL)
                self.assertEqual(report["stopped"]["stage"], "list_check")

    def test_read_pr_stop_stays_the_stop_reason_when_list_matches(self):
        routes = base_routes()
        routes[f"{P}/pulls/3/comments"] = {"error": 429}
        report = run(routes)
        self.assertEqual(report["list_check"]["status"], rbc.MATCH)
        self.assertEqual(report["stopped"]["stage"], "read_pr")

    def test_listing_failure_does_not_query_search(self):
        transport = FakeTransport({f"{P}/pulls": {"error": 403}, SEARCH: search(3)})
        report = rbc.build_report(dm.Reader(transport, REPO), date(2026, 12, 10), date(2026, 12, 11), BOT, now=NOW)
        self.assertEqual(report["stopped"]["stage"], "list_merged_prs")
        self.assertNotIn("list_check", report)
        self.assertFalse(any(c[0] == SEARCH for c in transport.calls))


class StopAndListCheckTest(unittest.TestCase):
    """#1806: a per-PR stop and a listing-check result together; the re-run hint only on MISMATCH."""

    RERUN = "時間をおいて再実行し、MATCH の結果だけを比較に使う"

    def _routes(self, search_body, pr_error=None):
        routes = base_routes()
        routes[SEARCH] = search_body
        if pr_error is not None:
            routes[f"{P}/pulls/3/comments"] = {"error": pr_error}
        return routes

    def test_read_pr_stop_with_mismatch_keeps_read_pr_and_has_both_notes(self):
        report = run(self._routes(search(4), pr_error=429))
        self.assertEqual(report["stopped"]["stage"], "read_pr")
        self.assertEqual(report["stopped"]["http_status"], 429)
        self.assertEqual(report["status"], rbc.PARTIAL)
        self.assertEqual(report["list_check"]["status"], rbc.MISMATCH)
        self.assertIn("COMPLETE としない", report["note"])
        self.assertIn(self.RERUN, report["note"])
        self.assertIn("索引に未反映", report["note"])
        self.assertEqual(report["prs_unread"], [3, 4])

    def test_read_pr_stop_with_unavailable_has_no_rerun_hint(self):
        report = run(self._routes({"error": 403}, pr_error=429))
        self.assertEqual(report["stopped"]["stage"], "read_pr")
        self.assertEqual(report["list_check"]["status"], rbc.UNAVAILABLE)
        self.assertEqual(report["status"], rbc.PARTIAL)
        self.assertIn("COMPLETE としない", report["note"])
        self.assertNotIn(self.RERUN, report["note"])

    def test_mismatch_without_stop_has_rerun_hint_and_match_has_none(self):
        report = run(self._routes(search(4)))
        self.assertEqual(report["stopped"]["stage"], "list_check")
        self.assertEqual(report["status"], rbc.PARTIAL)
        self.assertIn(self.RERUN, report["note"])
        self.assertNotIn("\n", report["note"])

        match = run(self._routes(search(3)))
        self.assertEqual(match["list_check"]["status"], rbc.MATCH)
        self.assertEqual(match["status"], rbc.COMPLETE)
        self.assertNotIn(self.RERUN, match["note"])

    def test_unavailable_without_stop_has_no_rerun_hint(self):
        report = run(self._routes({"error": 429}))
        self.assertEqual(report["stopped"]["stage"], "list_check")
        self.assertNotIn(self.RERUN, report["note"])


class FinalHeadDenominatorTest(unittest.TestCase):
    """#1804: PRs whose final head is unknown are not in the final-head denominator."""

    def test_unknown_final_head_is_removed_from_denominator_only(self):
        routes = base_routes()
        routes[f"{P}/pulls"][0][2]["head"] = {}  # PR 3 (bot reviewed, head unknown)
        report = run(routes)
        self.assertEqual(report["prs_final_head_unknown"], [3])
        self.assertEqual(report["prs_with_bot_review_on_final_head"], {"numerator": 1, "denominator": 2, "value": 0.5})
        # Other rates keep the read PRs as denominator.
        self.assertEqual(report["prs_with_bot_review"]["denominator"], 3)
        self.assertEqual(report["status"], rbc.COMPLETE)

    def test_denominator_definition_is_in_note(self):
        report = run(base_routes())
        self.assertIn("最終 head が不明な PR を除いた数", report["note"])
        self.assertNotIn("\n", report["note"])


if __name__ == "__main__":
    unittest.main()
