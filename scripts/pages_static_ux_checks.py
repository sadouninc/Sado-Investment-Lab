#!/usr/bin/env python3
"""Static UX checks on a fully generated Pages site (#950 Phase C, slice C1).

担当: ♦️ソラ

Read-only. Input is the generated site (``site-src`` after every generation
step of ``.github/workflows/publish-site.yml``, or a Jekyll ``_site``), the
``design-system.css`` it uses and caller-supplied build evidence. Checks:

* **C01 (precondition)** -- the input is a fully generated site: build evidence
  names a commit and every generation step, ``design-system.css`` is readable,
  and every checked page loads it (directly, or through its Jekyll layout).
  Otherwise C01 is UNKNOWN and so are C03 / C07 / C08 (an intermediate build
  without the stylesheet once produced a false report, #806 7311188323).
* **C03** -- every ``data-state`` on ``codex-status-chip`` / ``codex-alert``
  is defined in the CSS *for that component* (``.codex-alert[data-state="x"]``
  etc.). An undefined value falls back to the default style and is FAIL.
* **C07** -- body text shows a UTC timestamp (``...T..:..(+00:00|Z)``) without
  a JST rendering in the same display unit (block element / Markdown line).
* **C08** -- a heading (h1-h3, Markdown ``#``-``###``) or status chip whose
  text is only English identifiers (snake_case / kebab-case / UPPER_SNAKE).
  Other English-only text is counted, never FAIL (no false positives).

``code`` / ``pre`` (and, for C08, ``details``) content is excluded. Pages
whose URL has a year / year-month segment (dated archives, as in #1189) are
excluded and counted. Results per check are PASS / FAIL / UNKNOWN /
NOT_APPLICABLE; the overall result is never PASS while a check is UNKNOWN.
No thresholds, fixes, network, workflow or issue writes.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

SCHEMA = "pages_static_ux_checks_v1"
PASS, FAIL, UNKNOWN, NA = "PASS", "FAIL", "UNKNOWN", "NOT_APPLICABLE"
CHECK_IDS = ("C01", "C03", "C07", "C08")
COMPONENTS = ("codex-status-chip", "codex-alert")
# Generation steps of publish-site.yml (tests excluded), in order.
REQUIRED_BUILD_STEPS = (
    "scripts.market_phase.pipeline",
    "scripts/investor_dna_v2.py",
    ".github/pages/build_site.py",
    ".github/pages/concept.py",
    ".github/pages/build_daihen_cockpit.py",
    ".github/pages/build_morning_dataset.py",
    ".github/pages/build_risk_preflight.py",
    ".github/pages/build_architecture.py",
    ".github/pages/build_investor_dna.py",
    ".github/pages/build_ai_morning_reports.py",
)
EXAMPLE_LIMIT = 20

_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_UTC_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\+00:00|Z)(?![\w:])")
_JST_RE = re.compile(r"JST|\+09:00|日本時間")
_IDENT_TOKEN = re.compile(r"^(?:[a-z][a-z0-9]*(?:[_-][a-z0-9]+)+|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)$")
_ARCHIVE_SEGMENT = re.compile(r"^(?:\d{4}|\d{4}-\d{2}(?:-\d{2})?)$")
_TEMPLATE = re.compile(r"\{\{|\{%|\$\{")
_CSS_STATE_RULE = re.compile(r"\.(codex-status-chip|codex-alert)\[data-state=[\"']?([A-Za-z0-9_-]+)[\"']?\]")
_STYLESHEET_LINK = re.compile(r"<link[^>]+design-system\.css", re.IGNORECASE)
# Block-level display units for C07. Inline elements (span, strong, a, small, time ...) are part of
# their enclosing block, so a timestamp and its JST note split across a <span> stay in one unit.
_BLOCK_TAGS = {"p", "li", "td", "th", "dd", "dt", "h1", "h2", "h3", "h4", "h5", "h6", "summary",
               "figcaption", "caption", "blockquote", "div", "section", "article", "header", "footer"}
_VOID_TAGS = {"br", "hr", "img", "input", "link", "meta", "source", "wbr", "area", "base", "col", "embed", "track"}


# --------------------------------------------------------------------------- parsing

def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    """Return (front matter key/values, body). Only simple ``key: value`` lines are read."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines(keepends=True)
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            meta: dict[str, str] = {}
            for line in lines[1:index]:
                key, sep, value = line.partition(":")
                if sep and key.strip() and not key.startswith((" ", "\t")):
                    meta[key.strip()] = value.strip().strip("'\"")
            return meta, "".join(lines[index + 1:])
    return {}, text


