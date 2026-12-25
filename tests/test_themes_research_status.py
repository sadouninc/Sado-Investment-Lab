"""#1754: 投資テーマの見出しを日本語にし、調査前のテーマを「調査前」と示す（#1746 / #1753 の続き）。"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
THEMES_DIR = ROOT / "02_Themes"

ALERT = (
    '<p class="codex-alert" data-state="unknown">'
    "このテーマは調査前です（見出しだけで、本文はまだありません）。</p>"
)

# AI 以外の10テーマ（stem → slug、H1）。slug・H1 は #1751 から変えない。
NOT_RESEARCHED = {
    "Datacenter": ("datacenter", "データセンター"),
    "Fusion": ("fusion", "核融合"),
    "Mobility": ("mobility", "モビリティ"),
    "Nuclear": ("nuclear", "原子力"),
    "Perovskite": ("perovskite", "ペロブスカイト太陽電池"),
    "Power_Grid": ("power-grid", "送配電網"),
    "RareEarth": ("rareearth", "レアアース"),
    "Robotics": ("robotics", "ロボティクス"),
    "Semiconductor": ("semiconductor", "半導体"),
    "Space": ("space", "宇宙"),
}

JAPANESE_HEADINGS = [
    "## 投資仮説",
    "## 需要の源",
    "## 供給網",
    "## 恩恵を受ける企業",
    "## リスク",
    "## 先行指標",
    "## 出典",
]
OLD_ENGLISH_HEADINGS = [
    "## Thesis",
    "## Demand Drivers",
    "## Supply Chain",
    "## Beneficiaries",
    "## Risks",
    "## Indicators",
    "## Sources",
]


def _load_build_site(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "build_site_for_themes_research_status", ROOT / ".github" / "pages" / "build_site.py"
    )
    assert spec and spec.loader
    build_site = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, build_site)
    spec.loader.exec_module(build_site)
    return build_site


@pytest.fixture()
def build_site(monkeypatch):
    return _load_build_site(monkeypatch)


@pytest.fixture()
def built_themes(build_site, tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(build_site, "SITE", tmp_path)
    build_site.build_themes()
    return tmp_path / "themes"


def test_headings_only_is_not_researched(build_site) -> None:
    text = "# 宇宙\n\n" + "\n".join(JAPANESE_HEADINGS) + "\n"
    assert build_site.theme_is_not_researched(text) is True
    assert build_site.theme_is_not_researched("") is True
    assert build_site.theme_is_not_researched("# 題名\n\n   \n### 小見出し\n") is True


def test_one_body_line_is_researched(build_site) -> None:
    text = "# 宇宙\n\n## 投資仮説\n打ち上げ需要が増える。\n## 出典\n"
    assert build_site.theme_is_not_researched(text) is False
    assert build_site.theme_is_not_researched("# 題名\n> 引用だけ\n") is False


def test_ten_theme_sources_have_japanese_headings_only(tmp_path) -> None:
    for stem, (_page_slug, title) in NOT_RESEARCHED.items():
        lines = (THEMES_DIR / f"{stem}.md").read_text(encoding="utf-8").splitlines()
        assert lines[0] == f"# {title}", stem
        assert lines[1] == "", stem
        assert lines[2:] == JAPANESE_HEADINGS, stem
        for old in OLD_ENGLISH_HEADINGS:
            assert old not in lines, (stem, old)


def test_ai_theme_is_researched_and_has_no_alert(built_themes: Path) -> None:
    page = (built_themes / "ai" / "index.md").read_text(encoding="utf-8")
    assert "\n# AI（人工知能）\n" in page
    assert ALERT not in page
    assert "調査前" not in page


def test_not_researched_theme_pages_show_alert_after_breadcrumb(built_themes: Path) -> None:
    for stem, (page_slug, title) in NOT_RESEARCHED.items():
        page = (built_themes / page_slug / "index.md").read_text(encoding="utf-8")
        breadcrumb = (
            '<p class="breadcrumb"><a href="{{ \'/themes/\' | relative_url }}">投資テーマ</a> / '
            f"{title}</p>"
        )
        assert f"{breadcrumb}\n\n{ALERT}\n\n# {title}\n" in page, stem
        assert page.count(ALERT) == 1, stem
        assert f"permalink: /themes/{page_slug}/\n" in page, stem
        for old in OLD_ENGLISH_HEADINGS:
            assert f"\n{old}\n" not in page, (stem, old)
        for heading in JAPANESE_HEADINGS:
            assert f"\n{heading}\n" in page, (stem, heading)


def test_alert_follows_the_source_not_the_file_name(build_site, tmp_path, monkeypatch) -> None:
    themes = tmp_path / "repo" / "02_Themes"
    themes.mkdir(parents=True)
    (themes / "Space.md").write_text("# 宇宙\n\n## 投資仮説\n打ち上げ需要。\n", encoding="utf-8")
    (themes / "AI.md").write_text("# AI（人工知能）\n\n## はじめに\n", encoding="utf-8")
    monkeypatch.setattr(build_site, "ROOT", tmp_path / "repo")
    monkeypatch.setattr(build_site, "SITE", tmp_path / "site")
    build_site.build_themes()
    space = (tmp_path / "site" / "themes" / "space" / "index.md").read_text(encoding="utf-8")
    ai = (tmp_path / "site" / "themes" / "ai" / "index.md").read_text(encoding="utf-8")
    assert ALERT not in space
    assert ALERT in ai


def _theme_cards(built_themes: Path) -> dict[str, str]:
    index = (built_themes / "index.md").read_text(encoding="utf-8")
    cards = re.findall(r'<a class="content-card" href="[^"]*/themes/([^/]+)/[^"]*">(.*?)</a>', index)
    return dict(cards)


def test_theme_cards_show_research_status_not_file_name(built_themes: Path) -> None:
    cards = _theme_cards(built_themes)
    assert len(cards) == len(NOT_RESEARCHED) + 1
    assert cards["ai"] == "<strong>AI（人工知能）</strong><span>分析あり</span>"
    for _stem, (page_slug, title) in NOT_RESEARCHED.items():
        assert cards[page_slug] == f"<strong>{title}</strong><span>調査前（見出しのみ）</span>", page_slug
    for body in cards.values():
        assert ".md" not in body


def test_card_status_follows_the_source_not_the_file_name(build_site, tmp_path, monkeypatch) -> None:
    themes = tmp_path / "repo" / "02_Themes"
    themes.mkdir(parents=True)
    (themes / "Space.md").write_text("# 宇宙\n\n## 投資仮説\n打ち上げ需要。\n", encoding="utf-8")
    (themes / "AI.md").write_text("# AI（人工知能）\n\n## はじめに\n", encoding="utf-8")
    monkeypatch.setattr(build_site, "ROOT", tmp_path / "repo")
    monkeypatch.setattr(build_site, "SITE", tmp_path / "site")
    build_site.build_themes()
    cards = _theme_cards(tmp_path / "site" / "themes")
    assert cards["space"] == "<strong>宇宙</strong><span>分析あり</span>"
    assert cards["ai"] == "<strong>AI（人工知能）</strong><span>調査前（見出しのみ）</span>"
