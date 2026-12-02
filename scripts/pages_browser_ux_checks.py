#!/usr/bin/env python3
"""Browser UX checks C02 (text contrast) / C04 (control height) over captured observations (#950 Phase C, slice C2a).

担当: 🪐ソラ（#1273）

Pure judgement over *already captured* browser observations, like
``scripts/pages_browser_audit_contract.py`` (Phase B): this module never
launches a browser, fetches a URL, touches a workflow or writes to an issue.
The capture side (Playwright) is a later slice. Rules follow ⭐️ミナ's design
(#950 comments 7311748839 C02/C04 and 7344589964 "C02 の計測方法" 1-7 /
"C04 の対象"):

* **C01 (precondition)** -- the document declares schema
  ``pages_browser_ux_observation_v1`` and names its generator: a commit SHA
  and whether the pages were rendered from a Jekyll ``_site`` or directly from
  ``site-src``. Without it every check is UNKNOWN. A Markdown page rendered from
  ``site-src`` is UNKNOWN (Markdown not converted, 7344589964 #3).
* **C02** -- the effective background is found by walking the element's
  background chain from the inside out and alpha-compositing translucent
  colours until an opaque one is reached. A background image on an
  intermediate element makes that text UNKNOWN (never FAIL, counted); the
  background image of ``html`` / ``body`` is replaced by that element's
  background colour. A translucent foreground is composited too. Ratio uses
  WCAG 2.x relative luminance; minimum 4.5, or 3.0 for large text (24px+, or
  18.66px+ at weight 700+). Each observation must name ``theme`` light/dark
  (switched via ``data-theme``); an unknown theme or a failed switch is
  UNKNOWN, and a page observed in only one theme is never PASS.
* **C04** -- ``summary`` / ``select`` / ``button`` / ``a.codex-action`` in
  ``main`` are at least 44px tall. In-text links are NOT_APPLICABLE with a
  reason. Top navigation and breadcrumbs are one site-wide rule counted once.

Results are PASS / FAIL / UNKNOWN / NOT_APPLICABLE. The overall result is
never PASS while anything is UNKNOWN, or when nothing could be judged. No new
thresholds, colours or tokens; no fixes, network, browser or issue writes.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from typing import Any

SCHEMA = "pages_browser_ux_checks_v1"
OBSERVATION_SCHEMA = "pages_browser_ux_observation_v1"
PASS, FAIL, UNKNOWN, NA = "PASS", "FAIL", "UNKNOWN", "NOT_APPLICABLE"
CHECK_IDS = ("C01", "C02", "C04")
THEMES = ("light", "dark")
SOURCES = ("jekyll_site", "site_src")

# Thresholds come from #950 7311748839 / 7344589964 (WCAG 2.x AA); none are new.
CONTRAST_MIN = 4.5
CONTRAST_MIN_LARGE = 3.0
LARGE_TEXT_PX = 24.0
LARGE_BOLD_TEXT_PX = 18.66
BOLD_WEIGHT = 700
MIN_CONTROL_HEIGHT_PX = 44.0

C04_TARGET_KINDS = ("summary", "select", "button", "a.codex-action")
C04_SHARED_REGIONS = ("nav", "breadcrumb")
PAGE_ROOT_TAGS = ("html", "body")
EXAMPLE_LIMIT = 20

_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_HEX_RE = re.compile(r"^#([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RGB_RE = re.compile(r"^rgba?\((.*)\)$", re.IGNORECASE)

Color = tuple[float, float, float, float]  # r, g, b in 0-255, alpha in 0-1


# --------------------------------------------------------------------------- colour maths

def parse_color(value: Any) -> Color | None:
    """Parse a computed CSS colour (``rgb()``, ``rgba()``, ``#hex``, ``transparent``). None if unreadable."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.lower() == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    hex_match = _HEX_RE.match(text)
    if hex_match:
        digits = hex_match.group(1)
        if len(digits) in (3, 4):
            digits = "".join(ch * 2 for ch in digits)
        channels = [int(digits[i:i + 2], 16) for i in range(0, len(digits), 2)]
        alpha = channels[3] / 255 if len(channels) == 4 else 1.0
        return (float(channels[0]), float(channels[1]), float(channels[2]), alpha)
    rgb_match = _RGB_RE.match(text)
    if not rgb_match:
        return None
    inner = rgb_match.group(1).strip()
    alpha_part = None
    if "/" in inner:  # CSS Color 4: rgb(r g b / a)
        inner, alpha_part = (part.strip() for part in inner.split("/", 1))
    parts = [part for part in re.split(r"[\s,]+", inner) if part]
    if alpha_part is None and len(parts) == 4:
        alpha_part = parts.pop()
    if len(parts) != 3:
        return None
    try:
        rgb = [_channel(part) for part in parts]
        alpha = _alpha(alpha_part) if alpha_part is not None else 1.0
    except ValueError:
        return None
    return (rgb[0], rgb[1], rgb[2], alpha)


def _channel(part: str) -> float:
    number = float(part[:-1]) * 2.55 if part.endswith("%") else float(part)
    if not math.isfinite(number):
        raise ValueError(part)
    return min(255.0, max(0.0, number))


def _alpha(part: str) -> float:
    number = float(part[:-1]) / 100 if part.endswith("%") else float(part)
    if not math.isfinite(number):
        raise ValueError(part)
    return min(1.0, max(0.0, number))


def composite(top: Color, bottom: Color) -> Color:
    """Source-over alpha compositing of ``top`` onto ``bottom``."""
    alpha = top[3] + bottom[3] * (1 - top[3])
    if alpha == 0:
        return (0.0, 0.0, 0.0, 0.0)
    channels = [(top[i] * top[3] + bottom[i] * bottom[3] * (1 - top[3])) / alpha for i in range(3)]
    return (channels[0], channels[1], channels[2], alpha)


def relative_luminance(color: Color) -> float:
    def linear(channel: float) -> float:
        c = channel / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * linear(color[0]) + 0.7152 * linear(color[1]) + 0.0722 * linear(color[2])


def contrast_ratio(foreground: Color, background: Color) -> float:
    lighter, darker = sorted((relative_luminance(foreground), relative_luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def ratio_label(ratio: float) -> str:
    """Two decimals, truncated (never rounded up across a threshold: 4.499 shows 4.49)."""
    return f"{math.floor(ratio * 100) / 100:.2f}"


def color_css(color: Color) -> str:
    r, g, b = (round(channel) for channel in color[:3])
    return f"#{r:02x}{g:02x}{b:02x}"


def _has_image(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("", "none")
    return False


def effective_background(chain: Any) -> tuple[Color | None, str | None]:
    """Composite the background chain (element first, then ancestors, ``html`` last).

    Returns (opaque colour, None) or (None, reason). Translucent layers are
    stacked until an opaque colour is reached. An intermediate background image
    gives UNKNOWN; ``html`` / ``body`` images fall back to their colour.
    """
    if not isinstance(chain, list) or not chain:
        return None, "background chain is missing"
    layers: list[Color] = []
    for node in chain:
        if not isinstance(node, dict):
            return None, "background chain entry is not an object"
        tag = str(node.get("tag", "")).lower()
        if _has_image(node.get("background_image")) and tag not in PAGE_ROOT_TAGS:
            return None, "background image on an intermediate element"
        color = parse_color(node.get("background_color", "transparent"))
        if color is None:
            return None, f"unreadable background colour on <{tag or '?'}>"
        if color[3] == 0:
            continue
        layers.append(color)
        if color[3] >= 1:
            result = layers.pop()
            for layer in reversed(layers):
                result = composite(layer, result)
            return (result[0], result[1], result[2], 1.0), None
    return None, "no opaque background colour in the chain"


def is_large_text(font_size_px: float, font_weight: float) -> bool:
    return font_size_px >= LARGE_TEXT_PX or (font_size_px >= LARGE_BOLD_TEXT_PX and font_weight >= BOLD_WEIGHT)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _weight(value: Any) -> float | None:
    if isinstance(value, str):  # getComputedStyle().fontWeight is a string such as "700"
        text = value.strip().lower()
        named = {"normal": 400.0, "bold": 700.0}.get(text)
        if named is not None:
            return named
        try:
            number = float(text)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return _number(value)


def _text(value: Any, limit: int = 60) -> str:
    return " ".join(str(value).split())[:limit] if value is not None else ""


# --------------------------------------------------------------------------- C01

def provenance_problems(provenance: Any) -> list[str]:
    if not isinstance(provenance, dict):
        return ["provenance (commit, source) is missing"]
    problems = []
    commit = provenance.get("commit")
    if not isinstance(commit, str) or not _SHA_RE.match(commit):
        problems.append("provenance commit is missing or not a hex SHA")
    if provenance.get("source") not in SOURCES:
        problems.append("provenance source must be 'jekyll_site' or 'site_src'")
    return problems


def page_unconverted(page: dict[str, Any], source: str) -> bool:
    """A page rendered from ``site-src`` whose source is (or may be) Markdown."""
    return source == "site_src" and page.get("markdown") is not False


# --------------------------------------------------------------------------- C02

def judge_text(element: Any) -> dict[str, Any]:
    """Judge one text element. Returns a row with status PASS / FAIL / UNKNOWN / 'EXCLUDED'."""
    if not isinstance(element, dict):
        return {"status": UNKNOWN, "reason": "text element is not an object"}
    row = {"selector": _text(element.get("selector"), 120) or "?", "text": _text(element.get("text"))}
    if element.get("aria_hidden") or element.get("hidden"):
        return {**row, "status": "EXCLUDED", "reason": "aria-hidden / hidden"}
    if element.get("in_closed_details") and not element.get("is_summary"):
        return {**row, "status": "EXCLUDED", "reason": "inside a closed details (not its summary)"}
    background, reason = effective_background(element.get("background_chain"))
    if background is None:
        return {**row, "status": UNKNOWN, "reason": reason}
    foreground = parse_color(element.get("color"))
    if foreground is None:
        return {**row, "status": UNKNOWN, "reason": "unreadable foreground colour"}
    size, weight = _number(element.get("font_size_px")), _weight(element.get("font_weight", 400))
    if size is None or weight is None:
        return {**row, "status": UNKNOWN, "reason": "font size / weight missing"}
    if foreground[3] < 1:
        foreground = composite(foreground, background)
    ratio = contrast_ratio(foreground, background)
    minimum = CONTRAST_MIN_LARGE if is_large_text(size, weight) else CONTRAST_MIN
    return {**row, "status": PASS if ratio >= minimum else FAIL, "ratio": ratio_label(ratio), "minimum": minimum,
            "foreground": color_css(foreground), "background": color_css(background)}


def check_c02(observations: list[dict[str, Any]], source: str) -> dict[str, Any]:
    counts = {PASS: 0, FAIL: 0, UNKNOWN: 0, "EXCLUDED": 0}
    failures: list[dict[str, Any]] = []
    unknowns: list[dict[str, Any]] = []
    excluded_reasons: dict[str, int] = {}
    page_status: dict[tuple[Any, Any], dict[str, Any]] = {}

    for obs in observations:
        page = {"route": obs["route"], "theme": obs.get("theme"), "viewport": obs.get("viewport")}
        key = (obs["route"], obs.get("viewport"))
        entry = page_status.setdefault(key, {"route": key[0], "viewport": key[1], "themes": set(),
                                             "statuses": set(), "reasons": []})
        obs_reason = None
        if page_unconverted(obs, source):
            obs_reason = "Markdown page rendered from site-src (not converted)"
        elif obs.get("theme") not in THEMES:
            obs_reason = "theme is not recorded as light / dark (data-theme)"
        elif obs.get("theme_switch_failed"):
            obs_reason = "theme switch failed"
        elements = obs.get("text_elements")
        if obs_reason is None and not isinstance(elements, list):
            obs_reason = "text_elements is missing"
        if obs_reason is not None:
            counts[UNKNOWN] += 1
            entry["statuses"].add(UNKNOWN)
            entry["reasons"].append(obs_reason)
            unknowns.append({**page, "selector": "(page)", "reason": obs_reason})
            continue
        entry["themes"].add(obs["theme"])
        for element in elements:
            row = judge_text(element)
            counts[row["status"]] += 1
            if row["status"] == "EXCLUDED":
                excluded_reasons[row["reason"]] = excluded_reasons.get(row["reason"], 0) + 1
                continue
            entry["statuses"].add(row["status"])
            if row["status"] == FAIL:
                failures.append({**page, **row})
            elif row["status"] == UNKNOWN:
                unknowns.append({**page, **row})

    pages = []
    for entry in page_status.values():
        missing = [theme for theme in THEMES if theme not in entry["themes"]]
        reasons = list(dict.fromkeys(entry["reasons"]))
        if FAIL in entry["statuses"]:
            status = FAIL
        elif UNKNOWN in entry["statuses"] or missing or PASS not in entry["statuses"]:
            status = UNKNOWN
        else:
            status = PASS
        if missing:
            reasons.append("not observed in theme: " + ", ".join(missing))
        if not entry["statuses"]:
            reasons.append("no text element judged")
        pages.append({"route": entry["route"], "viewport": entry["viewport"], "status": status,
                      "themes_observed": sorted(entry["themes"]), "reasons": reasons})

    statuses = {page["status"] for page in pages}
    if FAIL in statuses:
        status = FAIL
    elif UNKNOWN in statuses or not pages or counts[PASS] == 0:
        status = UNKNOWN
    else:
        status = PASS
    return {"status": status, "judged": counts[PASS] + counts[FAIL], "pass_count": counts[PASS],
            "failure_count": counts[FAIL], "unknown_count": counts[UNKNOWN], "excluded_count": counts["EXCLUDED"],
            "excluded_by_reason": excluded_reasons, "failure_groups": group_failures(failures),
            "unknown_by_reason": _count(unknowns, "reason"), "unknown_examples": unknowns[:EXAMPLE_LIMIT],
            "pages": pages}


def group_failures(failures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Same selector and same ratio collapse into one row with a count (例「一次資料のリンク 4.45 × 183」)."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for row in failures:
        key = (row["selector"], row["ratio"])
        group = groups.setdefault(key, {"selector": row["selector"], "ratio": row["ratio"], "minimum": row["minimum"],
                                        "count": 0, "text_example": row["text"], "foreground": row["foreground"],
                                        "background": row["background"], "where": []})
        group["count"] += 1
        where = {"route": row["route"], "theme": row["theme"], "viewport": row["viewport"]}
        if where not in group["where"] and len(group["where"]) < EXAMPLE_LIMIT:
            group["where"].append(where)
    return sorted(groups.values(), key=lambda group: (-group["count"], group["ratio"], group["selector"]))


# --------------------------------------------------------------------------- C04

def check_c04(observations: list[dict[str, Any]], source: str) -> dict[str, Any]:
    main_controls: dict[tuple[Any, ...], dict[str, Any]] = {}
    shared: dict[tuple[str, str], dict[str, Any]] = {}
    failures, unknowns, not_applicable = [], [], []
    passed = out_of_scope = 0

    for obs in observations:
        controls = obs.get("controls")
        if page_unconverted(obs, source):
            unknowns.append({"route": obs["route"], "viewport": obs.get("viewport"), "selector": "(page)",
                             "reason": "Markdown page rendered from site-src (not converted)"})
            continue
        if not isinstance(controls, list):  # collector got nothing: never "no controls"
            unknowns.append({"route": obs["route"], "viewport": obs.get("viewport"), "selector": "(page)",
                             "reason": "controls is missing"})
            continue
        occurrence: dict[str, int] = {}
        for control in controls:
            if not isinstance(control, dict):
                unknowns.append({"route": obs["route"], "selector": "?", "reason": "control is not an object"})
                continue
            selector = _text(control.get("selector"), 120) or "?"
            region = control.get("region", "main")
            kind = control.get("kind")
            height = _number(control.get("height_px"))
            if region in C04_SHARED_REGIONS:  # one site-wide rule: count each (region, selector) once
                item = shared.setdefault((region, selector), {"region": region, "selector": selector,
                                                              "min_height_px": height, "pages": set(),
                                                              "unknown": height is None})
                item["pages"].add(obs["route"])
                if height is None:
                    item["unknown"] = True
                elif item["min_height_px"] is None or height < item["min_height_px"]:
                    item["min_height_px"] = height
                continue
            if region != "main":
                out_of_scope += 1
                continue
            # n-th control with this selector on the page: several summaries share one selector, and the
            # same n-th control observed in light and dark is one control (its heights are collected).
            nth = occurrence.get(selector, 0)
            occurrence[selector] = nth + 1
            key = (obs["route"], obs.get("viewport"), selector, nth)
            if key in main_controls:
                main_controls[key]["heights"].append(height)
                continue
            main_controls[key] = {"route": obs["route"], "viewport": obs.get("viewport"), "selector": selector,
                                  "kind": kind, "inline": bool(control.get("inline")), "heights": [height]}

    for item in main_controls.values():
        row = {name: item[name] for name in ("route", "viewport", "selector", "kind")}
        if item["kind"] == "link" and item["inline"]:
            not_applicable.append({**row, "reason": "in-text link (not a control)"})
            continue
        if item["kind"] not in C04_TARGET_KINDS:
            out_of_scope += 1
            continue
        # PR #1274 review P3-4: a control whose height differs by theme is judged by its smallest height,
        # and a height missing in any theme makes it UNKNOWN (no theme is skipped).
        heights = item["heights"]
        if any(height is None for height in heights):
            unknowns.append({**row, "reason": "height_px missing"})
            continue
        lowest = min(heights)
        if len(set(heights)) > 1:
            row["heights_by_observation_px"] = heights
        if lowest >= MIN_CONTROL_HEIGHT_PX:
            passed += 1
        else:
            failures.append({**row, "height_px": lowest})

    shared_rows = []
    for item in shared.values():
        if item["unknown"]:
            item_status = UNKNOWN
        else:
            item_status = PASS if item["min_height_px"] >= MIN_CONTROL_HEIGHT_PX else FAIL
        shared_rows.append({"region": item["region"], "selector": item["selector"], "status": item_status,
                            "min_height_px": item["min_height_px"], "page_count": len(item["pages"])})
    shared_rows.sort(key=lambda row: (row["status"] != FAIL, row["region"], row["selector"]))
    shared_statuses = {row["status"] for row in shared_rows}

    if failures or FAIL in shared_statuses:
        status = FAIL
    elif unknowns or UNKNOWN in shared_statuses:
        status = UNKNOWN
    elif passed or shared_rows:
        status = PASS
    else:
        status = NA
    groups: dict[tuple[str, float], dict[str, Any]] = {}
    for row in failures:
        group = groups.setdefault((row["selector"], row["height_px"]), {
            "selector": row["selector"], "kind": row["kind"], "height_px": row["height_px"], "count": 0, "where": []})
        group["count"] += 1
        if len(group["where"]) < EXAMPLE_LIMIT:
            group["where"].append({"route": row["route"], "viewport": row["viewport"]})
    return {"status": status, "minimum_px": MIN_CONTROL_HEIGHT_PX, "pass_count": passed,
            "failure_count": len(failures), "unknown_count": len(unknowns),
            "not_applicable_count": len(not_applicable), "out_of_scope_count": out_of_scope,
            "failure_groups": sorted(groups.values(), key=lambda group: (-group["count"], group["height_px"])),
            "shared_navigation": shared_rows, "unknown_examples": unknowns[:EXAMPLE_LIMIT],
            "not_applicable_examples": not_applicable[:EXAMPLE_LIMIT]}


def _count(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row[key]] = counts.get(row[key], 0) + 1
    return counts


# --------------------------------------------------------------------------- run

def _well_formed_page(page: Any) -> bool:
    return isinstance(page, dict) and isinstance(page.get("route"), str) and _number(page.get("viewport")) is not None


def run_checks(observation: Any) -> dict[str, Any]:
    """Judge C01 / C02 / C04 over one observation document. Never raises for its content."""
    report: dict[str, Any] = {"schema": SCHEMA,
                              "side_effects": "none (pure judgement; no browser, network, fix, workflow or issue write)"}
    if not isinstance(observation, dict):
        observation = {}
    provenance = observation.get("provenance")
    report["provenance"] = provenance if isinstance(provenance, dict) else None
    raw_pages = observation.get("pages")
    pages = [page for page in raw_pages if _well_formed_page(page)] if isinstance(raw_pages, list) else []
    malformed = (len(raw_pages) - len(pages)) if isinstance(raw_pages, list) else 0

    c01_reasons = provenance_problems(provenance)
    if observation.get("schema") != OBSERVATION_SCHEMA:
        c01_reasons.append(f"observation schema is not {OBSERVATION_SCHEMA}")
    precondition_failed = bool(c01_reasons)
    if not pages:
        c01_reasons.append("no page observations")
    if malformed:
        c01_reasons.append(f"{malformed} page observation(s) are malformed (route must be text, viewport a number)")
    checks: dict[str, Any] = {}
    if precondition_failed or not pages:
        checks["C01"] = {"status": UNKNOWN, "reasons": c01_reasons}
        for check_id in ("C02", "C04"):
            checks[check_id] = {"status": UNKNOWN, "reasons": ["C01 precondition not met"]}
    else:
        source = provenance["source"]
        unconverted = sorted({page["route"] for page in pages if page_unconverted(page, source)})
        if unconverted:
            c01_reasons.append(f"{len(unconverted)} Markdown page(s) rendered from site-src (not converted)")
        checks["C01"] = {"status": UNKNOWN if c01_reasons else PASS, "reasons": c01_reasons,
                         "unconverted_markdown_pages": unconverted[:EXAMPLE_LIMIT]}
        checks["C02"] = check_c02(pages, source)
        checks["C04"] = check_c04(pages, source)
    report["inventory"] = {"observations": len(pages), "malformed_observations": malformed,
                           "routes": len({page["route"] for page in pages})}
    report["checks"] = checks
    statuses = [checks[check_id]["status"] for check_id in CHECK_IDS]
    if FAIL in statuses:
        overall = FAIL
    elif UNKNOWN in statuses:
        overall = UNKNOWN
    elif checks["C02"]["status"] != PASS and checks["C04"]["status"] != PASS:
        overall = UNKNOWN  # nothing was judged: never PASS
    else:
        overall = PASS
    report["overall"] = overall
    report["summary_ja"] = summary_ja(report)
    return report


# --------------------------------------------------------------------------- output

NEXT_OWNER = {"C01": "🎐リン（収集側 slice：生成元の証跡・Jekyll ビルド）",
              "C02": "⭐️ミナ（色トークン / design-system）",
              "C04": "⭐️ミナ（操作部品の寸法 / design-system）"}
CHECK_NAMES = {"C01": "前提（生成元の証跡）", "C02": "文字のコントラスト（ライト・ダーク）",
               "C04": "操作できる要素の高さ 44px 以上"}


def summary_ja(report: dict[str, Any]) -> str:
    """何が → どこで → 値 → 次の担当 の順の日本語要約。"""
    inventory = report.get("inventory", {})
    lines = [f"ブラウザUXチェック（#950 C2a）: 全体 {report['overall']}",
             f"観測 {inventory.get('observations', 0)} 件（{inventory.get('routes', 0)} ページ）"]
    for check_id in CHECK_IDS:
        result = report["checks"][check_id]
        head = f"- {check_id} {CHECK_NAMES[check_id]}: {result['status']}"
        if check_id == "C02" and "judged" in result:
            head += (f"（判定 {result['judged']} / 不合格 {result['failure_count']} / 判定不能 "
                     f"{result['unknown_count']} / 対象外 {result['excluded_count']}）")
        if check_id == "C04" and "pass_count" in result:
            head += (f"（合格 {result['pass_count']} / 不合格 {result['failure_count']} / 判定不能 "
                     f"{result['unknown_count']} / 文中リンク N/A {result['not_applicable_count']}）")
        if result["status"] == FAIL:
            head += f" → 次の担当: {NEXT_OWNER[check_id]}"
        lines.append(head)
        if check_id == "C02" and result.get("failure_groups"):
            for group in result["failure_groups"][:5]:
                where = group["where"][0]
                lines.append(f"    - 「{group['text_example']}」（{group['selector']}）→ {where['route']} "
                             f"{where['theme']} {where['viewport']}px ほか → {group['ratio']} × {group['count']}"
                             f"（基準 {group['minimum']}、文字 {group['foreground']} / 背景 {group['background']}）")
        if check_id == "C02" and result.get("unknown_by_reason"):
            reasons = "、".join(f"{reason} × {count}" for reason, count in result["unknown_by_reason"].items())
            lines.append(f"    - 判定不能の内訳: {reasons}")
        if check_id == "C04":
            for group in result.get("failure_groups", [])[:5]:
                where = group["where"][0]
                lines.append(f"    - {group['kind']}（{group['selector']}）→ {where['route']} {where['viewport']}px ほか "
                             f"→ {group['height_px']:g}px × {group['count']}")
            for row in result.get("shared_navigation", []):
                if row["status"] != PASS:
                    height = "?" if row["min_height_px"] is None else f"{row['min_height_px']:g}px"
                    lines.append(f"    - 共通の{row['region']}（{row['selector']}）→ 全 {row['page_count']} ページ "
                                 f"→ 最小 {height}（{row['status']}、1回だけ数える）")
        if result.get("reasons") and result["status"] != PASS:
            lines.append("    - 理由: " + "; ".join(result["reasons"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--observations", required=True, help="observation JSON (pages_browser_ux_observation_v1)")
    parser.add_argument("--output", help="write the JSON report here")
    args = parser.parse_args(argv)
    try:
        with open(args.observations, encoding="utf-8") as handle:
            observation = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        observation = None
    report = run_checks(observation)
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(report["summary_ja"])
    return 0  # a report, not a gate (same as pages_static_ux_checks); CI wiring is a later slice


if __name__ == "__main__":
    sys.exit(main())
