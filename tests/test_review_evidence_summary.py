"""#1024: offline combined judgment of collector report + refresh plan.

担当: 🪐ソラ

Fixtures are synthetic. Evidence reports are produced by the real #983
``build_report`` and plans by the real #999 ``plan_refresh``, so the summary is
tested against the existing output contracts rather than hand-written copies.
"""
from __future__ import annotations

import copy
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import pr_review_evidence as collector  # noqa: E402
from scripts import review_evidence_refresh_plan as rp  # noqa: E402
from scripts import review_evidence_summary as rs  # noqa: E402

H1 = "a" * 40
H2 = "b" * 40
BASE = "c" * 40


def snapshot(head=H1, *, current=None, after=None, ci="success", ci_status="completed",
             review_state="COMMENTED", review_commit=None, unresolved=0):
    current = head if current is None else current
    after = current if after is None else after
    return {
        "repository": "sadouninc/Sado-Investment-Lab",
        "event_name": "pull_request",
        "event_action": "synchronize",
        "event_head_sha": head,
        "run_id": 999,
        "run_attempt": 1,
        "collected_at": "2026-11-29T01:00:00+00:00",
        "pull_request": {"number": 42, "head_sha": current, "head_sha_after": after,
                         "base_sha": BASE, "draft": True},
        "workflow_runs": [{"id": 1, "name": "build", "head_sha": head, "status": ci_status,
                           "conclusion": ci if ci_status == "completed" else None,
                           "run_attempt": 1, "run_started_at": "2026-11-29T00:59:00Z",
                           "event": "pull_request"}],
        "reviews": [{"state": review_state, "user": {"login": "reviewer"},
                     "commit_id": review_commit or head, "submitted_at": "2026-11-29T00:58:00Z"}],
        "review_threads": [{"isResolved": i >= unresolved} for i in range(max(unresolved, 1))],
        "errors": [],
    }


def evidence(**kwargs):
    return collector.build_report(snapshot(**kwargs))


def pr_event(action="synchronize", head=H1, at="2026-11-29T00:50:00Z", merged=False):
    return {"kind": "pull_request", "action": action, "head_sha": head, "at": at, "merged": merged}


def run_event(head=H1, at="2026-11-29T00:59:30Z", status="completed", conclusion="success", run_id=1):
    return {"kind": "workflow_run", "name": "build", "run_id": run_id, "run_attempt": 1,
            "head_sha": head, "at": at, "status": status, "conclusion": conclusion}


def previous(head=H1, key=None, count=1, at="2026-11-29T01:00:00Z", status="EVIDENCE_COLLECTED"):
    return {"head_sha": head, "collected_at": at, "status": status, "refresh_key": key, "refresh_count": count}


def settled_plan(head=H1, events=None):
    """A WAIT plan: the previous collection already covered every observation."""
    events = events if events is not None else [pr_event(head=head), run_event(head=head)]
    first = rp.plan_refresh(events)
    plan = rp.plan_refresh(events, previous(head=head, key=first["refresh_key"]))
    assert plan["decision"] == "WAIT", plan
    return plan


