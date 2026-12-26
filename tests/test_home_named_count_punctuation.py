"""#1785: the 「、」 between names in the home freshness count line never starts a line.

⭐️ミナ (PR #1783 Design Gate 6512666693) saw 「、」 wrap to the head of a line at
320px. The separator now sits inside the preceding name's keep-all span; the
visible text, order, count, 「ほか m件」 rule and escaping are unchanged.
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
spec = importlib.util.spec_from_file_location("enrich_home_today_named_count", MODULE_PATH)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

LABEL = "取得状況に欠けがあるもの"
SPAN_OPEN = f'<span style="{module._NAME_STYLE}">'

CASES = {
    "one": ["セクター循環"],
    "two": ["セクター循環", "AIデータセンター・電力インフラ"],
    "three": ["セクター循環", "AIデータセンター・電力インフラ", "防衛ドローン・小型量産の国内調達"],
    "four_or_more": ["セクター循環", "AIデータセンター・電力インフラ", "防衛ドローン・小型量産の国内調達",
                     "フィジカルAI", "量子"],
}


def _visible(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def _expected_visible(names: list[str]) -> str:
    """The visible sentence as it read before #1785 (independent of the markup)."""
    shown = names[: module._COUNT_NAMES_SHOWN]
    listed = "、".join(shown)
    rest = len(names) - module._COUNT_NAMES_SHOWN
    if rest > 0:
        listed += f" ほか {rest}件"
    return f"{LABEL}: {len(names)}件（{listed}）"


def _spans(fragment: str) -> list[str]:
    return re.findall(re.escape(SPAN_OPEN) + r"(.*?)</span>", fragment)


@pytest.mark.parametrize("names", CASES.values(), ids=CASES.keys())
def test_visible_text_is_unchanged(names):
    assert _visible(module._named_count(LABEL, names)) == _expected_visible(names)


@pytest.mark.parametrize("names", CASES.values(), ids=CASES.keys())
def test_separator_never_sits_outside_a_name_span(names):
    out = module._named_count(LABEL, names)
    assert "</span>、" not in out
    # Every 「、」 of the name list is inside a span (the label carries none).
    outside = re.sub(re.escape(SPAN_OPEN) + r".*?</span>", "", out)
    assert "、" not in outside


@pytest.mark.parametrize("names", CASES.values(), ids=CASES.keys())
def test_only_non_last_shown_names_carry_the_separator(names):
    spans = _spans(module._named_count(LABEL, names))
    shown = names[: module._COUNT_NAMES_SHOWN]
    assert len(spans) == len(shown)
    assert not spans[-1].endswith("、")
    for inner, name in zip(spans[:-1], shown[:-1]):
        assert inner == f"{html.escape(name)}、"
    assert spans[-1] == html.escape(shown[-1])


def test_hoka_stays_outside_the_last_span():
    out = module._named_count(LABEL, CASES["four_or_more"])
    assert out.endswith("防衛ドローン・小型量産の国内調達</span> ほか 2件）")


def test_escaping_of_names_is_unchanged():
    names = ["a<b>", "c&d", "e"]
    out = module._named_count(LABEL, names)
    assert out == (
        f"{LABEL}: 3件（{SPAN_OPEN}a&lt;b&gt;、</span>{SPAN_OPEN}c&amp;d、</span>{SPAN_OPEN}e</span>）"
    )
    assert "<b>" not in out
    assert _visible(out) == _expected_visible(names)


def test_no_names_keeps_the_bare_count():
    assert module._named_count(LABEL, []) == f"{LABEL}: 0件"
