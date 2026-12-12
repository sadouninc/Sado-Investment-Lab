#!/usr/bin/env python3
"""Render the production snapshot on ``pages-previews`` after checking it is the expected commit (#1525).

担当: 🪐ソラ（SORA_SCHEDULED）。#1523 の続き（#1144 L5 の確認経路）。

Since #1523 the production deploy also puts the exact bytes it published under
``production/`` on the ``pages-previews`` branch, with ``production-snapshot.json``
describing them. This script turns "take it out, check it, render it" into one
command, and refuses to render when the check fails:

1. **Take out** -- ``production/`` is read from the *local* git object store at the
   tip of ``--ref`` (``git show`` / ``git archive``) and unpacked into a temporary
   directory. The working tree, the index and the current branch are not touched.
   This script never talks to the network; fetching is the caller's job::

       git fetch --no-tags --depth=1 origin \\
           +refs/heads/pages-previews:refs/remotes/origin/pages-previews

2. **Check (fail-closed)** -- nothing is rendered and the exit status is 4 when
   ``production-snapshot.json`` is missing or not a JSON object, ``production`` is
   not ``true``, ``rewritten`` is not ``false``, ``base_path`` is not a path, or
   ``source_sha`` does not match ``--expect-sha`` (a prefix match is accepted, but
   ``--expect-sha`` must be at least 7 hex characters).
   ``deployed_at`` is the time the snapshot was made, not the commit time; match
   on ``source_sha`` and ``run_id``.

3. **Serve and render** -- the snapshot is served on 127.0.0.1 under its own
   ``base_path`` (``/Sado-Investment-Lab/``), so it renders in its final layout.
   Each route x viewport x theme is screenshotted with Playwright. The theme is
   switched the same way as ``pages_browser_ux_collect.py`` (``data-theme``), and
   every request to another origin is aborted and counted, as in that collector.

4. **Summary** -- ``<out-dir>/render-summary.json`` carries ``source_sha``,
   ``run_id``, ``run_attempt``, ``event``, the commit at the tip of ``--ref`` and one
   row per image (route / viewport / theme / HTTP status / render error). A page
   that failed to render stays in the summary with its error; it is never dropped.

Exit status: 0 all pages rendered, 1 some page failed or the renderer crashed (summary written),
2 bad arguments, 3 Playwright/Chromium unavailable, 4 snapshot check failed.

Not here: judging the screenshots, the L5 / L5-R definitions, workflow changes,
writes to ``pages-previews``, reaching the public URL.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

try:  # imported as ``scripts.production_snapshot_render`` (tests) or run as a file
    from scripts.pages_browser_audit_contract import MANDATORY_VIEWPORTS
    from scripts.pages_browser_ux_checks import THEMES
    from scripts.pages_browser_ux_collect import (
        NAVIGATION_TIMEOUT_MS,
        SWITCH_THEME_JS,
        TRANSITION_TIMEOUT_MS,
        VIEWPORT_HEIGHT,
        _request_gate,
        normalize_base_path,
        page_url,
        parse_themes,
        parse_viewports,
        playwright_status,
        read_routes,
        serve,
    )
except ImportError:  # pragma: no cover - direct ``python3 scripts/production_snapshot_render.py``
    from pages_browser_audit_contract import MANDATORY_VIEWPORTS
    from pages_browser_ux_checks import THEMES
    from pages_browser_ux_collect import (
        NAVIGATION_TIMEOUT_MS,
        SWITCH_THEME_JS,
        TRANSITION_TIMEOUT_MS,
        VIEWPORT_HEIGHT,
        _request_gate,
        normalize_base_path,
        page_url,
        parse_themes,
        parse_viewports,
        playwright_status,
        read_routes,
        serve,
    )

SUMMARY_SCHEMA = "production_snapshot_render_v1"
SUMMARY_NAME = "render-summary.json"
TOOL = "scripts/production_snapshot_render.py"
DEFAULT_REF = "origin/pages-previews"
SNAPSHOT_DIR = "production"
METADATA_NAME = "production-snapshot.json"
MIN_SHA_LENGTH = 7

EXIT_OK = 0
EXIT_RENDER_FAILURES = 1
EXIT_USAGE = 2
EXIT_NO_BROWSER = 3
EXIT_CHECK_FAILED = 4

_EXPECT_RE = re.compile(r"^[0-9a-f]+$")
_FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")

# ``renderer(origin, base_path, routes, viewports, themes, out_dir) -> rows``; one row per route x viewport x theme.
Renderer = Callable[[str, str, list[str], list[int], list[str], Path], list[dict[str, Any]]]


class SnapshotCheckError(Exception):
    """The snapshot cannot be trusted as the expected production commit; nothing is rendered."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


# --------------------------------------------------------------------------- check (pure)

