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

#1816: `issue_comment` は #1815 の `research-feed-v1` を含む、OWNER・MEMBER・COLLABORATOR の
コメントだけ build する。評価器は `github.event.issue.number`・`contains(...)`（文字列と
`fromJSON` の配列）・`fromJSON(...)`・`!` を GitHub Actions と同じ意味で扱う。

担当: 🪐ソラ
"""
from __future__ import annotations

import json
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
    "github.event.comment.author_association",
    "github.event.workflow_run.conclusion",
    "github.event.workflow_run.name",
    "github.event.comment.body",
    "github.event.issue.number",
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


def _as_text(value: object) -> str:
    # GitHub Actions treats a missing context value (null) as '' in contains().
    return "" if value is None else str(value)


def _contains(search: object, item: object) -> bool:
    """GitHub Actions `contains`: case-insensitive; array search compares items."""
    if isinstance(search, list):
        return any(_as_text(entry).lower() == _as_text(item).lower() for entry in search)
    return _as_text(item).lower() in _as_text(search).lower()


def _from_json(text: str) -> object:
    return json.loads(text)


def _evaluate(
    condition: str,
    event_name: str,
    run_name: str = "",
    conclusion: str = "",
    issue_number: int | None = None,
    comment_body: str | None = None,
    author_association: str | None = None,
) -> bool:
    """Evaluate the build `if` for one event.

    Supported: ==, !=, &&, ||, !, parentheses, string and integer literals,
    contains(...) and fromJSON(...). Anything else fails the test.
    """
    values = {
        "github.event_name": event_name,
        "github.event.workflow_run.name": run_name,
        "github.event.workflow_run.conclusion": conclusion,
        "github.event.issue.number": issue_number,
        "github.event.comment.body": comment_body,
        "github.event.comment.author_association": author_association,
    }
    names: dict[str, object] = {"_contains": _contains, "_from_json": _from_json}
    expression = condition
    for index, path in enumerate(_CONTEXT_PATHS):
        # Context values go in as variables, so a comment body is never parsed.
        names[f"_v{index}"] = values[path]
        expression = expression.replace(path, f"_v{index}")
    expression = re.sub(r"\bcontains\(", "_contains(", expression)
    expression = re.sub(r"\bfromJSON\(", "_from_json(", expression)
    expression = expression.replace("&&", " and ").replace("||", " or ")
    expression = re.sub(r"!(?!=)", " not ", expression)
    # Anything left besides literals, comparisons, and/or/not, the supported
    # functions, context variables, commas and parentheses means the condition
    # grew a construct this test does not understand.
    leftover = re.sub(
        r"'[^']*'|==|!=|\band\b|\bor\b|\bnot\b|\b_contains\b|\b_from_json\b"
        r"|\b_v\d+\b|\b\d+\b|[(),\s]",
        "",
        expression,
    )
    if leftover:
        raise AssertionError(f"unsupported construct in build if: {leftover!r}")
    return bool(eval(expression, {"__builtins__": {}}, names))  # sanitised above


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
        feed_body = "<!-- research-feed-v1 -->\n```yaml\nschema: research-feed-v1\n```"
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
            # #1816: issue_comment only for #1815 research-feed-v1 by a trusted writer.
            (("issue_comment", "", "", 1815, feed_body, "OWNER"), True),
            (("issue_comment", "", "", 1815, feed_body, "MEMBER"), True),
            (("issue_comment", "", "", 1815, feed_body, "COLLABORATOR"), True),
            (("issue_comment", "", "", 1816, feed_body, "OWNER"), False),
            (("issue_comment", "", "", 1815, "ordinary comment", "OWNER"), False),
            (("issue_comment", "", "", 1815, feed_body, "NONE"), False),
            (("issue_comment", "", "", 1815, feed_body, "CONTRIBUTOR"), False),
            (("issue_comment", "", "", 1815, feed_body, None), False),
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
