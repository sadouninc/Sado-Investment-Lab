from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from scripts import dev_metrics_github as dm

FIXTURE = Path(__file__).parent / "fixtures" / "dev_metrics" / "scenario_basic.json"
REPO_PATH = "/repos/example/lab"


class FakeTransport:
    """Network-free GET transport driven by the synthetic fixture."""

    honor_created = True

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, path, params):
        self.calls.append(("GET", path, dict(params)))
        key = path + (f"?branch={params['branch']}" if "branch" in params else "")
        route = self.responses.get(key)
        if route is None:
            raise dm.ApiError(404, path, "not in fixture")
        if "error" in route:
            raise dm.ApiError(route["error"], path, "fixture error")
        if "json" in route:
            return route["json"]
        page = params.get("page", 1)
        pages = route["pages"]
        if "created" in params and self.honor_created:
            # GitHub's ``created=>=YYYY-MM-DD`` filter, applied before paging.
            floor = params["created"].removeprefix(">=")
            kept = [item for page_items in pages for item in page_items if item.get("created_at", "") >= floor]
            size = params["per_page"]
            pages = [kept[i : i + size] for i in range(0, len(kept), size)] or [[]]
        if page > len(pages):
            if route.get("strict_pages"):
                raise dm.ApiError(500, path, f"page {page} should not be requested")
            chunk = []
        else:
            chunk = pages[page - 1]
        return {route["list_key"]: chunk} if route.get("list_key") else chunk


SEARCH_PATH = "/search/issues"


def _add_q4_route(fx):
    """Q4 (#2009) searches 🌊ナギ's Issues; the shared fixtures have none."""

    fx["responses"].setdefault(SEARCH_PATH, {"json": {"total_count": 0, "incomplete_results": False, "items": []}})
    return fx


def load_fixture():
    return _add_q4_route(json.loads(FIXTURE.read_text(encoding="utf-8")))


def run(fixture=None, now=None, transport_cls=None, **kwargs):
    fx = fixture or load_fixture()
    transport = (transport_cls or FakeTransport)(fx["responses"])
    reader = dm.Reader(transport, fx["repo"], per_page=fx["per_page"])
    report = dm.build_report(
        reader,
        date.fromisoformat(fx["date"]),
        now=dm.parse_ts(now or fx["now"]),
        **kwargs,
    )
    return report, transport


class IgnoresCreatedTransport(FakeTransport):
    """The pre-#1213 request shape: the server returns every run of the branch."""

    honor_created = False


INDEX_PATH = f"{REPO_PATH}/issues/738/comments"


def _index_comments(fx):
    return [c for page in fx["responses"][INDEX_PATH]["pages"] for c in page]


def _set_index_author(fx, login):
    for comment in _index_comments(fx):
        if "revision" in comment["body"]:
            comment["user"] = {"login": login}


def _forged_index(revision, created_at, login):
    body = (
        f"WORKER_QUEUE_INDEX_V1 revision {revision}\n```json\n"
        + json.dumps(
            {
                "schema": "worker_queue_index_v1",
                "revision": revision,
                "authority": "LUNA",
                "semantics": "discovery_only",
                "workers": {"KAI": {"review_prs": [], "now": [], "next": [], "reserve": []}},
            }
        )
        + "\n```\n"
    )
    return {"id": 99, "created_at": created_at, "user": {"login": login}, "body": body}


class ContractTest(unittest.TestCase):
    def test_top_level_contract(self):
        report, _ = run(now="2026-12-02T14:52:00Z")  # 23:52 JST daily run
        self.assertEqual(
            ["schema", "schema_version", "date", "window", "status", "generated_at", "sources", "metrics"],
            list(report),
        )
        self.assertEqual("dev_metrics_v1", report["schema"])
        self.assertEqual(1, report["schema_version"])
        self.assertEqual("provisional", report["status"])
        self.assertEqual(
            {"start": "2026-12-02T00:00:00+09:00", "end": "2026-12-03T00:00:00+09:00"}, report["window"]
        )
        self.assertEqual("2026-12-02T23:52:00+09:00", report["generated_at"])
        self.assertEqual(
            ["R1", "R2", "Q1", "Q2", "Q3", "Q4", "F1", "F2", "V1"], list(report["metrics"])
        )
        source = report["sources"][0]
        self.assertEqual("github_api", source["id"])
        # Run before the JST day ended -> partial, never "complete".
        self.assertEqual("partial", source["coverage"])
        for value in report["metrics"].values():
            self.assertIn(value["status"], {"MEASURED", "UNKNOWN", "NOT_APPLICABLE", "PENDING"})

    def test_only_get_requests_and_pagination_stops(self):
        _, transport = run()
        self.assertTrue(all(method == "GET" for method, _, _ in transport.calls))
        pull_pages = [p["page"] for m, path, p in transport.calls if path == f"{REPO_PATH}/pulls"]
        # Stops after the page whose last item is older than the Q1 cohort start
        # (page 6 is strict in the fixture and would raise).
        self.assertEqual([1, 2, 3, 4, 5], pull_pages)

    def test_unknown_metrics_carry_reason_not_zero(self):
        report, _ = run()
        for key in ("R2",):
            metric = report["metrics"][key]
            self.assertEqual("UNKNOWN", metric["status"])
            self.assertTrue(metric["reason"])
            self.assertNotIn("value", metric)


class VolumeAndQualityTest(unittest.TestCase):
    def test_provisional_run_excludes_merges_after_as_of(self):
        v1 = run(now="2026-12-02T14:52:00Z")[0]["metrics"]["V1"]
        self.assertEqual(2, v1["value"])  # #105 (23:59:59 JST) is not yet observable

    def test_v1_jst_boundary_and_duplicate_pr(self):
        v1 = run()[0]["metrics"]["V1"]
        # #103 merged at 00:00:00 JST (included), #105 at 23:59:59 JST (included),
        # #104 at next day 00:00 JST (excluded), #102 at 23:59 the day before (excluded),
        # #101 closed without merge, #106 listed twice across pages.
        self.assertEqual("MEASURED", v1["status"])
        self.assertEqual(3, v1["value"])
        self.assertEqual({"feat": 1, "fix": 1, "unknown": 1}, v1["breakdown"])
        self.assertEqual(3, len(v1["evidence"]))

    def test_q1_cohort_and_lower_bound(self):
        q1 = run()[0]["metrics"]["Q1"]
        self.assertEqual("MEASURED", q1["status"])
        self.assertEqual((1, 2), (q1["numerator"], q1["denominator"]))
        self.assertEqual(0.5, q1["value"])
        self.assertEqual([90], q1["breakdown"]["regressed"])
        self.assertEqual({"90": [103]}, q1["detail"]["fixed_by"])
        self.assertEqual([102, 106], q1["detail"]["unknown_block_prs_in_observation"])
        self.assertTrue(q1["detail"]["numerator_is_lower_bound"])

    def test_q1_pending_when_observation_incomplete(self):
        # At 14:00 JST the #91 window (ends 19:00 JST) is still open.
        q1 = run(now="2026-12-02T05:00:00Z")[0]["metrics"]["Q1"]
        self.assertEqual([91], q1["detail"]["pending"])
        self.assertEqual((1, 1), (q1["numerator"], q1["denominator"]))

    def test_q1_pending_status_when_nothing_complete(self):
        q1 = run(now="2026-12-02T01:00:00Z")[0]["metrics"]["Q1"]
        self.assertEqual("PENDING", q1["status"])
        self.assertEqual([90, 91], q1["detail"]["pending"])
        self.assertNotIn("value", q1)

    def test_q1_fix_of_matching_cohort_pr_has_no_unmatched(self):
        # #103 is a regression fix with fix_of: #90, a merged PR in range (#1808).
        q1 = run()[0]["metrics"]["Q1"]
        self.assertEqual({"90": [103]}, q1["detail"]["fixed_by"])
        self.assertEqual({}, q1["detail"]["fix_of_unmatched"])
        self.assertIn("fix_of_unmatched_note", q1["detail"])

    def _q1_prs(self, fix_of, fix_cause="regression"):
        def pr(number, merged, block):
            ts = dm.parse_ts(merged)
            return dm.PR(number, f"pr {number}", "", f"https://example/{number}", ts, ts, None, block)

        feat = {"type": "feat", "fix_of": []}
        return [
            pr(10, "2026-11-25T03:00:00Z", feat),
            pr(11, "2026-11-25T04:00:00Z", feat),
            pr(20, "2026-11-27T03:00:00Z", {"type": "fix", "fix_cause": fix_cause, "fix_of": fix_of}),
        ]

    def _q1(self, prs):
        start = dm.parse_ts("2026-11-24T15:00:00Z")
        return dm.metric_q1(prs, start, dm.parse_ts("2026-11-25T15:00:00Z"), dm.parse_ts("2026-12-03T15:00:00Z"))

    def test_q1_fix_of_issue_number_is_reported_without_changing_value(self):
        # fix_of: #1804 style mistake — an Issue number, not a merged PR (#1808).
        base = self._q1(self._q1_prs([]))
        q1 = self._q1(self._q1_prs([1804, 10, 9]))
        self.assertEqual({"20": [9, 1804]}, q1["detail"]["fix_of_unmatched"])
        self.assertEqual((1, 2), (q1["numerator"], q1["denominator"]))
        self.assertEqual({"10": [20]}, q1["detail"]["fixed_by"])
        only_issue = self._q1(self._q1_prs([1804]))
        self.assertEqual({"20": [1804]}, only_issue["detail"]["fix_of_unmatched"])
        for key in ("status", "value", "numerator", "denominator", "breakdown"):
            self.assertEqual(base[key], only_issue[key], key)
        for key in ("fixed_by", "numerator_is_lower_bound"):
            self.assertEqual(base["detail"][key], only_issue["detail"][key], key)

    def test_q1_fix_of_unmatched_note_lists_three_causes_in_order(self):
        # Real data (#443, #1547, ...) were PRs merged before the cohort, so the
        # note names that first, then an unmerged PR, then an Issue number (#1810).
        note = self._q1(self._q1_prs([]))["detail"]["fix_of_unmatched_note"]
        positions = [note.find(w) for w in ("cohort より前", "未 merge", "Issue 番号")]
        self.assertNotIn(-1, positions, note)
        self.assertEqual(sorted(positions), positions, note)
        self.assertIn("回帰の数には入れていない", note)

    def test_q1_fix_of_unmatched_ignores_fixes_not_counted_in_q1(self):
        q1 = self._q1(self._q1_prs([1804], fix_cause="review_followup"))
        self.assertEqual({}, q1["detail"]["fix_of_unmatched"])
        self.assertEqual(0, q1["numerator"])

    def test_q2_formal_and_verdict_with_review_dedup(self):
        q2 = run()[0]["metrics"]["Q2"]
        self.assertEqual("MEASURED", q2["status"])
        self.assertEqual(2, q2["value"])
        self.assertEqual({"formal": 1, "verdict": 1, "total": 2}, q2["breakdown"]["per_pr"]["105"])
        self.assertEqual(1, q2["breakdown"]["prs_with_changes"])
        self.assertEqual((1, 3), (q2["numerator"], q2["denominator"]))

    def test_q2_permission_denied_is_unknown(self):
        fx = load_fixture()
        fx["responses"][f"{REPO_PATH}/pulls/106/reviews"] = {"error": 403}
        report, _ = run(fx)
        q2 = report["metrics"]["Q2"]
        self.assertEqual("UNKNOWN", q2["status"])
        self.assertIn("106", q2["reason"])
        self.assertEqual("UNKNOWN", q2["partial"]["per_pr"]["106"])
        self.assertNotIn("value", q2)
        self.assertIn({"path": f"{REPO_PATH}/pulls/106/reviews", "status": 403}, report["sources"][0]["errors"])

    def test_q3_attempt_and_pr_units(self):
        q3 = run()[0]["metrics"]["Q3"]
        # The basic fixture's runs carry no workflow path / name, so no merge gate
        # check can be found: UNKNOWN with a reason, never silently all-aux (#1313).
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertIn("gate workflow", q3["reason"])
        self.assertNotIn("value", q3)
        # Run 500 predates the PR and is ignored; run 501 attempt 1 failed then passed.
        per_pr = q3["partial"]["per_pr"]["105"]
        self.assertEqual(
            {"attempts": 3, "failed_attempts": 2, "unfinished_attempts": 0},
            {k: per_pr[k] for k in ("attempts", "failed_attempts", "unfinished_attempts")},
        )
        self.assertEqual(per_pr["attempts"], per_pr["aux"]["attempts"])
        self.assertEqual(4, q3["partial"]["attempts"])
        self.assertEqual(2, q3["partial"]["failed_attempts"])
        self.assertEqual(1, q3["partial"]["prs_with_failure"])

    def test_q3_missing_runs_is_unknown(self):
        fx = load_fixture()
        del fx["responses"][f"{REPO_PATH}/actions/runs?branch=misc"]
        q3 = run(fx)[0]["metrics"]["Q3"]
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertIn("106", q3["reason"])

    def test_r2_unknown_and_q4_measured_zero(self):
        metrics = run()[0]["metrics"]
        self.assertIn("#1144", metrics["R2"]["reason"])
        # No 🌊ナギ registrations in the shared fixture: a measured zero.
        self.assertEqual("MEASURED", metrics["Q4"]["status"])
        self.assertEqual(0, metrics["Q4"]["value"])


