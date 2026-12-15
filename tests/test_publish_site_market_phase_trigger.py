"""#1386: Market Phase の夕方の価格更新を当日中に公開 Pages へ出す。

`update-market-phase.yml` は GITHUB_TOKEN で push するため、`publish-site.yml` の
`push` トリガーは起動しない。代わりに `workflow_run`（完了で起動、success のときだけ
build）に Market Phase を加えていることを固定する。権限は変えない。

#1551: AI Morning Analyst は AI レポートだけが失敗した日も検査済みの朝データを
main に commit する（#1549 / #1550）が、run は failure で終わる。その failure の
ときだけ build を走らせ、朝のうちに Home へ当日分を出す。Market Phase の failure・
cancelled・skipped では従来どおり走らないことも固定する。

#1582: build `if` に書かれた workflow 名の文字列が、実際の workflow ファイルの
`name:` と一致することを固定する。改名されたら `if` 側も黙って外れずテストで落ちる。

担当: 🪐ソラ
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
PUBLISH = WORKFLOWS / "publish-site.yml"
MARKET_PHASE = WORKFLOWS / "update-market-phase.yml"
MORNING_ANALYST = WORKFLOWS / "ai-morning-analyst.yml"


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(workflow: dict) -> dict:
    # PyYAML (YAML 1.1) reads the bare key `on` as boolean True.
    return workflow.get("on", workflow.get(True))


_CONTEXT_PATHS = (
    "github.event.workflow_run.conclusion",
    "github.event.workflow_run.name",
    "github.event_name",
)


_RUN_NAME = re.compile(r"github\.event\.workflow_run\.name\s*==\s*'([^']*)'")
_FAILURE_RUN_NAME = re.compile(
    r"github\.event\.workflow_run\.name\s*==\s*'([^']*)'\s*&&\s*"
    r"github\.event\.workflow_run\.conclusion\s*==\s*'failure'"
)


def _workflow_file_names() -> set[str]:
    """`name:` of every workflow file actually in .github/workflows."""
    names = set()
    for path in sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")]):
        workflow = _load(path)
        if isinstance(workflow, dict) and isinstance(workflow.get("name"), str):
            names.add(workflow["name"])
    return names


def _evaluate(condition: str, event_name: str, run_name: str = "", conclusion: str = "") -> bool:
    """Evaluate the build `if` for one event (only ==, !=, &&, ||, parentheses)."""
    values = {
        "github.event_name": event_name,
        "github.event.workflow_run.name": run_name,
        "github.event.workflow_run.conclusion": conclusion,
    }
    expression = condition
    for path in _CONTEXT_PATHS:
        expression = expression.replace(path, repr(values[path]))
    expression = expression.replace("&&", " and ").replace("||", " or ")
    # Anything left besides string literals, comparisons, and/or and parentheses
    # means the condition grew a construct this test does not understand.
    leftover = re.sub(r"'[^']*'|==|!=|\band\b|\bor\b|[()\s]", "", expression)
    if leftover:
        raise AssertionError(f"unsupported construct in build if: {leftover!r}")
    return bool(eval(expression, {"__builtins__": {}}, {}))  # sanitised above


class PublishSiteMarketPhaseTriggerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.publish = _load(PUBLISH)
        self.workflow_run = _triggers(self.publish)["workflow_run"]

    def test_workflow_run_lists_morning_analyst_and_market_phase(self) -> None:
        self.assertEqual(
            self.workflow_run["workflows"],
            ["AI Morning Analyst", "Update Sado Market Phase Analyzer"],
        )
        self.assertEqual(self.workflow_run["types"], ["completed"])

    def test_names_match_the_source_workflows(self) -> None:
        names = {_load(MARKET_PHASE)["name"], _load(MORNING_ANALYST)["name"]}
        self.assertEqual(set(self.workflow_run["workflows"]), names)

    def test_build_runs_after_successful_workflow_run(self) -> None:
        condition = self.publish["jobs"]["build"]["if"]
        self.assertIn("github.event_name != 'workflow_run'", condition)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", condition)

    def test_build_also_runs_after_ai_morning_analyst_failure_only(self) -> None:
        condition = self.publish["jobs"]["build"]["if"]
        self.assertIn("github.event.workflow_run.name == 'AI Morning Analyst'", condition)
        self.assertIn("github.event.workflow_run.conclusion == 'failure'", condition)
        # Market Phase must never be paired with failure in the condition.
        self.assertNotIn("Update Sado Market Phase Analyzer", condition)
        self.assertNotIn("cancelled", condition)
        self.assertNotIn("skipped", condition)
        self.assertNotIn("always()", condition)
        self.assertNotIn("failure()", condition)

    def test_failure_branch_names_the_actual_morning_analyst_workflow(self) -> None:
        condition = self.publish["jobs"]["build"]["if"]
        failure_names = _FAILURE_RUN_NAME.findall(condition)
        self.assertEqual(failure_names, [_load(MORNING_ANALYST)["name"]])

    def test_every_workflow_name_in_build_if_is_a_real_triggering_workflow(self) -> None:
        condition = self.publish["jobs"]["build"]["if"]
        names = _RUN_NAME.findall(condition)
        self.assertTrue(names, "build if no longer names any workflow_run")
        actual = _workflow_file_names()
        for name in names:
            with self.subTest(name=name):
                self.assertIn(name, self.workflow_run["workflows"])
                self.assertIn(name, actual)

    def test_build_condition_by_event(self) -> None:
        condition = self.publish["jobs"]["build"]["if"]
        ai = "AI Morning Analyst"
        mp = "Update Sado Market Phase Analyzer"
        cases = [
            (("push",), True),
            (("pull_request",), True),
            (("schedule",), True),
            (("workflow_dispatch",), True),
            (("workflow_run", ai, "success"), True),
            (("workflow_run", ai, "failure"), True),
            (("workflow_run", ai, "cancelled"), False),
            (("workflow_run", ai, "skipped"), False),
            (("workflow_run", ai, "timed_out"), False),
            (("workflow_run", mp, "success"), True),
            (("workflow_run", mp, "failure"), False),
            (("workflow_run", mp, "cancelled"), False),
            (("workflow_run", mp, "skipped"), False),
        ]
        for args, expected in cases:
            with self.subTest(event=args):
                self.assertIs(_evaluate(condition, *args), expected)

    def test_publish_jobs_follow_build_without_their_own_workflow_run_gate(self) -> None:
        # deploy / production-snapshot run only after build succeeded (implicit
        # success()), so widening build is enough; they must not re-filter on
        # workflow_run or bypass build with always().
        jobs = self.publish["jobs"]
        self.assertEqual(jobs["deploy"]["needs"], "build")
        self.assertEqual(jobs["deploy"]["if"], "github.event_name != 'pull_request'")
        self.assertEqual(jobs["production-snapshot"]["needs"], ["build", "deploy"])
        self.assertEqual(
            jobs["production-snapshot"]["if"],
            "github.event_name != 'pull_request' && needs.deploy.result == 'success'",
        )

    def test_workflow_run_checks_out_main(self) -> None:
        checkout = next(
            step for step in self.publish["jobs"]["build"]["steps"]
            if step.get("name") == "Checkout"
        )
        self.assertEqual(
            checkout["with"]["ref"],
            "${{ github.event_name == 'workflow_run' && 'main' || github.sha }}",
        )

    def test_permissions_unchanged(self) -> None:
        self.assertEqual(
            self.publish["permissions"],
            {"contents": "read", "pages": "write", "id-token": "write"},
        )


if __name__ == "__main__":
    unittest.main()