def normalize_expect_sha(text: str) -> str:
    sha = str(text or "").strip().lower()
    if len(sha) < MIN_SHA_LENGTH:
        raise ValueError(f"--expect-sha must be at least {MIN_SHA_LENGTH} hex characters: {text!r}")
    if len(sha) > 40 or not _EXPECT_RE.match(sha):
        raise ValueError(f"--expect-sha must be a hex commit SHA (7-40 characters): {text!r}")
    return sha


def check_metadata(raw: str | None, expect_sha: str) -> tuple[dict[str, Any], list[str]]:
    """Parse ``production-snapshot.json`` and list every reason it must not be rendered (empty = OK)."""
    if raw is None:
        return {}, [f"{SNAPSHOT_DIR}/{METADATA_NAME} が無い（production の写しが ref に無い）"]
    try:
        meta = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {}, [f"{METADATA_NAME} が JSON として読めない（{exc.msg}, line {exc.lineno}）"]
    if not isinstance(meta, dict):
        return {}, [f"{METADATA_NAME} が JSON オブジェクトではない（{type(meta).__name__}）"]
    problems = []
    if meta.get("production") is not True:
        problems.append(f"production が true ではない（{meta.get('production')!r}）")
    if meta.get("rewritten") is not False:
        problems.append(f"rewritten が false ではない（{meta.get('rewritten')!r}）")
    base_path = meta.get("base_path")
    if not isinstance(base_path, str) or not base_path.startswith("/") or ".." in base_path.split("/"):
        problems.append(f"base_path が配信パスではない（{base_path!r}）")
    source_sha = meta.get("source_sha")
    if not isinstance(source_sha, str) or not _FULL_SHA_RE.match(source_sha):
        problems.append(f"source_sha が40桁の commit SHA ではない（{source_sha!r}）")
    elif not source_sha.startswith(expect_sha):
        problems.append(f"source_sha {source_sha} が --expect-sha {expect_sha} と一致しない")
    return meta, problems


# --------------------------------------------------------------------------- git (read-only, local)

# A partial clone (``--filter=blob:none`` etc.) could fetch missing objects on demand from ``git show`` /
# ``git archive``. ``GIT_NO_LAZY_FETCH`` (git 2.44+) forbids that; older git ignores it, so the docs also say
# not to use a partial clone (review 6312203789 P3-2).
_GIT_ENV_OVERRIDES = {"GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}


def _git(repo: str | Path, *args: str, binary: bool = False) -> subprocess.CompletedProcess:
    env = {**os.environ, **_GIT_ENV_OVERRIDES}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=not binary, check=False,
                          env=env)


def resolve_ref(repo: str | Path, ref: str) -> str:
    result = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    commit = (result.stdout or "").strip()
    if result.returncode != 0 or not _FULL_SHA_RE.match(commit):
        raise SnapshotCheckError([f"ref {ref!r} がローカルに無い（先に git fetch する。手順は --help）"])
    return commit


def read_metadata(repo: str | Path, commit: str) -> str | None:
    result = _git(repo, "show", f"{commit}:{SNAPSHOT_DIR}/{METADATA_NAME}", binary=True)
    if result.returncode != 0:
        return None
    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return "�"  # not JSON: reported by check_metadata


def extract_snapshot(repo: str | Path, commit: str, dest: str | Path) -> Path:
    """Unpack ``production/`` at ``commit`` into ``dest`` from the object store (no checkout). Returns the site root."""
    result = _git(repo, "archive", "--format=tar", commit, SNAPSHOT_DIR, binary=True)
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise SnapshotCheckError([f"git archive に失敗（{message[0] if message else result.returncode}）"])
    try:
        with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
            archive.extractall(dest, filter="data")
    except tarfile.TarError as exc:  # unreadable archive or a member the ``data`` filter refuses
        raise SnapshotCheckError([f"git archive の出力を展開できない（{type(exc).__name__}: {exc}）"]) from exc
    site = Path(dest) / SNAPSHOT_DIR
    if not site.is_dir():
        raise SnapshotCheckError([f"{SNAPSHOT_DIR}/ を取り出せなかった"])
    return site


# --------------------------------------------------------------------------- rendering

def image_name(index: int, route: str, viewport: int, theme: str) -> str:
    slug = _SLUG_RE.sub("_", route.strip("/").replace("/", "__")) or "index"
    return f"{index:02d}-{slug}-{viewport}-{theme}.png"


def page_row(route: str, viewport: int, theme: str, url: str, *, http_status: int | None, image: str | None,
             render_error: str | None, blocked: int) -> dict[str, Any]:
    return {"route": route, "viewport": viewport, "theme": theme, "url": url, "http_status": http_status,
            "image": image, "render_error": render_error, "blocked_external_requests": blocked}