class ComposeTests(unittest.TestCase):
    def test_consistent_only_on_same_exact_head_and_never_approval(self):
        out = rs.compose(evidence(), settled_plan())
        self.assertEqual(out["status"], "CONSISTENT")
        self.assertEqual(out["exact_head_sha"], H1)
        self.assertIs(out["is_approval"], False)
        self.assertIs(out["merge_authorized"], False)
        self.assertNotIn("PASS", json.dumps(out))
        self.assertFalse(out["refresh_due"])

    def test_head_mismatch_between_evidence_and_plan_is_stale(self):
        events = [pr_event(head=H1), pr_event(head=H2, at="2026-11-29T01:10:00Z")]
        plan = rp.plan_refresh(events, previous(head=H1))
        out = rs.compose(evidence(head=H1), plan)
        self.assertEqual(out["status"], "STALE")
        self.assertIsNone(out["exact_head_sha"])
        self.assertTrue(out["refresh_due"])
        self.assertIn("evidence head differs from the planner's latest head", out["reasons"])

    def test_collector_stale_head_is_stale(self):
        out = rs.compose(evidence(head=H1, current=H2), settled_plan(head=H2))
        self.assertEqual(out["status"], "STALE")
        self.assertIsNone(out["exact_head_sha"])

    def test_newer_observation_since_evidence_is_stale_not_consistent(self):
        events = [pr_event(), run_event(), {"kind": "review", "head_sha": H1, "at": "2026-11-29T01:05:00Z"}]
        first = rp.plan_refresh(events[:2])
        plan = rp.plan_refresh(events, previous(key=first["refresh_key"]))
        self.assertEqual(plan["decision"], "REFRESH")
        out = rs.compose(evidence(), plan)
        self.assertEqual(out["status"], "STALE")
        self.assertTrue(out["refresh_due"])
        self.assertEqual(out["refresh_key"], plan["refresh_key"])

    def test_blocker_on_latest_head_stays_blocked_even_when_refresh_due(self):
        events = [pr_event(), run_event(conclusion="failure"),
                  {"kind": "review", "head_sha": H1, "at": "2026-11-29T01:05:00Z"}]
        plan = rp.plan_refresh(events, previous(status="BLOCKED"))
        self.assertEqual(plan["decision"], "REFRESH")
        out = rs.compose(evidence(ci="failure"), plan)
        self.assertEqual(out["status"], "BLOCKED")
        self.assertEqual(out["exact_head_sha"], H1)
        self.assertTrue(out["refresh_due"])

    def test_unresolved_threads_and_changes_requested_are_blocked(self):
        self.assertEqual(rs.compose(evidence(unresolved=2), settled_plan())["status"], "BLOCKED")
        self.assertEqual(rs.compose(evidence(review_state="CHANGES_REQUESTED"), settled_plan())["status"],
                         "BLOCKED")

    def test_pending_ci_in_evidence_is_pending(self):
        events = [pr_event(), run_event(status="in_progress", conclusion=None)]
        out = rs.compose(evidence(ci_status="in_progress"), settled_plan(events=events))
        self.assertEqual(out["status"], "PENDING")

    def test_run_in_progress_seen_by_planner_after_success_evidence_is_pending(self):
        events = [pr_event(), run_event(status="in_progress", conclusion=None, run_id=2)]
        out = rs.compose(evidence(), settled_plan(events=events))
        self.assertEqual(out["status"], "PENDING")
        self.assertIn("workflow run observed in progress after the evidence", out["reasons"])

    def test_closed_and_merged(self):
        for merged, reason in ((True, "pull request merged"), (False, "pull request closed")):
            plan = rp.plan_refresh([pr_event(), pr_event("closed", at="2026-11-29T02:00:00Z", merged=merged)])
            out = rs.compose(evidence(), plan)
            self.assertEqual(out["status"], "CLOSED")
            self.assertEqual(out["reasons"], [reason])
            self.assertIsNone(out["exact_head_sha"])

    def test_close_on_a_head_the_evidence_does_not_describe_is_unknown(self):
        for merged in (True, False):
            plan = rp.plan_refresh([pr_event(head=H2),
                                    pr_event("closed", head=H2, at="2026-11-29T02:00:00Z", merged=merged)])
            self.assertEqual(plan["decision"], "DONE")
            out = rs.compose(evidence(head=H1), plan)
            self.assertEqual(out["status"], "UNKNOWN")
            self.assertEqual(out["reasons"], ["close observed on a head the evidence does not describe"])

    def test_close_with_unverified_evidence_head_is_unknown(self):
        snap = snapshot()
        snap["pull_request"]["head_sha_after"] = None
        plan = rp.plan_refresh([pr_event(), pr_event("closed", at="2026-11-29T02:00:00Z")])
        self.assertEqual(rs.compose(collector.build_report(snap), plan)["status"], "UNKNOWN")

    def test_refresh_bound_is_unknown_not_consistent(self):
        plan = rp.plan_refresh([pr_event()], previous(count=6))
        self.assertEqual(plan["decision"], "DONE")
        out = rs.compose(evidence(), plan)
        self.assertEqual(out["status"], "UNKNOWN")

    def test_plan_unknown_is_unknown(self):
        plan = rp.plan_refresh("not a list")
        self.assertEqual(rs.compose(evidence(), plan)["status"], "UNKNOWN")

    def test_evidence_unknown_is_unknown(self):
        report = collector.build_report({"errors": ["collection failed"]})
        out = rs.compose(report, settled_plan())
        self.assertEqual(out["status"], "UNKNOWN")
        self.assertIn("evidence status is UNKNOWN", out["reasons"])

    def test_no_exact_head_review_is_unknown(self):
        out = rs.compose(evidence(review_commit=H2), settled_plan())
        self.assertEqual(out["status"], "UNKNOWN")

    def test_blocked_with_unverified_head_is_unknown(self):
        snap = snapshot(unresolved=1)
        snap["pull_request"]["head_sha_after"] = None
        report = collector.build_report(snap)
        self.assertEqual(report["status"], "BLOCKED")
        out = rs.compose(report, settled_plan())
        self.assertEqual(out["status"], "UNKNOWN")
        self.assertIn("evidence head could not be verified", out["reasons"])

    def test_missing_inputs_are_unknown(self):
        for ev, plan in ((None, settled_plan()), (evidence(), None), ([], {}), ("x", 1)):
            out = rs.compose(ev, plan)
            self.assertEqual(out["status"], "UNKNOWN")
            self.assertIs(out["is_approval"], False)


