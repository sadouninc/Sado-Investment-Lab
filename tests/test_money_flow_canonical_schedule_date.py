"""#1226 slice B: schedule as_of uses the scheduled date; persist retries the push.

The workflow shell is extracted from `.github/workflows/money-flow-canonical.yml`
and executed locally (a fake `date` on PATH, a local bare repository as
`origin`) so the behaviour is checked, not only the text.
"""

import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "money-flow-canonical.yml"


def _step_script(text: str, step_name: str) -> str:
    """Return the dedented `run: |` block of the named step."""
    marker = f"      - name: {step_name}\n"
    if marker not in text:
        raise AssertionError(f"step not found: {step_name}")
    rest = text.split(marker, 1)[1]
    end = rest.find("\n      - name: ")
    block = rest if end == -1 else rest[:end]
    run = block.split("        run: |\n", 1)[1]
    lines = []
    for line in run.splitlines():
        if line.strip() and not line.startswith("          "):
            # Anything after the run block inside the same step must be
            # step-level YAML (8-space keys), never a stray script line.
            if not line.startswith("        ") or line.startswith("         "):
                raise AssertionError(f"unexpected line ends run block of {step_name}: {line!r}")
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines)) + "\n"


# Last meaningful line of each extracted script; guards against silent truncation.
STEP_TAIL_MARKERS = {
    "Resolve run mode": "echo \"as_of=$AS_OF\" >> \"$GITHUB_OUTPUT\"",
    "Persist canonical Market Evidence": "done",
    "Job summary": "} >> \"$GITHUB_STEP_SUMMARY\"",
}


def _write_fake_date(bin_dir: Path, utc_date: str, jst_date: str) -> None:
    """`date -u +%F` -> utc_date, `TZ=Asia/Tokyo date +%F` -> jst_date."""
    script = textwrap.dedent(
        f"""\
        #!/bin/sh
        for arg in "$@"; do
          if [ "$arg" = "-u" ]; then echo '{utc_date}'; exit 0; fi
        done
        if [ "${{TZ:-}}" = "Asia/Tokyo" ]; then echo '{jst_date}'; exit 0; fi
        echo 'unexpected date call' >&2
        exit 9
        """
    )
    path = bin_dir / "date"
    path.write_text(script, encoding="utf-8")
    path.chmod(0o755)


def _read_outputs(path: Path) -> dict:
    outputs = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            outputs[key] = value
    return outputs


