from __future__ import annotations

import copy
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from scripts.handoff_contract_audit import (
    AC_MISSING,
    AUTONOMY_MISSING,
    AUTONOMY_NEGATED,
    AUTONOMY_NOT_STANDARD,
    CONFLICT,
    CONTRACT_COMPLETE_CONDITIONAL,
    DUPLICATE_HANDOFF,
    FIELD_CONFLICT,
    HANDOFF_INVALID,
    HANDOFFS_INVALID,
    HARD_DENY,
    HOLD,
    IN_PROGRESS,
    INCOMPLETE,
    NON_GOALS_MISSING,
    OWNER_MISMATCH,
    OWNER_MISSING,
    PATH_INVALID,
    PATH_NOT_EXACT,
    PATHS_EMPTY,
    PATHS_MISSING,
    POINTER_STATE_UNRECOGNIZED,
    RESULT_OK,
    RESULT_PARTIAL,
    RESULT_UNKNOWN,
    STATE_CONFLICT,
    STATUS_AMBIGUOUS,
    STATUS_MISSING,
    STATUS_NEGATED,
    STATUS_UNRECOGNIZED,
    VERDICTS,
    YELLOW_UNSPECIFIED,
    audit_handoff,
    audit_handoffs,
    main,
    parse_fields,
)

WORKER = "SYNTH_WORKER"

FIELDS = {
    "owner": f"担当: {WORKER} (exclusive conditional Single Implementation Owner)",
    "status": "Status: READY_AFTER_PREFLIGHT → READY_FOR_IMPLEMENTATION only after fresh preflight; otherwise HOLD.",
    "autonomy": "Autonomy: STANDARD after current preflight and ACK.",
    "ac": "Acceptance Criteria: 合成入力の欠損と矛盾を列挙する。",
    "paths": "Scope exact new-only paths: scripts/synth_module.py, tests/test_synth_module.py. Before editing confirm current main.",
    "yellow": "YELLOW permissions: own Issue ACK/preflight/evidence comments only.",
    "non_goals": "Non-goals: no live fetch, no workflow, no #79 changes.",
}


def body(*, drop: tuple[str, ...] = (), **override: str) -> str:
    """Synthetic handoff body in the team's field-line format."""

    lines = ["発信: 合成Flow Authority", "種別: Implementation Handoff"]
    for key, line in FIELDS.items():
        if key in drop:
            continue
        lines.append(override.get(key, line))
    return "\n".join(lines)


def gap_codes(entry: dict) -> list[str]:
    return [gap["gap"] for gap in entry["gaps"]]


