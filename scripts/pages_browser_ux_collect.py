#!/usr/bin/env python3
"""Collect browser UX observations C02 / C04 from a built site (#950 Phase C, slice C2b).

担当: 🪐ソラ（#1275）

Produces the ``pages_browser_ux_observation_v1`` document that
``scripts/pages_browser_ux_checks.py`` (slice C2a) judges. The measuring method
follows ⭐️ミナ #950 comment 7344589964 ("C02 の計測方法" 1-4 and "C04 の対象"):

* **Input (C01)** -- an already built directory (normally the Jekyll ``_site``;
  building it is the caller's job), the routes, the commit SHA and the source
  (``jekyll_site`` / ``site_src``) all come from arguments and go into
  ``provenance``. The directory is served by a local HTTP server bound to
  127.0.0.1; every request to another origin is aborted and counted, so the
  collector never reaches the network.
* **Theme** -- ``document.documentElement.dataset.theme`` is set to ``light`` /
  ``dark``; finite running animations/transitions are awaited before measuring.
  If the attribute does not stick or the wait times out, the page records
  ``theme_switch_failed: true`` (the judge then says UNKNOWN, never PASS).
* **C02** -- one row per element that carries visible text of its own, with its
  computed colour, font size / weight, aria-hidden / hidden / closed-details
  flags and its background chain (element -> ancestors -> ``html``). When a
  child carries the same text only the child is kept (no double counting).
* **C04** -- ``summary`` / ``select`` / ``button`` / ``a.codex-action`` and
  links, with ``region`` (main / nav / breadcrumb / other), ``inline`` for
  links and the rendered height.
* **Output** -- one page per route x theme x viewport. A page that failed to
  render stays in the output with ``render_error`` and no measurements, so the
  judge reports it as UNKNOWN instead of silently dropping it.

No thresholds or judgement here (that is C2a), no fixes, no workflow, no issue
or PR writes, no external network.
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import http.server
import json
import re
import sys
import threading
import urllib.parse
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

try:  # imported as ``scripts.pages_browser_ux_collect`` (tests) or run as a file
    from scripts.pages_browser_audit_contract import MANDATORY_VIEWPORTS
    from scripts.pages_browser_ux_checks import OBSERVATION_SCHEMA, SOURCES, THEMES
except ImportError:  # pragma: no cover - direct ``python3 scripts/pages_browser_ux_collect.py``
    from pages_browser_audit_contract import MANDATORY_VIEWPORTS
    from pages_browser_ux_checks import OBSERVATION_SCHEMA, SOURCES, THEMES

COLLECTOR = "scripts/pages_browser_ux_collect.py"
VIEWPORT_HEIGHT = 800
NAVIGATION_TIMEOUT_MS = 15000
TRANSITION_TIMEOUT_MS = 3000
TEXT_EXAMPLE_LIMIT = 80
LOCAL_HOST = "127.0.0.1"
PASS_THROUGH_SCHEMES = ("data", "blob", "about")

_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


# --------------------------------------------------------------------------- argument checks (pure)

def parse_viewports(text: str) -> list[int]:
    """Comma separated widths; the mandatory 320 / 390 are always included."""
    widths: set[int] = set(MANDATORY_VIEWPORTS)
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or int(part) <= 0:
            raise ValueError(f"viewport must be a positive integer: {part!r}")
        widths.add(int(part))
    return sorted(widths)


def parse_themes(text: str) -> list[str]:
    themes = [part.strip() for part in str(text).split(",") if part.strip()]
    unknown = [theme for theme in themes if theme not in THEMES]
    if unknown or not themes:
        raise ValueError(f"themes must be a subset of {list(THEMES)}: {text!r}")
    return list(dict.fromkeys(themes))


def normalize_route(route: str) -> str:
    """A site-relative path such as ``/risk-preflight/``. No scheme, host, query or ``..``."""
    route = str(route).strip()
    if not route.startswith("/") or route.startswith("//"):
        raise ValueError(f"route must start with a single '/': {route!r}")
    parsed = urllib.parse.urlsplit(route)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError(f"route must be a plain path: {route!r}")
    if ".." in route.split("/"):
        raise ValueError(f"route must not contain '..': {route!r}")
    return route


def normalize_base_path(base_path: str) -> str:
    """``/`` or ``/Sado-Investment-Lab/`` (leading and trailing slash)."""
    base = "/" + str(base_path).strip().strip("/")
    return base if base == "/" else base + "/"


def read_routes(routes: Sequence[str], routes_file: str | None) -> list[str]:
    collected = list(routes)
    if routes_file:
        for line in Path(routes_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                collected.append(line)
    return list(dict.fromkeys(normalize_route(route) for route in collected))


def argument_problems(site_dir: str, commit: str, source: str) -> list[str]:
    problems = []
    if not Path(site_dir).is_dir():
        problems.append(f"site directory does not exist: {site_dir}")
    if not isinstance(commit, str) or not _SHA_RE.match(commit):
        problems.append("commit must be a lowercase hex SHA (7-40 characters)")
    if source not in SOURCES:
        problems.append(f"source must be one of {list(SOURCES)}")
    return problems


def page_url(origin: str, base_path: str, route: str) -> str:
    return origin + normalize_base_path(base_path).rstrip("/") + route


def markdown_flag(source: str, site_dir: str | Path, route: str) -> bool | None:
    """Only meaningful for ``site_src``: False when the route is an HTML file, True for Markdown, else None.

    None is treated by the judge as "may be Markdown" (UNKNOWN), i.e. fail-closed.
    """
    if source != "site_src":
        return None
    root = Path(site_dir)
    rel = route.strip("/")
    stems = [rel + "/index", rel] if rel else ["index"]
    for stem in stems:
        if (root / f"{stem}.html").is_file():
            return False
        if any((root / f"{stem}{ext}").is_file() for ext in (".md", ".markdown")):
            return True
    return None


# --------------------------------------------------------------------------- shaping (pure)

def _norm(text: Any) -> str:
    return " ".join(str(text or "").split())


def select_text_elements(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only elements whose text is their own (7344589964 #4: 同じ文字を持つ子があるときは子だけ).

    ``raw`` rows come from the page script and carry ``index`` (document order),
    ``ancestors`` (indices of ancestor elements), ``own_text`` (direct text
    nodes) and ``text`` (all text). Two rules:

    1. An element without text of its own is a container; its children are
       measured instead.
    2. If a kept descendant carries the same text, only the descendant is kept.
    """
    with_own = [row for row in raw if _norm(row.get("own_text"))]
    texts_below: dict[int, set[str]] = {}
    for row in with_own:
        for ancestor in row.get("ancestors") or []:
            texts_below.setdefault(ancestor, set()).add(_norm(row.get("text")))
    kept = [row for row in with_own if _norm(row.get("text")) not in texts_below.get(row.get("index"), set())]
    return [observation_text_row(row) for row in kept]