class FlowAndReachTest(unittest.TestCase):
    def test_f1_lead_time_from_handoff(self):
        f1 = run()[0]["metrics"]["F1"]
        self.assertEqual("MEASURED", f1["status"])
        b = f1["breakdown"]
        self.assertEqual(2, b["n"])
        self.assertEqual(10.5, b["median"])
        self.assertEqual(16.0, b["p90"])
        self.assertEqual({"handoff_not_found": [106]}, b["excluded"])
        self.assertEqual(1, b["excluded_count"])
        self.assertEqual("comment 9000000001", b["per_pr"]["105"]["source"])
        # Latest handoff created before the PR opened (not the later re-post, not prose
        # without "Status:"); a bulleted conditional handoff is kept with its kind.
        self.assertEqual("comment 2", b["per_pr"]["103"]["source"])
        self.assertEqual("READY_AFTER_PREFLIGHT", b["per_pr"]["103"]["kind"])
        self.assertEqual("READY_FOR_IMPLEMENTATION", b["per_pr"]["105"]["kind"])
        self.assertEqual({"READY_AFTER_PREFLIGHT": 1, "READY_FOR_IMPLEMENTATION": 1}, b["handoff_kinds"])
        self.assertEqual(1.5, b["handoff_to_pr_open_median"])

    def test_f2_idle_minutes_from_index_history(self):
        f2 = run()[0]["metrics"]["F2"]
        self.assertEqual("MEASURED", f2["status"])
        self.assertEqual({"KAI": 540.0, "SORA_SCHEDULED": 360.0}, f2["breakdown"]["per_worker_idle_minutes"])
        self.assertEqual([10, 11, 12], f2["breakdown"]["revisions"])
        self.assertEqual("2026-12-03T00:00:00+09:00", f2["breakdown"]["observed_until"])

    def test_f2_provisional_observes_until_now(self):
        f2 = run(now="2026-12-02T14:52:00Z")[0]["metrics"]["F2"]
        self.assertEqual("2026-12-02T23:52:00+09:00", f2["breakdown"]["observed_until"])

    def test_f2_history_hole_is_unknown(self):
        fx = load_fixture()
        pages = fx["responses"][f"{REPO_PATH}/issues/738/comments"]["pages"]
        pages[0] = [c for c in pages[0] if c["id"] != 71]
        pages[0].append({"id": 70, "created_at": "2026-12-01T11:00:00Z", "body": "plain text"})
        f2 = run(fx)[0]["metrics"]["F2"]
        self.assertEqual("UNKNOWN", f2["status"])
        self.assertIn("穴", f2["reason"])

    def test_f2_malformed_publication_in_window_is_unknown(self):
        fx = load_fixture()
        pages = fx["responses"][f"{REPO_PATH}/issues/738/comments"]["pages"]
        pages[1][0] = dict(pages[1][0], body="WORKER_QUEUE_INDEX_V1 revision 11\n```json\n{broken\n```\n")
        f2 = run(fx)[0]["metrics"]["F2"]
        self.assertEqual("UNKNOWN", f2["status"])

    def test_r1_declared_vs_verified(self):
        r1 = run()[0]["metrics"]["R1"]
        self.assertEqual("MEASURED", r1["status"])
        features = r1["breakdown"]["features"]
        self.assertEqual(["#200 S1", "#201"], list(features))
        self.assertEqual("L4", features["#200 S1"]["dod_target"])
        self.assertEqual("L3", features["#200 S1"]["dod_claimed"])
        self.assertEqual("L5-R", features["#200 S1"]["dod_verified"])
        self.assertEqual(
            [{"level": "L4", "evidence": "run-123"}, {"level": "L5-R", "evidence": "https://example.test/shot"}],
            features["#200 S1"]["verified"],
        )  # the duplicated L5-R line is counted once
        self.assertIsNone(features["#201"]["dod_verified"])
        self.assertEqual((1, 2), (r1["numerator"], r1["denominator"]))
        self.assertEqual([106], r1["breakdown"]["unknown_prs"])


    def test_f1_cited_handoff_after_pr_open_falls_back(self):
        fx = load_fixture()
        route = fx["responses"][f"{REPO_PATH}/issues/comments/9000000001"]["json"]
        route["created_at"] = "2026-12-02T02:00:00Z"  # after #105 opened (01:00Z)
        fx["responses"][f"{REPO_PATH}/issues/200"] = {"json": {"created_at": "2026-12-01T00:00:00Z", "body": "x"}}
        f1 = run(fx)[0]["metrics"]["F1"]
        self.assertIn(105, f1["breakdown"]["excluded"]["handoff_not_found"])

    def test_f1_long_comment_id_is_accepted(self):
        fx = load_fixture()
        responses = fx["responses"]
        responses[f"{REPO_PATH}/issues/comments/1234567890123"] = responses.pop(f"{REPO_PATH}/issues/comments/9000000001")
        body_pages = responses[f"{REPO_PATH}/pulls"]["pages"]
        for page in body_pages:
            for item in page:
                if item["number"] == 105:
                    item["body"] = item["body"].replace("9000000001", "1234567890123")
        f1 = run(fx)[0]["metrics"]["F1"]
        self.assertEqual("comment 1234567890123", f1["breakdown"]["per_pr"]["105"]["source"])


class FailureAndEdgeTest(unittest.TestCase):
    def test_pull_listing_failure_marks_unknown_not_zero(self):
        fx = load_fixture()
        fx["responses"][f"{REPO_PATH}/pulls"] = {"error": 403}
        report, _ = run(fx)
        for key in ("V1", "Q1", "Q2", "Q3", "F1", "R1"):
            self.assertEqual("UNKNOWN", report["metrics"][key]["status"], key)
            self.assertNotIn("value", report["metrics"][key])
        self.assertEqual("unknown", report["sources"][0]["coverage"])

    def test_day_without_merges(self):
        fx = load_fixture()
        fx["date"] = "2026-11-28"
        fx["responses"][f"{REPO_PATH}/pulls"]["strict_pages"] = False
        report, _ = run(fx, now="2026-11-29T03:00:00Z")
        metrics = report["metrics"]
        self.assertEqual(("MEASURED", 0), (metrics["V1"]["status"], metrics["V1"]["value"]))
        self.assertEqual("NOT_APPLICABLE", metrics["F1"]["status"])
        self.assertEqual("NOT_APPLICABLE", metrics["R1"]["status"])

    def test_final_report_after_day_end_has_complete_coverage(self):
        fx = load_fixture()
        report, _ = run(fx)
        self.assertEqual("complete", report["sources"][0]["coverage"])
        self.assertEqual("2026-12-03T00:00:00+09:00", report["sources"][0]["as_of"])