class ResolveRunModeScheduleDateTest(unittest.TestCase):
    """Schedule runs that start after JST midnight keep the scheduled date."""

    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.script = _step_script(cls.text, "Resolve run mode")

    def _run(self, event: str, utc_date: str, jst_date: str, as_of: str = "") -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            _write_fake_date(bin_dir, utc_date, jst_date)
            output = tmp_path / "out"
            output.write_text("", encoding="utf-8")
            script = tmp_path / "mode.sh"
            script.write_text(self.script, encoding="utf-8")
            env = {
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "GITHUB_OUTPUT": str(output),
                "INPUT_THEME_ID": "",
                "INPUT_AS_OF": as_of,
                "BACKFILL_START": "",
                "BACKFILL_END": "",
                "EVENT_NAME": event,
            }
            result = subprocess.run(
                ["bash", str(script)], env=env, cwd=ROOT, capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return _read_outputs(output)

    def test_delayed_schedule_run_after_jst_midnight_uses_scheduled_date(self):
        # Cron 08:30 UTC on 2026-10-07 started 15:39 UTC (= 2026-10-08 00:39 JST).
        out = self._run("schedule", utc_date="2026-10-07", jst_date="2026-10-08")
        self.assertEqual(out["mode"], "SCHEDULED")
        self.assertEqual(out["as_of"], "2026-10-07")
        self.assertEqual(out["as_of_source"], "schedule_utc_date")
        self.assertEqual(out["theme_id"], "theme:ai-data-center-power-infrastructure")

    def test_on_time_schedule_run_is_unchanged(self):
        out = self._run("schedule", utc_date="2026-12-01", jst_date="2026-12-01")
        self.assertEqual(out["as_of"], "2026-12-01")
        self.assertEqual(out["as_of_source"], "schedule_utc_date")

    def test_workflow_dispatch_default_keeps_jst_today(self):
        out = self._run("workflow_dispatch", utc_date="2026-10-07", jst_date="2026-10-08")
        self.assertEqual(out["mode"], "SCHEDULED")
        self.assertEqual(out["as_of"], "2026-10-08")
        self.assertEqual(out["as_of_source"], "jst_today")

    def test_explicit_as_of_input_wins_for_every_event(self):
        for event in ("workflow_dispatch", "schedule"):
            out = self._run(event, utc_date="2026-10-07", jst_date="2026-10-08", as_of="2026-09-30")
            self.assertEqual(out["as_of"], "2026-09-30")
            self.assertEqual(out["as_of_source"], "input")

    def test_run_delayed_past_utc_midnight_is_not_back_dated(self):
        # Cron for 2026-10-07 started 00:20 UTC 2026-10-08 (= 09:20 JST): the UTC
        # date is already the next day. Same date as the old JST rule; the guard
        # (benchmark latest session == as_of) decides, as before.
        out = self._run("schedule", utc_date="2026-10-08", jst_date="2026-10-08")
        self.assertEqual(out["as_of"], "2026-10-08")
        self.assertEqual(out["as_of_source"], "schedule_utc_date")

    def test_invalid_as_of_writes_no_partial_scheduled_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            output = tmp_path / "out"
            output.write_text("", encoding="utf-8")
            script = tmp_path / "mode.sh"
            script.write_text(self.script, encoding="utf-8")
            env = dict(os.environ, GITHUB_OUTPUT=str(output), INPUT_THEME_ID="",
                       INPUT_AS_OF="2026-13-40", BACKFILL_START="", BACKFILL_END="",
                       EVENT_NAME="workflow_dispatch")
            result = subprocess.run(["bash", str(script)], env=env, cwd=ROOT,
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            outputs = _read_outputs(output)
            for key in ("as_of_source", "mode", "as_of"):
                self.assertNotIn(key, outputs)

    def test_extracted_scripts_are_complete(self):
        for step, marker in STEP_TAIL_MARKERS.items():
            script = _step_script(self.text, step)
            self.assertEqual(marker, script.rstrip().splitlines()[-1].strip(), step)

    def test_guard_still_compares_the_resolved_date_with_the_exchange_session(self):
        # The guard step itself is untouched: the resolved as_of is passed as-is.
        guard = _step_script(self.text, "Run guarded current-session snapshot")
        self.assertIn("--as-of '${{ steps.mode.outputs.as_of }}'", guard)

    def test_job_summary_reports_the_scheduled_date_source(self):
        summary = _step_script(self.text, "Job summary")
        self.assertIn("steps.mode.outputs.as_of_source", summary)
        self.assertIn("scheduled session date", summary)


@unittest.skipUnless(shutil.which("git"), "git is required")
class PersistPushRetryTest(unittest.TestCase):
    """Persist rebases onto a moved main and retries; conflicts fail closed."""

    @classmethod
    def setUpClass(cls):
        text = WORKFLOW.read_text(encoding="utf-8")
        script = _step_script(text, "Persist canonical Market Evidence")
        script = script.replace(
            "${{ steps.mode.outputs.lead_time_output }}", "data/lead.json"
        ).replace("${{ steps.mode.outputs.v2_output }}", "data/lead-v2.json")
        cls.raw_script = script
        # Make the retry wait instant in tests.
        cls.script = re.sub(r"sleep \$\(\(attempt \* 10\)\)", "sleep 0", script)

    def _git(self, cwd: Path, *args: str) -> str:
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e")
        result = subprocess.run(
            ["git", *args], cwd=cwd, env=env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def _setup(self, tmp: Path):
        origin = tmp / "origin.git"
        self._git(tmp, "init", "-q", "--bare", "-b", "main", str(origin))
        seed = tmp / "seed"
        self._git(tmp, "clone", "-q", str(origin), str(seed))
        history = seed / "data/generated/public/money-flow/history.jsonl"
        history.parent.mkdir(parents=True)
        history.write_text('{"as_of": "2026-12-01"}\n', encoding="utf-8")
        (seed / "other.txt").write_text("base\n", encoding="utf-8")
        self._git(seed, "add", "-A")
        self._git(seed, "commit", "-q", "-m", "seed")
        self._git(seed, "push", "-q", "origin", "HEAD:main")
        work = tmp / "work"
        self._git(tmp, "clone", "-q", str(origin), str(work))
        return origin, seed, work

    def _run_persist(self, work: Path, script_text: str, hook: str = ""):
        script = work.parent / "persist.sh"
        script.write_text(script_text, encoding="utf-8")
        env = dict(os.environ)
        if hook:
            # A pre-push hook that moves origin/main once, emulating another
            # commit landing on main while the canonical run was computing.
            hooks = work / ".git" / "hooks"
            (hooks / "pre-push").write_text(hook, encoding="utf-8")
            (hooks / "pre-push").chmod(0o755)
        return subprocess.run(
            ["bash", str(script)], cwd=work, env=env, capture_output=True, text=True
        )

    def _append_history(self, work: Path, line: str):
        history = work / "data/generated/public/money-flow/history.jsonl"
        with history.open("a", encoding="utf-8") as fh:
            fh.write(line)

    def test_push_after_main_moved_is_rebased_and_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            origin, seed, work = self._setup(tmp_path)
            self._append_history(work, '{"as_of": "2026-12-02"}\n')
            hook = textwrap.dedent(
                f"""\
                #!/bin/sh
                flag="{tmp_path}/moved"
                [ -f "$flag" ] && exit 0
                touch "$flag"
                cd "{seed}" || exit 1
                unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
                echo other > other.txt
                git -c user.name=t -c user.email=t@e commit -q -am 'unrelated main commit' || exit 1
                git push -q origin HEAD:main || exit 1
                exit 0
                """
            )
            result = self._run_persist(work, self.script, hook)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("attempt 2/3", result.stdout)
            log = self._git(tmp_path, "--git-dir", str(origin), "log", "--format=%s", "main")
            self.assertEqual(
                log.splitlines(),
                [
                    "data: persist canonical Money Flow evidence [担当: automation]",
                    "unrelated main commit",
                    "seed",
                ],
            )

    def test_rebase_conflict_stops_without_force_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            origin, seed, work = self._setup(tmp_path)
            self._append_history(work, '{"as_of": "2026-12-02", "run": "work"}\n')
            # main gets a conflicting edit to the same history line.
            self._append_history(seed, '{"as_of": "2026-12-02", "run": "other"}\n')
            self._git(seed, "commit", "-q", "-am", "conflicting history")
            self._git(seed, "push", "-q", "origin", "HEAD:main")
            before = self._git(tmp_path, "--git-dir", str(origin), "rev-parse", "main")
            result = self._run_persist(work, self.script)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("fail-closed", result.stderr)
            after = self._git(tmp_path, "--git-dir", str(origin), "rev-parse", "main")
            self.assertEqual(before, after)
            # No rebase left half-done in the work tree.
            self.assertFalse((work / ".git" / "rebase-merge").exists())
            self.assertFalse((work / ".git" / "rebase-apply").exists())

    def test_persist_never_force_pushes_and_bounds_attempts(self):
        self.assertNotIn("--force", self.raw_script)
        self.assertNotRegex(self.raw_script, r"git push[^\n]*\s-f\b")
        self.assertNotIn("+HEAD:main", self.raw_script)
        self.assertIn("PUSH_ATTEMPTS=3", self.raw_script)
        self.assertIn("git pull --rebase origin main", self.raw_script)
        self.assertIn("git rebase --abort", self.raw_script)
        self.assertIn("sleep $((attempt * 10))", self.raw_script)

    def test_idempotent_rerun_still_exits_before_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            origin, _seed, work = self._setup(tmp_path)
            before = self._git(tmp_path, "--git-dir", str(origin), "rev-parse", "main")
            result = self._run_persist(work, self.script)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("idempotent rerun", result.stdout)
            after = self._git(tmp_path, "--git-dir", str(origin), "rev-parse", "main")
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