def observation_text_row(row: dict[str, Any]) -> dict[str, Any]:
    """The C2a field set (selector, text, colours, flags, background chain)."""
    return {
        "selector": row.get("selector") or "?",
        "text": _norm(row.get("own_text"))[:TEXT_EXAMPLE_LIMIT],
        "color": row.get("color"),
        "font_size_px": row.get("font_size_px"),
        "font_weight": row.get("font_weight"),
        "aria_hidden": bool(row.get("aria_hidden")),
        "hidden": bool(row.get("hidden")),
        "in_closed_details": bool(row.get("in_closed_details")),
        "is_summary": bool(row.get("is_summary")),
        "background_chain": row.get("background_chain") or [],
    }


def measured_page(route: str, theme: str, viewport: int, markdown: bool | None, switch: dict[str, Any],
                  measured: dict[str, Any], blocked: int) -> dict[str, Any]:
    failed = switch.get("applied") != theme or bool(switch.get("timed_out"))
    return {
        "route": route, "theme": theme, "viewport": viewport, "markdown": markdown,
        "theme_switch_failed": failed,
        "theme_switch": {"applied": switch.get("applied"), "waited_animations": switch.get("waited_animations", 0),
                         "timed_out": bool(switch.get("timed_out"))},
        "blocked_external_requests": blocked,
        "text_elements": select_text_elements(measured.get("text_elements_raw") or []),
        "controls": measured.get("controls") or [],
        "hidden_controls_skipped": int(measured.get("hidden_controls_skipped") or 0),
    }