class AccuracyFixTest(unittest.TestCase):
    """#1213 (M2.1): F2 targets, R1 cutoff, index authors, Q2/Q3 edges."""

    # -- F2: target workers ---------------------------------------------------

    def _with_unassigned_worker(self):
        fx = load_fixture()
        for comment in _index_comments(fx):
            if "revision" not in comment["body"]:
                continue
            head, rest = comment["body"].split("```json\n", 1)
            payload, tail = rest.split("\n```", 1)
            data = json.loads(payload)
            data["workers"]["ANTIGRAVITY_LOCAL"] = {"review_prs": [], "now": [], "next": [], "reserve": []}
            comment["body"] = head + "```json\n" + json.dumps(data) + "\n```" + tail
        return fx

    def test_f2_default_targets_only_workers_with_items(self):
        f2 = run(self._with_unassigned_worker())[0]["metrics"]["F2"]
        self.assertEqual("MEASURED", f2["status"])
        b = f2["breakdown"]
        self.assertEqual("assigned_in_window", b["worker_selection"])
        self.assertEqual(["KAI", "SORA_SCHEDULED"], b["target_workers"])
        # Every worker is still listed; the unassigned one is excluded from value.
        self.assertEqual(
            {"ANTIGRAVITY_LOCAL": 1440.0, "KAI": 540.0, "SORA_SCHEDULED": 360.0}, b["per_worker_idle_minutes"]
        )
        self.assertEqual(["ANTIGRAVITY_LOCAL"], list(b["excluded_workers"]))
        self.assertIn("割当なし", b["excluded_workers"]["ANTIGRAVITY_LOCAL"])
        self.assertEqual(900.0, f2["value"])

    def test_f2_workers_argument_selects_value(self):
        f2 = run(self._with_unassigned_worker(), workers=["KAI"])[0]["metrics"]["F2"]
        b = f2["breakdown"]
        self.assertEqual("argument", b["worker_selection"])
        self.assertEqual(540.0, f2["value"])
        self.assertEqual({"ANTIGRAVITY_LOCAL", "SORA_SCHEDULED"}, set(b["excluded_workers"]))
        self.assertEqual(3, len(b["per_worker_idle_minutes"]))

    def test_f2_unknown_requested_worker_is_unknown_not_zero(self):
        f2 = run(workers=["KAI", "NOBODY"])[0]["metrics"]["F2"]
        self.assertEqual("UNKNOWN", f2["status"])
        self.assertIn("NOBODY", f2["reason"])
        self.assertNotIn("value", f2)

    def test_cli_parses_workers_and_authors(self):
        args = dm._parse_args(
            ["--date", "2026-12-02", "--workers", "KAI, SORA_SCHEDULED,KAI", "--index-authors", "lin-bot"]
        )
        self.assertEqual(["KAI", "SORA_SCHEDULED"], args.workers)
        self.assertEqual(["lin-bot"], args.index_authors)
        self.assertIsNone(dm._parse_args(["--date", "2026-12-02"]).workers)

    # -- R1: DOD_VERIFIED posted by as_of ---------------------------------------

    def test_r1_ignores_proofs_after_as_of_and_without_timestamp(self):
        r1 = run()[0]["metrics"]["R1"]
        b = r1["breakdown"]
        self.assertEqual("2026-12-03T00:00:00+09:00", b["verified_cutoff"])
        self.assertEqual(1, b["ignored_posts_after_cutoff"])  # L6 posted 01:00 JST next day
        self.assertEqual(1, b["ignored_posts_without_timestamp"])
        self.assertEqual("L5-R", b["features"]["#200 S1"]["dod_verified"])  # not L6
        self.assertIsNone(b["features"]["#201"]["dod_verified"])

    def test_r1_final_is_stable_when_rerun_later(self):
        first = run(now="2026-12-03T00:30:00Z")[0]["metrics"]["R1"]
        later = run(now="2026-12-10T00:00:00Z")[0]["metrics"]["R1"]
        self.assertEqual(first, later)

    def test_r1_cutoff_boundary(self):
        fx = load_fixture()
        comments = fx["responses"][f"{REPO_PATH}/issues/200/comments"]["pages"][0]
        comments[0]["created_at"] = "2026-12-02T15:00:00Z"  # exactly as_of -> counted
        comments[1]["created_at"] = "2026-12-02T15:00:01Z"  # 1s later -> not counted
        b = run(fx)[0]["metrics"]["R1"]["breakdown"]
        levels = [v["level"] for v in b["features"]["#200 S1"]["verified"]]
        self.assertEqual(["L4", "L5-R"], levels)
        self.assertEqual(1, b["ignored_posts_after_cutoff"])

    def test_r1_review_uses_submitted_at(self):
        fx = load_fixture()
        fx["responses"][f"{REPO_PATH}/pulls/105/reviews"]["pages"][0].append(
            {"id": 5, "state": "COMMENTED", "submitted_at": "2026-12-02T10:00:00Z",
             "body": "DOD_VERIFIED: L5 feature=#200 S1 evidence=review-shot"}
        )
        features = run(fx)[0]["metrics"]["R1"]["breakdown"]["features"]
        self.assertEqual("L5", features["#200 S1"]["dod_verified"])

    # -- #738 index authors -----------------------------------------------------

    def test_index_authors_default_is_unverified_note(self):
        report, _ = run()
        self.assertIn("投稿者未検証", report["sources"][0]["note"])
        self.assertFalse(report["metrics"]["F2"]["breakdown"]["index_authors_verified"])

    def test_forged_index_without_allow_list_breaks_history(self):
        fx = load_fixture()
        _set_index_author(fx, "lin-bot")
        fx["responses"][INDEX_PATH]["pages"][1].insert(1, _forged_index(99, "2026-12-02T03:00:00Z", "mallory"))
        self.assertEqual("UNKNOWN", run(fx)[0]["metrics"]["F2"]["status"])

    def test_index_authors_ignore_other_posters_and_report_count(self):
        baseline = run()[0]["metrics"]["F2"]
        fx = load_fixture()
        _set_index_author(fx, "lin-bot")
        fx["responses"][INDEX_PATH]["pages"][1].insert(1, _forged_index(99, "2026-12-02T03:00:00Z", "mallory"))
        report, _ = run(fx, index_authors=["lin-bot"])
        f2 = report["metrics"]["F2"]
        self.assertEqual("MEASURED", f2["status"])
        self.assertEqual(baseline["value"], f2["value"])
        self.assertEqual([10, 11, 12], f2["breakdown"]["revisions"])
        self.assertTrue(f2["breakdown"]["index_authors_verified"])
        source = report["sources"][0]
        self.assertIn(
            {"path": INDEX_PATH, "status": "index_author_not_allowed", "count": 1}, source["errors"]
        )
        self.assertNotIn("投稿者未検証", source["note"])
        # Filtering is not a fetch failure: coverage stays complete.
        self.assertEqual("complete", source["coverage"])

    def test_index_authors_reject_posts_without_user(self):
        fx = load_fixture()  # fixture index comments carry no ``user``
        f2 = run(fx, index_authors=["lin-bot"])[0]["metrics"]["F2"]
        self.assertEqual("UNKNOWN", f2["status"])  # nothing accepted -> history hole, not 0

    # -- Q2 / Q3 ------------------------------------------------------------------

    def test_q2_not_applicable_without_merges(self):
        fx = load_fixture()
        fx["date"] = "2026-11-28"
        fx["responses"][f"{REPO_PATH}/pulls"]["strict_pages"] = False
        q2 = run(fx, now="2026-11-29T03:00:00Z")[0]["metrics"]["Q2"]
        self.assertEqual("NOT_APPLICABLE", q2["status"])
        self.assertNotIn("value", q2)

    def test_q2_verdict_line_in_backticks(self):
        for body in (
            "## 技術判定: `CHANGES_REQUIRED`",
            "技術判定： ``CHANGES_REQUIRED``（P1 1件）",
            "Verdict: **`REQUEST_CHANGES`**",
        ):
            self.assertTrue(dm._VERDICT_RE.search(body), body)
        self.assertIsNone(dm._VERDICT_RE.search("## 技術判定: `PASS_WITH_SCOPE`"))

    def test_q2_verdict_line_with_qualifier(self):
        # #2006: ⭐️ミナ's Design Gate verdict was not counted in Q2.
        for body in (
            "## Design / UX 判定: CHANGES_REQUIRED",
            "Design / UX 判定：**CHANGES_REQUIRED**",
            "レビュー本文\n\n## Design / UX 判定: CHANGES_REQUIRED\n\n- P1 ...",
        ):
            self.assertTrue(dm._VERDICT_RE.search(body), body)
        for body in (
            "本判定が CHANGES_REQUIRED の間は Design Gate 未通過。",
            "## Design / UX 判定: PASS_WITH_SCOPE",
            "前回の判定は CHANGES_REQUIRED だった。",
        ):
            self.assertIsNone(dm._VERDICT_RE.search(body), body)

    def test_q3_created_filter_same_result_fewer_calls(self):
        def with_old_runs():
            fx = load_fixture()
            route = fx["responses"][f"{REPO_PATH}/actions/runs?branch=feat-200"]
            old = [
                {"id": 400 + i, "head_branch": "feat-200", "created_at": f"2026-11-2{i}T00:00:00Z",
                 "run_attempt": 1, "conclusion": "failure"}
                for i in range(4)
            ]
            # A reused branch name: older runs fill later pages (newest first).
            runs = [item for page in route["pages"] for item in page] + old
            route["pages"] = [runs[i : i + 2] for i in range(0, len(runs), 2)]
            return fx

        runs_path = f"{REPO_PATH}/actions/runs"
        new_report, new_t = run(with_old_runs())
        old_report, old_t = run(with_old_runs(), transport_cls=IgnoresCreatedTransport)
        self.assertEqual(old_report["metrics"]["Q3"], new_report["metrics"]["Q3"])
        new_calls = [p for _, path, p in new_t.calls if path == runs_path]
        old_calls = [p for _, path, p in old_t.calls if path == runs_path]
        self.assertLess(len(new_calls), len(old_calls))
        self.assertTrue(all(p["created"].startswith(">=") for p in new_calls))
        self.assertIn({"branch": "feat-200", "created": ">=2026-12-02", "per_page": 2, "page": 1}, new_calls)


class BlockParsingTest(unittest.TestCase):
    def test_block_fields(self):
        body = "x\n<!-- dev-metrics-v1\ntype: fix\nfeature: #1143 B1, #1144   # comment\ndod_target: L4\ndod_claimed: L3\nfix_of: #1157\nfix_cause: defect\n-->"
        block = dm.parse_block(body)
        self.assertEqual("fix", block["type"])
        self.assertEqual(["#1143 B1", "#1144"], block["features"])
        self.assertEqual(("L4", "L3"), (block["dod_target"], block["dod_claimed"]))
        self.assertEqual([1157], block["fix_of"])
        self.assertEqual("defect", block["fix_cause"])

    def test_unfilled_template_is_unknown(self):
        body = "<!-- dev-metrics-v1\ntype: feat | fix | test\nfix_cause: regression | defect\n-->"
        block = dm.parse_block(body)
        self.assertEqual("unknown", block["type"])

    def test_missing_or_ambiguous_block(self):
        self.assertIsNone(dm.parse_block(None))
        self.assertIsNone(dm.parse_block("no block"))
        two = "<!-- dev-metrics-v1\ntype: feat\n-->\n<!-- dev-metrics-v1\ntype: fix\n-->"
        self.assertIsNone(dm.parse_block(two))
        dup = "<!-- dev-metrics-v1\ntype: feat\ntype: fix\n-->"
        self.assertIsNone(dm.parse_block(dup))

    def test_fix_without_cause_is_unknown_cause(self):
        block = dm.parse_block("<!-- dev-metrics-v1\ntype: fix\nfix_of: #1\n-->")
        self.assertEqual("unknown", block["fix_cause"])


