"""#1189 I7: 企業分析ページ（Company Cards）の見出しのメタ行に「研究ノートの日付と経過日数」を出す。

公開ビルドでは ``build_architecture.publish_company_cards()`` が企業分析ページを作るため、規則と表示は
``company_cards.py``、生成日の決定は ``build_architecture.main()`` にある（scope amendment 7372928468）。
"""

import inspect
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path

import build_architecture
import company_cards

GENERATED_ON = date(2026, 12, 3)
MARKER = '<p class="codex-data-date">'
META_OPEN = '<div class="codex-page-header__meta">'


def _publish(
    generated_on: date | None,
    *,
    notes: dict[str, str] | None = None,
) -> dict[str, str]:
    """``publish_company_cards`` を一時の出力先で実行し、``{相対パス: 本文}`` を返す。

    ``notes`` を渡すと一時の 03_Companies を使う（無ければ repo の実際のノート）。
    """
    with tempfile.TemporaryDirectory() as temporary:
        original = (build_architecture.COMPANY_SOURCE, build_architecture.COMPANY_SITE)
        if notes is not None:
            source = Path(temporary) / "03_Companies"
            for relative, body in notes.items():
                path = source / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body, encoding="utf-8")
            build_architecture.COMPANY_SOURCE = source
        build_architecture.COMPANY_SITE = Path(temporary) / "companies"
        try:
            if generated_on is None:
                build_architecture.publish_company_cards()
            else:
                build_architecture.publish_company_cards(generated_on)
            site = build_architecture.COMPANY_SITE
            return {
                path.relative_to(site).as_posix(): path.read_text(encoding="utf-8")
                for path in sorted(site.rglob("index.md"))
            }
        finally:
            build_architecture.COMPANY_SOURCE, build_architecture.COMPANY_SITE = original


def _header_meta(page: str) -> str:
    start = page.index(META_OPEN) + len(META_OPEN)
    return page[start:page.index("</header>", start)]


class ResearchNoteDateRuleTest(unittest.TestCase):
    rule = staticmethod(company_cards.research_note_date)

    def test_front_matter_as_of_wins_over_labeled_body_date(self):
        markdown = "---\ntitle: X\nas_of: 2026-08-13\n---\n\n# X\n\nUpdated: 2026-09-01\n"
        self.assertEqual(self.rule(markdown), "2026-08-13")

    def test_quoted_front_matter_as_of(self):
        self.assertEqual(self.rule('---\ntitle: X\nas_of: "2026-08-13"\n---\n# X\n'), "2026-08-13")

    def test_front_matter_without_as_of_falls_back_to_labeled_date(self):
        self.assertEqual(self.rule("---\ntitle: X\n---\n# X\n\n更新日: 2026-08-12\n"), "2026-08-12")

    def test_horizontal_rule_is_not_front_matter(self):
        markdown = "# 日東紡\n\n> Updated: 2026-08-06\n\n---\n\nas_of: 2026-01-01\n\n---\n"
        self.assertEqual(self.rule(markdown), "2026-08-06")

    def test_updated_and_koshinbi_labels(self):
        self.assertEqual(self.rule("> Updated: 2026-08-08\n"), "2026-08-08")
        self.assertEqual(self.rule("更新日: 2026-08-12\n"), "2026-08-12")

    def test_hyokabi_label_with_full_width_colon_and_emphasis(self):
        self.assertEqual(self.rule("**評価日：2026-08-02**\n"), "2026-08-02")
        self.assertEqual(self.rule("**評価日**：2026-08-02\n"), "2026-08-02")
        self.assertEqual(self.rule("評価日: **2026-08-02**\n"), "2026-08-02")

    def test_first_labeled_date_is_used(self):
        self.assertEqual(self.rule("本文\n\n評価日：2026-08-02\n\nUpdated: 2026-09-09\n"), "2026-08-02")

    def test_unlabeled_dates_are_not_used(self):
        markdown = (
            "# Sony\n\n- FY2026 Q1 決算データ（2026-07-31公式IR時点）\n"
            "- issued shares at 2026-06-30: 1\n- Date: 2026-08-01\n"
        )
        self.assertIsNone(self.rule(markdown))

    def test_label_without_colon_is_not_used(self):
        self.assertIsNone(self.rule("Updated 2026-08-08\n"))

    def test_summarize_company_uses_the_same_rule(self):
        for markdown, expected in (
            ("---\nas_of: 2026-08-13\n---\n# X\n", "2026-08-13"),
            ("# X\n\n**評価日：2026-08-02**\n", "2026-08-02"),
            ("# X\n\n> Updated: 2026-08-08\n", "2026-08-08"),
            ("# X\n\n本文 2026-07-31\n", None),
        ):
            summary = company_cards.summarize_company("X", "Test", Path("x.md"), markdown)
            self.assertEqual(summary.freshness, expected, markdown)

    def test_impossible_calendar_date_renders_unknown(self):
        summary = company_cards.summarize_company("X", "Test", Path("x.md"), "# X\n\nUpdated: 2026-02-30\n")
        rendered = company_cards.render_company_page_summary(summary, GENERATED_ON)
        self.assertIn("不明（新しいとは限りません）", rendered)
        self.assertNotIn('<time datetime="2026-02-30"', rendered)