class AuditHandoffTest(unittest.TestCase):
    # --- normal ------------------------------------------------------

    def test_complete_handoff_is_conditional_never_ready(self):
        entry = audit_handoff(issue=1000, body=body(), pointer_state="READY_AFTER_PREFLIGHT", expected_worker=WORKER)
        self.assertEqual(CONTRACT_COMPLETE_CONDITIONAL, entry["verdict"], entry["gaps"])
        self.assertEqual([], entry["gaps"])
        self.assertFalse(entry["verified_ready"])
        self.assertTrue(entry["requires_fresh_preflight_and_ack"])
        self.assertTrue(entry["autonomy_standard"])
        self.assertTrue(entry["autonomy_conditional"])
        self.assertEqual(["scripts/synth_module.py", "tests/test_synth_module.py"], entry["allowed_paths"])
        self.assertEqual("READY_AFTER_PREFLIGHT", entry["body_state"])
        self.assertEqual("EXPLICIT", entry["yellow_permissions"])

    def test_ready_claim_in_body_is_still_not_verified_ready(self):
        entry = audit_handoff(issue=1000, body=body(status="Status: READY_FOR_IMPLEMENTATION", autonomy="Autonomy: STANDARD"))
        self.assertEqual(CONTRACT_COMPLETE_CONDITIONAL, entry["verdict"])
        self.assertFalse(entry["verified_ready"])
        self.assertFalse(entry["autonomy_conditional"])

    def test_markdown_headings_bold_and_list_fields(self):
        text = "\n".join(
            [
                f"- **担当:** {WORKER}",
                "- **Status:** READY_AFTER_PREFLIGHT",
                "- **Autonomy:** STANDARD",
                "## Acceptance Criteria",
                "- 欠損を列挙する",
                "- 矛盾を列挙する",
                "## Allowed paths",
                "- `scripts/synth_module.py`",
                "## YELLOW permissions",
                "none",
                "## Non-goals",
                "- no live fetch",
            ]
        )
        entry = audit_handoff(issue=1001, body=text, expected_worker=WORKER)
        self.assertEqual(CONTRACT_COMPLETE_CONDITIONAL, entry["verdict"], entry["gaps"])
        self.assertEqual(["scripts/synth_module.py"], entry["allowed_paths"])
        self.assertEqual("NONE", entry["yellow_permissions"])
        self.assertIn("矛盾を列挙する", parse_fields(text)["ac"][0])

    # --- missing -----------------------------------------------------

    def test_each_missing_field_is_listed(self):
        expected = {
            "owner": OWNER_MISSING,
            "status": STATUS_MISSING,
            "autonomy": AUTONOMY_MISSING,
            "ac": AC_MISSING,
            "paths": PATHS_MISSING,
            "yellow": YELLOW_UNSPECIFIED,
            "non_goals": NON_GOALS_MISSING,
        }
        for field, code in expected.items():
            entry = audit_handoff(issue=1000, body=body(drop=(field,)))
            self.assertEqual(INCOMPLETE, entry["verdict"], field)
            self.assertEqual([code], gap_codes(entry), field)

    def test_empty_body_lists_every_gap(self):
        entry = audit_handoff(issue=1000, body="")
        self.assertEqual(INCOMPLETE, entry["verdict"])
        self.assertEqual(7, len(entry["gaps"]))
        self.assertEqual(INCOMPLETE, audit_handoff(issue=1000, body=None)["verdict"])

    def test_empty_values_are_gaps(self):
        entry = audit_handoff(issue=1000, body=body(ac="Acceptance Criteria:", non_goals="Non-goals:  "))
        self.assertEqual([AC_MISSING, NON_GOALS_MISSING], gap_codes(entry))
        entry = audit_handoff(issue=1000, body=body(paths="Allowed paths: 既存パターンに従う"))
        self.assertEqual([PATHS_EMPTY], gap_codes(entry))

    # --- mentions, quotations and negations ---------------------------

    def test_mentions_quotes_and_code_blocks_do_not_grant(self):
        prose = body(drop=("autonomy",)) + "\nこのhandoffは Autonomy: STANDARD をまだ付与しない。"
        quoted = body(drop=("autonomy",)) + "\n> Autonomy: STANDARD"
        fenced = body(drop=("autonomy",)) + "\n```\nAutonomy: STANDARD\n```"
        for text in (prose, quoted, fenced):
            entry = audit_handoff(issue=1000, body=text)
            self.assertFalse(entry["autonomy_standard"])
            self.assertEqual([AUTONOMY_MISSING], gap_codes(entry))

    def test_negated_or_non_standard_autonomy(self):
        for value in (
            "Autonomy: STANDARD is not granted",
            "Autonomy: STANDARD ではない",
            "Autonomy: STANDARD なし",
            "Autonomy: STANDARD revoked",
        ):
            entry = audit_handoff(issue=1000, body=body(autonomy=value))
            self.assertFalse(entry["autonomy_standard"], value)
            self.assertEqual([AUTONOMY_NEGATED], gap_codes(entry), value)
        for value in ("Autonomy: NOT STANDARD", "Autonomy: RESTRICTED", "Autonomy: standard", "Autonomy: STANDARDIZED"):
            entry = audit_handoff(issue=1000, body=body(autonomy=value))
            self.assertEqual([AUTONOMY_NOT_STANDARD], gap_codes(entry), value)

    # --- contradictions ----------------------------------------------

    def test_conflicting_field_values(self):
        text = body() + "\nAutonomy: RESTRICTED"
        entry = audit_handoff(issue=1000, body=text)
        self.assertEqual(CONFLICT, entry["verdict"])
        self.assertEqual([FIELD_CONFLICT], gap_codes(entry))
        self.assertFalse(entry["autonomy_standard"])
        same_twice = body() + "\n" + FIELDS["autonomy"]
        self.assertEqual(CONTRACT_COMPLETE_CONDITIONAL, audit_handoff(issue=1000, body=same_twice)["verdict"])

    def test_owner_mismatch_is_exact_token(self):
        entry = audit_handoff(issue=1000, body=body(owner="担当: SYNTH_WORKER_2"), expected_worker=WORKER)
        self.assertEqual([OWNER_MISMATCH], gap_codes(entry))
        entry = audit_handoff(issue=1000, body=body(owner="担当: synth_worker"), expected_worker=WORKER)
        self.assertEqual([OWNER_MISMATCH], gap_codes(entry))

    def test_hold_and_in_progress_are_never_ready(self):
        hold_body = audit_handoff(issue=1000, body=body(status="Status: DEPENDENCY_HOLD until #999 merges"))
        self.assertEqual(HOLD, hold_body["verdict"])
        hold_pointer = audit_handoff(issue=1000, body=body(), pointer_state="DEPENDENCY_HOLD")
        self.assertEqual(HOLD, hold_pointer["verdict"])
        self.assertEqual([STATE_CONFLICT], gap_codes(hold_pointer))
        implementing = audit_handoff(issue=1000, body=body(), pointer_state="IMPLEMENTING")
        self.assertEqual(IN_PROGRESS, implementing["verdict"])
        self.assertEqual([STATE_CONFLICT], gap_codes(implementing))
        for entry in (hold_body, hold_pointer, implementing):
            self.assertFalse(entry["verified_ready"])

    def test_ready_pointer_cannot_override_body_hold(self):
        entry = audit_handoff(issue=1000, body=body(status="Status: HOLD"), pointer_state="READY_FOR_IMPLEMENTATION")
        self.assertEqual(HOLD, entry["verdict"])
        self.assertEqual([STATE_CONFLICT], gap_codes(entry))

    def test_unrecognized_status_and_pointer(self):
        entry = audit_handoff(issue=1000, body=body(status="Status: almost ready"), pointer_state="GO")
        self.assertEqual([STATUS_UNRECOGNIZED, POINTER_STATE_UNRECOGNIZED], gap_codes(entry))
        self.assertEqual(INCOMPLETE, entry["verdict"])

    # --- boundaries ---------------------------------------------------

    def test_paths_must_be_exact_and_relative(self):
        entry = audit_handoff(issue=1000, body=body(paths="Allowed paths: scripts/*.py, ../secret.py, /etc/x.py, tests/test_a.py"))
        self.assertEqual([PATH_NOT_EXACT, PATH_INVALID, PATH_INVALID], gap_codes(entry))
        self.assertEqual(["tests/test_a.py"], entry["allowed_paths"])
        self.assertEqual(INCOMPLETE, entry["verdict"])

    def test_path_line_ignores_urls_and_issue_refs(self):
        entry = audit_handoff(
            issue=1000,
            body=body(
                paths="Scope exact paths: `docs/a.md`, scripts/pkg/, tests/ (see https://example.invalid/x.py, #738, e.g. 1.5). "
                "Confirm owner/path and path/overlap conflicts."
            ),
        )
        self.assertEqual(["docs/a.md", "scripts/pkg/", "tests/"], entry["allowed_paths"])
        self.assertEqual([], entry["gaps"])

    # --- review 6113007579 regressions --------------------------------

    def test_empty_owner_is_missing_without_expected_worker(self):
        for owner in ("担当:", "担当:   ", "- **担当:**"):
            entry = audit_handoff(issue=1000, body=body(owner=owner))
            self.assertEqual([OWNER_MISSING], gap_codes(entry), owner)
            self.assertEqual(INCOMPLETE, entry["verdict"], owner)
            self.assertIsNone(entry["owner"])
            entry = audit_handoff(issue=1000, body=body(owner=owner), expected_worker=WORKER)
            self.assertEqual([OWNER_MISSING], gap_codes(entry), owner)

    def test_contradictory_status_tokens_are_ambiguous(self):
        for value, verdict in (
            ("Status: READY_FOR_IMPLEMENTATION / HOLD", HOLD),
            ("Status: HOLD / READY_FOR_IMPLEMENTATION", HOLD),
            ("Status: READY_FOR_IMPLEMENTATION, IMPLEMENTING", IN_PROGRESS),
            ("Status: READY_FOR_IMPLEMENTATION or READY_AFTER_PREFLIGHT", CONFLICT),
            ("Status: (pending) → HOLD", HOLD),
        ):
            entry = audit_handoff(issue=1000, body=body(status=value))
            self.assertIn(STATUS_AMBIGUOUS, gap_codes(entry), value)
            self.assertIsNone(entry["body_state"], value)
            self.assertEqual(verdict, entry["verdict"], value)
            self.assertFalse(entry["verified_ready"])

    def test_negated_ready_status_is_not_ready(self):
        for value in ("Status: not READY_FOR_IMPLEMENTATION", "Status: READY_FOR_IMPLEMENTATION ではない"):
            entry = audit_handoff(issue=1000, body=body(status=value))
            self.assertEqual([STATUS_NEGATED], gap_codes(entry), value)
            self.assertIsNone(entry["body_state"])
            self.assertEqual(INCOMPLETE, entry["verdict"])
        # A negation never weakens a hold.
        entry = audit_handoff(issue=1000, body=body(status="Status: HOLD — not ready"))
        self.assertEqual(HOLD, entry["verdict"])

    def test_status_transitions_and_fallback(self):
        # Team format: conditional target is future, fallback clause ignored.
        entry = audit_handoff(issue=1000, body=body())
        self.assertEqual("READY_AFTER_PREFLIGHT", entry["body_state"])
        # Unconditional transition: the target is the current state.
        entry = audit_handoff(issue=1000, body=body(status="Status: READY_AFTER_PREFLIGHT → IMPLEMENTING（handoff に基づく）"))
        self.assertEqual("IMPLEMENTING", entry["body_state"])
        self.assertEqual(IN_PROGRESS, entry["verdict"])
        entry = audit_handoff(issue=1000, body=body(status="Status: IMPLEMENTING -> REVIEW_WAIT"))
        self.assertEqual("REVIEW_WAIT", entry["body_state"])

    def test_windows_absolute_and_uri_paths_are_invalid(self):
        entry = audit_handoff(
            issue=1000,
            body=body(paths="Allowed paths: C:/repo/file.py, c:\\repo\\x.py, file:///repo/y.py, tests/test_a.py"),
        )
        self.assertEqual([PATH_INVALID, PATH_INVALID, PATH_INVALID], gap_codes(entry))
        self.assertEqual(["tests/test_a.py"], entry["allowed_paths"])

    def test_globs_without_extension_are_not_silently_ignored(self):
        entry = audit_handoff(
            issue=1000,
            body=body(paths="Allowed paths: scripts/*/foo, scripts/**, tests/test_?, docs/[ab]/, tests/test_a.py"),
        )
        self.assertEqual([PATH_NOT_EXACT] * 4, gap_codes(entry))
        self.assertEqual(
            ["scripts/*/foo", "scripts/**", "tests/test_?", "docs/[ab]/"], [gap["path"] for gap in entry["gaps"]]
        )
        self.assertEqual(INCOMPLETE, entry["verdict"])
        # "**" in a value is a glob, not bold markup: never widened to "scripts/".
        entry = audit_handoff(issue=1000, body=body(paths="- **Allowed paths:** scripts/**, tests/test_a.py"))
        self.assertEqual([PATH_NOT_EXACT], gap_codes(entry))
        self.assertEqual(["tests/test_a.py"], entry["allowed_paths"])

    def test_fence_closes_only_on_matching_marker(self):
        for fenced in (
            "```\n~~~\nAutonomy: STANDARD\n```",
            "~~~\n```\nAutonomy: STANDARD\n~~~",
            "````\n```\nAutonomy: STANDARD\n````",
            "```python\n```js\nAutonomy: STANDARD\n```",
            "```\nAutonomy: STANDARD",  # unclosed: the rest stays hidden
        ):
            text = body(drop=("autonomy",)) + "\n" + fenced
            entry = audit_handoff(issue=1000, body=text)
            self.assertFalse(entry["autonomy_standard"], fenced)
            self.assertEqual([AUTONOMY_MISSING], gap_codes(entry), fenced)
        # A properly closed fence does not hide what follows.
        text = body(drop=("autonomy",)) + "\n~~~~\nx\n~~~~~\nAutonomy: STANDARD"
        self.assertTrue(audit_handoff(issue=1000, body=text)["autonomy_standard"])

    def test_issue_79_is_hard_deny(self):
        entry = audit_handoff(issue=79, body=body())
        self.assertEqual(HARD_DENY, entry["verdict"])
        self.assertIn("HARD_DENY_ISSUE", gap_codes(entry))


