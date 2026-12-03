"""#1189 I7: 研究ノート（企業分析ページ）に「研究ノートの日付と経過日数」を出す。"""

import inspect
import tempfile
import unittest
from datetime import date
from pathlib import Path

import build_site

GENERATED_ON = date(2026, 12, 3)
MARKER = 'class="codex-data-date"'


def _build(pages: dict[str, str], generated_on: date | None, *, root: Path | None = None) -> dict[str, str]:
    """一時 ROOT の 03_Companies/<カテゴリ>/*.md から企業分析ページを生成し、出力本文を返す。

    ``root`` を渡すと、その 03_Companies をそのまま使う（実際のノートの期待値の確認用）。
    """
    with tempfile.TemporaryDirectory() as temporary:
        if root is None:
            root = Path(temporary) / "root"
            for relative, body in pages.items():
                path = root / "03_Companies" / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body, encoding="utf-8")
        original = (build_site.ROOT, build_site.SITE)
        build_site.ROOT = root
        build_site.SITE = Path(temporary) / "site"
        try:
            if generated_on is None:
                build_site.build_companies()
            else:
                build_site.build_companies(generated_on)
            outputs = {}
            for relative in pages:
                category, name = relative.split("/")
                path = (
                    build_site.SITE
                    / "companies"
                    / build_site.slug(category)
                    / build_site.slug(Path(name).stem)
                    / "index.md"
                )
                outputs[relative] = path.read_text(encoding="utf-8")
            outputs["__index__"] = (build_site.SITE / "companies" / "index.md").read_text(encoding="utf-8")
            return outputs
        finally:
            build_site.ROOT, build_site.SITE = original


class ResearchNoteDateRuleTest(unittest.TestCase):
    def test_front_matter_as_of_wins_over_labeled_body_date(self):
        markdown = "---\ntitle: X\nas_of: 2026-08-13\n---\n\n# X\n\nUpdated: 2026-09-01\n"
        self.assertEqual(build_site.research_note_date(markdown), "2026-08-13")

    def test_quoted_front_matter_as_of(self):
        markdown = '---\ntitle: X\nas_of: "2026-08-13"\n---\n# X\n'
        self.assertEqual(build_site.research_note_date(markdown), "2026-08-13")

    def test_front_matter_without_as_of_falls_back_to_labeled_date(self):
        markdown = "---\ntitle: X\n---\n# X\n\n更新日: 2026-08-12\n"
        self.assertEqual(build_site.research_note_date(markdown), "2026-08-12")

    def test_horizontal_rule_is_not_front_matter(self):
        markdown = "# 日東紡\n\n> Updated: 2026-08-06\n\n---\n\nas_of: 2026-01-01\n\n---\n"
        self.assertEqual(build_site.research_note_date(markdown), "2026-08-06")

    def test_updated_label(self):
        self.assertEqual(build_site.research_note_date("> Updated: 2026-08-08\n"), "2026-08-08")

    def test_koshinbi_label(self):
        self.assertEqual(build_site.research_note_date("更新日: 2026-08-12\n"), "2026-08-12")

    def test_hyokabi_label_with_full_width_colon_and_emphasis(self):
        self.assertEqual(build_site.research_note_date("**評価日：2026-08-02**\n"), "2026-08-02")
        self.assertEqual(build_site.research_note_date("**評価日**：2026-08-02\n"), "2026-08-02")
        self.assertEqual(build_site.research_note_date("評価日: **2026-08-02**\n"), "2026-08-02")

    def test_first_labeled_date_is_used(self):
        markdown = "本文\n\n評価日：2026-08-02\n\nUpdated: 2026-09-09\n"
        self.assertEqual(build_site.research_note_date(markdown), "2026-08-02")

    def test_unlabeled_dates_are_not_used(self):
        markdown = (
            "# Sony\n\n- FY2026 Q1 決算データ（2026-07-31公式IR時点）\n"
            "- issued shares at 2026-06-30: 1\n- Date: 2026-08-01\n"
        )
        self.assertIsNone(build_site.research_note_date(markdown))

    def test_label_without_colon_is_not_used(self):
        self.assertIsNone(build_site.research_note_date("Updated 2026-08-08\n"))

    def test_impossible_calendar_date_renders_unknown(self):
        markdown = "Updated: 2026-02-30\n"
        output = _build({"Semiconductor/X.md": "# X\n\n" + markdown}, GENERATED_ON)["Semiconductor/X.md"]
        self.assertIn("不明（新しいとは限りません）", output)
        self.assertNotIn('<time datetime="2026-02-30"', output)


