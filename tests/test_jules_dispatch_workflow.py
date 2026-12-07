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
