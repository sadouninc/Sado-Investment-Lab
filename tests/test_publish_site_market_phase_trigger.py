"""#1386: Market Phase の夕方の価格更新を当日中に公開 Pages へ出す。

`update-market-phase.yml` は GITHUB_TOKEN で push するため、`publish-site.yml` の
`push` トリガーは起動しない。代わりに `workflow_run`（完了で起動、success のときだけ
build）に Market Phase を加えていることを固定する。権限は変えない。

担当: 🪐ソラ
"""
from __future__ import annotations

from pathlib import Path
import unittest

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

    def test_build_runs_only_after_successful_workflow_run(self) -> None:
        condition = self.publish["jobs"]["build"]["if"]
        self.assertIn("github.event_name != 'workflow_run'", condition)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", condition)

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
