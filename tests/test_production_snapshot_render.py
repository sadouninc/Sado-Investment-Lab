"""#1525: take the production snapshot out of ``pages-previews``, check it, render it.

担当: 🪐ソラ（SORA_SCHEDULED）. Every test builds its own git sandbox (a bare
"origin" plus a consumer clone, no network). The check and the serve + summary
path always run with a stub renderer that fetches each page over HTTP; the real
Playwright renderer is exercised additionally where Chromium can be launched.
"""
from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from scripts import production_snapshot_render as psr

SHA = "d8d7a82de7a81e6bd8daa1593b51b5b117494d44"
OTHER_SHA = "5a69b72000000000000000000000000000000000"
GOOD_META = {
    "schema_version": "1.0", "production": True, "source_sha": SHA, "source_ref": SHA, "run_id": 48954839768,
    "run_attempt": 1, "event": "push", "deployed_at": "2026-12-12T08:56:57Z", "artifact_name": "github-pages",
    "base_path": "/Sado-Investment-Lab/", "rewritten": False,
}
SITE = {
    "index.html": "<!doctype html><title>top</title><link rel=stylesheet href=/Sado-Investment-Lab/assets/s.css>"
                  "<h1>production top</h1>",
    "risk-preflight/index.html": "<!doctype html><title>rp</title>"
                                 "<script src=https://example.invalid/x.js></script><h1>risk preflight</h1>",
    "assets/s.css": "body{color:#123}",
}
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1"}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, check=True, capture_output=True,
                          text=True).stdout.strip()


