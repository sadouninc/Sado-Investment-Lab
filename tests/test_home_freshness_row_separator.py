"""#1790: the 「・」 between facts in a home freshness row never sits on a line by itself.

⭐️ミナ (PR #1786 Design Gate 6513199812) saw a line holding only 「・」 in the
「確認が必要なデータ」 rows at 320px: the separator was outside the facts'
inline-block spans. It now sits inside the preceding fact's span (right after the
fact) in a no-wrap unit, so a fact that fills the line cannot leave 「 ・」 alone on
the next line; the space after it stays outside. The visible text, the order and wording
of the facts, the date units and the escaping are unchanged.
"""

from __future__ import annotations

import html
import importlib.util
from pathlib import Path
import re
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / ".github" / "pages" / "enrich_home_today.py"
spec = importlib.util.spec_from_file_location("enrich_home_today_fact_separator", MODULE_PATH)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

FACT_OPEN = f'<span style="{module._FACT_STYLE}">'
DATE_OPEN = f'<span style="{module._DATE_STYLE}">'
NOWRAP_OPEN = '<span style="white-space:nowrap;">'
MARK_HTML = NOWRAP_OPEN + " ・</span>"

BASE = {"name": "sector_rotation", "token": "warn", "label": "要確認", "status": "STALE"}

# Rows with 1, 2, 3 and 4 facts (データの日付 is always present).
CASES = {
    "one": {**BASE, "as_of": "2026-08-01", "alignment_state": "NOT_COMPARABLE",
            "not_comparable_reasons": ["STATUS_NOT_OK"], "coverage_state": "COMPLETE"},
    "two": {**BASE, "as_of": "2026-08-01", "alignment_state": "SAME_DAY",
            "coverage_state": "COMPLETE"},
    "three": {**BASE, "as_of": "2026-08-01", "alignment_state": "BEHIND", "lag_days": 2,
              "coverage_state": "INCOMPLETE", "missing_sessions": ["2026-07-30", "2026-07-31"]},
    "four": {**BASE, "as_of": "2026-08-01", "alignment_state": "BEHIND", "lag_days": 2,
             "reason_code": "age_exceeds_limit", "age_days": 5, "freshness_limit_days": 3,
             "coverage_state": "INCOMPLETE", "missing_sessions": ["2026-07-30", "2026-07-31",
                                                                   "2026-08-01", "2026-08-02"]},
}


def _facts(row):
    facts = ["データの日付: " + (row["as_of"] or "未確認")]
    facts += [
        text for text in (module._alignment_phrase(row), module._age_text(row),
                          module._coverage_phrase(row)) if text
    ]
    return facts


def _meta_line(fragment: str) -> str:
    match = re.search(r'<p class="codex-evidence__meta"[^>]*>(.*?)</p>', fragment)
    assert match, fragment
    return match.group(1)


def _visible(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def _fact_spans(line: str) -> list[str]:
    """Inner HTML of each top-level fact span (date spans nest inside them)."""
    assert DATE_OPEN == NOWRAP_OPEN  # both nested units share one opening tag
    inner_dates = line.replace(DATE_OPEN, "\x00").replace("</span>", "\x01")
    spans, i = [], 0
    while True:
        start = inner_dates.find(FACT_OPEN, i)
        if start < 0:
            return spans
        j, depth = start + len(FACT_OPEN), 0
        while True:
            ch = inner_dates[j]
            if ch == "\x00":
                depth += 1
            elif ch == "\x01":
                if depth == 0:
                    break
                depth -= 1
            j += 1
        spans.append(inner_dates[start + len(FACT_OPEN):j]
                     .replace("\x00", DATE_OPEN).replace("\x01", "</span>"))
        i = j + 1


def _outside_fact_spans(line: str) -> str:
    out, pos = line, 0
    for inner in _fact_spans(line):
        whole = FACT_OPEN + inner + "</span>"
        pos = out.find(whole)
        out = out[:pos] + out[pos + len(whole):]
    return out


@pytest.mark.parametrize("count, row", [(n, row) for n, row in enumerate(CASES.values(), 1)],
                         ids=CASES.keys())
def test_case_has_the_intended_number_of_facts(count, row):
    assert len(_facts(row)) == count


@pytest.mark.parametrize("row", CASES.values(), ids=CASES.keys())
def test_visible_text_is_unchanged(row):
    line = _meta_line(module._freshness_row(row))
    assert _visible(line) == module._FACT_SEPARATOR.join(_facts(row))


@pytest.mark.parametrize("row", CASES.values(), ids=CASES.keys())
def test_separator_never_sits_outside_a_fact_span(row):
    line = _meta_line(module._freshness_row(row))
    # The old markup put 「 ・ 」 right after a fact span's close.
    assert "</span> ・ " not in line
    assert "・" not in _visible(_outside_fact_spans(line))
    # Between two fact spans there is only the plain space.
    assert _outside_fact_spans(line) == " " * (len(_facts(row)) - 1)


@pytest.mark.parametrize("row", CASES.values(), ids=CASES.keys())
def test_each_non_last_fact_ends_with_the_separator_and_the_last_does_not(row):
    line = _meta_line(module._freshness_row(row))
    spans = _fact_spans(line)
    facts = _facts(row)
    assert len(spans) == len(facts)
    for inner, fact in zip(spans[:-1], facts[:-1]):
        assert inner == module._date_html(fact) + MARK_HTML
    assert spans[-1] == module._date_html(facts[-1])
    assert not _visible(spans[-1]).endswith("・")


def test_escaping_is_unchanged():
    row = {**BASE, "as_of": "2026-08-01 <b>&x</b>", "coverage_state": "INCOMPLETE",
           "missing_sessions": ["<i>&y</i>"]}
    line = _meta_line(module._freshness_row(row))
    assert "<b>" not in line and "<i>" not in line
    assert "&lt;b&gt;&amp;x&lt;/b&gt;" in line
    assert "&lt;i&gt;&amp;y&lt;/i&gt;" in line
    assert _visible(line) == module._FACT_SEPARATOR.join(_facts(row))
    spans = _fact_spans(line)
    assert spans[0] == module._date_html(_facts(row)[0]) + MARK_HTML


def test_sector_card_separator_is_not_changed():
    """Non-goal: the other ``_FACT_SEPARATOR.join`` (sector cards) keeps its markup."""
    source = MODULE_PATH.read_text(encoding="utf-8")
    assert "_FACT_SEPARATOR.join(f'<span style=\"{_FACT_STYLE}\">{_fact_html(fact)}</span>' for fact in facts)" in source