class FencedBlockParsingTest(unittest.TestCase):
    """#1839: a ```dev-metrics-v1 code fence is read like the HTML comment form."""

    FIELDS = (
        "type: fix\n"
        "feature: #1143 B1, #1144   # comment\n"
        "handoff: 8124385003          # 依頼元\n"
        "dod_target: L4\n"
        "dod_claimed: L3\n"
        "fix_of: #1157\n"
        "fix_cause: defect\n"
    )

    def html(self, fields=None):
        return f"<!-- dev-metrics-v1\n{fields or self.FIELDS}-->"

    def fence(self, fields=None, ticks="```", info="dev-metrics-v1"):
        return f"{ticks}{info}\n{fields or self.FIELDS}{ticks}"

    def test_fence_equals_html_comment(self):
        expected = dm.parse_block("本文\n" + self.html() + "\n後ろ")
        self.assertIsNotNone(expected)
        self.assertEqual(expected, dm.parse_block("本文\n" + self.fence() + "\n後ろ"))
        self.assertEqual("8124385003", expected["handoff"])

    def test_fence_variants(self):
        expected = dm.parse_block(self.html())
        # Space before the info string, longer fence, trailing spaces, CRLF.
        self.assertEqual(expected, dm.parse_block(self.fence(info=" dev-metrics-v1 ")))
        self.assertEqual(expected, dm.parse_block(self.fence(ticks="````") + "   "))
        self.assertEqual(expected, dm.parse_block(self.fence().replace("\n", "\r\n")))
        # A shorter backtick line does not close a longer fence.
        body = "````dev-metrics-v1\n" + self.FIELDS + "```\n````"
        self.assertEqual(expected, dm.parse_block(body))

    def test_both_forms_or_two_fences_are_ambiguous(self):
        self.assertIsNone(dm.parse_block(self.html() + "\n\n" + self.fence()))
        self.assertIsNone(dm.parse_block(self.fence() + "\n\n" + self.fence("type: feat\n")))

    def test_unclosed_fence_is_ambiguous(self):
        self.assertIsNone(dm.parse_block("```dev-metrics-v1\ntype: feat\n"))

    def test_html_comment_inside_text_fence_counts_once(self):
        # #1851 spec 2 / AC3: an HTML comment block inside a fence is an
        # example, so it is no longer counted at all (was: counted once).
        body = "例:\n```text\n" + self.html() + "\n```\n"
        self.assertIsNone(dm.parse_block(body))

    def test_other_info_string_fence_is_not_read(self):
        self.assertIsNone(dm.parse_block("```yaml\ntype: feat\ndod_target: L4\n```"))
        self.assertIsNone(dm.parse_block("```dev-metrics-v2\ntype: feat\n```"))
        self.assertIsNone(dm.parse_block("```text\ntype: feat\n```"))

    def test_metrics_fence_inside_other_fence_is_not_read(self):
        body = "````markdown\n" + self.fence() + "\n````"
        self.assertIsNone(dm.parse_block(body))


class CommonMarkFenceTest(unittest.TestCase):
    """#1849: fences follow CommonMark (tildes, 0-3 spaces of indent)."""

    FIELDS = FencedBlockParsingTest.FIELDS
    html = FencedBlockParsingTest.html
    fence = FencedBlockParsingTest.fence

    def test_metrics_fence_inside_tilde_fence_is_example(self):
        # AC1 / #1841 P3-1. Before #1849 only backtick fences were seen, so
        # this body returned the dict (the inner ```dev-metrics-v1 was read).
        body = "例:\n~~~text\n" + self.fence() + "\n~~~\n"
        self.assertIsNone(dm.parse_block(body))
        self.assertIsNone(dm.parse_block("~~~\n" + self.fence() + "\n~~~"))

    def test_indented_fence_is_read(self):
        # AC2 / #1841 P3-2: 1-3 spaces before the fence are allowed.
        expected = dm.parse_block(self.html())
        for indent in (" ", "  ", "   "):
            body = f"{indent}```dev-metrics-v1\n{self.FIELDS}{indent}```"
            self.assertEqual(expected, dm.parse_block(body), repr(indent))
        # The closing line may be indented differently from the opening.
        self.assertEqual(expected, dm.parse_block(f"  ```dev-metrics-v1\n{self.FIELDS}```"))

    def test_tilde_metrics_fence_equals_backtick(self):
        # AC3.
        expected = dm.parse_block(self.fence())
        self.assertIsNotNone(expected)
        self.assertEqual(expected, dm.parse_block(self.fence(ticks="~~~")))
        self.assertEqual(expected, dm.parse_block(self.fence(ticks="~~~~", info=" dev-metrics-v1 ")))
        # A tilde fence's info string may contain backticks (it is still not ours).
        self.assertIsNone(dm.parse_block("~~~`dev-metrics-v1`\ntype: feat\n~~~"))

    def test_closing_needs_the_same_character(self):
        # AC4: ``` does not close ~~~, and ~~~ does not close ```.
        inner_backticks = "~~~text\n```\n" + self.fence() + "\n~~~"
        # The first ``` line is fence content, so the metrics fence stays an example.
        self.assertIsNone(dm.parse_block(inner_backticks))
        unclosed_tilde = "~~~dev-metrics-v1\n" + self.FIELDS + "```\n"
        self.assertIsNone(dm.parse_block(unclosed_tilde))  # unclosed -> ambiguous
        expected = dm.parse_block(self.html())
        tilde_then_close = "~~~dev-metrics-v1\n" + self.FIELDS + "```\n~~~"
        block = dm.parse_block(tilde_then_close)
        self.assertEqual(expected, block)  # the ``` line has no colon, so fields are equal
        self.assertIsNone(dm.parse_block("```dev-metrics-v1\n" + self.FIELDS + "~~~\n"))
        # A shorter tilde line does not close a longer tilde fence.
        self.assertEqual(expected, dm.parse_block("~~~~dev-metrics-v1\n" + self.FIELDS + "~~~\n~~~~"))

    def test_four_space_indent_is_not_a_fence(self):
        # AC4 / spec 5: indented code.
        self.assertIsNone(dm.parse_block(f"    ```dev-metrics-v1\n{self.FIELDS}    ```"))
        # A 4-space indented line does not close an open fence either.
        expected = dm.parse_block(self.html())
        body = "```dev-metrics-v1\n" + self.FIELDS + "    ```\n```"
        self.assertEqual(expected, dm.parse_block(body))
        # A 4-space indented "fence" does not hide a following real block.
        self.assertEqual(expected, dm.parse_block("    ~~~text\n\n" + self.fence()))


class HtmlCommentInsideFenceTest(unittest.TestCase):
    """#1851: an HTML comment block inside a code fence is an example."""

    FIELDS = FencedBlockParsingTest.FIELDS
    html = FencedBlockParsingTest.html
    EXAMPLE = "<!-- dev-metrics-v1\ntype: feat | fix | test\ndod_target: L4\n-->"

    def test_example_in_backtick_fence_and_real_block_outside(self):
        # AC1. Before #1851 the example was counted too, so this was None.
        expected = dm.parse_block(self.html())
        self.assertIsNotNone(expected)
        body = "書き方:\n```text\n" + self.EXAMPLE + "\n```\n\n" + self.html()
        self.assertEqual(expected, dm.parse_block(body))
        # The real block may also come before the example.
        body = self.html() + "\n\n```text\n" + self.EXAMPLE + "\n```\n"
        self.assertEqual(expected, dm.parse_block(body))
        # A fence with no info string, a longer fence and CRLF behave the same.
        self.assertEqual(expected, dm.parse_block("```\n" + self.EXAMPLE + "\n```\n" + self.html()))
        self.assertEqual(expected, dm.parse_block("````md\n" + self.EXAMPLE + "\n```\n````\n" + self.html()))
        crlf = ("```text\n" + self.EXAMPLE + "\n```\n" + self.html()).replace("\n", "\r\n")
        self.assertEqual(dm.parse_block(self.html().replace("\n", "\r\n")), dm.parse_block(crlf))

    def test_example_in_tilde_fence_and_real_block_outside(self):
        # AC2.
        expected = dm.parse_block(self.html())
        body = "~~~text\n" + self.EXAMPLE + "\n~~~\n" + self.html()
        self.assertEqual(expected, dm.parse_block(body))
        # Indented (0-3 spaces) tilde fence.
        body = "   ~~~\n" + self.EXAMPLE + "\n   ~~~\n" + self.html()
        self.assertEqual(expected, dm.parse_block(body))

    def test_example_only_is_none(self):
        # AC3.
        self.assertIsNone(dm.parse_block("```text\n" + self.html() + "\n```"))
        self.assertIsNone(dm.parse_block("~~~\n" + self.html() + "\n~~~"))
        # The example inside a ```dev-metrics-v1 fence is not counted either
        # (spec 3): the fence itself is the one block.
        fenced = "```dev-metrics-v1\n" + self.FIELDS + "<!-- dev-metrics-v1 -->\n```"
        block = dm.parse_block(fenced)
        self.assertIsNotNone(block)
        self.assertEqual("fix", block["type"])

    def test_unclosed_fence_hides_the_rest(self):
        # AC4 / spec 4: an unclosed fence runs to the end of the body.
        self.assertIsNone(dm.parse_block("```text\n例\n\n" + self.html()))
        self.assertIsNone(dm.parse_block("~~~\n例\n" + self.html()))
        # A real block before the unclosed fence is still counted.
        expected = dm.parse_block(self.html())
        self.assertEqual(expected, dm.parse_block(self.html() + "\n```text\n" + self.EXAMPLE))

    def test_four_space_indent_is_not_a_fence(self):
        # AC4: 4-space indented ```text is indented code, not a fence.
        expected = dm.parse_block(self.html())
        self.assertEqual(expected, dm.parse_block("    ```text\n\n" + self.html()))
        self.assertEqual(expected, dm.parse_block("    ```text\n" + self.html() + "\n    ```"))


HANDOFF_FIXTURE = Path(__file__).parent / "fixtures" / "dev_metrics" / "scenario_handoff_field.json"


def run_f1_handoff(mutate=None):
    fx = _add_q4_route(json.loads(HANDOFF_FIXTURE.read_text(encoding="utf-8")))
    if mutate:
        mutate(fx)
    reader = dm.Reader(FakeTransport(fx["responses"]), fx["repo"], per_page=fx["per_page"])
    start, _ = dm.day_window(date.fromisoformat(fx["date"]))
    prs = dm.fetch_merged_prs(reader, start)
    return dm.metric_f1(reader, prs), reader