class ContradictionTests(unittest.TestCase):
    def assertUnknown(self, ev, plan, reason):
        out = rs.compose(ev, plan)
        self.assertEqual(out["status"], "UNKNOWN", out)
        self.assertIn(reason, out["reasons"])

    def test_evidence_claiming_approval_is_rejected(self):
        for value in (True, None, "false", 0):
            ev = evidence()
            ev["is_approval"] = value
            self.assertUnknown(ev, settled_plan(), "evidence report claims approval")

    def test_verdict_upgraded_without_sections_is_rejected(self):
        ev = evidence(ci="failure")
        ev["status"] = "EVIDENCE_COLLECTED"
        self.assertUnknown(ev, settled_plan(), "evidence verdict contradicts its sections")

    def test_current_head_with_mismatched_shas_is_rejected(self):
        ev = evidence()
        ev["head"]["current_head_sha"] = H2
        self.assertUnknown(ev, settled_plan(), "evidence head contradicts its status")

    def test_schema_and_type_violations(self):
        for mutate in (
            lambda e: e.update(schema_version=2),
            lambda e: e.update(schema_version=True),
            lambda e: e.update(status="PASS"),
            lambda e: e.update(head="x"),
            lambda e: e["head"].update(event_head_sha="not-a-sha"),
            lambda e: e.pop("review_threads"),
            lambda e: e["ci"].pop("status"),
        ):
            ev = evidence()
            mutate(ev)
            self.assertEqual(rs.compose(ev, settled_plan())["status"], "UNKNOWN")

    def test_plan_violations(self):
        good = settled_plan()
        for mutate in (
            lambda p: p.update(schema_version=2),
            lambda p: p.update(decision="GO"),
            lambda p: p.update(terminal=True),
            lambda p: p.update(latest_head=None),
            lambda p: p.update(refresh_key="xyz"),
            lambda p: p.update(latest_runs="none"),
            lambda p: p.update(latest_runs=[{"status": "completed"}]),
            lambda p: p.update(reasons=[1]),
            lambda p: p.update(side_effects="dispatched"),
        ):
            plan = copy.deepcopy(good)
            mutate(plan)
            self.assertEqual(rs.compose(evidence(), plan)["status"], "UNKNOWN", plan)

    def test_unhashable_or_wrong_type_fields_are_unknown_not_crash(self):
        wrong_values = ([], {}, [1], {"a": 1}, 1, 1.5, True, None)
        evidence_fields = (
            ("status",), ("schema_version",), ("is_approval",), ("head", "status"),
            ("head", "event_head_sha"), ("ci", "status"), ("reviews", "status"),
            ("review_threads", "status"), ("review_threads", "unresolved"), ("provenance",),
            ("provenance", "pull_request"),
        )
        plan_fields = (("decision",), ("schema_version",), ("terminal",), ("latest_head",),
                       ("refresh_key",), ("reasons",), ("side_effects",), ("latest_runs",))
        for value in wrong_values:
            for path in evidence_fields:
                ev = evidence()
                target = ev
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = copy.deepcopy(value)
                out = rs.compose(ev, settled_plan())
                self.assertIs(out["is_approval"], False)
                type_valid = (path in {("provenance",), ("provenance", "pull_request")}
                              or (path == ("schema_version",) and value == 1 and value is not True))
                if not type_valid:
                    self.assertEqual(out["status"], "UNKNOWN", (path, value))
                rs.render_summary_ja(out)
            for path in plan_fields:
                plan = settled_plan()
                plan[path[0]] = copy.deepcopy(value)
                out = rs.compose(evidence(), plan)
                type_valid = ((path == ("refresh_key",) and value is None)
                              or (path in {("reasons",), ("latest_runs",)} and value == [])
                              or (path == ("schema_version",) and value == 1 and value is not True))
                if not type_valid:
                    self.assertEqual(out["status"], "UNKNOWN", (path, value))
                rs.render_summary_ja(out)
        for value in wrong_values:
            plan = settled_plan()
            plan["latest_runs"] = [{"name": "build", "status": copy.deepcopy(value)}]
            out = rs.compose(evidence(), plan)
            if value is not None:
                self.assertEqual(out["status"], "UNKNOWN", value)

    def test_done_without_known_reason_is_rejected(self):
        plan = rp.plan_refresh([pr_event(), pr_event("closed", at="2026-11-29T02:00:00Z")])
        plan["reasons"] = ["something else"]
        self.assertUnknown(evidence(), plan, "refresh plan is internally inconsistent")
        plan["reasons"] = ["pull request merged", "pull request closed"]
        self.assertUnknown(evidence(), plan, "refresh plan is internally inconsistent")

    def test_inputs_not_mutated(self):
        ev, plan = evidence(), settled_plan()
        ev_copy, plan_copy = copy.deepcopy(ev), copy.deepcopy(plan)
        rs.compose(ev, plan)
        self.assertEqual(ev, ev_copy)
        self.assertEqual(plan, plan_copy)