def strip_markdown_code(body: str) -> str:
    """Blank out fenced code blocks and inline code spans (keeping line structure)."""
    out: list[str] = []
    fenced = False
    for line in body.splitlines(keepends=True):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            out.append("\n" if line.endswith("\n") else "")
            continue
        if fenced:
            out.append("\n" if line.endswith("\n") else "")
            continue
        out.append(re.sub(r"`[^`\n]*`", " ", line))
    return "".join(out)


@dataclass
class _Unit:
    key: tuple[Any, ...]
    texts: list[str] = field(default_factory=list)


class _PageParser(HTMLParser):
    """Collects component states, headings/chip texts and display-unit text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []  # (tag, element id)
        self.counter = 0
        self.excluded = 0  # depth inside code/pre/script/style
        self.in_details = 0
        self.states: list[dict[str, Any]] = []
        self.units: dict[tuple[Any, ...], _Unit] = {}
        self.labels: list[dict[str, Any]] = []  # headings / chips: {"kind", "id", "text", "line"}
        self._label_stack: list[dict[str, Any]] = []
        self.stylesheet_link = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        if tag == "link" and "design-system.css" in attributes.get("href", "") \
                and "stylesheet" in attributes.get("rel", ""):
            self.stylesheet_link = True
        classes = set(attributes.get("class", "").split())
        line = self.getpos()[0]
        for component in COMPONENTS:
            if component in classes and "data-state" in attributes:
                self.states.append({"component": component, "value": attributes["data-state"], "line": line})
        if tag in _VOID_TAGS:
            return
        self.counter += 1
        self.stack.append((tag, self.counter))
        if tag in {"code", "pre", "script", "style", "template"}:
            self.excluded += 1
        if tag == "details":
            self.in_details += 1
        if tag in {"h1", "h2", "h3"} or "codex-status-chip" in classes:
            label = {"kind": "heading" if tag in {"h1", "h2", "h3"} else "chip", "id": self.counter,
                     "text": [], "line": line, "in_details": self.in_details > 0}
            self.labels.append(label)
            self._label_stack.append(label)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                for closed_tag, closed_id in self.stack[index:]:
                    if closed_tag in {"code", "pre", "script", "style", "template"}:
                        self.excluded = max(0, self.excluded - 1)
                    if closed_tag == "details":
                        self.in_details = max(0, self.in_details - 1)
                    self._label_stack = [lab for lab in self._label_stack if lab["id"] != closed_id]
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self.excluded:
            return
        block = next((element_id for tag, element_id in reversed(self.stack) if tag in _BLOCK_TAGS), None)
        key = ("element", block) if block is not None else ("line", self.getpos()[0])
        self.units.setdefault(key, _Unit(key)).texts.append(data)
        for label in self._label_stack:
            label["text"].append(data)


def parse_page(source: str) -> dict[str, Any]:
    meta, body = split_front_matter(source)
    offset = source[: len(source) - len(body)].count("\n")  # front matter lines, so lines match the file
    cleaned = strip_markdown_code(body)
    parser = _PageParser()
    parser.feed(cleaned)
    parser.close()
    for state in parser.states:
        state["line"] += offset
    labels = [{"kind": lab["kind"], "text": " ".join("".join(lab["text"]).split()), "line": lab["line"] + offset,
               "in_details": lab["in_details"]} for lab in parser.labels]
    fenced_free = cleaned.splitlines()
    in_html_block = False
    for number, line in enumerate(fenced_free, start=1):
        stripped = line.strip()
        if stripped.startswith("<") and not stripped.startswith("<!--"):
            in_html_block = True
        if not stripped:
            in_html_block = False
        match = re.match(r"^(#{1,3})\s+(.+?)\s*#*\s*$", line)
        if match and not in_html_block:
            labels.append({"kind": "heading", "text": re.sub(r"[*_]{1,2}(.+?)[*_]{1,2}", r"\1", match.group(2)),
                           "line": number + offset, "in_details": False})
    units = [" ".join("".join(unit.texts).split()) for unit in parser.units.values()]
    return {"meta": meta, "states": parser.states, "labels": labels, "units": units,
            "stylesheet_link": parser.stylesheet_link or bool(_STYLESHEET_LINK.search(cleaned))}


def defined_states(css_text: str) -> dict[str, set[str]]:
    states: dict[str, set[str]] = {component: set() for component in COMPONENTS}
    for component, value in _CSS_STATE_RULE.findall(css_text):
        states[component].add(value)
    return states


def is_identifier_only(text: str) -> bool:
    tokens = [token for token in re.split(r"[\s/|,:()（）・]+", text) if token]
    return bool(tokens) and all(_IDENT_TOKEN.match(token) for token in tokens)


def is_english_only(text: str) -> bool:
    return bool(text) and text.isascii() and bool(re.search(r"[A-Za-z]", text))


# --------------------------------------------------------------------------- site walk

def page_route(site_root: Path, path: Path, meta: dict[str, str]) -> str:
    permalink = meta.get("permalink")
    if permalink:
        return permalink
    relative = path.relative_to(site_root).as_posix()
    for suffix in ("index.md", "index.html"):
        if relative.endswith(suffix):
            return "/" + relative[: -len(suffix)]
    return "/" + re.sub(r"\.(md|html)$", "/", relative)


def is_dated_archive(route: str) -> bool:
    return any(_ARCHIVE_SEGMENT.match(segment) for segment in route.strip("/").split("/") if segment)


def iter_pages(site_root: Path) -> list[Path]:
    pages = []
    for path in sorted(site_root.rglob("*")):
        relative = path.relative_to(site_root).parts
        if not path.is_file() or path.suffix not in {".md", ".html"}:
            continue
        if any(part.startswith(("_", ".")) for part in relative[:-1]) or relative[0] == "assets":
            continue
        pages.append(path)
    return pages


def _layout_links_stylesheet(site_root: Path, layout: str | None, cache: dict[str, bool]) -> bool:
    if not layout:
        return False
    if layout not in cache:
        cache[layout] = False  # sentinel first: a circular layout chain ends here instead of recursing
        candidate = site_root / "_layouts" / f"{layout}.html"
        try:
            text = candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        meta, body = split_front_matter(text)
        cache[layout] = bool(_STYLESHEET_LINK.search(body)) or _layout_links_stylesheet(
            site_root, meta.get("layout"), cache)
    return cache[layout]


def _evidence_problems(evidence: Any) -> list[str]:
    if not isinstance(evidence, dict):
        return ["build evidence is missing or not a JSON object"]
    problems = []
    commit = evidence.get("commit")
    if not isinstance(commit, str) or not _SHA_RE.match(commit):
        problems.append("build evidence commit is missing or not a hex SHA")
    steps = evidence.get("steps_completed")
    if not isinstance(steps, list) or not all(isinstance(step, str) for step in steps):
        problems.append("build evidence steps_completed is missing or not a list of strings")
    else:
        missing = [step for step in REQUIRED_BUILD_STEPS if step not in steps]
        if missing:
            problems.append("generation steps not completed: " + ", ".join(missing))
    return problems


# --------------------------------------------------------------------------- checks

def _result(status: str, **extra: Any) -> dict[str, Any]:
    return {"status": status, **extra}


def run_checks(site_root: Path, css_path: Path, build_evidence: Any) -> dict[str, Any]:
    """Run C01/C03/C07/C08 over a generated site. Never raises for site content."""
    site_root = Path(site_root)
    report: dict[str, Any] = {"schema": SCHEMA, "site_root": str(site_root), "css": str(css_path),
                              "build_evidence": build_evidence if isinstance(build_evidence, dict) else None,
                              "side_effects": "none (read-only; no fix, workflow, network or issue write)"}
    c01_reasons = _evidence_problems(build_evidence)
    css_text = None
    try:
        css_text = Path(css_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        c01_reasons.append(f"design-system.css is not readable: {exc.__class__.__name__}")
    if not site_root.is_dir():
        c01_reasons.append("site root is not a directory")
        pages: list[Path] = []
    else:
        pages = iter_pages(site_root)
        if not pages:
            c01_reasons.append("no generated pages found under the site root")

    checked: list[tuple[str, dict[str, Any]]] = []
    archives = 0
    unreadable: list[str] = []
    no_stylesheet: list[str] = []
    layout_cache: dict[str, bool] = {}
    for path in pages:
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            unreadable.append(path.relative_to(site_root).as_posix())
            continue
        parsed = parse_page(source)
        route = page_route(site_root, path, parsed["meta"])
        if is_dated_archive(route):
            archives += 1
            continue
        if not (parsed["stylesheet_link"] or _layout_links_stylesheet(site_root, parsed["meta"].get("layout"), layout_cache)):
            no_stylesheet.append(route)
        checked.append((route, parsed))
    if no_stylesheet:
        c01_reasons.append(f"{len(no_stylesheet)} page(s) do not load design-system.css (intermediate build?)")
    if unreadable:
        c01_reasons.append(f"{len(unreadable)} page(s) could not be read as UTF-8")

    report["inventory"] = {"pages_found": len(pages), "pages_checked": len(checked),
                           "dated_archives_excluded": archives, "unreadable": unreadable,
                           "pages_without_stylesheet": no_stylesheet[:EXAMPLE_LIMIT]}
    checks: dict[str, Any] = {}
    if c01_reasons:
        checks["C01"] = _result(UNKNOWN, reasons=c01_reasons)
        for check_id in ("C03", "C07", "C08"):
            checks[check_id] = _result(UNKNOWN, reasons=["C01 precondition not met"])
    else:
        checks["C01"] = _result(PASS, reasons=[])
        checks["C03"] = _check_c03(checked, defined_states(css_text or ""))
        checks["C07"] = _check_c07(checked)
        checks["C08"] = _check_c08(checked)
    report["checks"] = checks
    statuses = [checks[check_id]["status"] for check_id in CHECK_IDS]
    report["overall"] = FAIL if FAIL in statuses else UNKNOWN if UNKNOWN in statuses else PASS
    report["summary_ja"] = summary_ja(report)
    return report


def _check_c03(pages: list[tuple[str, dict[str, Any]]], defined: dict[str, set[str]]) -> dict[str, Any]:
    if not any(defined.values()):
        return _result(UNKNOWN, reasons=["no component data-state rules found in the CSS"])
    failures, templated, observed = [], 0, 0
    for route, parsed in pages:
        for state in parsed["states"]:
            if _TEMPLATE.search(state["value"]):
                templated += 1
                continue
            observed += 1  # only values actually checked
            if state["value"] not in defined[state["component"]]:
                failures.append({"route": route, "line": state["line"], "component": state["component"],
                                 "value": state["value"]})
    if observed == 0 and templated:
        # values exist but are only resolved at render time: not checkable statically, never PASS
        return _result(UNKNOWN, reasons=[f"all {templated} data-state value(s) are templated; not checkable statically"],
                       observed=0, templated_skipped=templated, failures=[])
    if observed == 0:
        return _result(NA, reasons=["no codex-status-chip / codex-alert with data-state found"],
                       observed=0, templated_skipped=0, failures=[])
    status = FAIL if failures else PASS
    return _result(status, observed=observed, templated_skipped=templated, failure_count=len(failures),
                   by_value=_count_by(failures, ("component", "value")), failures=failures[:EXAMPLE_LIMIT],
                   defined={component: sorted(values) for component, values in defined.items()})


def _check_c07(pages: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    failures, matched = [], 0
    for route, parsed in pages:
        for unit in parsed["units"]:
            stamps = _UTC_RE.findall(unit)
            if not stamps:
                continue
            matched += len(stamps)
            if not _JST_RE.search(unit):
                failures.append({"route": route, "timestamps": stamps[:3], "text": unit[:120]})
    if matched == 0:
        return _result(NA, reasons=["no UTC timestamp found in body text"], failures=[])
    return _result(FAIL if failures else PASS, utc_timestamps=matched, failure_count=len(failures),
                   failures=failures[:EXAMPLE_LIMIT])


def _check_c08(pages: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    failures, english_only, observed = [], [], 0
    for route, parsed in pages:
        for label in parsed["labels"]:
            text = label["text"]
            if not text or label["in_details"] or _TEMPLATE.search(text):
                continue
            observed += 1
            if is_identifier_only(text):
                failures.append({"route": route, "kind": label["kind"], "line": label["line"], "text": text[:80]})
            elif is_english_only(text):
                english_only.append({"route": route, "kind": label["kind"], "text": text[:80]})
    if observed == 0:
        return _result(NA, reasons=["no headings or status chips found"], failures=[])
    return _result(FAIL if failures else PASS, observed=observed, failure_count=len(failures),
                   failures=failures[:EXAMPLE_LIMIT], english_only_recorded=len(english_only),
                   english_only_examples=english_only[:EXAMPLE_LIMIT])


def _count_by(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    counts: dict[tuple[Any, ...], int] = {}
    for row in rows:
        key = tuple(row[name] for name in keys)
        counts[key] = counts.get(key, 0) + 1
    return [{**dict(zip(keys, key)), "count": count} for key, count in sorted(counts.items(), key=lambda kv: -kv[1])]


# --------------------------------------------------------------------------- output

NEXT_OWNER = {"C01": "🎐リン（生成手順・証跡の確認）", "C03": "⭐️ミナ（状態トークン / design-system）",
              "C07": "各ページの担当 slice（JST 表記）", "C08": "各ページの担当 slice（日本語の表示名）"}
CHECK_NAMES = {"C01": "前提（全生成手順の成果物か）", "C03": "状態トークンが CSS に定義されている",
               "C07": "UTC 時刻に JST の表記がある", "C08": "見出し・チップが英語の識別子だけでない"}


def summary_ja(report: dict[str, Any]) -> str:
    """何が → どこで → 値 → 次の担当 の順の日本語要約。"""
    inventory = report.get("inventory", {})
    lines = [f"静的UXチェック（#950 C1）: 全体 {report['overall']}",
             (f"対象 {inventory.get('pages_checked', 0)} ページ（日付入りアーカイブ "
              f"{inventory.get('dated_archives_excluded', 0)} ページは対象外）")]
    for check_id in CHECK_IDS:
        result = report["checks"][check_id]
        head = f"- {check_id} {CHECK_NAMES[check_id]}: {result['status']}"
        if result["status"] == FAIL:
            head += f"（{result.get('failure_count', 0)} 件）→ 次の担当: {NEXT_OWNER[check_id]}"
            for failure in result.get("failures", [])[:3]:
                where = failure.get("route", "?")
                value = failure.get("value") or failure.get("text") or ", ".join(failure.get("timestamps", []))
                head += f"\n    - {where}: {value}"
        elif result.get("reasons"):
            head += "（" + "; ".join(result["reasons"]) + "）"
        lines.append(head)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site-root", required=True, type=Path)
    parser.add_argument("--css", required=True, type=Path)
    parser.add_argument("--build-evidence", type=Path, help="JSON: {commit, steps_completed: [...]}")
    parser.add_argument("--output", type=Path, help="write the JSON report here")
    args = parser.parse_args(argv)
    evidence = None
    if args.build_evidence:
        try:
            evidence = json.loads(args.build_evidence.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            evidence = None
    report = run_checks(args.site_root, args.css, evidence)
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(report["summary_ja"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