class HandoffFieldTest(unittest.TestCase):
    """#1246 (#1207 M2.2): F1 reads the block ``handoff:`` field first."""

    def test_parse_handoff_field_values(self):
        self.assertEqual(("comment", "7338781026"), dm.parse_handoff_field("7338781026"))
        self.assertEqual(("comment", "7338781026"), dm.parse_handoff_field("7338781026（READY handoff）"))
        self.assertEqual(("issue", 1234), dm.parse_handoff_field("issue#1234"))
        self.assertEqual(("issue", 1234), dm.parse_handoff_field("Issue #1234"))
        self.assertEqual(("none", "Owner の直接指示"), dm.parse_handoff_field("none（Owner の直接指示）"))
        self.assertEqual(("none", "hotfix"), dm.parse_handoff_field("none (hotfix)"))
        self.assertEqual(("none", "理由なし"), dm.parse_handoff_field("none"))
        self.assertEqual(("missing", None), dm.parse_handoff_field(None))
        self.assertEqual(("missing", None), dm.parse_handoff_field("  "))
        for bad in ("see above", "#1234", "12345", "nonexistent", "7338781026x"):
            self.assertEqual("invalid", dm.parse_handoff_field(bad)[0], bad)

    def test_block_keeps_handoff_and_strips_trailing_comment(self):
        block = dm.parse_block("<!-- dev-metrics-v1\ntype: feat\nhandoff: 7338781026          # 依頼元\n-->")
        self.assertEqual("7338781026", block["handoff"])
        block = dm.parse_block("<!-- dev-metrics-v1\ntype: feat\nhandoff: issue#1251\n-->")
        self.assertEqual("issue#1251", block["handoff"])
        self.assertIsNone(dm.parse_block("<!-- dev-metrics-v1\ntype: feat\n-->")["handoff"])

    def test_field_comment_and_issue_are_used_first(self):
        f1, _ = run_f1_handoff()
        rows = f1["breakdown"]["per_pr"]
        # The field wins over the older "handoff <id>" prose in the same body.
        self.assertEqual("handoff field: comment 8000000001", rows["201"]["source"])
        self.assertEqual("READY_FOR_IMPLEMENTATION", rows["201"]["kind"])
        self.assertEqual(9.0, rows["201"]["lead_hours"])  # 21:00Z -> merged 06:00Z
        self.assertEqual("handoff field: issue #300 body", rows["202"]["source"])
        self.assertEqual(11.0, rows["202"]["lead_hours"])
        # A declared comment without a Status line is still the declared handoff.
        self.assertEqual("handoff field: comment 8000000004", rows["211"]["source"])
        self.assertEqual(dm.DECLARED_KIND, rows["211"]["kind"])

    def test_handoff_none_leaves_denominator_and_counts_by_reason(self):
        f1, _ = run_f1_handoff()
        b = f1["breakdown"]
        self.assertEqual(
            {"count": 3, "by_reason": {"Owner の直接指示": [203, 204], "理由なし": [205]}}, b["handoff_none"]
        )
        for number in (203, 204, 205):
            self.assertNotIn(str(number), b["per_pr"])
            self.assertFalse(any(number in prs for prs in b["excluded"].values()))
        self.assertEqual(4, b["n"])
        self.assertEqual(["201", "202", "206", "211"], sorted(b["per_pr"]))

    def test_exclusion_reasons_are_split(self):
        f1, _ = run_f1_handoff()
        b = f1["breakdown"]
        self.assertEqual(
            {
                "api_error": [212],
                "handoff_invalid": [207, 208, 209, 213],
                "handoff_not_found": [210],
            },
            {k: sorted(v) for k, v in b["excluded"].items()},
        )
        self.assertEqual(6, b["excluded_count"])

    def test_unreadable_field_falls_back_to_search(self):
        f1, _ = run_f1_handoff()
        row = f1["breakdown"]["per_pr"]["206"]
        self.assertEqual("comment 31", row["source"])
        self.assertEqual("unparseable", row["handoff_field_problem"])
        self.assertEqual([206], f1["breakdown"]["handoff_field"]["fallback_after_field_problem"])

    def test_handoff_after_pr_open_is_not_used(self):
        def later_but_fallback(fx):
            # #208 cites a handoff posted after it opened; give it a linked Issue whose
            # READY comment predates the PR so the fallback is observable.
            for item in fx["responses"]["/repos/example/lab/pulls"]["pages"][0]:
                if item["number"] == 208:
                    item["body"] = item["body"].replace("feature: #900", "feature: #301")

        f1, _ = run_f1_handoff()
        self.assertIn(208, f1["breakdown"]["excluded"]["handoff_invalid"])
        f1, _ = run_f1_handoff(later_but_fallback)
        row = f1["breakdown"]["per_pr"]["208"]
        self.assertEqual("comment 31", row["source"])
        self.assertEqual("after_pr_open", row["handoff_field_problem"])

    def test_field_states_are_reported(self):
        f1, _ = run_f1_handoff()
        self.assertEqual(
            {"api_error": 1, "invalid": 5, "missing": 1, "none": 3, "ok": 3},
            f1["breakdown"]["handoff_field"]["states"],
        )

    def test_all_none_day_is_not_applicable(self):
        def only_none(fx):
            pages = fx["responses"]["/repos/example/lab/pulls"]["pages"]
            pages[0] = [p for p in pages[0] if p["number"] in (203, 205)]

        f1, _ = run_f1_handoff(only_none)
        self.assertEqual("NOT_APPLICABLE", f1["status"])
        self.assertEqual(2, f1["handoff_none"]["count"])

    def test_only_get_requests_and_none_skips_lookups(self):
        _, reader = run_f1_handoff()
        self.assertTrue(all(call[0] == "GET" for call in reader.transport.calls))

        def only_none(fx):
            pages = fx["responses"]["/repos/example/lab/pulls"]["pages"]
            pages[0] = [p for p in pages[0] if p["number"] in (203, 205)]

        _, reader = run_f1_handoff(only_none)
        self.assertEqual(["/repos/example/lab/pulls"], sorted({call[1] for call in reader.transport.calls}))


class CliAndTransportTest(unittest.TestCase):
    def test_cli_writes_output(self):
        fx = load_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            code = dm.main(
                ["--date", "2026-12-02", "--output", str(out), "--status", "final", "--repo", "example/lab",
                 "--now", "2026-12-03T01:00:00Z"],
                transport=FakeTransport(copy.deepcopy(fx["responses"])),
            )
            self.assertEqual(0, code)
            report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual("final", report["status"])
        self.assertEqual("2026-12-02", report["date"])

    def test_cli_rejects_bad_status(self):
        with self.assertRaises(SystemExit):
            dm.main(["--date", "2026-12-02", "--status", "done"], transport=FakeTransport({}))

    def test_urllib_transport_builds_get_only(self):
        request = dm.UrllibTransport("t0ken").build_request("/repos/a/b/pulls", {"page": 2, "state": "closed"})
        self.assertEqual("GET", request.get_method())
        self.assertIsNone(request.data)
        self.assertEqual("https://api.github.com/repos/a/b/pulls?page=2&state=closed", request.full_url)
        self.assertEqual("Bearer t0ken", request.get_header("Authorization"))


if __name__ == "__main__":
    unittest.main()


Q3_FIXTURE = Path(__file__).parent / "fixtures" / "dev_metrics" / "scenario_q3_gate_aux.json"


class Q3GateAuxTest(unittest.TestCase):
    """#1313 (M2.3): Q3 split into merge gate checks and Q3-aux."""

    def q3(self, *cases, mutate=None):
        fx = _add_q4_route(json.loads(Q3_FIXTURE.read_text(encoding="utf-8")))
        if mutate:
            mutate(fx)
        reader = dm.Reader(FakeTransport(fx["responses"]), fx["repo"], per_page=fx["per_page"])
        prs = [
            dm.PR(
                number=item["number"],
                title=f"pr {item['number']}",
                body=None,
                url="",
                created_at=dm.parse_ts(item["created_at"]),
                merged_at=dm.parse_ts(item["merged_at"]),
                head_ref=item["branch"],
                block=None,
            )
            for item in (fx["prs"][case] for case in cases)
        ]
        return dm.metric_q3(reader, prs)

    def test_gate_names_are_constants(self):
        checks = {f"{g.path}:{g.job}" for g in dm.Q3_GATE_CHECKS}
        self.assertEqual(
            {
                ".github/workflows/pr-preflight.yml:preflight",
                ".github/workflows/pr-review-evidence.yml:pr-review-evidence",
                ".github/workflows/publish-site.yml:build",
            },
            checks,
        )

    def test_gate_success_with_aux_startup_failure(self):
        q3 = self.q3("gate-ok")
        self.assertEqual("MEASURED", q3["status"])
        self.assertEqual((0, 0, 1), (q3["value"], q3["numerator"], q3["denominator"]))
        gate, aux = q3["breakdown"]["gate"], q3["breakdown"]["aux"]
        self.assertEqual((2, 0, 0), (gate["attempts"], gate["failed_attempts"], gate["prs_with_failure"]))
        self.assertEqual((1, 1, 1), (aux["attempts"], aux["failed_attempts"], aux["prs_with_failure"]))
        self.assertEqual(1, q3["breakdown"]["failed_attempts"])  # all-run total keeps the aux failure

    def test_gate_failure_attempt_and_pr_units(self):
        q3 = self.q3("gate-ok", "gate-fail")
        self.assertEqual("MEASURED", q3["status"])
        self.assertEqual((1, 2), (q3["numerator"], q3["denominator"]))
        per_pr = q3["breakdown"]["per_pr"]["802"]
        # preflight #1 failed, #2 passed; evidence passed; Pages build passed.
        self.assertEqual({"attempts": 4, "failed_attempts": 1, "unfinished_attempts": 0}, per_pr["gate"])
        # Pages preview failed: not a gate job, so aux.
        self.assertEqual({"attempts": 1, "failed_attempts": 1, "unfinished_attempts": 0}, per_pr["aux"])
        gate, aux = q3["breakdown"]["gate"], q3["breakdown"]["aux"]
        self.assertEqual((6, 1, 1), (gate["attempts"], gate["failed_attempts"], gate["prs_with_failure"]))
        self.assertEqual((2, 2, 2), (aux["attempts"], aux["failed_attempts"], aux["prs_with_failure"]))

    def test_renamed_gate_job_is_unknown(self):
        q3 = self.q3("gate-ok", "renamed-job")
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertIn("preflight", q3["reason"])
        self.assertIn("preflight-v2", q3["reason"])
        self.assertNotIn("value", q3)

    def test_renamed_workflow_name_is_unknown(self):
        q3 = self.q3("renamed-workflow")
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertIn("PR Preflight v2", q3["reason"])

    def test_moved_workflow_path_is_unknown(self):
        def move(fx):
            for page in fx["responses"]["/repos/example/lab/actions/runs?branch=gate-ok"]["pages"]:
                for item in page:
                    if item["name"] == "PR Preflight":
                        item["path"] = ".github/workflows/pr-checks.yml"

        q3 = self.q3("gate-ok", mutate=move)
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertIn("pr-checks.yml", q3["reason"])

    def test_path_and_name_on_different_rows_is_unknown(self):
        # #1320 (❤️レイ PR #1318 P3-1): path of PR Preflight + name of PR Review
        # Evidence matches two different rows -> reason, counted in neither gate nor aux.
        def cross(fx):
            for page in fx["responses"]["/repos/example/lab/actions/runs?branch=gate-ok"]["pages"]:
                for item in page:
                    if item["name"] == "PR Preflight":
                        item["name"] = "PR Review Evidence (#977)"

        q3 = self.q3("gate-ok", mutate=cross)
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertNotIn("value", q3)
        self.assertIn(
            "workflow .github/workflows/pr-preflight.yml の名前 'PR Review Evidence (#977)' が一覧の別の行と一致",
            q3["reason"],
        )
        baseline = self.q3("gate-ok")["breakdown"]["per_pr"]
        crossed = q3["partial"]["per_pr"]
        pr = next(iter(baseline))
        # the crossed attempt is still in the all-run total, but in neither gate nor aux
        self.assertEqual(baseline[pr]["attempts"], crossed[pr]["attempts"])
        self.assertEqual(baseline[pr]["gate"]["attempts"] - 1, crossed[pr]["gate"]["attempts"])
        self.assertEqual(baseline[pr]["aux"], crossed[pr]["aux"])

    def test_gate_workflow_pairs(self):
        pre, ev = dm.Q3_GATE_CHECKS[0], dm.Q3_GATE_CHECKS[1]
        A = lambda path, name: dm.Attempt(1, 1, "success", path, name)
        # both match the same row / path only / name only: unchanged (#1318)
        self.assertEqual(([pre], None), dm._gate_workflow(A(pre.path, pre.workflow)))
        self.assertEqual(([pre], None), dm._gate_workflow(A(pre.path, None)))
        self.assertEqual(([pre], None), dm._gate_workflow(A(None, pre.workflow)))
        checks, reason = dm._gate_workflow(A(pre.path, "Other"))
        self.assertEqual([pre], checks)
        self.assertIn("名前が 'Other'", reason)
        checks, reason = dm._gate_workflow(A(".github/workflows/x.yml", pre.workflow))
        self.assertEqual([pre], checks)
        self.assertIn("path が .github/workflows/x.yml", reason)
        self.assertEqual(([], None), dm._gate_workflow(A(".github/workflows/x.yml", "Other")))
        # path and name on different rows: no checks, reason given
        checks, reason = dm._gate_workflow(A(pre.path, ev.workflow))
        self.assertIsNone(checks)
        self.assertIn("一覧の別の行と一致", reason)
        self.assertIn(ev.path, reason)

    def test_missing_every_pr_gate_workflow_is_unknown(self):
        def drop_evidence(fx):
            route = fx["responses"]["/repos/example/lab/actions/runs?branch=gate-ok"]
            route["pages"] = [[r for r in page if r["name"] != "PR Review Evidence (#977)"] for page in route["pages"]]

        q3 = self.q3("gate-ok", mutate=drop_evidence)
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertIn("pr-review-evidence.yml", q3["reason"])

    def test_path_filtered_gate_workflow_may_be_absent(self):
        # Pages ``publish-site`` has ``paths`` filters: no run is not a rename.
        self.assertEqual("MEASURED", self.q3("gate-ok")["status"])

    def test_gate_workflow_startup_failure_counts_as_gate_failure(self):
        q3 = self.q3("gate-startup")
        self.assertEqual("MEASURED", q3["status"])
        self.assertEqual({"attempts": 2, "failed_attempts": 1, "unfinished_attempts": 0}, q3["breakdown"]["per_pr"]["805"]["gate"])
        self.assertEqual(1, q3["numerator"])

    def test_jobs_fetch_failure_is_unknown(self):
        def break_jobs(fx):
            fx["responses"]["/repos/example/lab/actions/runs/701/attempts/1/jobs"] = {"error": 403}

        q3 = self.q3("gate-ok", mutate=break_jobs)
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertIn("801", q3["reason"])