class RealResearchNotesTest(unittest.TestCase):
    EXPECTED = {
        "semiconductor/3110-nittobo/index.md": ("2026-08-06", "119日前"),
        "infrastructure/6622-daihen/index.md": ("2026-08-08", "117日前"),
        "infrastructure/ai-dc-strong-watch/index.md": ("2026-08-12", "113日前"),
        "mobility/6232-acsl-vs-278a-terra-drone/index.md": ("2026-08-13", "112日前"),
        "semiconductor/4063-shinetsu/index.md": ("2026-08-02", "123日前"),
    }
    SONY = "ai/6758-sony/index.md"

    @classmethod
    def setUpClass(cls):
        cls.pages = _publish(GENERATED_ON)

    def test_every_note_page_has_the_component_once_in_the_header_meta(self):
        note_pages = [name for name in self.pages if name != "index.md"]
        self.assertEqual(sorted(note_pages), sorted([*self.EXPECTED, self.SONY]))
        for name in note_pages:
            page = self.pages[name]
            self.assertEqual(page.count(MARKER), 1, name)
            self.assertTrue(_header_meta(page).startswith(MARKER), name)
            self.assertNotIn("Freshness:", page, name)
            self.assertIn("研究ノートの日付: ", page, name)
            self.assertIn("生成日 2026-12-03 時点", page, name)

    def test_expected_dates_and_ages(self):
        for name, (iso, age) in self.EXPECTED.items():
            meta = _header_meta(self.pages[name])
            self.assertIn(f'<time datetime="{iso}">{iso}</time>', meta, name)
            self.assertIn(f'<span class="codex-data-date__age">{age}</span>', meta, name)

    def test_sony_is_unknown(self):
        meta = _header_meta(self.pages[self.SONY])
        self.assertIn("研究ノートの日付: </span>不明（新しいとは限りません）", meta)
        self.assertIn('data-state="unknown">日付不明</span>', meta)
        self.assertNotIn("<time", meta)

    def test_source_and_other_meta_chips_are_kept(self):
        self.assertIn("<span>元ノート: 6758_Sony.md</span>", self.pages[self.SONY])
        strong_watch = _header_meta(self.pages["infrastructure/ai-dc-strong-watch/index.md"])
        self.assertIn("Valuation: 3社とも未接続 / UNKNOWN", strong_watch)
        self.assertIn("<span>元ノート: AI_DC_Strong_Watch.md</span>", strong_watch)

    def test_meta_row_has_no_english_source_label(self):
        for name, page in self.pages.items():
            if name == "index.md":
                continue
            self.assertNotIn("Source:", _header_meta(page), name)

    def test_index_page_has_no_component(self):
        self.assertNotIn(MARKER, self.pages["index.md"])