def make_sandbox(tmp_path: Path, metadata: dict | str | None = GOOD_META, site: dict | None = None,
                 with_production: bool = True) -> Path:
    """Bare origin with ``main`` and ``pages-previews``; returns a consumer clone that has fetched both."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    builder = tmp_path / "builder"
    git(tmp_path, "clone", "-q", str(origin), str(builder))
    (builder / "README.md").write_text("main\n", encoding="utf-8")
    git(builder, "add", "README.md")
    git(builder, "commit", "-q", "-m", "main")
    git(builder, "push", "-q", "origin", "HEAD:main")
    git(builder, "checkout", "-q", "--orphan", "pages-previews")
    git(builder, "rm", "-rq", "--cached", ".")
    (builder / "README.md").unlink()
    (builder / "pr-1").mkdir()
    (builder / "pr-1" / "index.html").write_text("preview", encoding="utf-8")
    if with_production:
        prod = builder / "production"
        for rel, text in (SITE if site is None else site).items():
            (prod / rel).parent.mkdir(parents=True, exist_ok=True)
            (prod / rel).write_text(text, encoding="utf-8")
        if metadata is not None:
            raw = metadata if isinstance(metadata, str) else json.dumps(metadata)
            (prod / psr.METADATA_NAME).write_text(raw, encoding="utf-8")
    git(builder, "add", "-A")
    git(builder, "commit", "-q", "-m", "snapshot")
    git(builder, "push", "-q", "origin", "HEAD:pages-previews")
    consumer = tmp_path / "consumer"
    git(tmp_path, "clone", "-q", str(origin), str(consumer))
    git(consumer, "fetch", "-q", "origin", "+refs/heads/pages-previews:refs/remotes/origin/pages-previews")
    return consumer


def fetching_renderer(calls: list):
    """Stub renderer: fetch each page over HTTP from the local server and keep its bytes as the 'image'."""
    def renderer(origin, base_path, routes, viewports, themes, out_dir):
        calls.append((origin, base_path))
        rows = []
        for index, route in enumerate(routes):
            url = psr.page_url(origin, base_path, route)
            for viewport in viewports:
                for theme in themes:
                    try:
                        with urllib.request.urlopen(url, timeout=5) as response:
                            status, body = response.status, response.read()
                        name = psr.image_name(index, route, viewport, theme)
                        (out_dir / name).write_bytes(body)
                        rows.append(psr.page_row(route, viewport, theme, url, http_status=status, image=name,
                                                 render_error=None, blocked=0))
                    except urllib.error.HTTPError as exc:
                        rows.append(psr.page_row(route, viewport, theme, url, http_status=exc.code, image=None,
                                                 render_error=f"HTTP {exc.code}", blocked=0))
        return rows
    return renderer


def must_not_render(*_args, **_kwargs):
    raise AssertionError("renderer must not be called when the check fails")


def run(consumer: Path, out: Path, expect: str = SHA[:7], routes=("/",), renderer=None):
    return psr.run(repo=consumer, ref="origin/pages-previews", expect_sha=expect, routes=list(routes),
                   viewports=[320, 390], themes=["light", "dark"], out_dir=out,
                   renderer=renderer or fetching_renderer([]))


# --- the check is fail-closed (AC1) --------------------------------------------------------------

@pytest.mark.parametrize("metadata, reason", [
    (None, "が無い"),
    ("{not json", "JSON として読めない"),
    ("[1, 2]", "JSON オブジェクトではない"),
    ({**GOOD_META, "production": False}, "production が true ではない"),
    ({**GOOD_META, "production": "true"}, "production が true ではない"),
    ({k: v for k, v in GOOD_META.items() if k != "production"}, "production が true ではない"),
    ({**GOOD_META, "rewritten": True}, "rewritten が false ではない"),
    ({k: v for k, v in GOOD_META.items() if k != "rewritten"}, "rewritten が false ではない"),
    ({**GOOD_META, "source_sha": OTHER_SHA}, "一致しない"),
    ({**GOOD_META, "source_sha": SHA[:12]}, "40桁"),
    ({**GOOD_META, "base_path": None}, "base_path"),
])
def test_check_failures_never_render(tmp_path, metadata, reason):
    consumer = make_sandbox(tmp_path, metadata)
    out = tmp_path / "out"
    code, summary = run(consumer, out, renderer=must_not_render)
    assert code == psr.EXIT_CHECK_FAILED
    assert summary["status"] == "CHECK_FAILED" and summary["pages"] == []
    assert any(reason in problem for problem in summary["problems"]), summary["problems"]
    assert sorted(p.name for p in out.iterdir()) == [psr.SUMMARY_NAME]  # no images


def test_missing_production_dir_and_missing_ref_never_render(tmp_path):
    consumer = make_sandbox(tmp_path, with_production=False)
    code, summary = run(consumer, tmp_path / "out", renderer=must_not_render)
    assert code == psr.EXIT_CHECK_FAILED and "が無い" in summary["problems"][0]
    code, summary = psr.run(repo=consumer, ref="origin/no-such-branch", expect_sha=SHA, routes=["/"],
                            viewports=[320], themes=["light"], out_dir=tmp_path / "out2", renderer=must_not_render)
    assert code == psr.EXIT_CHECK_FAILED and "git fetch" in summary["problems"][0]


@pytest.mark.parametrize("bad", ["", "d8d7a8", "D8D", "xyz1234", "g8d7a82", SHA + "0"])
def test_expect_sha_must_be_hex_and_at_least_7(bad):
    with pytest.raises(ValueError):
        psr.normalize_expect_sha(bad)


def test_expect_sha_prefix_and_case():
    assert psr.normalize_expect_sha(" D8D7A82 ") == "d8d7a82"
    assert psr.check_metadata(json.dumps(GOOD_META), "d8d7a82")[1] == []
    assert psr.check_metadata(json.dumps(GOOD_META), SHA)[1] == []
    assert psr.check_metadata(json.dumps(GOOD_META), "d8d7a83")[1]


def test_cli_short_sha_is_rejected_before_anything(tmp_path, capsys):
    consumer = make_sandbox(tmp_path)
    with pytest.raises(SystemExit) as exc:
        psr.main(["--repo", str(consumer), "--expect-sha", "d8d7a8", "--route", "/", "--out-dir",
                  str(tmp_path / "out")], renderer=must_not_render)
    assert exc.value.code == psr.EXIT_USAGE
    assert not (tmp_path / "out").exists()


def test_cli_mismatch_exits_nonzero_with_reason(tmp_path, capsys):
    consumer = make_sandbox(tmp_path)
    code = psr.main(["--repo", str(consumer), "--expect-sha", OTHER_SHA[:7], "--route", "/", "--out-dir",
                     str(tmp_path / "out")], renderer=must_not_render)
    assert code == psr.EXIT_CHECK_FAILED
    assert "照合できないため描画しません" in capsys.readouterr().err


# --- a matching snapshot is served under base_path and summarised (AC2) ---------------------------

def test_matching_snapshot_is_served_under_base_path_and_summarised(tmp_path):
    consumer = make_sandbox(tmp_path)
    out = tmp_path / "out"
    calls: list = []
    code, summary = run(consumer, out, routes=("/", "/risk-preflight/"), renderer=fetching_renderer(calls))
    assert code == psr.EXIT_OK and summary["status"] == "RENDERED"
    assert calls and calls[0][1] == "/Sado-Investment-Lab/"
    pages = summary["pages"]
    assert len(pages) == 2 * 2 * 2
    assert all(p["http_status"] == 200 and p["render_error"] is None for p in pages)
    assert all("/Sado-Investment-Lab/" in p["url"] for p in pages)
    assert (out / pages[0]["image"]).read_text(encoding="utf-8").endswith("<h1>production top</h1>")
    on_disk = json.loads((out / psr.SUMMARY_NAME).read_text(encoding="utf-8"))
    assert on_disk == summary
    head = git(consumer, "rev-parse", "origin/pages-previews")
    assert summary["ref_commit"] == head
    for key in ("source_sha", "run_id", "run_attempt", "event"):
        assert summary[key] == GOOD_META[key]
    assert summary["render_failures"] == 0


def test_failed_pages_stay_in_the_summary(tmp_path):
    consumer = make_sandbox(tmp_path)
    code, summary = run(consumer, tmp_path / "out", routes=("/", "/not-there/"))
    assert code == psr.EXIT_RENDER_FAILURES and summary["status"] == "RENDER_FAILURES"
    missing = [p for p in summary["pages"] if p["route"] == "/not-there/"]
    assert len(missing) == 4 and all(p["http_status"] == 404 and p["render_error"] == "HTTP 404" for p in missing)
    assert summary["render_failures"] == 4


def test_short_renderer_output_is_a_failure(tmp_path):
    consumer = make_sandbox(tmp_path)
    code, summary = run(consumer, tmp_path / "out", renderer=lambda *a: [])
    assert code == psr.EXIT_RENDER_FAILURES and "行数" in summary["problems"][0]


def test_root_outside_base_path_is_not_served(tmp_path):
    consumer = make_sandbox(tmp_path)

    def renderer(origin, base_path, routes, viewports, themes, out_dir):
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(origin + "/index.html", timeout=5)
        assert exc.value.code == 404
        return fetching_renderer([])(origin, base_path, routes, viewports, themes, out_dir)

    assert run(consumer, tmp_path / "out", renderer=renderer)[0] == psr.EXIT_OK


def test_image_names_are_unique_and_safe():
    names = {psr.image_name(i, r, 390, "dark") for i, r in enumerate(["/", "/a/b/", "/a__b/", "/x y/"])}
    assert len(names) == 4 and all("/" not in n and " " not in n for n in names)
    assert psr.image_name(0, "/", 320, "light") == "00-index-320-light.png"


# --- working tree untouched, local git only (AC3) ------------------------------------------------

def test_working_tree_and_branch_are_not_changed(tmp_path, monkeypatch):
    consumer = make_sandbox(tmp_path)
    (consumer / "untracked.txt").write_text("keep me", encoding="utf-8")
    (consumer / "README.md").write_text("local edit\n", encoding="utf-8")
    before = (git(consumer, "rev-parse", "HEAD"), git(consumer, "symbolic-ref", "HEAD"),
              git(consumer, "status", "--porcelain"), git(consumer, "stash", "list"))
    seen: list[list[str]] = []
    real_run = subprocess.run

    def recording_run(cmd, *args, **kwargs):
        seen.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(psr.subprocess, "run", recording_run)
    code, _ = run(consumer, tmp_path / "out", routes=("/", "/risk-preflight/"))
    assert code == psr.EXIT_OK
    after = (git(consumer, "rev-parse", "HEAD"), git(consumer, "symbolic-ref", "HEAD"),
             git(consumer, "status", "--porcelain"), git(consumer, "stash", "list"))
    assert before == after
    assert (consumer / "README.md").read_text(encoding="utf-8") == "local edit\n"
    assert not (consumer / "production").exists()
    subcommands = {cmd[3] for cmd in seen if cmd[:2] == ["git", "-C"]}
    assert subcommands <= {"rev-parse", "show", "archive"}, subcommands  # no fetch / pull / clone / ls-remote
    assert all(cmd[0] == "git" for cmd in seen)


def test_extraction_stays_inside_the_temp_dir(tmp_path):
    consumer = make_sandbox(tmp_path)
    head = git(consumer, "rev-parse", "origin/pages-previews")
    dest = tmp_path / "x"
    dest.mkdir()
    site = psr.extract_snapshot(consumer, head, dest)
    assert site == dest / "production"
    assert sorted(p.name for p in dest.iterdir()) == ["production"]  # pr-* namespaces are not taken out


@pytest.mark.parametrize("stdout", [b"", b"not a tar archive" * 40])
def test_unreadable_archive_is_a_check_failure_not_a_crash(tmp_path, monkeypatch, stdout):
    """Review 6312135264: git archive exiting 0 with empty / corrupt output must stop with exit 4."""
    consumer = make_sandbox(tmp_path)
    real_git = psr._git

    def fake_git(repo, *args, binary=False):
        if args and args[0] == "archive":
            return subprocess.CompletedProcess(["git", *args], 0, stdout=stdout, stderr=b"")
        return real_git(repo, *args, binary=binary)

    monkeypatch.setattr(psr, "_git", fake_git)
    out = tmp_path / "out"
    code, summary = run(consumer, out, renderer=must_not_render)
    assert code == psr.EXIT_CHECK_FAILED and summary["status"] == "CHECK_FAILED"
    assert "展開できない" in summary["problems"][0]
    assert sorted(p.name for p in out.iterdir()) == [psr.SUMMARY_NAME]


# --- real browser (where available) --------------------------------------------------------------

READY, NOT_READY_REASON = psr.playwright_status()


@pytest.mark.skipif(not READY, reason=f"Playwright/Chromium unavailable: {NOT_READY_REASON}")
def test_playwright_renders_and_blocks_external_requests(tmp_path):
    consumer = make_sandbox(tmp_path)
    out = tmp_path / "out"
    code, summary = psr.run(repo=consumer, ref="origin/pages-previews", expect_sha=SHA, routes=["/", "/risk-preflight/"],
                            viewports=[320], themes=["light", "dark"], out_dir=out)
    assert code == psr.EXIT_OK, summary
    assert summary["renderer"] == "playwright_renderer"
    for page in summary["pages"]:
        assert page["http_status"] == 200 and page["render_error"] is None
        assert (out / page["image"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    external = [p for p in summary["pages"] if p["route"] == "/risk-preflight/"]
    assert all(p["blocked_external_requests"] == 1 for p in external)
    assert summary["blocked_external_requests"] == 1  # counted once per page load, not once per theme


# --- review 6312203789 follow-ups ------------------------------------------------------------------

def test_renderer_crash_still_writes_the_summary(tmp_path):
    consumer = make_sandbox(tmp_path)

    def crashing(*_args):
        raise RuntimeError("browser crashed\nsecond line")

    out = tmp_path / "out"
    code, summary = run(consumer, out, renderer=crashing)
    assert code == psr.EXIT_RENDER_FAILURES and summary["status"] == "RENDER_FAILURES"
    assert summary["problems"] == ["描画が途中で止まった（RuntimeError: browser crashed）"]
    written = json.loads((out / psr.SUMMARY_NAME).read_text(encoding="utf-8"))
    assert written["status"] == "RENDER_FAILURES" and written["pages"] == [] and written["source_sha"] == SHA


def test_git_calls_forbid_lazy_fetch_and_prompts(tmp_path, monkeypatch):
    seen = []
    real_run = subprocess.run

    def spy(cmd, *args, **kwargs):
        if cmd[:1] == ["git"]:
            seen.append(kwargs.get("env") or {})
        return real_run(cmd, *args, **kwargs)

    consumer = make_sandbox(tmp_path)
    monkeypatch.setattr(psr.subprocess, "run", spy)
    code, _ = run(consumer, tmp_path / "out")
    assert code == psr.EXIT_OK and seen
    assert all(env.get("GIT_NO_LAZY_FETCH") == "1" and env.get("GIT_TERMINAL_PROMPT") == "0" for env in seen)


def test_server_teardown_error_keeps_rendered_rows(tmp_path, monkeypatch):
    import contextlib

    real_serve = psr.serve

    @contextlib.contextmanager
    def failing_teardown(*args, **kwargs):
        with real_serve(*args, **kwargs) as origin:
            yield origin
        raise OSError("server_close failed")

    consumer = make_sandbox(tmp_path)
    monkeypatch.setattr(psr, "serve", failing_teardown)
    out = tmp_path / "out"
    code, summary = run(consumer, out)
    assert code == psr.EXIT_RENDER_FAILURES and summary["status"] == "RENDER_FAILURES"
    assert summary["problems"] == ["描画が途中で止まった（OSError: server_close failed）"]
    assert summary["pages"]  # rows rendered before the teardown error are not dropped
    assert all(not row.get("render_error") for row in summary["pages"])
    written = json.loads((out / psr.SUMMARY_NAME).read_text(encoding="utf-8"))
    assert written["pages"] == summary["pages"]