class R1RefsMatchTest(unittest.TestCase):
    """#1798: DOD_VERIFIED matched via the PR body's ``Refs #N`` and counted per PR."""

    AS_OF = "2026-12-02T15:00:00Z"
    T_OK = "2026-12-02T14:00:00Z"
    T_LATE = "2026-12-02T15:00:01Z"

    @staticmethod
    def pr(number, feature, refs_line="", target="L5", claimed="L1"):
        body = (
            f"{refs_line}\n\n<!-- dev-metrics-v1\ntype: feat\nfeature: {feature}\n"
            f"dod_target: {target}\ndod_claimed: {claimed}\n-->"
        )
        ts = dm.parse_ts("2026-12-02T10:00:00Z")
        return dm.PR(
            number=number, title=f"feat: {number}", body=body, url="", created_at=ts,
            merged_at=ts, head_ref=None, block=dm.parse_block(body),
        )

    @staticmethod
    def proof(level, feature, evidence, at, key="created_at"):
        item = {"id": 1, "body": f"DOD_VERIFIED: {level} feature={feature} evidence={evidence} by=⭐️ミナ"}
        if at:
            item[key] = at
        return item

    def r1(self, prs, posts):
        """``posts``: {source suffix: [items]}; every other source is empty."""

        responses = {}
        for pr in prs:
            for suffix in (f"/pulls/{pr.number}/reviews", f"/issues/{pr.number}/comments"):
                responses[REPO_PATH + suffix] = {"pages": [[]]}
            for ref in dm._pr_refs(pr):
                responses[f"{REPO_PATH}/issues/{ref}/comments"] = {"pages": [[]]}
            number = dm._feature_issue(pr.block["features"][0])
            responses[f"{REPO_PATH}/issues/{number}/comments"] = {"pages": [[]]}
        for suffix, items in posts.items():
            responses[REPO_PATH + suffix] = {"pages": [items]}
        reader = dm.Reader(FakeTransport(responses), "example/lab", per_page=100)
        return dm.metric_r1(reader, prs, dm.parse_ts(self.AS_OF))

    def test_refs_parsing(self):
        self.assertEqual([1788], dm._pr_refs(self.pr(1789, "#1229", "Refs #1788（作業契約）")))
        self.assertEqual([1, 2, 3], dm._pr_refs(self.pr(9, "#5", "refs: #2, #1\nCloses #3")))
        self.assertEqual([4], dm._pr_refs(self.pr(9, "#5", "Fixes #4")))
        # ``fix_of: #90`` / ``type: fix`` in the block are not Refs.
        body = "<!-- dev-metrics-v1\ntype: fix\nfeature: #5\nfix_of: #90\nfix_cause: regression\n-->"
        self.assertEqual([], dm._pr_refs(dm.PR(9, "t", body, "", None, None, None, dm.parse_block(body))))

    def test_a_feature_match_unchanged(self):
        r1 = self.r1([self.pr(10, "#200")], {"/issues/10/comments": [self.proof("L5", "#200", "e1", self.T_OK)]})
        row = r1["breakdown"]["features"]["#200"]
        self.assertEqual([{"level": "L5", "evidence": "e1"}], row["verified"])
        self.assertEqual({"10": {"refs": [], "dod_verified": "L5"}}, row["per_pr"])
        self.assertEqual((1, 1), (r1["numerator"], r1["denominator"]))

    def test_b_refs_match_on_pr_comment_and_on_refs_issue(self):
        prs = [self.pr(11, "#1229", "Refs #1788"), self.pr(12, "#1229", "Refs #1771")]
        r1 = self.r1(
            prs,
            {
                "/issues/11/comments": [self.proof("L5-R", "#1788", "shot-a", self.T_OK)],
                "/issues/1771/comments": [self.proof("L5-R", "#1771", "shot-b", self.T_OK)],
            },
        )
        row = r1["breakdown"]["features"]["#1229"]
        self.assertEqual("L5-R", row["dod_verified"])
        self.assertEqual(
            [
                {"level": "L5-R", "evidence": "shot-a", "matched_via": "refs #1788"},
                {"level": "L5-R", "evidence": "shot-b", "matched_via": "refs #1771"},
            ],
            row["verified"],
        )
        self.assertEqual(2, row["verified_prs"])
        self.assertEqual((2, 2), (r1["breakdown"]["verified_prs"], r1["breakdown"]["prs_with_block"]))
        self.assertEqual((1, 1), (r1["numerator"], r1["denominator"]))  # R1 value stays per feature

    def test_b_review_submitted_at_counts(self):
        r1 = self.r1(
            [self.pr(11, "#1229", "Refs #1788")],
            {"/pulls/11/reviews": [self.proof("L5", "#1788", "rv", self.T_OK, key="submitted_at")]},
        )
        self.assertEqual("L5", r1["breakdown"]["features"]["#1229"]["per_pr"]["11"]["dod_verified"])

    def test_c_unmatched_feature_is_not_counted(self):
        r1 = self.r1(
            [self.pr(11, "#1229", "Refs #1788")],
            {"/issues/11/comments": [self.proof("L5", "#9999", "x", self.T_OK), self.proof("L5", "#1788 I2", "y", self.T_OK)]},
        )
        row = r1["breakdown"]["features"]["#1229"]
        self.assertIsNone(row["dod_verified"])
        self.assertEqual([], row["verified"])
        self.assertEqual((0, 1), (r1["numerator"], r1["denominator"]))

    def test_d_two_prs_one_verified_and_no_cross_pr_credit(self):
        # #12 also Refs #1788, but the proof is written only in #11's own comments.
        prs = [self.pr(11, "#1229", "Refs #1788"), self.pr(12, "#1229", "Refs #1788 #1790")]
        r1 = self.r1(prs, {"/issues/11/comments": [self.proof("L5-R", "#1788", "shot", self.T_OK)]})
        row = r1["breakdown"]["features"]["#1229"]
        self.assertEqual("L5-R", row["dod_verified"])  # row: highest level present
        self.assertEqual({"refs": [1788], "dod_verified": "L5-R"}, row["per_pr"]["11"])
        self.assertEqual({"refs": [1788, 1790], "dod_verified": None}, row["per_pr"]["12"])
        self.assertEqual(1, row["verified_prs"])
        self.assertEqual((1, 2), (r1["breakdown"]["verified_prs"], r1["breakdown"]["prs_with_block"]))

    def test_d_refs_issue_shared_by_two_prs_counts_for_both(self):
        prs = [self.pr(11, "#1229", "Refs #1788"), self.pr(12, "#1229", "Refs #1788")]
        r1 = self.r1(prs, {"/issues/1788/comments": [self.proof("L5", "#1788", "e", self.T_OK)]})
        self.assertEqual(2, r1["breakdown"]["features"]["#1229"]["verified_prs"])

    def test_e_l5_and_l5r_kept_apart(self):
        r1 = self.r1(
            [self.pr(11, "#1229", "Refs #1788")],
            {"/issues/11/comments": [self.proof("L5-R", "#1788", "r", self.T_OK), self.proof("L5", "#1229", "p", self.T_OK)]},
        )
        row = r1["breakdown"]["features"]["#1229"]
        self.assertEqual(
            [{"level": "L5-R", "evidence": "r", "matched_via": "refs #1788"}, {"level": "L5", "evidence": "p"}],
            row["verified"],
        )  # L5-R ranks below L5 and is listed as its own entry
        self.assertEqual("L5", row["dod_verified"])
        self.assertEqual("L5", row["per_pr"]["11"]["dod_verified"])

    def test_e_l5r_only_stays_l5r(self):
        r1 = self.r1(
            [self.pr(11, "#1229", "Refs #1788")],
            {"/issues/11/comments": [self.proof("L5-R", "#1788", "r", self.T_OK)]},
        )
        self.assertEqual("L5-R", r1["breakdown"]["features"]["#1229"]["per_pr"]["11"]["dod_verified"])

    def test_f_after_cutoff_or_no_timestamp_not_counted_via_refs(self):
        r1 = self.r1(
            [self.pr(11, "#1229", "Refs #1788")],
            {
                "/issues/1788/comments": [
                    self.proof("L5", "#1788", "late", self.T_LATE),
                    self.proof("L5", "#1788", "nots", None),
                ]
            },
        )
        b = r1["breakdown"]
        self.assertIsNone(b["features"]["#1229"]["dod_verified"])
        self.assertEqual(0, b["verified_prs"])
        self.assertEqual((1, 1), (b["ignored_posts_after_cutoff"], b["ignored_posts_without_timestamp"]))

    def test_g_pr_without_refs(self):
        r1 = self.r1([self.pr(13, "#300")], {"/issues/13/comments": [self.proof("L5", "#1788", "e", self.T_OK)]})
        row = r1["breakdown"]["features"]["#300"]
        self.assertEqual({"13": {"refs": [], "dod_verified": None}}, row["per_pr"])
        self.assertEqual(0, row["verified_prs"])

    def test_refs_issue_fetch_failure_is_unknown(self):
        # Fail closed when a Refs Issue cannot be read.
        prs = [self.pr(11, "#1229", "Refs #1788")]
        responses = {}
        for suffix in ("/pulls/11/reviews", "/issues/11/comments", "/issues/1229/comments"):
            responses[REPO_PATH + suffix] = {"pages": [[]]}
        responses[f"{REPO_PATH}/issues/1788/comments"] = {"error": 403}
        reader = dm.Reader(FakeTransport(responses), "example/lab", per_page=100)
        r1 = dm.metric_r1(reader, prs, dm.parse_ts(self.AS_OF))
        self.assertEqual("UNKNOWN", r1["status"])
        self.assertIn("/issues/1788/comments", r1["reason"])