class RenderTests(unittest.TestCase):
    def test_summary_is_japanese_and_disclaims_approval(self):
        text = rs.render_summary_ja(rs.compose(evidence(), settled_plan()))
        self.assertIn("証跡は最新HEADで整合（承認ではありません）", text)
        self.assertIn("PASS・承認・merge可否を示すものではありません", text)
        self.assertIn("`aaaaaaaaaaaa`", text)

    def test_every_status_and_reason_has_japanese_label(self):
        self.assertEqual(set(rs.STATUS_LABELS_JA), set(rs.NEXT_ACTION_JA))
        cases = [
            (None, None),
            (evidence(), rp.plan_refresh([pr_event(), pr_event("closed", at="2026-11-29T02:00:00Z")])),
            (evidence(head=H1, current=H2), settled_plan(head=H2)),
            (evidence(ci="failure"), settled_plan()),
            (evidence(ci_status="in_progress"), settled_plan()),
        ]
        for ev, plan in cases:
            out = rs.compose(ev, plan)
            for reason in out["reasons"]:
                self.assertIn(reason, rs.REASON_LABELS_JA)
            rs.render_summary_ja(out)

    def test_unknown_summary_shows_unconfirmed_not_values(self):
        text = rs.render_summary_ja(rs.compose(None, None))
        self.assertIn("判定対象のHEAD: 未確認", text)
        self.assertIn("PR: 未確認", text)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ev = self.dir / "ev.json"
        self.plan = self.dir / "plan.json"
        self.ev.write_text(json.dumps(evidence()), encoding="utf-8")
        self.plan.write_text(json.dumps(settled_plan()), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rs.main(["--evidence", str(self.ev), "--plan", str(self.plan), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_stdout_json(self):
        code, out, err = self.run_cli()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "CONSISTENT")
        self.assertEqual(err, "")

    def test_output_and_summary_files(self):
        target, md = self.dir / "s.json", self.dir / "s.md"
        code, out, _ = self.run_cli("--output", str(target), "--summary", str(md))
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["status"], "CONSISTENT")
        self.assertIn("統合判定", md.read_text(encoding="utf-8"))

    def test_strict_json_rejections_exit_2(self):
        bad_inputs = {
            '{"a": 1, "a": 2}': "duplicate JSON object key",
            '{"a": NaN}': "non-finite JSON constant NaN",
            '{"a": Infinity}': "non-finite JSON constant Infinity",
            '{"a": 1e999}': "non-finite JSON number",
            '{"a": ' + "9" * 40 + "}": "integer literal longer",
            "[" * 70 + "]" * 70: "nesting deeper than",
            "{": "invalid JSON",
        }
        for text, message in bad_inputs.items():
            self.plan.write_text(text, encoding="utf-8")
            code, out, err = self.run_cli()
            self.assertEqual(code, 2, text)
            self.assertEqual(out, "")
            self.assertIn("plan: ", err)
            self.assertIn(message, err)

    def test_deep_nesting_in_strings_is_not_counted(self):
        report = evidence()
        report["provenance"]["event_name"] = "[" * 200
        self.ev.write_text(json.dumps(report), encoding="utf-8")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)

    def test_missing_and_non_utf8_files_exit_2(self):
        self.ev.unlink()
        code, _, err = self.run_cli()
        self.assertEqual((code, err.strip()), (2, "error: evidence: cannot read file"))
        self.ev.write_bytes(b"\xff\xfe")
        code, _, err = self.run_cli()
        self.assertEqual((code, err.strip()), (2, "error: evidence: not UTF-8"))

    def test_unwritable_output_exit_2_without_stdout(self):
        code, out, err = self.run_cli("--output", str(self.dir / "missing" / "s.json"))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(err.strip(), "error: cannot write output file")

    def test_valid_json_with_wrong_shape_is_unknown_report_not_crash(self):
        self.plan.write_text("[]", encoding="utf-8")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "UNKNOWN")

    def test_valid_json_with_unhashable_field_values_is_unknown_report(self):
        cases = []
        ev = evidence(); ev["status"] = []; cases.append((ev, settled_plan()))
        ev = evidence(); ev["head"]["status"] = {}; cases.append((ev, settled_plan()))
        plan = settled_plan(); plan["decision"] = []; cases.append((evidence(), plan))
        for ev, plan in cases:
            self.ev.write_text(json.dumps(ev), encoding="utf-8")
            self.plan.write_text(json.dumps(plan), encoding="utf-8")
            md = self.dir / "s.md"
            code, out, err = self.run_cli("--summary", str(md))
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out)["status"], "UNKNOWN")
            self.assertIn("UNKNOWN", md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
