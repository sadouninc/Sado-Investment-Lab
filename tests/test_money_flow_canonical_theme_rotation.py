"""#1226 slice C: schedule runs process AI/DC -> Defense Drone -> Physical AI in turn.

担当: 🪐ソラ（SORA_SCHEDULED）
種別: Test

The step shell is extracted from `.github/workflows/money-flow-canonical.yml`
and executed locally with a fake `python -m scripts.money_flow_scheduled_run`
so the rotation behaviour is checked, not only the text.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "money-flow-canonical.yml"

AI_DC = "theme:ai-data-center-power-infrastructure"
DRONE = "theme:defense-drone-small-mass-domestic"
PHYSICAL = "theme:physical-ai-robotics-core"
FUSION = "theme:fusion-energy-component-supply-chain"
ROTATION = [AI_DC, DRONE, PHYSICAL]
SLUGS = {AI_DC: "ai-dc", DRONE: "defense-drone", PHYSICAL: "physical-ai", FUSION: "fusion"}
HISTORY = "data/generated/public/money-flow/history.jsonl"


def _step_block(text: str, step_name: str) -> str:
    marker = f"      - name: {step_name}\n"
    if marker not in text:
        raise AssertionError(f"step not found: {step_name}")
    rest = text.split(marker, 1)[1]
    end = rest.find("\n      - name: ")
    return rest if end == -1 else rest[:end]


def _step_script(text: str, step_name: str) -> str:
    run = _step_block(text, step_name).split("        run: |\n", 1)[1]
    lines = []
    for line in run.splitlines():
        if line.strip() and not line.startswith("          "):
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines)) + "\n"


def _isolate_tmp(script: str, directory: Path) -> str:
    """#1453: point fixed `/tmp/...` paths at a per-test directory.

    The workflow uses fixed names under /tmp, so two checkouts running this test
    at the same time would overwrite each other. `${RUNNER_TEMP:-/tmp}` is left
    as it is: it has no slash after `/tmp`, and the test sets RUNNER_TEMP.
    """
    return script.replace("/tmp/", f"{directory}/")


def _step_if(text: str, step_name: str) -> str:
    match = re.search(r"^        if: (.+)$", _step_block(text, step_name), re.M)
    assert match, step_name
    return match.group(1)


def _read_outputs(path: Path) -> dict[str, str]:
    outputs: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            outputs[key] = value
    return outputs


# Fake `python`: intercepts `-m scripts.money_flow_scheduled_run`, delegates the rest.
FAKE_PYTHON = textwrap.dedent(
    """\
    #!/bin/sh
    if [ "$1" = "-m" ] && [ "$2" = "scripts.money_flow_scheduled_run" ]; then
      theme=''
      prev=''
      for arg in "$@"; do
        if [ "$prev" = "--theme-id" ]; then theme="$arg"; fi
        prev="$arg"
      done
      echo "$theme" >> "$FAKE_CALLS"
      behaviour=$(grep "^$theme=" "$FAKE_PLAN" | cut -d= -f2)
      case "$behaviour" in
        COMPLETED)
          echo "{\\"as_of\\": \\"$theme\\"}" >> data/generated/public/money-flow/history.jsonl
          echo '{"status": "COMPLETED", "guard": {"reason": "READY"}, "result": {}}'
          exit 0 ;;
        SKIPPED)
          echo '{"status": "SKIPPED", "guard": {"reason": "MARKET_SESSION_NOT_CURRENT"}, "result": null}'
          exit 0 ;;
        FAIL_AFTER_WRITE)
          echo "{\\"partial\\": \\"$theme\\"}" >> data/generated/public/money-flow/history.jsonl
          echo 'boom' >&2
          exit 4 ;;
        *)
          echo "no plan for $theme" >&2
          exit 9 ;;
      esac
    fi
    exec "$REAL_PYTHON" "$@"
    """
)


class ScheduledThemeRotationRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.script = _step_script(cls.text, "Run guarded current-session snapshot").replace(
            "${{ steps.mode.outputs.as_of }}", "2026-12-02"
        )

    def _run(self, plan: dict[str, str], rotation: str, primary: str = AI_DC):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name)
        bin_dir = work / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "python"
        fake.write_text(FAKE_PYTHON, encoding="utf-8")
        fake.chmod(0o755)
        history = work / HISTORY
        history.parent.mkdir(parents=True)
        history.write_text('{"as_of": "seed"}\n', encoding="utf-8")
        plan_file = work / "plan"
        plan_file.write_text("".join(f"{k}={v}\n" for k, v in plan.items()), encoding="utf-8")
        calls = work / "calls"
        calls.write_text("", encoding="utf-8")
        output = work / "out"
        output.write_text("", encoding="utf-8")
        script = work / "scheduled.sh"
        fixed_tmp = work / "fixed-tmp"
        fixed_tmp.mkdir()
        script.write_text(_isolate_tmp(self.script, fixed_tmp), encoding="utf-8")
        env = dict(
            os.environ,
            PATH=f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            REAL_PYTHON=sys.executable,
            FAKE_PLAN=str(plan_file),
            FAKE_CALLS=str(calls),
            GITHUB_OUTPUT=str(output),
            ROTATION=rotation,
            PRIMARY_THEME=primary,
            RUNNER_TEMP=str(work),
        )
        # GitHub Actions runs `run:` blocks with `bash -e {0}`; test under the same errexit.
        result = subprocess.run(["bash", "-e", str(script)], cwd=work, env=env, capture_output=True, text=True)
        table = work / "money-flow-theme-status.md"
        return (
            result,
            _read_outputs(output),
            calls.read_text(encoding="utf-8").split(),
            history.read_text(encoding="utf-8") if history.exists() else None,
            table.read_text(encoding="utf-8") if table.exists() else "",
        )

    def test_schedule_processes_three_themes_in_order(self):
        result, out, calls, history, table = self._run({t: "COMPLETED" for t in ROTATION}, "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ROTATION)
        self.assertNotIn(FUSION, calls)
        self.assertEqual(out["completed_themes"], "," + ",".join(ROTATION) + ",")
        self.assertEqual(out["any_completed"], "true")
        self.assertEqual(out["failed_themes"], "")
        self.assertEqual(out["status"], "COMPLETED")
        for theme in ROTATION:
            self.assertIn(theme, history)
            self.assertIn(f"policy-lead-time-{SLUGS[theme]}-v2.json", out["persist_paths"])
            self.assertIn(f"| `{theme}` | `COMPLETED` |", table)

    def test_skipped_theme_does_not_stop_the_rest(self):
        plan = {AI_DC: "SKIPPED", DRONE: "COMPLETED", PHYSICAL: "COMPLETED"}
        result, out, calls, _history, table = self._run(plan, "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ROTATION)
        self.assertEqual(out["completed_themes"], f",{DRONE},{PHYSICAL},")
        self.assertEqual(out["status"], "SKIPPED")
        self.assertEqual(out["reason"], "MARKET_SESSION_NOT_CURRENT")
        self.assertNotIn("ai-dc", out["persist_paths"])
        self.assertIn(f"| `{AI_DC}` | `SKIPPED` | `MARKET_SESSION_NOT_CURRENT` |", table)

    def test_failed_theme_continues_is_rolled_back_and_reported(self):
        plan = {AI_DC: "COMPLETED", DRONE: "FAIL_AFTER_WRITE", PHYSICAL: "COMPLETED"}
        result, out, calls, history, table = self._run(plan, "true")
        # The step itself finishes so COMPLETED themes are persisted; the job
        # is failed afterwards by the dedicated step (see condition test).
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ROTATION)
        self.assertEqual(out["failed_themes"], DRONE)
        self.assertEqual(out["completed_themes"], f",{AI_DC},{PHYSICAL},")
        self.assertNotIn("partial", history)
        self.assertIn(AI_DC, history)
        self.assertIn(PHYSICAL, history)
        self.assertIn(f"| `{DRONE}` | `FAILED` | `exit 4` |", table)

    def test_all_failed_marks_nothing_completed(self):
        result, out, _calls, history, _table = self._run({t: "FAIL_AFTER_WRITE" for t in ROTATION}, "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(out["any_completed"], "false")
        self.assertEqual(out["failed_themes"], ",".join(ROTATION))
        self.assertEqual(history, '{"as_of": "seed"}\n')

    def test_single_theme_run_is_unchanged(self):
        result, out, calls, _history, _table = self._run({DRONE: "COMPLETED"}, "false", primary=DRONE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [DRONE])
        self.assertEqual(out["status"], "COMPLETED")
        self.assertEqual(out["completed_themes"], f",{DRONE},")

    def test_single_theme_failure_still_fails_the_step_immediately(self):
        result, out, calls, _history, _table = self._run({AI_DC: "FAIL_AFTER_WRITE"}, "false")
        self.assertEqual(result.returncode, 4)
        self.assertEqual(calls, [AI_DC])
        self.assertNotIn("status", out)
        self.assertNotIn("completed_themes", out)


class TmpIsolationTest(unittest.TestCase):
    def test_fixed_tmp_paths_move_and_runner_temp_stays(self):
        script = "A='/tmp/a.jsonl'\nB=\"/tmp/run-${T#theme:}.json\"\nC=\"${RUNNER_TEMP:-/tmp}/c.md\"\n"
        self.assertEqual(
            _isolate_tmp(script, Path("/work/x")),
            "A='/work/x/a.jsonl'\nB=\"/work/x/run-${T#theme:}.json\"\nC=\"${RUNNER_TEMP:-/tmp}/c.md\"\n",
        )


class ResolveRunModeRotationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = _step_script(WORKFLOW.read_text(encoding="utf-8"), "Resolve run mode")

    def _run(self, event: str, theme: str = "") -> dict[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.write_text("", encoding="utf-8")
            script = Path(tmp) / "mode.sh"
            script.write_text(self.script, encoding="utf-8")
            env = dict(os.environ, GITHUB_OUTPUT=str(out), INPUT_THEME_ID=theme, INPUT_AS_OF="2026-12-01",
                       BACKFILL_START="", BACKFILL_END="", EVENT_NAME=event)
            result = subprocess.run(["bash", "-e", str(script)], cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return _read_outputs(out)

    def test_only_schedule_rotates(self):
        self.assertEqual(self._run("schedule")["rotation"], "true")
        self.assertEqual(self._run("workflow_dispatch", AI_DC)["rotation"], "false")
        self.assertEqual(self._run("workflow_dispatch", DRONE)["theme_id"], DRONE)

    def test_dispatch_default_theme_is_still_ai_dc(self):
        out = self._run("workflow_dispatch")
        self.assertEqual(out["theme_id"], AI_DC)
        self.assertEqual(out["rotation"], "false")


class RotationConditionsContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def test_sector_runs_only_when_ai_dc_completed(self):
        cond = _step_if(self.text, "Run Sector canonical snapshot")
        self.assertIn(f"contains(steps.scheduled.outputs.completed_themes, ',{AI_DC},')", cond)
        for other in (DRONE, PHYSICAL, FUSION):
            self.assertNotIn(other, cond)

    def test_policy_lead_time_refresh_only_for_completed_theme_or_its_backfill(self):
        names = {
            AI_DC: "Refresh AI/DC Policy Lead-Time projection",
            DRONE: "Refresh Defense Drone Policy Lead-Time projection",
            PHYSICAL: "Refresh Physical AI Policy Lead-Time projection",
            FUSION: "Refresh Fusion Policy Lead-Time projection",
        }
        for theme, name in names.items():
            cond = _step_if(self.text, name)
            self.assertEqual(
                cond,
                f"(steps.mode.outputs.theme_id == '{theme}' && steps.mode.outputs.mode == 'BACKFILL') "
                f"|| contains(steps.scheduled.outputs.completed_themes, ',{theme},')",
            )
            self.assertNotIn("SECTOR_BOOTSTRAP", cond)
            self.assertIn(f"policy-lead-time-{SLUGS[theme]}-v2.json", _step_script(self.text, name))

    def test_output_paths_match_the_run_mode_mapping(self):
        mode = _step_script(self.text, "Resolve run mode")
        scheduled = _step_script(self.text, "Run guarded current-session snapshot")
        for slug in SLUGS.values():
            v1 = f"data/generated/public/money-flow/policy-lead-time-{slug}.json"
            v2 = f"data/generated/public/money-flow/policy-lead-time-{slug}-v2.json"
            self.assertIn(f"LEAD_TIME_OUTPUT='{v1}'", mode)
            self.assertIn(f"V2_OUTPUT='{v2}'", mode)
            self.assertIn(f"{v1} {v2}", scheduled)

    def test_rotation_excludes_fusion(self):
        scheduled = _step_script(self.text, "Run guarded current-session snapshot")
        line = next(l for l in scheduled.splitlines() if l.startswith("ROTATION_THEMES="))
        self.assertEqual(line, f"ROTATION_THEMES='{' '.join(ROTATION)}'")

    def test_persist_and_pages_follow_any_completed_theme(self):
        for name in ("Persist canonical Market Evidence", "Refresh Pages after canonical run"):
            cond = _step_if(self.text, name)
            self.assertIn("steps.scheduled.outputs.any_completed == 'true'", cond)
            self.assertIn("steps.mode.outputs.mode == 'BACKFILL'", cond)
            self.assertIn("steps.mode.outputs.mode == 'SECTOR_BOOTSTRAP'", cond)
        persist = _step_script(self.text, "Persist canonical Market Evidence")
        self.assertIn('for path in ${SCHEDULED_PERSIST_PATHS:-}; do', persist)
        self.assertNotIn("--force", persist)

    def test_failed_theme_fails_the_job_after_persist(self):
        steps = re.findall(r"^      - name: (.+)$", self.text, re.M)
        self.assertEqual(steps[-1], "Fail when a scheduled theme failed")
        self.assertLess(steps.index("Persist canonical Market Evidence"), steps.index(steps[-1]))
        self.assertEqual(
            _step_if(self.text, "Fail when a scheduled theme failed"),
            "always() && steps.scheduled.outputs.failed_themes != ''",
        )
        self.assertIn("exit 1", _step_script(self.text, "Fail when a scheduled theme failed"))

    def test_job_summary_reports_theme_status_table(self):
        summary = _step_script(self.text, "Job summary")
        self.assertIn('"${RUNNER_TEMP:-/tmp}/money-flow-theme-status.md"', summary)
        scheduled = _step_script(self.text, "Run guarded current-session snapshot")
        self.assertIn('STATUS_TABLE="${RUNNER_TEMP:-/tmp}/money-flow-theme-status.md"', scheduled)
        self.assertIn("### Theme status", summary)

    def test_triggers_permissions_concurrency_and_cron_unchanged(self):
        self.assertIn("    - cron: '30 8 * * 1-5'\n", self.text)
        self.assertIn("permissions:\n  contents: write\n  actions: write\n\n", self.text)
        self.assertIn("concurrency:\n  group: money-flow-canonical-run\n  cancel-in-progress: false\n", self.text)
        on_block = self.text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", on_block, re.M), ["push", "schedule", "workflow_dispatch"])


if __name__ == "__main__":
    unittest.main()