def failed_page(route: str, theme: str, viewport: int, markdown: bool | None, reason: str,
                blocked: int) -> dict[str, Any]:
    """Kept in the output with a reason and without measurements (the judge reports UNKNOWN)."""
    return {"route": route, "theme": theme, "viewport": viewport, "markdown": markdown,
            "render_error": reason, "blocked_external_requests": blocked}


def build_document(*, commit: str, source: str, site_dir: str, base_path: str, routes: list[str],
                   viewports: list[int], themes: list[str], pages: list[dict[str, Any]],
                   blocked_total: int) -> dict[str, Any]:
    return {
        "schema": OBSERVATION_SCHEMA,
        "provenance": {
            "commit": commit, "source": source, "site_dir": str(site_dir),
            "base_path": normalize_base_path(base_path), "routes": routes, "viewports": viewports,
            "themes": themes, "collector": COLLECTOR, "server": f"http://{LOCAL_HOST} (local only)",
            "blocked_external_requests": blocked_total,
            "render_failures": sum(1 for page in pages if "render_error" in page),
        },
        "pages": pages,
    }


# --------------------------------------------------------------------------- local server

class _SiteHandler(http.server.SimpleHTTPRequestHandler):
    base_path = "/"

    def translate_path(self, path: str) -> str:
        # The base path is matched on the raw (still percent-encoded) path, and the rest is decoded exactly
        # once by SimpleHTTPRequestHandler, which joins it word by word under ``directory`` and drops
        # ``..`` / absolute segments, so a request can never leave the site directory.
        raw = urllib.parse.urlsplit(path).path
        if self.base_path != "/":
            if not (raw + "/").startswith(self.base_path):
                return str(Path(self.directory) / ".outside-base-path-not-served")  # does not exist: 404
            raw = "/" + raw[len(self.base_path):]
        return super().translate_path(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return


@contextlib.contextmanager
def serve(site_dir: str | Path, base_path: str = "/") -> Iterator[str]:
    """Serve ``site_dir`` under ``base_path`` on 127.0.0.1 (random port). Yields the origin."""
    handler = type("SiteHandler", (_SiteHandler,), {"base_path": normalize_base_path(base_path)})
    server = http.server.ThreadingHTTPServer((LOCAL_HOST, 0),
                                             functools.partial(handler, directory=str(site_dir)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{LOCAL_HOST}:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# --------------------------------------------------------------------------- page scripts

SWITCH_THEME_JS = """
async ({theme, timeoutMs}) => {
  const root = document.documentElement;
  root.dataset.theme = theme;
  const frames = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  await frames();
  const finite = document.getAnimations().filter(a => {
    try { return a.playState !== 'finished' && a.effect && isFinite(a.effect.getComputedTiming().endTime); }
    catch (e) { return false; }
  });
  let timedOut = false;
  if (finite.length) {
    const done = Promise.all(finite.map(a => a.finished.catch(() => null)));
    const timer = new Promise(r => setTimeout(() => { timedOut = true; r(); }, timeoutMs));
    await Promise.race([done, timer]);
  }
  await frames();
  return {applied: root.dataset.theme || null, waited_animations: finite.length, timed_out: timedOut};
}
"""

COLLECT_JS = r"""
() => {
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'HEAD', 'TITLE', 'META', 'LINK']);
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const part = e => {
    let s = e.tagName.toLowerCase();
    if (e.id) return s + '#' + CSS.escape(e.id);
    const cls = [...e.classList].slice(0, 2);
    return cls.length ? s + '.' + cls.map(c => CSS.escape(c)).join('.') : s;
  };
  const selectorOf = el => {
    const parts = [];
    for (let e = el; e && e !== document.documentElement && parts.length < 4; e = e.parentElement) {
      parts.unshift(part(e));
      if (e.id || e.tagName === 'MAIN' || e.tagName === 'BODY') break;
    }
    return parts.join(' > ');
  };
  const visible = el => {
    if (!el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;  // visually-hidden (1px clip) text is not on screen
  };
  const detailsState = el => {
    // closedAny: inside any closed <details>; closedContent: inside a closed <details> but not in its own summary
    let closedAny = false, closedContent = false;
    for (let e = el; e; e = e.parentElement) {
      if (e.tagName === 'DETAILS' && !e.open && e !== el) {
        closedAny = true;
        const s = el.closest('summary');
        if (!(s && s.parentElement === e)) closedContent = true;
      }
    }
    return {closedAny, closedContent};
  };
  const index = new Map();
  const all = [document.body, ...document.body.querySelectorAll('*')];
  all.forEach((e, i) => index.set(e, i));
  const textRows = [];
  for (const el of all) {
    if (SKIP.has(el.tagName) || el instanceof SVGElement) continue;
    let own = '';
    for (const n of el.childNodes) if (n.nodeType === Node.TEXT_NODE) own += n.textContent;
    own = norm(own);
    if (!own) continue;
    const cs = getComputedStyle(el);
    const ancestors = [];
    const chain = [];
    for (let e = el; e; e = e.parentElement) {
      if (e !== el && index.has(e)) ancestors.push(index.get(e));
      const s = getComputedStyle(e);
      chain.push({tag: e.tagName.toLowerCase(), background_color: s.backgroundColor, background_image: s.backgroundImage});
    }
    const d = detailsState(el);
    textRows.push({
      index: index.get(el), ancestors, own_text: own, text: norm(el.textContent),
      selector: selectorOf(el), color: cs.color, font_size_px: parseFloat(cs.fontSize), font_weight: cs.fontWeight,
      aria_hidden: !!el.closest('[aria-hidden="true"]'),
      hidden: !visible(el) && !d.closedContent,
      in_closed_details: d.closedAny,
      is_summary: !!el.closest('summary') && !d.closedContent,
      background_chain: chain,
    });
  }
  const controls = [];
  let hiddenControls = 0;
  for (const el of document.body.querySelectorAll('summary, select, button, a[href]')) {
    const tag = el.tagName.toLowerCase();
    let kind = tag;
    if (tag === 'a') kind = el.classList.contains('codex-action') ? 'a.codex-action' : 'link';
    if (!visible(el)) { hiddenControls += 1; continue; }
    let region = 'other';
    if (el.closest('.breadcrumb, [aria-label="現在地"], [aria-label*="breadcrumb" i]')) region = 'breadcrumb';
    else if (el.closest('nav, [role="navigation"]')) region = 'nav';
    else if (el.closest('main, [role="main"]')) region = 'main';
    const row = {selector: selectorOf(el), kind, region,
                 height_px: Math.round(el.getBoundingClientRect().height * 100) / 100};
    if (kind === 'link') row.inline = getComputedStyle(el).display === 'inline';
    controls.push(row);
  }
  return {text_elements_raw: textRows, controls, hidden_controls_skipped: hiddenControls};
}
"""


# --------------------------------------------------------------------------- browser

def playwright_status() -> tuple[bool, str]:
    """(True, '') when Playwright for Python can launch Chromium here, else (False, reason)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return False, f"playwright is not installed ({exc})"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                browser.version  # noqa: B018 - touch the launched browser
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001 - any launch failure means "cannot run here"
        return False, f"chromium cannot be launched ({type(exc).__name__}: {str(exc).splitlines()[0][:160]})"
    return True, ""


def is_local_request(url: str, origin: str) -> bool:
    """Requests to the local server (or inline data / blob URLs) go through; everything else is aborted."""
    return url == origin or url.startswith(origin + "/") or urllib.parse.urlsplit(url).scheme in PASS_THROUGH_SCHEMES


def _request_gate(origin: str, blocked: list[str]) -> Any:
    def gate(request_route: Any) -> None:
        url = request_route.request.url
        if is_local_request(url, origin):
            request_route.continue_()
        else:
            blocked.append(url)
            request_route.abort()
    return gate


def collect(*, site_dir: str, routes: list[str], viewports: list[int], themes: list[str], commit: str,
            source: str, base_path: str = "/", navigation_timeout_ms: int = NAVIGATION_TIMEOUT_MS,
            transition_timeout_ms: int = TRANSITION_TIMEOUT_MS) -> dict[str, Any]:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    pages: list[dict[str, Any]] = []
    blocked_total = 0
    with serve(site_dir, base_path) as origin, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for route in routes:
                markdown = markdown_flag(source, site_dir, route)
                for viewport in viewports:
                    context = browser.new_context(viewport={"width": viewport, "height": VIEWPORT_HEIGHT})
                    blocked: list[str] = []
                    context.route("**/*", _request_gate(origin, blocked))
                    page = context.new_page()
                    error = None
                    try:
                        response = page.goto(page_url(origin, base_path, route), wait_until="load",
                                             timeout=navigation_timeout_ms)
                        if response is None:
                            error = "no response"
                        elif response.status >= 400:
                            error = f"HTTP {response.status}"
                        else:
                            page.evaluate("() => document.fonts.ready.then(() => true)")
                    except PlaywrightError as exc:
                        error = f"render failed: {str(exc).splitlines()[0][:200]}"
                    for theme in themes:
                        if error is None:
                            try:
                                switch = page.evaluate(SWITCH_THEME_JS,
                                                       {"theme": theme, "timeoutMs": transition_timeout_ms})
                                measured = page.evaluate(COLLECT_JS)
                            except PlaywrightError as exc:
                                pages.append(failed_page(route, theme, viewport, markdown,
                                                         f"measure failed: {str(exc).splitlines()[0][:200]}",
                                                         len(blocked)))
                                continue
                            pages.append(measured_page(route, theme, viewport, markdown, switch, measured,
                                                       len(blocked)))
                        else:
                            pages.append(failed_page(route, theme, viewport, markdown, error, len(blocked)))
                    blocked_total += len(blocked)
                    context.close()
        finally:
            browser.close()
    return build_document(commit=commit, source=source, site_dir=site_dir, base_path=base_path, routes=routes,
                          viewports=viewports, themes=themes, pages=pages, blocked_total=blocked_total)


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site-dir", required=True, help="built site directory (normally Jekyll _site)")
    parser.add_argument("--route", action="append", default=[], help="site-relative route, e.g. /risk-preflight/")
    parser.add_argument("--routes-file", help="file with one route per line (# comments allowed)")
    parser.add_argument("--commit", required=True, help="commit SHA the site was built from")
    parser.add_argument("--source", required=True, choices=SOURCES, help="jekyll_site or site_src")
    parser.add_argument("--base-path", default="/", help="path prefix the site is served under (Jekyll baseurl)")
    parser.add_argument("--viewports", default=",".join(str(v) for v in MANDATORY_VIEWPORTS),
                        help="comma separated widths (320 and 390 are always included)")
    parser.add_argument("--themes", default=",".join(THEMES), help="comma separated: light,dark")
    parser.add_argument("--output", help="write the observation JSON here (default: stdout)")
    parser.add_argument("--navigation-timeout-ms", type=int, default=NAVIGATION_TIMEOUT_MS)
    parser.add_argument("--transition-timeout-ms", type=int, default=TRANSITION_TIMEOUT_MS)
    args = parser.parse_args(argv)

    try:
        routes = read_routes(args.route, args.routes_file)
        viewports = parse_viewports(args.viewports)
        themes = parse_themes(args.themes)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    problems = argument_problems(args.site_dir, args.commit, args.source)
    if not routes:
        problems.append("at least one --route or --routes-file entry is required")
    if problems:
        parser.error("; ".join(problems))

    ready, reason = playwright_status()
    if not ready:
        print(f"収集できません: {reason}", file=sys.stderr)
        return 3
    document = collect(site_dir=args.site_dir, routes=routes, viewports=viewports, themes=themes,
                       commit=args.commit, source=args.source, base_path=args.base_path,
                       navigation_timeout_ms=args.navigation_timeout_ms,
                       transition_timeout_ms=args.transition_timeout_ms)
    text = json.dumps(document, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    prov = document["provenance"]
    print(f"観測 {len(document['pages'])} ページ（route {len(routes)} × 端末幅 {len(viewports)} × テーマ {len(themes)}）、"
          f"描画失敗 {prov['render_failures']}、外部への要求を遮断 {prov['blocked_external_requests']} 件",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