class WithoutGeneratedOnTest(unittest.TestCase):
    NOTES = {
        "Semiconductor/3110_Nittobo.md": "# 日東紡\n\n> Updated: 2026-08-06\n\n## AIサマリー\n\n本文\n",
        "AI/6758_Sony.md": "# Sony\n\n## Review State\n\n本文 2026-07-31\n",
        "Infrastructure/AI_DC_Strong_Watch.md": (
            "# AI/DC Strong Watch 3\n\n更新日: 2026-08-12\n\n状態: `STRONG_WATCH / ENTRY_REVIEW`\n"
        ),
    }

    def test_without_generated_on_the_freshness_chip_is_kept(self):
        pages = _publish(None, notes=self.NOTES)
        for name, page in pages.items():
            self.assertNotIn(MARKER, page, name)
        self.assertIn(
            '<span class="codex-status-chip" data-state="normal">Freshness: 2026-08-06</span>',
            pages["semiconductor/3110-nittobo/index.md"],
        )
        self.assertIn(
            '<span class="codex-status-chip" data-state="unavailable">Freshness: 更新日未記録</span>',
            pages["ai/6758-sony/index.md"],
        )

    def test_component_replaces_only_the_freshness_chip(self):
        without = _publish(None, notes=self.NOTES)
        with_date = _publish(GENERATED_ON, notes=self.NOTES)
        self.assertEqual(sorted(without), sorted(with_date))
        chip = re.compile(r'<span class="codex-status-chip" data-state="[a-z]+">Freshness: [^<]*</span>')
        component = re.compile(r'<p class="codex-data-date">.*?</p>')
        for name in without:
            self.assertEqual(
                component.sub("", with_date[name]), chip.sub("", without[name]), name
            )

    def test_source_notes_are_not_modified(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "03_Companies"
            note = source / "Semiconductor" / "3110_Nittobo.md"
            note.parent.mkdir(parents=True)
            body = self.NOTES["Semiconductor/3110_Nittobo.md"]
            note.write_text(body, encoding="utf-8")
            original = (build_architecture.COMPANY_SOURCE, build_architecture.COMPANY_SITE)
            build_architecture.COMPANY_SOURCE = source
            build_architecture.COMPANY_SITE = Path(temporary) / "companies"
            try:
                build_architecture.publish_company_cards(GENERATED_ON)
            finally:
                build_architecture.COMPANY_SOURCE, build_architecture.COMPANY_SITE = original
            self.assertEqual(note.read_text(encoding="utf-8"), body)


class MainCallTest(unittest.TestCase):
    def test_main_decides_generated_on_once_and_passes_it(self):
        source = inspect.getsource(build_architecture.main)
        self.assertIn("publish_company_cards(generated_on)", source)
        self.assertNotIn("publish_company_cards()", source)
        self.assertEqual(source.count("generated_on = "), 1)

    def test_render_side_does_not_take_today(self):
        source = inspect.getsource(company_cards)
        self.assertNotIn("date.today", source)
        self.assertNotIn("datetime.now", source)


class MetaRowSpacingCssTest(unittest.TestCase):
    """#1189 I8: メタ行の中だけ .codex-data-date の外側の余白を0にする（静的確認）。"""

    CSS = (Path(__file__).resolve().parent / "design-system.css").read_text(encoding="utf-8")

    @staticmethod
    def _rules(css: str) -> list[tuple[str, str]]:
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        return [(sel.strip(), body.strip()) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]

    def test_margin_reset_is_scoped_to_header_meta(self):
        rules = self._rules(self.CSS)
        scoped = [body for sel, body in rules if sel == ".codex-page-header__meta > .codex-data-date"]
        self.assertEqual(scoped, ["margin: 0;"])

    def test_standalone_component_margin_is_unchanged(self):
        rules = self._rules(self.CSS)
        standalone = [body for sel, body in rules if sel == ".codex-data-date"]
        self.assertEqual(len(standalone), 1)
        self.assertIn("margin: .25rem 0 .75rem;", standalone[0])
        for sel, body in rules:
            if "margin" in body and ".codex-data-date" in sel and sel != ".codex-data-date":
                self.assertEqual(sel, ".codex-page-header__meta > .codex-data-date", sel)


class CategoryDisplayNameIndexTest(unittest.TestCase):
    """#1362 (#1336 S1f): 一覧の分類見出しと企業ページの分類チップは日本語の表示名、URLは不変。"""

    NOTES = {
        "AI/6758_Sony.md": "# Sony\n\n## Review State\n\n本文\n",
        "Infrastructure/6622_Daihen.md": "# ダイヘン（6622）\n\n> Updated: 2026-08-08\n\n## AIサマリー\n\n本文\n",
        "Mobility/7203_Toyota.md": "# トヨタ\n\n## AIサマリー\n\n本文\n",
        "Semiconductor/3110_Nittobo.md": "# 日東紡\n\n## AIサマリー\n\n本文\n",
        "Space/9999_Example.md": "# Example\n\n## AIサマリー\n\n本文\n",
    }

    @classmethod
    def setUpClass(cls):
        cls.pages = _publish(GENERATED_ON, notes=cls.NOTES)

    def test_index_headings_use_display_names(self):
        index = self.pages["index.md"]
        for heading in ("AI", "インフラ", "モビリティ", "半導体", "Space"):
            self.assertIn(f"<h2>{heading}</h2>", index, heading)
        for english in ("Infrastructure", "Mobility", "Semiconductor"):
            self.assertNotIn(f"<h2>{english}</h2>", index, english)
            self.assertNotIn(f">{english}</span>", index, english)

    def test_index_cards_have_no_category_tag_and_show_source_note(self):
        index = self.pages["index.md"]
        self.assertNotIn("codex-card-question", index)
        self.assertIn("<span>元ノート: 6622_Daihen.md</span>", index)

    def test_urls_and_paths_are_unchanged(self):
        self.assertIn("infrastructure/6622-daihen/index.md", self.pages)
        self.assertIn("'/companies/infrastructure/6622-daihen/'", self.pages["index.md"])
        self.assertIn("space/9999-example/index.md", self.pages)

    def test_company_page_chip_uses_display_name(self):
        daihen = self.pages["infrastructure/6622-daihen/index.md"]
        self.assertIn('<span class="codex-status-chip" data-state="normal">インフラ</span>', daihen)
        space = self.pages["space/9999-example/index.md"]
        self.assertIn('<span class="codex-status-chip" data-state="normal">Space</span>', space)


if __name__ == "__main__":
    unittest.main()
