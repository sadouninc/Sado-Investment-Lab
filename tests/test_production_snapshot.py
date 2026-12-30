"""#1523: copy of the deployed production Pages artifact on `pages-previews/production/`.

Fixes the `production-snapshot` job of publish-site.yml:
- it runs only after a successful production deploy and never for pull requests;
- it uses the deployed `github-pages` artifact as-is (no rebuild, no link rewrite,
  no PR PREVIEW banner), so `production/` holds the same bytes as the public site;
- it replaces only `production/`, keeps every `pr-*` namespace, never force-pushes,
  and retries a non-fast-forward rejection a bounded number of times;
- it records `production/production-snapshot.json` (source_sha, run_id, ...).

The real `run:` scripts from the workflow are executed against synthetic bare git
repositories (no network, no GitHub).

担当: 🪐ソラ
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "publish-site.yml"
SOURCE_SHA = "c" * 40


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _job() -> dict:
    return _workflow()["jobs"]["production-snapshot"]


def _step(name: str) -> dict:
    return next(step for step in _job()["steps"] if step.get("name") == name)


def _evaluate_if(expression: str, *, event_name: str, deploy_result: str) -> bool:
    """Evaluate the job's `if` for the two inputs it may depend on.

    Only the operators used by the job are supported; anything else fails the
    test so a future edit must update this evaluator consciously.
    """
    python = expression
    python = python.replace("github.event_name", repr(event_name))
    python = python.replace("needs.deploy.result", repr(deploy_result))
    python = python.replace("&&", " and ").replace("||", " or ")
    # Any context reference left outside quoted literals is unsupported.
    if re.search(r"[A-Za-z_(]", re.sub(r"'[^']*'|\band\b|\bor\b", "", python)):
        raise AssertionError(f"unsupported expression: {expression}")
    return bool(eval(python, {"__builtins__": {}}, {}))  # noqa: S307 - test-only, fixed input


class ProductionSnapshotWorkflowContractTest(unittest.TestCase):
    def test_job_depends_on_deploy_and_build(self) -> None:
        self.assertEqual(sorted(_job()["needs"]), ["build", "deploy"])

    def test_job_runs_only_after_successful_non_pr_deploy(self) -> None:
        expression = _job()["if"]
        for event in ("push", "schedule", "workflow_run", "workflow_dispatch"):
            self.assertTrue(_evaluate_if(expression, event_name=event, deploy_result="success"), event)
            for result in ("failure", "cancelled", "skipped"):
                self.assertFalse(
                    _evaluate_if(expression, event_name=event, deploy_result=result),
                    (event, result),
                )
        for result in ("success", "failure", "skipped"):
            self.assertFalse(_evaluate_if(expression, event_name="pull_request", deploy_result=result))

    def test_job_permission_is_contents_write_only(self) -> None:
        self.assertEqual(_job()["permissions"], {"contents": "write"})

    def test_workflow_level_permissions_and_existing_jobs_unchanged(self) -> None:
        workflow = _workflow()
        self.assertEqual(
            workflow["permissions"],
            {"contents": "read", "pages": "write", "id-token": "write"},
        )
        deploy = workflow["jobs"]["deploy"]
        self.assertEqual(deploy["if"], "github.event_name != 'pull_request'")
        self.assertEqual(deploy["needs"], "build")
        self.assertNotIn("continue-on-error", deploy)
        # Nothing existing waits on the snapshot, so its failure cannot hold back deploy.
        for name, job in workflow["jobs"].items():
            if name == "production-snapshot":
                continue
            needs = job.get("needs", [])
            needs = [needs] if isinstance(needs, str) else needs
            self.assertNotIn("production-snapshot", needs, name)

    def test_uses_deployed_artifact_without_rebuild_or_rewrite(self) -> None:
        steps = _job()["steps"]
        download = next(s for s in steps if str(s.get("uses", "")).startswith("actions/download-artifact@"))
        self.assertEqual(download["with"]["name"], "github-pages")
        text = json.dumps(steps)
        for forbidden in ("jekyll-build-pages", "build_site.py", "upload-pages-artifact",
                          "deploy-pages", "prepare_pr_preview", "PR PREVIEW"):
            self.assertNotIn(forbidden, text, forbidden)

    def test_push_is_never_forced_and_only_touches_production(self) -> None:
        script = _step("Publish production snapshot")["run"]
        push_lines = [line for line in script.splitlines() if "git push" in line]
        self.assertEqual(len(push_lines), 1)
        self.assertNotRegex(push_lines[0], r"--force|\s-f\b|\+[0-9a-z${]")
        self.assertIn('namespace="production"', script)
        self.assertIn('rm -rf "${wt:?}/${namespace}"', script)
        self.assertIn('git -C "${wt}" add -A -- "${namespace}"', script)
        self.assertNotIn("pr-", script)


def git(*args: str, cwd: Path, check: bool = True) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    result = subprocess.run(["git", *args], cwd=cwd, env=env, text=True,
                            capture_output=True, check=check)
    return result.stdout.strip()


# Which git invocation the flaky wrapper breaks: the shell test that matches
# it, the counter file name and the error it prints (#1908, #1916).
_FLAKY_COMMANDS: dict[str, tuple[str, str, str]] = {
    "fetch": ('[ "$1" = fetch ]', "fetch.count",
              "fatal: protocol error: bad pack header"),
    "worktree add": ('[ "$1" = worktree ] && [ "$2" = add ]', "worktree-add.count",
                     "fatal: could not open 'objects/pack': bad pack header"),
}


def install_flaky_git(bin_dir: Path, *, failures: int, command: str = "fetch") -> Path:
    """A `git` on PATH whose first `failures` runs of `command` die with exit 128.

    `command` is "fetch" (a broken transport) or "worktree add" (#1916). Every
    other command (and every later run of `command`) is the real git. Returns
    the counter file: one line per `command` attempted.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    real = shutil.which("git")
    assert real
    match, counter_name, message = _FLAKY_COMMANDS[command]
    counter = bin_dir / counter_name
    wrapper = bin_dir / "git"
    wrapper.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        if {match}; then
          echo x >> "{counter}"
          n=$(wc -l < "{counter}" | tr -d ' ')
          if [ "$n" -le {failures} ]; then
            echo "{message}" >&2
            exit 128
          fi
        fi
        exec "{real}" "$@"
        """))
    wrapper.chmod(0o755)
    return counter


SITE_FILES: dict[str, bytes] = {
    "index.html": (
        '<html><head><link rel="stylesheet" href="/Sado-Investment-Lab/assets/site.css">'
        '</head><body><a href="/Sado-Investment-Lab/framework/">Framework</a>'
        "<p>本番</p></body></html>"
    ).encode("utf-8"),
    "framework/index.html": b"<html><body>Framework</body></html>",
    "assets/site.css": b"body{color:#111}\n",
    "data/x.json": b'{"a": 1}\n',
}


class Sandbox:
    def __init__(self, root: Path):
        self.root = root
        self.origin = root / "origin.git"
        git("init", "--quiet", "--bare", str(self.origin), cwd=root)
        git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.origin)
        seed = root / "seed"
        git("init", "--quiet", "-b", "main", str(seed), cwd=root)
        (seed / "README.md").write_text("repo\n")
        git("add", ".", cwd=seed)
        git("commit", "--quiet", "-m", "init", cwd=seed)
        git("push", "--quiet", str(self.origin), "main", cwd=seed)
        self.workspace = root / "ws"
        git("clone", "--quiet", str(self.origin), str(self.workspace), cwd=root)

    def seed_branch(self, files: dict[str, str]) -> None:
        other = self.root / f"other-{len(list(self.root.iterdir()))}"
        git("clone", "--quiet", str(self.origin), str(other), cwd=self.root)
        if git("ls-remote", str(self.origin), "refs/heads/pages-previews", cwd=other):
            git("checkout", "--quiet", "-B", "pages-previews", "origin/pages-previews", cwd=other)
        else:
            git("checkout", "--quiet", "--orphan", "pages-previews", cwd=other)
            git("rm", "-rf", "--quiet", ".", cwd=other)
        for rel, content in files.items():
            target = other / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        git("add", "-A", cwd=other)
        git("commit", "--quiet", "-m", "seed", cwd=other)
        git("push", "--quiet", "origin", "HEAD:refs/heads/pages-previews", cwd=other)

    def write_artifact(self) -> None:
        # Same shape as actions/upload-pages-artifact: a tar of the site root.
        artifact = self.workspace / "production-artifact"
        artifact.mkdir()
        with tarfile.open(artifact / "artifact.tar", "w") as tar:
            for rel, content in SITE_FILES.items():
                info = tarfile.TarInfo(f"./{rel}")
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))

    def _run(self, step_name: str, extra_env: dict[str, str]) -> tuple[int, dict, str]:
        step = _step(step_name)
        output = self.root / f"out-{len(list(self.root.iterdir()))}.txt"
        output.write_text("")
        script = self.root / f"{step_name.replace(' ', '_')}.sh"
        script.write_text(step["run"])
        env = {**os.environ, "GITHUB_OUTPUT": str(output), "GITHUB_RUN_ID": "42",
               "GITHUB_STEP_SUMMARY": str(self.root / "summary.md")}
        for key, value in step.get("env", {}).items():
            env[key] = str(value)
        env.update(extra_env)
        proc = subprocess.run(["bash", "-e", str(script)], cwd=self.workspace, env=env,
                              text=True, capture_output=True, timeout=120)
        outputs = dict(line.split("=", 1) for line in output.read_text().splitlines() if "=" in line)
        return proc.returncode, outputs, proc.stdout + proc.stderr

    def prepare(self) -> tuple[int, str]:
        rc, _, log = self._run("Prepare production snapshot", {
            "SOURCE_SHA": SOURCE_SHA, "SOURCE_REF": SOURCE_SHA, "RUN_ID": "42",
            "RUN_ATTEMPT": "1", "EVENT_NAME": "push", "ARTIFACT_NAME": "github-pages",
        })
        return rc, log

    def publish(self, *, attempts: int = 5, path_prefix: Path | None = None) -> tuple[int, dict, str]:
        env = {
            "SOURCE_SHA": SOURCE_SHA,
            "SNAPSHOT_MAX_ATTEMPTS": str(attempts),
            "SNAPSHOT_BACKOFF_SECONDS": "0",
        }
        if path_prefix is not None:
            env["PATH"] = f"{path_prefix}{os.pathsep}{os.environ['PATH']}"
        return self._run("Publish production snapshot", env)

    def remote_tip(self) -> str:
        return git("rev-parse", "refs/heads/pages-previews", cwd=self.origin, check=False)

    def remote_bytes(self, path: str) -> bytes | None:
        result = subprocess.run(["git", "show", f"refs/heads/pages-previews:{path}"],
                                cwd=self.origin, capture_output=True)
        return result.stdout if result.returncode == 0 else None

    def remote_tree(self, prefix: str) -> list[str]:
        out = git("ls-tree", "-r", "--name-only", "refs/heads/pages-previews", prefix, cwd=self.origin)
        return sorted(out.split()) if out else []

    def install_competitor_hook(self, *, always: bool) -> None:
        competitor = self.root / "competitor"
        if not competitor.exists():
            git("clone", "--quiet", str(self.origin), str(competitor), cwd=self.root)
        marker = self.root / "competitor.marker"
        hook = self.workspace / ".git" / "hooks" / "pre-push"
        hook.write_text(textwrap.dedent(f"""\
            #!/bin/sh
            if [ "{'always' if always else 'once'}" = once ] && [ -e "{marker}" ]; then exit 0; fi
            touch "{marker}"
            echo x >> "{marker}.count"
            n=$(wc -l < "{marker}.count" | tr -d ' ')
            cd "{competitor}" || exit 1
            export GIT_AUTHOR_NAME=c GIT_AUTHOR_EMAIL=c@example.com GIT_COMMITTER_NAME=c GIT_COMMITTER_EMAIL=c@example.com
            unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
            git fetch --quiet origin
            if git rev-parse --verify --quiet origin/pages-previews >/dev/null; then
              git checkout --quiet -B pages-previews origin/pages-previews
            else
              git checkout --quiet --orphan pages-previews && git rm -rf --quiet . >/dev/null 2>&1
            fi
            mkdir -p pr-99 && date +%s%N > "pr-99/stamp-$n"
            git add -A && git commit --quiet -m "competitor $n" && git push --quiet origin HEAD:refs/heads/pages-previews
            exit 0
            """))
        hook.chmod(0o755)


class ProductionSnapshotPublishTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sb = Sandbox(Path(self._tmp.name))
        self.sb.write_artifact()
        rc, log = self.sb.prepare()
        self.assertEqual(rc, 0, log)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_snapshot_is_byte_identical_to_deployed_artifact(self) -> None:
        rc, out, log = self.sb.publish()
        self.assertEqual(rc, 0, log)
        self.assertEqual(out["state"], "published")
        self.assertEqual(out["snapshot_ref"], self.sb.remote_tip())
        for rel, content in SITE_FILES.items():
            self.assertEqual(self.sb.remote_bytes(f"production/{rel}"), content, rel)
        index = self.sb.remote_bytes("production/index.html") or b""
        self.assertNotIn(b"PR PREVIEW", index)
        self.assertNotIn(b"sado-pr-preview-banner", index)
        self.assertEqual(self.sb.remote_bytes("production/.nojekyll"), b"")
        expected = sorted(f"production/{rel}" for rel in SITE_FILES) + [
            "production/.nojekyll", "production/production-snapshot.json",
        ]
        self.assertEqual(self.sb.remote_tree("production/"), sorted(expected))

    def test_metadata_records_source_and_run(self) -> None:
        rc, _, log = self.sb.publish()
        self.assertEqual(rc, 0, log)
        meta = json.loads(self.sb.remote_bytes("production/production-snapshot.json") or b"{}")
        self.assertEqual(meta["source_sha"], SOURCE_SHA)
        self.assertEqual(meta["run_id"], 42)
        self.assertEqual(meta["run_attempt"], 1)
        self.assertEqual(meta["event"], "push")
        self.assertEqual(meta["artifact_name"], "github-pages")
        self.assertRegex(meta["deployed_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertIs(meta["production"], True)
        self.assertIs(meta["rewritten"], False)
        self.assertEqual(meta["base_path"], "/Sado-Investment-Lab/")

    def test_replaces_previous_production_and_keeps_pr_namespaces(self) -> None:
        self.sb.seed_branch({
            "pr-7/index.html": "PR 7",
            "pr-1500/index.html": "PR 1500",
            "production/old-page.html": "stale production",
            "production/index.html": "old index",
        })
        rc, _, log = self.sb.publish()
        self.assertEqual(rc, 0, log)
        self.assertEqual(self.sb.remote_bytes("pr-7/index.html"), b"PR 7")
        self.assertEqual(self.sb.remote_bytes("pr-1500/index.html"), b"PR 1500")
        self.assertIsNone(self.sb.remote_bytes("production/old-page.html"))
        self.assertEqual(self.sb.remote_bytes("production/index.html"), SITE_FILES["index.html"])

    def test_non_fast_forward_race_retries_without_force(self) -> None:
        self.sb.seed_branch({"pr-7/index.html": "PR 7"})
        self.sb.install_competitor_hook(always=False)
        rc, out, log = self.sb.publish()
        self.assertEqual(rc, 0, log)
        self.assertEqual(out["attempts"], "2")
        self.assertIn("production snapshot push rejected (attempt 1/5)", log)
        tip = self.sb.remote_tip()
        competitor = git("log", "--format=%H", "--grep=competitor", "-1", "refs/heads/pages-previews",
                         cwd=self.sb.origin)
        self.assertTrue(competitor)
        subprocess.run(["git", "merge-base", "--is-ancestor", competitor, tip],
                       cwd=self.sb.origin, check=True)
        self.assertEqual(self.sb.remote_bytes("pr-7/index.html"), b"PR 7")
        self.assertTrue(self.sb.remote_tree("pr-99/"))

    def test_retry_exhaustion_fails_closed_and_keeps_other_writers(self) -> None:
        self.sb.install_competitor_hook(always=True)
        rc, out, log = self.sb.publish(attempts=3)
        self.assertNotEqual(rc, 0)
        self.assertEqual(out.get("state"), "failed")
        self.assertNotIn("snapshot_ref", out)
        self.assertIn("failed after 3 attempts (no force push)", log)
        self.assertIsNone(self.sb.remote_bytes("production/index.html"))
        self.assertEqual(len(self.sb.remote_tree("pr-99/")), 3)


    def test_transient_fetch_failure_is_retried(self) -> None:
        # #1908: run 52646656696 died on `bad pack header` in the first fetch.
        self.sb.seed_branch({"pr-7/index.html": "PR 7"})
        counter = install_flaky_git(self.sb.root / "flaky-bin", failures=1)
        rc, out, log = self.sb.publish(path_prefix=counter.parent)
        self.assertEqual(rc, 0, log)
        self.assertEqual(out["state"], "published")
        self.assertEqual(out["attempts"], "2")
        self.assertIn("production snapshot fetch of pages-previews failed (exit 128, attempt 1/5)", log)
        self.assertEqual(len(counter.read_text().splitlines()), 2)
        self.assertEqual(out["snapshot_ref"], self.sb.remote_tip())
        self.assertEqual(self.sb.remote_bytes("production/index.html"), SITE_FILES["index.html"])
        self.assertEqual(self.sb.remote_bytes("pr-7/index.html"), b"PR 7")

    def test_fetch_failure_on_every_attempt_fails_closed(self) -> None:
        self.sb.seed_branch({"pr-7/index.html": "PR 7"})
        before = self.sb.remote_tip()
        counter = install_flaky_git(self.sb.root / "flaky-bin", failures=99)
        rc, out, log = self.sb.publish(attempts=3, path_prefix=counter.parent)
        self.assertNotEqual(rc, 0)
        self.assertEqual(out.get("state"), "failed")
        self.assertNotIn("snapshot_ref", out)
        self.assertIn("failed after 3 attempts (no force push)", log)
        self.assertEqual(len(counter.read_text().splitlines()), 3)
        # Nothing pushed, no fresh branch: the remote tip is untouched.
        self.assertEqual(self.sb.remote_tip(), before)
        self.assertIsNone(self.sb.remote_bytes("production/index.html"))
        self.assertEqual(self.sb.remote_bytes("pr-7/index.html"), b"PR 7")

    def test_transient_worktree_add_failure_is_retried(self) -> None:
        # #1916 (PR #1915 P3-1): the fetch succeeds but `git worktree add` of the
        # fetched tip fails once; the next attempt must publish.
        self.sb.seed_branch({"pr-7/index.html": "PR 7"})
        counter = install_flaky_git(self.sb.root / "flaky-bin", failures=1, command="worktree add")
        rc, out, log = self.sb.publish(path_prefix=counter.parent)
        self.assertEqual(rc, 0, log)
        self.assertEqual(out["state"], "published")
        self.assertEqual(out["attempts"], "2")
        self.assertIn(
            "production snapshot worktree add of pages-previews failed (exit 128, attempt 1/5)", log)
        self.assertNotIn("production snapshot fetch of pages-previews failed", log)
        self.assertEqual(len(counter.read_text().splitlines()), 2)
        self.assertEqual(out["snapshot_ref"], self.sb.remote_tip())
        self.assertEqual(self.sb.remote_bytes("production/index.html"), SITE_FILES["index.html"])
        self.assertEqual(self.sb.remote_bytes("pr-7/index.html"), b"PR 7")

    def test_worktree_add_failure_on_every_attempt_fails_closed(self) -> None:
        self.sb.seed_branch({"pr-7/index.html": "PR 7"})
        before = self.sb.remote_tip()
        counter = install_flaky_git(self.sb.root / "flaky-bin", failures=99, command="worktree add")
        rc, out, log = self.sb.publish(attempts=3, path_prefix=counter.parent)
        self.assertNotEqual(rc, 0)
        self.assertEqual(out.get("state"), "failed")
        self.assertNotIn("snapshot_ref", out)
        self.assertIn("failed after 3 attempts (no force push)", log)
        self.assertEqual(len(counter.read_text().splitlines()), 3)
        # Nothing pushed: the remote tip is untouched.
        self.assertEqual(self.sb.remote_tip(), before)
        self.assertIsNone(self.sb.remote_bytes("production/index.html"))
        self.assertEqual(self.sb.remote_bytes("pr-7/index.html"), b"PR 7")


if __name__ == "__main__":
    unittest.main()