def playwright_renderer(origin: str, base_path: str, routes: list[str], viewports: list[int], themes: list[str],
                        out_dir: Path) -> list[dict[str, Any]]:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    rows: list[dict[str, Any]] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for index, route in enumerate(routes):
                url = page_url(origin, base_path, route)
                for viewport in viewports:
                    context = browser.new_context(viewport={"width": viewport, "height": VIEWPORT_HEIGHT})
                    blocked: list[str] = []
                    context.route("**/*", _request_gate(origin, blocked))
                    page = context.new_page()
                    status, error = None, None
                    try:
                        response = page.goto(url, wait_until="load", timeout=NAVIGATION_TIMEOUT_MS)
                        if response is None:
                            error = "no response"
                        else:
                            status = response.status
                            if status >= 400:
                                error = f"HTTP {status}"
                            else:
                                page.evaluate("() => document.fonts.ready.then(() => true)")
                    except PlaywrightError as exc:
                        error = f"render failed: {str(exc).splitlines()[0][:200]}"
                    for theme in themes:
                        image, theme_error = None, error
                        if error is None:
                            try:
                                switch = page.evaluate(SWITCH_THEME_JS,
                                                       {"theme": theme, "timeoutMs": TRANSITION_TIMEOUT_MS})
                                name = image_name(index, route, viewport, theme)
                                page.screenshot(path=str(out_dir / name), full_page=True)
                                image = name
                                if switch.get("applied") != theme or switch.get("timed_out"):
                                    theme_error = (f"theme switch failed (applied={switch.get('applied')!r}, "
                                                   f"timed_out={bool(switch.get('timed_out'))})")
                            except PlaywrightError as exc:
                                theme_error = f"screenshot failed: {str(exc).splitlines()[0][:200]}"
                        rows.append(page_row(route, viewport, theme, url, http_status=status, image=image,
                                             render_error=theme_error, blocked=len(blocked)))
                    context.close()
        finally:
            browser.close()
    return rows


# --------------------------------------------------------------------------- orchestration

def build_summary(*, ref: str, ref_commit: str | None, expect_sha: str, meta: dict[str, Any], status: str,
                  problems: list[str], routes: list[str], viewports: list[int], themes: list[str],
                  renderer: str, pages: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": SUMMARY_SCHEMA,
        "status": status,
        "problems": problems,
        "tool": TOOL,
        "ref": ref,
        "ref_commit": ref_commit,
        "expect_sha": expect_sha,
        "source_sha": meta.get("source_sha"),
        "source_ref": meta.get("source_ref"),
        "run_id": meta.get("run_id"),
        "run_attempt": meta.get("run_attempt"),
        "event": meta.get("event"),
        "deployed_at": meta.get("deployed_at"),
        "deployed_at_note": "snapshot 作成時刻。照合には run_id と source_sha を使う",
        "base_path": meta.get("base_path"),
        "rewritten": meta.get("rewritten"),
        "routes": routes,
        "viewports": viewports,
        "themes": themes,
        "renderer": renderer,
        "server": "http://127.0.0.1 (local only)",
        # one browser context per route x viewport (its themes share the count): count each context once
        "blocked_external_requests": sum(
            max(int(row.get("blocked_external_requests") or 0) for row in pages
                if (row.get("route"), row.get("viewport")) == key)
            for key in dict.fromkeys((row.get("route"), row.get("viewport")) for row in pages)),
        "render_failures": sum(1 for row in pages if row.get("render_error")),
        "pages": pages,
    }


