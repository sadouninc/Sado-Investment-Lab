"""#1549: deliver today's Morning Dataset even when the AI report fails.

The AI Morning Analyst workflow used to commit the Morning Dataset only together
with the AI report. When the report step failed (e.g. the OpenAI model was
deprecated, #1546), the verified dataset was thrown away and Home kept showing
an older day. These tests pin the fallback step that commits only the dataset.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(".github/workflows/ai-morning-analyst.yml")
DATASET = "data/generated/public/morning-dataset.json"
FALLBACK_NAME = "Commit Morning Dataset when the AI report failed"

SUCCESS_COMMIT_RUN = """set -euo pipefail
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add 05_Daily_Reports/Morning
git add -f data/generated/diagnostics/openai
git add -f data/generated/public/morning-dataset.json
if git diff --cached --quiet; then
  echo "No report changes to commit."
  exit 0
fi
git commit -m "chore: add AI morning report ${AS_OF_JST}"
git push origin HEAD:main
"""


def _job() -> dict:
    payload = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return payload["jobs"]["generate"]


def _steps() -> list[dict]:
    return _job()["steps"]


def _step(name: str) -> dict:
    matches = [step for step in _steps() if step.get("name") == name]
    assert len(matches) == 1, name
    return matches[0]


def _index(name: str) -> int:
    return [step.get("name") for step in _steps()].index(name)


def test_dataset_verify_step_has_id():
    step = _step("Verify Morning Dataset repository sources are explicit")
    assert step["id"] == "dataset_verify"
    assert step["if"] == "steps.recovery.outputs.should_generate == 'true'"


def test_fallback_step_runs_only_after_a_failure_with_a_verified_dataset():
    step = _step(FALLBACK_NAME)
    condition = step["if"]
    assert "failure()" in condition
    assert "steps.recovery.outputs.should_generate == 'true'" in condition
    assert "steps.dataset_verify.outcome == 'success'" in condition
    assert "always()" not in condition
    # Placed after the normal commit so it is the last step of the job.
    assert _index(FALLBACK_NAME) == len(_steps()) - 1
    assert _index(FALLBACK_NAME) > _index("Commit report and diagnostics")
    assert _index(FALLBACK_NAME) > _index("Generate AI Morning Report")


def test_fallback_step_stages_only_the_morning_dataset():
    run = _step(FALLBACK_NAME)["run"]
    add_lines = [line.strip() for line in run.splitlines() if line.strip().startswith("git add")]
    assert add_lines == [f"git add -f {DATASET}"]
    assert "05_Daily_Reports" not in run
    assert "diagnostics" not in run
    assert "git reset -q\n" in run
    assert "git push origin HEAD:main" in run
    assert "AI report failed" in run
    assert "set -euo pipefail" in run


def test_failure_stays_visible():
    job = _job()
    assert "continue-on-error" not in job
    for step in _steps():
        assert "continue-on-error" not in step, step.get("name")


def test_success_commit_step_is_unchanged():
    step = _step("Commit report and diagnostics")
    assert step["if"] == "steps.recovery.outputs.should_generate == 'true'"
    assert step["run"] == SUCCESS_COMMIT_RUN


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="git/bash required")
def test_fallback_script_commits_and_pushes_only_the_dataset(tmp_path: Path):
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    _git(work, "config", "user.name", "test")
    _git(work, "config", "user.email", "test@example.invalid")
    dataset = work / DATASET
    dataset.parent.mkdir(parents=True)
    dataset.write_text('{"as_of": "2026-12-11"}\n', encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "base")
    _git(work, "remote", "add", "origin", str(remote))
    _git(work, "push", "-q", "origin", "HEAD:main")

    # State after a failed AI report: new dataset, partial report staged by a failed step.
    dataset.write_text('{"as_of": "2026-12-14"}\n', encoding="utf-8")
    report = work / "05_Daily_Reports/Morning/2026-12-14.md"
    report.parent.mkdir(parents=True)
    report.write_text("partial\n", encoding="utf-8")
    _git(work, "add", "05_Daily_Reports/Morning")

    script = _step(FALLBACK_NAME)["run"]
    env = {**os.environ, "AS_OF_JST": "2026-12-14"}
    subprocess.run(["bash", "-c", script], cwd=work, env=env, check=True, capture_output=True)

    files = _git(remote, "show", "--name-only", "--format=%s", "main").split("\n")
    assert files[0] == "chore: add Morning Dataset 2026-12-14 (AI report failed)"
    assert [f for f in files[1:] if f] == [DATASET]
    assert '"2026-12-14"' in _git(remote, "show", f"main:{DATASET}")
    # The partial report stays in the working tree but is not committed.
    assert report.exists()

    # A second invocation with no dataset change is a no-op.
    head = _git(remote, "rev-parse", "main")
    result = subprocess.run(["bash", "-c", script], cwd=work, env=env, check=True, capture_output=True, text=True)
    assert "No Morning Dataset changes to commit." in result.stdout
    assert _git(remote, "rev-parse", "main") == head


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="git/bash required")
def test_fallback_does_not_push_a_local_report_commit_after_a_failed_push(tmp_path: Path):
    """If the success commit step committed locally but its push failed, the
    fallback must not push that report commit (it exits before pushing)."""
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    _git(work, "config", "user.name", "test")
    _git(work, "config", "user.email", "test@example.invalid")
    dataset = work / DATASET
    dataset.parent.mkdir(parents=True)
    dataset.write_text('{"as_of": "2026-12-11"}\n', encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "base")
    _git(work, "remote", "add", "origin", str(remote))
    _git(work, "push", "-q", "origin", "HEAD:main")
    base = _git(remote, "rev-parse", "main")

    # Success commit step: report + diagnostics + dataset committed locally, push failed.
    dataset.write_text('{"as_of": "2026-12-14"}\n', encoding="utf-8")
    report = work / "05_Daily_Reports/Morning/2026-12-14.md"
    report.parent.mkdir(parents=True)
    report.write_text("# AI Morning Report\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "chore: add AI morning report 2026-12-14")

    script = _step(FALLBACK_NAME)["run"]
    env = {**os.environ, "AS_OF_JST": "2026-12-14"}
    result = subprocess.run(["bash", "-c", script], cwd=work, env=env, check=True, capture_output=True, text=True)
    assert "No Morning Dataset changes to commit." in result.stdout
    assert _git(remote, "rev-parse", "main") == base
