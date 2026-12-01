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
        if page > len(pages):
            if route.get("strict_pages"):
                raise dm.ApiError(500, path, f"page {page} should not be requested")
            chunk = []
        else:
            chunk = pages[page - 1]
        return {route["list_key"]: chunk} if route.get("list_key") else chunk


def load_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def run(fixture=None, now=None):
    fx = fixture or load_fixture()
    transport = FakeTransport(fx["responses"])
    reader = dm.Reader(transport, fx["repo"], per_page=fx["per_page"])
    report = dm.build_report(
        reader,
        date.fromisoformat(fx["date"]),
        now=dm.parse_ts(now or fx["now"]),
    )
    return report, transport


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
        for key in ("R2", "Q4"):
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
        self.assertEqual("MEASURED", q3["status"])
        # Run 500 predates the PR and is ignored; run 501 attempt 1 failed then passed.
        self.assertEqual({"attempts": 3, "failed_attempts": 2, "unfinished_attempts": 0}, q3["breakdown"]["per_pr"]["105"])
        self.assertEqual(4, q3["breakdown"]["attempts"])
        self.assertEqual(2, q3["breakdown"]["failed_attempts"])
        self.assertEqual((1, 3), (q3["numerator"], q3["denominator"]))

    def test_q3_missing_runs_is_unknown(self):
        fx = load_fixture()
        del fx["responses"][f"{REPO_PATH}/actions/runs?branch=misc"]
        q3 = run(fx)[0]["metrics"]["Q3"]
        self.assertEqual("UNKNOWN", q3["status"])
        self.assertIn("106", q3["reason"])

    def test_q4_and_r2_unknown(self):
        metrics = run()[0]["metrics"]
        self.assertIn("#1144", metrics["R2"]["reason"])
        self.assertIn("#1192", metrics["Q4"]["reason"])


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