def write_summary(out_dir: Path, summary: dict[str, Any]) -> Path:
    path = out_dir / SUMMARY_NAME
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def run(*, repo: str | Path, ref: str, expect_sha: str, routes: list[str], viewports: list[int], themes: list[str],
        out_dir: str | Path, renderer: Renderer | None = None) -> tuple[int, dict[str, Any]]:
    """Check, then (only if the check passes) extract, serve and render. Always writes the summary."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    render = renderer or playwright_renderer
    renderer_name = getattr(render, "__name__", type(render).__name__)
    common = {"ref": ref, "expect_sha": expect_sha, "routes": routes, "viewports": viewports, "themes": themes,
              "renderer": renderer_name}

    ref_commit = None
    try:
        ref_commit = resolve_ref(repo, ref)
        meta, problems = check_metadata(read_metadata(repo, ref_commit), expect_sha)
    except SnapshotCheckError as exc:
        meta, problems = {}, exc.problems
    if problems:
        summary = build_summary(ref_commit=ref_commit, meta=meta, status="CHECK_FAILED", problems=problems,
                                pages=[], **common)
        write_summary(out, summary)
        return EXIT_CHECK_FAILED, summary

    if renderer is None:
        ready, reason = playwright_status()
        if not ready:
            summary = build_summary(ref_commit=ref_commit, meta=meta, status="NO_BROWSER",
                                    problems=[f"描画できない: {reason}"], pages=[], **common)
            write_summary(out, summary)
            return EXIT_NO_BROWSER, summary

    base_path = normalize_base_path(meta["base_path"])
    with tempfile.TemporaryDirectory(prefix="production-snapshot-") as tmp:
        try:
            site = extract_snapshot(repo, ref_commit, tmp)
        except SnapshotCheckError as exc:
            summary = build_summary(ref_commit=ref_commit, meta=meta, status="CHECK_FAILED", problems=exc.problems,
                                    pages=[], **common)
            write_summary(out, summary)
            return EXIT_CHECK_FAILED, summary
        _, recheck = check_metadata((site / METADATA_NAME).read_text(encoding="utf-8")
                                    if (site / METADATA_NAME).is_file() else None, expect_sha)
        if recheck:  # the unpacked copy must say the same as the object we checked
            summary = build_summary(ref_commit=ref_commit, meta=meta, status="CHECK_FAILED", problems=recheck,
                                    pages=[], **common)
            write_summary(out, summary)
            return EXIT_CHECK_FAILED, summary
        pages: list[dict[str, Any]] = []
        try:
            with serve(site, base_path) as origin:
                pages = render(origin, base_path, routes, viewports, themes, out)
        except Exception as exc:  # noqa: BLE001 - a crash must still leave a summary (review 6312203789 P3-1)
            # If the renderer finished and only the server teardown raised, keep the rows it returned
            # (review 6312565181); a renderer crash leaves ``pages`` empty.
            first = (str(exc).splitlines() or [""])[0][:200]
            summary = build_summary(ref_commit=ref_commit, meta=meta, status="RENDER_FAILURES",
                                    problems=[f"描画が途中で止まった（{type(exc).__name__}: {first}）"],
                                    pages=pages, **common)
            write_summary(out, summary)
            return EXIT_RENDER_FAILURES, summary

    expected = len(routes) * len(viewports) * len(themes)
    problems = [] if len(pages) == expected else [f"描画結果の行数 {len(pages)} が期待 {expected} と合わない"]
    failed = any(row.get("render_error") for row in pages) or bool(problems)
    summary = build_summary(ref_commit=ref_commit, meta=meta, status="RENDER_FAILURES" if failed else "RENDERED",
                            problems=problems, pages=pages, **common)
    write_summary(out, summary)
    return (EXIT_RENDER_FAILURES if failed else EXIT_OK), summary


# --------------------------------------------------------------------------- CLI

def main(argv: Sequence[str] | None = None, renderer: Renderer | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog="\n".join(__doc__.splitlines()[2:]))
    parser.add_argument("--repo", default=".", help="local git repository to read from (default: current directory)")
    parser.add_argument("--ref", default=DEFAULT_REF, help=f"branch holding production/ (default: {DEFAULT_REF})")
    parser.add_argument("--expect-sha", required=True, help="public commit to confirm (7-40 hex, prefix match)")
    parser.add_argument("--route", action="append", default=[], help="site-relative route, e.g. /risk-preflight/")
    parser.add_argument("--routes-file", help="file with one route per line (# comments allowed)")
    parser.add_argument("--out-dir", required=True, help="directory for screenshots and render-summary.json")
    parser.add_argument("--viewports", default=",".join(str(v) for v in MANDATORY_VIEWPORTS),
                        help="comma separated widths; 320 and 390 are always included (add 1280 for desktop)")
    parser.add_argument("--themes", default=",".join(THEMES), help="comma separated: light,dark")
    args = parser.parse_args(argv)

    try:
        expect_sha = normalize_expect_sha(args.expect_sha)
        routes = read_routes(args.route, args.routes_file)
        viewports = parse_viewports(args.viewports)
        themes = parse_themes(args.themes)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if not routes:
        parser.error("at least one --route or --routes-file entry is required")

    code, summary = run(repo=args.repo, ref=args.ref, expect_sha=expect_sha, routes=routes, viewports=viewports,
                        themes=themes, out_dir=args.out_dir, renderer=renderer)
    if code == EXIT_CHECK_FAILED:
        print("照合できないため描画しません:", file=sys.stderr)
        for problem in summary["problems"]:
            print(f"  - {problem}", file=sys.stderr)
    elif code == EXIT_NO_BROWSER:
        print(summary["problems"][0], file=sys.stderr)
    else:
        print(f"source_sha {summary['source_sha']}（run {summary['run_id']} attempt {summary['run_attempt']}、"
              f"{summary['event']}）を {len(summary['pages'])} 枚描画、描画失敗 {summary['render_failures']}、"
              f"外部への要求を遮断 {summary['blocked_external_requests']} 件 → {Path(args.out_dir) / SUMMARY_NAME}",
              file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
