"""#1751: /themes/ と11テーマのページの題名・見出しを日本語にする（#1746 の続き）。"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
THEMES_DIR = ROOT / "02_Themes"

# 旧題名（英語の H1）→ 新題名。slug はファイル名由来なので変わらない。
EXPECTED_TITLES = {
    "AI": "AI（人工知能）",
    "Datacenter": "データセンター",
    "Fusion": "核融合",
    "Mobility": "モビリティ",
    "Nuclear": "原子力",
    "Perovskite": "ペロブスカイト太陽電池",
    "Power_Grid": "送配電網",
    "RareEarth": "レアアース",
    "Robotics": "ロボティクス",
    "Semiconductor": "半導体",
    "Space": "宇宙",
}
EXPECTED_SLUGS = {
    "AI": "ai",
    "Datacenter": "datacenter",
    "Fusion": "fusion",
    "Mobility": "mobility",
    "Nuclear": "nuclear",
    "Perovskite": "perovskite",
    "Power_Grid": "power-grid",
    "RareEarth": "rareearth",
    "Robotics": "robotics",
    "Semiconductor": "semiconductor",
    "Space": "space",
}


@pytest.fixture()
def built_themes(tmp_path, monkeypatch) -> Path:
    spec = importlib.util.spec_from_file_location(
        "build_site_for_themes_japanese_titles", ROOT / ".github" / "pages" / "build_site.py"
    )
    assert spec and spec.loader
    build_site = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, build_site)
    spec.loader.exec_module(build_site)
    monkeypatch.setattr(build_site, "SITE", tmp_path)
    build_site.build_themes()
    return tmp_path / "themes"


def _front_matter_title(text: str) -> str:
    assert text.startswith("---\n"), "front matter not found"
    front = text.split("---\n", 2)[1]
    match = re.search(r"^title: ([^\n]*)$", front, re.MULTILINE)
    assert match, "front matter title not found"
    return match.group(1).strip()


def test_theme_sources_are_exactly_the_eleven_with_japanese_h1() -> None:
    stems = sorted(path.stem for path in THEMES_DIR.glob("*.md"))
    assert stems == sorted(EXPECTED_TITLES)
    for stem, title in EXPECTED_TITLES.items():
        first_line = (THEMES_DIR / f"{stem}.md").read_text(encoding="utf-8").splitlines()[0]
        assert first_line == f"# {title}", stem


def test_themes_index_title_and_heading_are_investment_themes(built_themes: Path) -> None:
    text = (built_themes / "index.md").read_text(encoding="utf-8")
    assert _front_matter_title(text) == "投資テーマ"
    assert "\n# 投資テーマ\n" in text
    assert "Themes" not in text.split("---", 2)[2].split('<div class="content-grid">', 1)[0]
    assert "permalink: /themes/\n" in text


def test_each_theme_page_title_breadcrumb_and_card_follow_japanese_h1(built_themes: Path) -> None:
    index = (built_themes / "index.md").read_text(encoding="utf-8")
    for stem, title in EXPECTED_TITLES.items():
        page_slug = EXPECTED_SLUGS[stem]
        page = (built_themes / page_slug / "index.md").read_text(encoding="utf-8")
        # 題名・説明・URL（slug は変わらない）
        assert _front_matter_title(page) == title, stem
        assert f"description: {title}のテーマ分析\n" in page, stem
        assert f"permalink: /themes/{page_slug}/\n" in page, stem
        # ページ側パンくずの最後の項目
        assert (
            '<p class="breadcrumb"><a href="{{ \'/themes/\' | relative_url }}">投資テーマ</a> / '
            f"{title}</p>"
        ) in page, stem
        # 本文の見出し（H1）
        assert f"\n# {title}\n" in page, stem
        # 英語の旧題名が題名・パンくず・見出しに残らない
        assert f"title: {stem}\n" not in page, stem
        assert f"</a> / {stem}</p>" not in page, stem
        assert f"\n# {stem}\n" not in page, stem
        # カードの見出しとリンク先。下段は調査の状態（#1754）で、ファイル名は出さない
        status = "分析あり" if stem == "AI" else "調査前（見出しのみ）"
        card = (
            f'<a class="content-card" href="{{{{ \'/themes/{page_slug}/\' | relative_url }}}}">'
            f"<strong>{title}</strong><span>{status}</span></a>"
        )
        assert card in index, stem
        assert f"<span>{stem}.md</span>" not in index, stem
        assert f"<strong>{stem}</strong>" not in index, stem


def test_theme_page_slugs_are_unchanged(built_themes: Path) -> None:
    pages = sorted(path.parent.name for path in built_themes.glob("*/index.md"))
    assert pages == sorted(EXPECTED_SLUGS.values())