class R1FullWidthRefsAndEvidenceTest(unittest.TestCase):
    """#1800: full-width ``＃`` / ``（`` in Refs, and ``evidence=`` up to `` by=``."""

    # Reuse the #1798 fixtures without re-running that class's tests.
    AS_OF = R1RefsMatchTest.AS_OF
    T_OK = R1RefsMatchTest.T_OK
    pr = staticmethod(R1RefsMatchTest.pr)
    proof = staticmethod(R1RefsMatchTest.proof)
    r1 = R1RefsMatchTest.r1

    def test_full_width_refs(self):
        self.assertEqual([1798], dm._pr_refs(self.pr(9, "#5", "Refs: ＃1798")))
        self.assertEqual([11], dm._pr_refs(self.pr(9, "#5", "Refs（#11）")))
        self.assertEqual([11], dm._pr_refs(self.pr(9, "#5", "Refs（＃11）")))
        self.assertEqual([1, 2], dm._pr_refs(self.pr(9, "#5", "Refs: ＃1, ＃2")))
        self.assertEqual([1, 2], dm._pr_refs(self.pr(9, "#5", "Refs ＃2 #1")))

    def test_full_width_refs_still_skip_fix_of_type_and_self(self):
        body = "Refs ＃9\n<!-- dev-metrics-v1\ntype: fix\nfeature: ＃5\nfix_of: ＃90\nfix_cause: regression\n-->"
        self.assertEqual([], dm._pr_refs(dm.PR(9, "t", body, "", None, None, None, dm.parse_block(body))))

    def test_evidence_with_spaces_runs_to_by(self):
        found = dm._verified_lines(["DOD_VERIFIED: L4 feature=#1207 evidence=run 51899909758 by=⭐️ミナ"])
        self.assertEqual({("#1207", "L4", "run 51899909758")}, found)

    def test_evidence_runs_to_line_end_without_by(self):
        text = "DOD_VERIFIED: L4 feature=#1207 evidence=run 51899909758  \r\n次の行"
        self.assertEqual({("#1207", "L4", "run 51899909758")}, dm._verified_lines([text]))

    def test_evidence_url_unchanged(self):
        url = "https://github.com/example/lab/actions/runs/1"
        found = dm._verified_lines([f"DOD_VERIFIED: L5 feature=#200 evidence={url} by=❤️レイ"])
        self.assertEqual({("#200", "L5", url)}, found)

    def test_same_line_twice_counts_once(self):
        line = "DOD_VERIFIED: L5 feature=#1788 evidence=run 7 by=⭐️ミナ"
        self.assertEqual(1, len(dm._verified_lines([line, line + "\n" + line])))

    def test_r1_via_full_width_refs_with_spaced_evidence(self):
        r1 = self.r1(
            [self.pr(11, "#1229", "Refs（＃1788）")],
            {"/issues/11/comments": [self.proof("L5", "#1788", "run 51899909758", self.T_OK)]},
        )
        row = r1["breakdown"]["features"]["#1229"]
        self.assertEqual(
            [{"level": "L5", "evidence": "run 51899909758", "matched_via": "refs #1788"}], row["verified"]
        )
        self.assertEqual({"refs": [1788], "dod_verified": "L5"}, row["per_pr"]["11"])


class HandoffIssueCommentTest(unittest.TestCase):
    """#1856: ``handoff: issue#99 7733916632`` is read as that comment."""

    CREATED = datetime.fromisoformat("2026-12-20T00:00:00+00:00")

    def pr(self, handoff):
        return dm.PR(
            number=1719,
            title="fix(#1): x",
            body="",
            url="https://github.com/example/lab/pull/1719",
            created_at=self.CREATED,
            merged_at=datetime.fromisoformat("2026-12-27T00:00:00+00:00"),
            head_ref="b",
            block={"type": "fix", "handoff": handoff},
        )

    def reader(self, issue_url):
        comment = {"id": 7733916632, "created_at": "2026-12-15T11:52:42Z", "body": "handoff"}
        if issue_url is not None:
            comment["issue_url"] = issue_url
        issue = {"number": 99, "created_at": "2026-08-08T03:35:24Z", "body": "board"}
        responses = {
            f"{REPO_PATH}/issues/comments/7733916632": {"json": comment},
            f"{REPO_PATH}/issues/99": {"json": issue},
        }
        return dm.Reader(FakeTransport(responses), "example/lab")

    def test_issue_number_then_comment_id_is_the_comment(self):
        # AC1 (spec 1): separators and spacing variants.
        for value in (
            "issue#99 7733916632",
            "Issue #99 7733916632",
            "issue # 99   7733916632",
            "issue#99/7733916632",
            "issue#99: 7733916632",
            "issue#99 の 7733916632",
            "issue#99の7733916632",
            "issue#99 7733916632（#99 のコメント）",
        ):
            self.assertEqual(("comment", "7733916632"), dm.parse_handoff_field(value), value)
            self.assertEqual(99, dm.handoff_field_comment_issue(value), value)

    def test_other_forms_are_unchanged(self):
        # AC3 (spec 3, 4).
        self.assertEqual(("issue", 1234), dm.parse_handoff_field("issue#1234"))
        self.assertEqual(("issue", 1234), dm.parse_handoff_field("issue#1234 の本文"))
        self.assertEqual(("issue", 1234), dm.parse_handoff_field("issue#1234 12345"))  # under 6 digits
        self.assertEqual(("comment", "7338781026"), dm.parse_handoff_field("7338781026"))
        self.assertEqual(("comment", "7338781026"), dm.parse_handoff_field("comment 7338781026"))
        self.assertEqual(("none", "理由"), dm.parse_handoff_field("none（理由）"))
        for value in ("issue#1234", "issue#1234 の本文", "7338781026", "comment 7338781026", "none（理由）", None):
            self.assertIsNone(dm.handoff_field_comment_issue(value), value)

    def test_comment_on_the_named_issue_is_used(self):
        reader = self.reader("https://api.github.com/repos/example/lab/issues/99")
        found, state, detail = dm._declared_handoff(reader, self.pr("issue#99 7733916632"))
        self.assertEqual(dm.HANDOFF_FIELD_OK, state)
        self.assertIsNone(detail)
        self.assertEqual("handoff field: comment 7733916632", found[1])
        self.assertEqual(datetime.fromisoformat("2026-12-15T11:52:42+00:00"), found[0])

    def test_comment_on_another_issue_is_invalid(self):
        # AC2 (spec 2): a comment of another Issue is not used.
        for issue_url in ("https://api.github.com/repos/example/lab/issues/990", None):
            reader = self.reader(issue_url)
            found, state, detail = dm._declared_handoff(reader, self.pr("issue#99 7733916632"))
            self.assertIsNone(found)
            self.assertEqual((dm.HANDOFF_FIELD_INVALID, "issue_mismatch"), (state, detail), issue_url)

    def test_plain_comment_id_is_not_checked_against_an_issue(self):
        reader = self.reader("https://api.github.com/repos/example/lab/issues/990")
        found, state, _ = dm._declared_handoff(reader, self.pr("7733916632"))
        self.assertEqual(dm.HANDOFF_FIELD_OK, state)
        self.assertEqual("handoff field: comment 7733916632", found[1])

    def test_bare_issue_is_still_the_body(self):
        reader = self.reader("https://api.github.com/repos/example/lab/issues/99")
        found, state, _ = dm._declared_handoff(reader, self.pr("issue#99"))
        self.assertEqual(dm.HANDOFF_FIELD_OK, state)
        self.assertEqual("handoff field: issue #99 body", found[1])


class HandoffIssueCommentWordTest(unittest.TestCase):
    """#1858: ``#1395 comment 7531474875`` is read as that comment."""

    CREATED = datetime.fromisoformat("2026-12-20T00:00:00+00:00")
    # Values written in real PR bodies (#1564, #1397, #1296).
    REAL = (
        ("Issue #1563 comment 7705033867（#738 index rev 220 comment 7705039074）", 1563, "7705033867"),
        ("issue#1563 comment 7705033867", 1563, "7705033867"),
        ("#1395 comment 7531474875（READY_FOR_IMPLEMENTATION / Autonomy: STANDARD）。Base: main `937a1d5`。", 1395, "7531474875"),
        ("#1189 comment 7374509451（#738 rev 116 SORA_SCHEDULED now）", 1189, "7374509451"),
        ("#1122 comment 7295730552（slice C2、Autonomy: STANDARD）／ ACK 7296076478", 1122, "7295730552"),
    )

    def pr(self, handoff):
        return dm.PR(
            number=1397,
            title="fix(#1): x",
            body="",
            url="https://github.com/example/lab/pull/1397",
            created_at=self.CREATED,
            merged_at=datetime.fromisoformat("2026-12-27T00:00:00+00:00"),
            head_ref="b",
            block={"type": "fix", "handoff": handoff},
        )

    def reader(self, issue_url):
        comment = {
            "id": 7531474875,
            "created_at": "2026-12-10T00:00:00Z",
            "body": "Status: READY_FOR_IMPLEMENTATION",
            "issue_url": issue_url,
        }
        responses = {f"{REPO_PATH}/issues/comments/7531474875": {"json": comment}}
        return dm.Reader(FakeTransport(responses), "example/lab")

    def test_real_values_are_the_comment(self):
        # AC1: the three forms, with the values of real PR bodies.
        for value, issue, comment_id in self.REAL:
            self.assertEqual(("comment", comment_id), dm.parse_handoff_field(value), value)
            self.assertEqual(issue, dm.handoff_field_comment_issue(value), value)

    def test_spacing_and_case_variants(self):
        for value in (
            "issue#1395 comment 7531474875",
            "Issue #1395 comment 7531474875",
            "ISSUE # 1395  COMMENT  7531474875",
            "#1395 comment 7531474875",
            "# 1395 Comment 7531474875",
            "#1395comment7531474875",
            "#1395 comment 7531474875。",
            "#1395 comment 7531474875／ACK 1234567",
        ):
            self.assertEqual(("comment", "7531474875"), dm.parse_handoff_field(value), value)
            self.assertEqual(1395, dm.handoff_field_comment_issue(value), value)

    def test_not_the_word_form(self):
        # The ID must end at a non-alphanumeric character and have 6+ digits;
        # ``#N`` without the word ``comment`` stays as before (invalid).
        self.assertEqual("invalid", dm.parse_handoff_field("#1395 comment 7531474875x")[0])
        self.assertEqual("invalid", dm.parse_handoff_field("#1395 comment 12345")[0])
        self.assertEqual("invalid", dm.parse_handoff_field("#1395 commentary 7531474875")[0])
        self.assertEqual("invalid", dm.parse_handoff_field("#1395 7531474875")[0])
        self.assertEqual(("issue", 1395), dm.parse_handoff_field("issue#1395 comment 12345"))
        for value in ("#1395 comment 7531474875x", "#1395 7531474875", "issue#1395 comment 12345"):
            self.assertIsNone(dm.handoff_field_comment_issue(value), value)

    def test_other_forms_are_unchanged(self):
        # AC3 (spec 3).
        self.assertEqual(("issue", 1234), dm.parse_handoff_field("issue#1234"))
        self.assertEqual(("issue", 1234), dm.parse_handoff_field("issue#1234 の本文"))
        self.assertEqual(("comment", "7733916632"), dm.parse_handoff_field("issue#99 7733916632"))
        self.assertEqual(99, dm.handoff_field_comment_issue("issue#99 7733916632"))
        self.assertEqual(("comment", "7338781026"), dm.parse_handoff_field("7338781026"))
        self.assertEqual(("comment", "7338781026"), dm.parse_handoff_field("comment 7338781026"))
        self.assertEqual(("none", "理由"), dm.parse_handoff_field("none（理由）"))
        body = "#1607 本文（…、所在 7768162486…）"
        self.assertEqual(("invalid", body), dm.parse_handoff_field(body))
        self.assertIsNone(dm.handoff_field_comment_issue(body))

    def test_comment_on_the_named_issue_is_used(self):
        reader = self.reader("https://api.github.com/repos/example/lab/issues/1395")
        found, state, detail = dm._declared_handoff(reader, self.pr("#1395 comment 7531474875（READY）"))
        self.assertEqual((dm.HANDOFF_FIELD_OK, None), (state, detail))
        self.assertEqual("handoff field: comment 7531474875", found[1])
        self.assertEqual("READY_FOR_IMPLEMENTATION", found[2])

    def test_comment_on_another_issue_is_invalid(self):
        # AC2: the comment is on another Issue.
        for value in ("#1395 comment 7531474875", "Issue #1395 comment 7531474875"):
            reader = self.reader("https://api.github.com/repos/example/lab/issues/13950")
            found, state, detail = dm._declared_handoff(reader, self.pr(value))
            self.assertIsNone(found)
            self.assertEqual((dm.HANDOFF_FIELD_INVALID, "issue_mismatch"), (state, detail), value)


