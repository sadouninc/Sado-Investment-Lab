"""#1785: the 「、」 between names in the home freshness count line never starts a line.

⭐️ミナ (PR #1783 Design Gate 6512666693) saw 「、」 wrap to the head of a line at
320px. The separator now sits inside the preceding name's keep-all span; the
visible text, order, count, 「ほか m件」 rule and escaping are unchanged.

#1788: the closing 「）」 never falls onto a line by itself (⭐️ミナ PR #1786 6513199812,
552–560px and 280–284px). It sits inside the last name's span, or inside the
single 「ほか m件）」 span; the space before 「ほか」 stays outside.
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
    rest = len(names) - module._COUNT_NAMES_SHOWN
    name_spans = spans[: len(shown)]
    assert len(spans) == len(shown) + (1 if rest > 0 else 0)
    assert not name_spans[-1].endswith("、")
    for inner, name in zip(name_spans[:-1], shown[:-1]):
        assert inner == f"{html.escape(name)}、"
    # #1788: 「）」 follows the last name inside its span unless 「ほか m件）」 follows.
    assert name_spans[-1] == html.escape(shown[-1]) + ("" if rest > 0 else "）")


def test_hoka_stays_outside_the_last_span():
    out = module._named_count(LABEL, CASES["four_or_more"])
    assert out.endswith(f"防衛ドローン・小型量産の国内調達</span> {SPAN_OPEN}ほか 2件）</span>")


def test_escaping_of_names_is_unchanged():
    names = ["a<b>", "c&d", "e"]
    out = module._named_count(LABEL, names)
    assert out == (
        f"{LABEL}: 3件（{SPAN_OPEN}a&lt;b&gt;、</span>{SPAN_OPEN}c&amp;d、</span>{SPAN_OPEN}e）</span>"
    )
    assert "<b>" not in out
    assert _visible(out) == _expected_visible(names)


def test_no_names_keeps_the_bare_count():
    assert module._named_count(LABEL, []) == f"{LABEL}: 0件"


# --- #1788: the closing 「）」 ---------------------------------------------------


@pytest.mark.parametrize("names", CASES.values(), ids=CASES.keys())
def test_closing_paren_never_sits_outside_a_span(names):
    out = module._named_count(LABEL, names)
    assert "</span>）" not in out
    outside = re.sub(re.escape(SPAN_OPEN) + r".*?</span>", "", out)
    assert "）" not in outside
    assert out.endswith("）</span>")
    assert out.count("）") == 1


@pytest.mark.parametrize("names", [CASES["four_or_more"], CASES["four_or_more"][:4]], ids=["rest2", "rest1"])
def test_hoka_and_closing_paren_are_one_span(names):
    out = module._named_count(LABEL, names)
    rest = len(names) - module._COUNT_NAMES_SHOWN
    assert out.endswith(f"</span> {SPAN_OPEN}ほか {rest}件）</span>")
    assert _spans(out)[-1] == f"ほか {rest}件）"
    # The half-width space before 「ほか」 stays outside every span.
    assert all(not inner.startswith(" ") for inner in _spans(out))


def test_opening_paren_stays_outside_the_first_span():
    for names in CASES.values():
        out = module._named_count(LABEL, names)
        assert out.startswith(f"{LABEL}: {len(names)}件（{SPAN_OPEN}")


@pytest.mark.parametrize("names", [["a<b>"], ["a<b>", "c&d"], ["a<b>", "c&d", "e", "f&g"]],
                         ids=["one", "two", "rest"])
def test_closing_paren_keeps_escaping(names):
    out = module._named_count(LABEL, names)
    assert "<b>" not in out and "&d" not in out.replace("&amp;d", "")
    assert _visible(out) == _expected_visible(names)
    assert "</span>）" not in out