class RealResearchNotesTest(unittest.TestCase):
    EXPECTED = {
        "Semiconductor/3110_Nittobo.md": ("2026-08-06", "119日前"),
        "Infrastructure/6622_Daihen.md": ("2026-08-08", "117日前"),
        "Infrastructure/AI_DC_Strong_Watch.md": ("2026-08-12", "113日前"),
        "Mobility/6232_ACSL_vs_278A_Terra_Drone.md": ("2026-08-13", "112日前"),
        "Semiconductor/4063_ShinEtsu.md": ("2026-08-02", "123日前"),
    }

    def test_expected_dates_of_current_notes(self):
        root = build_site.ROOT
        for relative, (iso, _age) in self.EXPECTED.items():
            markdown = (root / "03_Companies" / relative).read_text(encoding="utf-8")
            self.assertEqual(build_site.research_note_date(markdown), iso, relative)
        sony = (root / "03_Companies" / "AI" / "6758_Sony.md").read_text(encoding="utf-8")
        self.assertIsNone(build_site.research_note_date(sony))

    def test_rendered_pages_show_date_and_age(self):
        pages = list(self.EXPECTED) + ["AI/6758_Sony.md"]
        outputs = _build(dict.fromkeys(pages, ""), GENERATED_ON, root=build_site.ROOT)
        for relative, (iso, age) in self.EXPECTED.items():
            output = outputs[relative]
            self.assertIn(f'<time datetime="{iso}">{iso}</time>', output, relative)
            self.assertIn(f'<span class="codex-data-date__age">{age}</span>', output, relative)
            self.assertIn("研究ノートの日付: ", output, relative)
            self.assertIn("生成日 2026-12-03 時点", output, relative)
        sony = outputs["AI/6758_Sony.md"]
        self.assertIn("研究ノートの日付: </span>不明（新しいとは限りません）", sony)
        self.assertIn('data-state="unknown">日付不明</span>', sony)


class PlacementTest(unittest.TestCase):
    BODY = "# 日東紡\n\n> Updated: 2026-08-06\n\n本文\n"

    def test_component_is_right_after_breadcrumb_once(self):
        output = _build({"Semiconductor/3110_Nittobo.md": self.BODY}, GENERATED_ON)["Semiconductor/3110_Nittobo.md"]
        self.assertEqual(output.count(MARKER), 1)
        breadcrumb_end = output.index(" / Semiconductor / 日東紡</p>\n\n") + len(" / Semiconductor / 日東紡</p>\n\n")
        self.assertTrue(output[breadcrumb_end:].startswith('<p class="codex-data-date">'))
        component_end = output.index("</p>", breadcrumb_end) + len("</p>")
        self.assertEqual(output[component_end:], "\n\n" + self.BODY)
        self.assertNotIn("codex-status-chip", output[breadcrumb_end:component_end])

    def test_without_generated_on_output_is_unchanged(self):
        pages = {"Semiconductor/3110_Nittobo.md": self.BODY, "AI/6758_Sony.md": "# Sony\n"}
        without = _build(pages, None)
        with_date = _build(pages, GENERATED_ON)
        for relative, body in pages.items():
            self.assertNotIn(MARKER, without[relative])
            self.assertTrue(without[relative].endswith("</p>\n\n" + body))
            # 部品（とその後の空行）を取り除けば、引数なしの出力と一致する。
            start = with_date[relative].index('<p class="codex-data-date">')
            end = with_date[relative].index("</p>", start) + len("</p>\n\n")
            self.assertEqual(with_date[relative][:start] + with_date[relative][end:], without[relative])

    def test_index_page_has_no_component(self):
        outputs = _build({"Semiconductor/3110_Nittobo.md": self.BODY}, GENERATED_ON)
        self.assertNotIn(MARKER, outputs["__index__"])

    def test_source_notes_are_not_modified(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "root"
            source = root / "03_Companies" / "Semiconductor" / "3110_Nittobo.md"
            source.parent.mkdir(parents=True)
            source.write_text(self.BODY, encoding="utf-8")
            original = (build_site.ROOT, build_site.SITE)
            build_site.ROOT, build_site.SITE = root, Path(temporary) / "site"
            try:
                build_site.build_companies(GENERATED_ON)
            finally:
                build_site.ROOT, build_site.SITE = original
            self.assertEqual(source.read_text(encoding="utf-8"), self.BODY)


class MainCallTest(unittest.TestCase):
    def test_main_passes_the_single_generated_on(self):
        source = inspect.getsource(build_site.main)
        self.assertIn("build_companies(generated_on)", source)
        self.assertNotIn("build_companies()", source)
        self.assertEqual(source.count("generated_on = "), 1)


if __name__ == "__main__":
    unittest.main()