class AuditHandoffsTest(unittest.TestCase):
    def test_batch_counts_duplicates_and_invalid_items(self):
        handoffs = [
            {"issue": 1002, "body": body(), "pointer_state": "READY_AFTER_PREFLIGHT"},
            {"issue": 1001, "body": body(drop=("yellow",))},
            {"issue": 1003, "body": body()},
            {"issue": 1003, "body": body()},
            "x",
            {"issue": True, "body": body()},
            {"issue": 1004, "body": 5},
        ]
        result = audit_handoffs(handoffs)
        self.assertEqual(RESULT_PARTIAL, result["result_status"])
        self.assertEqual([4, 5, 6], [p["index"] for p in result["problems"]])
        self.assertTrue(all(p["problem"] == HANDOFF_INVALID for p in result["problems"]))
        self.assertEqual([1001, 1002, 1003, 1003], [e["issue"] for e in result["handoffs"]])
        dupes = [e for e in result["handoffs"] if e["issue"] == 1003]
        self.assertTrue(all(e["verdict"] == CONFLICT and DUPLICATE_HANDOFF in gap_codes(e) for e in dupes))
        self.assertEqual(1, result["counts"][CONTRACT_COMPLETE_CONDITIONAL])
        self.assertEqual(1, result["counts"][INCOMPLETE])
        self.assertEqual(2, result["counts"][CONFLICT])
        self.assertEqual(set(VERDICTS), set(result["counts"]))

    def test_all_complete_is_ok_and_empty_or_invalid_is_unknown(self):
        self.assertEqual(RESULT_OK, audit_handoffs([{"issue": 1000, "body": body()}])["result_status"])
        self.assertEqual(RESULT_UNKNOWN, audit_handoffs([])["result_status"])
        invalid = audit_handoffs({"issue": 1000})
        self.assertEqual(RESULT_UNKNOWN, invalid["result_status"])
        self.assertEqual(HANDOFFS_INVALID, invalid["problems"][0]["problem"])

    def test_inputs_not_mutated_and_deterministic(self):
        handoffs = [{"issue": 1001, "body": body()}, {"issue": 1000, "body": body(drop=("ac",))}]
        frozen = copy.deepcopy(handoffs)
        first = audit_handoffs(handoffs)
        self.assertEqual(frozen, handoffs)
        self.assertEqual(first, audit_handoffs(handoffs))

    def test_no_permission_or_signal_fields(self):
        flat = json.dumps(audit_handoffs([{"issue": 1000, "body": body()}]), ensure_ascii=False).lower()
        for forbidden in ("lease_id", "dispatch_id", "approved", "\"buy", "\"sell"):
            self.assertNotIn(forbidden, flat)

    def test_cli_exit_codes_and_strict_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"
            good.write_text(json.dumps({"handoffs": [{"issue": 1000, "body": body()}]}), encoding="utf-8")
            gaps = Path(tmp) / "gaps.json"
            gaps.write_text(json.dumps([{"issue": 1000, "body": ""}]), encoding="utf-8")
            dup_key = Path(tmp) / "dup.json"
            dup_key.write_text('{"handoffs": [], "handoffs": []}', encoding="utf-8")
            no_key = Path(tmp) / "no_key.json"
            no_key.write_text(json.dumps({"items": []}), encoding="utf-8")
            with unittest.mock.patch("sys.stdout"):
                self.assertEqual(0, main([str(good), "--worker", WORKER]))
                self.assertEqual(1, main([str(gaps)]))
                self.assertEqual(2, main([str(dup_key)]))
                self.assertEqual(2, main([str(no_key)]))
                self.assertEqual(2, main([str(Path(tmp) / "missing.json")]))


if __name__ == "__main__":
    unittest.main()