# --------------------------------------------------------------------------
# Q4 (#2009): 🌊ナギ's anomaly registrations
# --------------------------------------------------------------------------

NAGI = "From: 🌊ナギ [NAGI_SCHEDULED]"


def _q4_issue(number, first_line, created, closed=None, body="", pr=False):
    item = {
        "number": number,
        "created_at": created,
        "closed_at": closed,
        "state": "closed" if closed else "open",
        "body": f"{first_line}\n{body}",
    }
    if pr:
        item["pull_request"] = {"url": "x"}
    return item


def _q4_items():
    # Fixture day 2026-12-02 JST = 2026-12-01T15:00Z .. 2026-12-02T15:00Z (as_of = end).
    return [
        _q4_issue(10, NAGI, "2026-11-30T00:00:00Z", body="種別: 異常の登録\n優先度の提案: P2（確定は🎐リン）"),
        _q4_issue(11, NAGI + "（担当契約 #1192）", "2026-11-29T00:00:00Z", body="種別: 監視ログ（担当契約 #1192 の成果物）"),
        _q4_issue(
            12, NAGI, "2026-12-02T01:00:00Z", closed="2026-12-02T10:00:00Z",
            body="種別: 本番異常 — 優先度の提案: **P0**（朝のデータが生成されない）",
        ),
        # Closed after as_of: still open at the cutoff, not closed on the day.
        _q4_issue(
            13, NAGI, "2026-12-01T00:00:00Z", closed="2026-12-02T16:00:00Z",
            body="種別: 本番の異常\n優先度の提案: **高**（割当は🎐リン）",
        ),
        _q4_issue(14, "From: 🎐リン [RIN_CLAUDE_SCHEDULED]", "2026-12-02T02:00:00Z", body=f"CC: {NAGI}"),
        _q4_issue(15, NAGI, "2026-12-02T03:00:00Z", body="優先度の提案: P1", pr=True),
        # Leading blank lines; the heading form is not read (UNKNOWN, not guessed).
        _q4_issue(16, "\n\n" + NAGI, "2026-12-02T05:00:00Z", body="種別: 本番の異常\n## 優先度の提案\nP1"),
        # ``監視ログ`` only inside the parenthesis: an anomaly, not the log.
        _q4_issue(
            17, NAGI, "2026-11-20T00:00:00Z", closed="2026-11-25T00:00:00Z",
            body="種別: 本番品質監視の異常登録（担当契約 #1192、監視ログ #1279）\n優先度の提案: P3",
        ),
        _q4_issue(18, NAGI, "2026-12-02T16:00:00Z", body="優先度の提案: P0"),  # after as_of
    ]


class SearchTransport(FakeTransport):
    """Serves ``/search/issues`` page by page with ``total_count``."""

    def __init__(self, responses, items=None, incomplete_page=None, fail_page=None, total=None, shape=None):
        super().__init__(responses)
        self.items = _q4_items() if items is None else items
        self.incomplete_page = incomplete_page
        self.fail_page = fail_page
        self.total = total
        self.shape = shape

    def get(self, path, params):
        if path != SEARCH_PATH:
            return super().get(path, params)
        self.calls.append(("GET", path, dict(params)))
        page, size = params["page"], params["per_page"]
        if page == self.fail_page:
            raise dm.ApiError(502, path, "fixture error")
        if self.shape is not None:
            return self.shape
        return {
            "total_count": len(self.items) if self.total is None else self.total,
            "incomplete_results": page == self.incomplete_page,
            "items": self.items[(page - 1) * size : page * size],
        }


def run_q4(**kwargs):
    fx = load_fixture()
    del fx["responses"][SEARCH_PATH]
    transport = SearchTransport(fx["responses"], **kwargs)
    reader = dm.Reader(transport, fx["repo"], per_page=fx["per_page"])
    report = dm.build_report(reader, date.fromisoformat(fx["date"]), now=dm.parse_ts(fx["now"]))
    return report, transport


class Q4NagiAnomalyTest(unittest.TestCase):
    def test_targets_and_exclusions(self):
        report, transport = run_q4()
        q4 = report["metrics"]["Q4"]
        self.assertEqual("MEASURED", q4["status"])
        # Only 🌊ナギ's first-line Issues; #14 (other member) and #15 (PR) are not targets.
        self.assertEqual([10, 13, 16], [e["number"] for e in q4["open_at_cutoff"]["issues"]])
        self.assertEqual(3, q4["value"])
        self.assertEqual([{"number": 11, "reason": "種別: 監視ログ"}], q4["excluded"])
        self.assertEqual([12, 16], [e["number"] for e in q4["opened_on_day"]["issues"]])
        self.assertEqual("UNKNOWN", q4["recurrence"])
        self.assertIn("提案", q4["note"])
        # Read-only search, every page requested until the last short page.
        pages = [p["page"] for m, path, p in transport.calls if path == SEARCH_PATH]
        self.assertEqual([1, 2, 3, 4, 5], pages)
        self.assertTrue(all(m == "GET" for m, _, _ in transport.calls))
        query = next(p["q"] for m, path, p in transport.calls if path == SEARCH_PATH)
        self.assertEqual('repo:example/lab is:issue in:body "NAGI_SCHEDULED"', query)
        self.assertEqual("complete", report["sources"][0]["coverage"])

    def test_close_after_as_of_is_open_not_closed(self):
        q4 = run_q4()[0]["metrics"]["Q4"]
        closed = q4["closed_on_day"]["issues"]
        self.assertEqual([{"number": 12, "priority": "P0", "hours_to_close": 9.0}], closed)
        entry = next(e for e in q4["open_at_cutoff"]["issues"] if e["number"] == 13)
        self.assertEqual(39.0, entry["open_hours"])  # 2026-12-01T00Z .. as_of 2026-12-02T15Z
        self.assertEqual({"median": 39.0, "max": 63.0}, q4["open_hours"])

    def test_proposed_priority(self):
        q4 = run_q4()[0]["metrics"]["Q4"]
        by_number = {e["number"]: e["priority"] for e in q4["open_at_cutoff"]["issues"]}
        self.assertEqual({10: "P2", 13: "高", 16: "UNKNOWN"}, by_number)
        self.assertEqual(
            {"P0": 0, "P1": 0, "P2": 1, "P3": 0, "高": 1, "UNKNOWN": 1}, q4["proposed_priority_open"]
        )
        self.assertEqual("P0", dm._proposed_priority("優先度の提案: **P0**"))
        self.assertEqual("P2", dm._proposed_priority("- 優先度の提案：P2（影響なし）"))
        self.assertEqual("UNKNOWN", dm._proposed_priority("優先度案 P3"))
        self.assertEqual("UNKNOWN", dm._proposed_priority("優先度の提案: P30"))
        self.assertEqual("UNKNOWN", dm._proposed_priority(""))
        # Bold closed before the colon; ``高い`` is prose, not the value (#2010 P3-1).
        self.assertEqual("P2", dm._proposed_priority("**優先度の提案**: P2"))
        self.assertEqual("P1", dm._proposed_priority("優先度の提案:** P1"))
        self.assertEqual("高", dm._proposed_priority("優先度の提案: 高（確定は🎐リン）"))
        self.assertEqual("UNKNOWN", dm._proposed_priority("優先度の提案: 高いとは言えない"))

    def test_incomplete_results_is_unknown(self):
        report, _ = run_q4(incomplete_page=2)
        q4 = report["metrics"]["Q4"]
        self.assertEqual("UNKNOWN", q4["status"])
        self.assertNotIn("value", q4)
        self.assertIn("incomplete_results", q4["reason"])
        self.assertEqual("partial", report["sources"][0]["coverage"])

    def test_page_failure_is_unknown(self):
        report, _ = run_q4(fail_page=3)
        q4 = report["metrics"]["Q4"]
        self.assertEqual("UNKNOWN", q4["status"])
        self.assertNotIn("open_at_cutoff", q4)
        self.assertIn({"path": SEARCH_PATH, "status": 502}, report["sources"][0]["errors"])

    def test_missing_pages_is_unknown(self):
        # total_count says 12 but only 9 items are served.
        q4 = run_q4(total=12)[0]["metrics"]["Q4"]
        self.assertEqual("UNKNOWN", q4["status"])
        self.assertIn("9/12", q4["reason"])

    def test_unexpected_shape_is_unknown(self):
        q4 = run_q4(shape={"items": "oops"})[0]["metrics"]["Q4"]
        self.assertEqual("UNKNOWN", q4["status"])

    def test_other_metrics_unchanged_by_q4(self):
        base = run()[0]["metrics"]
        with_q4 = run_q4()[0]["metrics"]
        for key in base:
            if key != "Q4":
                self.assertEqual(base[key], with_q4[key], key)

    def test_deterministic_order(self):
        items = list(reversed(_q4_items()))
        q4 = run_q4(items=items)[0]["metrics"]["Q4"]
        self.assertEqual(run_q4()[0]["metrics"]["Q4"], q4)
