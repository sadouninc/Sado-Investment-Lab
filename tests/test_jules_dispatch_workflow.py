"""#1353: Jules Dispatcher は定期起動しない（Jules 終了・#685 STOP）。

Jules は 2026-11-11 から read-only、2026-12-31 に終了し、
`google-labs-code/jules-action` が解決できず 11/24 から毎日の schedule 実行が
failure になっていた。定期起動（`schedule:`）だけを外し、手動起動と
権限はそのまま残すことを固定する。
"""

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/jules-dispatch.yml"


def _load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _triggers(workflow: dict) -> dict:
    # PyYAML (YAML 1.1) は `on:` キーを真偽値 True として読む。
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict), "workflow の on: が読めない"
    return triggers


def test_jules_dispatch_has_no_schedule_trigger():
    triggers = _triggers(_load())
    assert "schedule" not in triggers
    assert "cron:" not in WORKFLOW.read_text(encoding="utf-8")


def test_jules_dispatch_keeps_manual_trigger():
    triggers = _triggers(_load())
    assert "workflow_dispatch" in triggers


def test_jules_dispatch_permissions_unchanged():
    assert _load()["permissions"] == {
        "contents": "read",
        "issues": "write",
        "pull-requests": "read",
    }


# #1373: 自動起動を一切なくす（`issues: edited` と到達しない分岐を外す）。


def _all_if_conditions(workflow: dict) -> list:
    conditions = []
    for job in workflow["jobs"].values():
        if "if" in job:
            conditions.append(str(job["if"]))
        for step in job.get("steps", []):
            if "if" in step:
                conditions.append(str(step["if"]))
    return conditions


def test_jules_dispatch_triggers_are_manual_only():
    triggers = _triggers(_load())
    assert set(triggers) == {"workflow_dispatch"}


def test_jules_dispatch_conditions_have_no_schedule_or_issues_branch():
    conditions = _all_if_conditions(_load())
    assert conditions, "if: 条件が見つからない"
    for condition in conditions:
        assert "schedule" not in condition, condition
        assert "issues" not in condition, condition
        assert "JULES_PRODUCTION_ENABLED" not in condition, condition


def test_jules_dispatch_invokes_only_on_manual_execute():
    steps = {s.get("id"): s for s in _load()["jobs"]["dispatch"]["steps"] if s.get("id")}
    claim_if = " ".join(str(steps["claim"]["if"]).split())
    assert claim_if == (
        "steps.guard.outputs.result == 'DISPATCH_ALLOWED' && "
        "github.event_name == 'workflow_dispatch' && inputs.execute"
    )
    dry_run = next(
        s for s in _load()["jobs"]["dispatch"]["steps"] if s.get("name") == "Dry-run summary"
    )
    dry_if = " ".join(str(dry_run["if"]).split())
    assert dry_if == (
        "steps.guard.outputs.result == 'DISPATCH_ALLOWED' && "
        "!(github.event_name == 'workflow_dispatch' && inputs.execute)"
    )
