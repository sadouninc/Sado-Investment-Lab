from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("company_cards.py")
SPEC = importlib.util.spec_from_file_location("company_cards", MODULE_PATH)
assert SPEC and SPEC.loader
company_cards = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = company_cards
SPEC.loader.exec_module(company_cards)


class CompanyCardContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.content = (
            "# ダイヘン（6622）\n\n"
            "> **Sado投資レポート**\n>\n"
            "> Updated: 2026-08-08\n\n"
            "## AIサマリー\n\n既存研究。\n\n"
            "## 1. Research Provenance\n\nSource。\n\n"
            "## 5. Research Status / Missing Data\n\n未補完。\n"
        )
        self.summary = company_cards.summarize_company(
            "ダイヘン（6622）",
            "Infrastructure",
            Path("6622_Daihen.md"),
            self.content,
        )

    def test_summary_uses_only_source_metadata(self) -> None:
        self.assertEqual(self.summary.freshness, "2026-08-08")
        self.assertEqual(len(self.summary.sections), 3)
        self.assertIn("Research Status / Missing Data", self.summary.sections[-1])

    def test_plain_updated_metadata_remains_supported(self) -> None:
        summary = company_cards.summarize_company(
            "Example",
            "Test",
            Path("example.md"),
            "# Example\n\nUpdated: 2026-08-09\n\n## Thesis\n\nText\n",
        )
        self.assertEqual(summary.freshness, "2026-08-09")

    def test_summary_surface_uses_canonical_design_system_primitives(self) -> None:
        rendered = company_cards.render_company_page_summary(self.summary)
        for primitive in (
            "codex-page-shell",
            "codex-page-header",
            "codex-status-chip",
            "codex-summary-grid",
            "codex-summary-card",
            "codex-action-row",
        ):
            self.assertIn(primitive, rendered)
        self.assertIn("Freshness: 2026-08-08", rendered)
        self.assertIn("推測しない", rendered)
        self.assertIn("未接続値はUNAVAILABLE", rendered)
        self.assertNotIn("96 / 100", rendered)

    def test_long_research_is_progressively_disclosed_without_duplicate_h1(self) -> None:
        rendered = company_cards.render_company_detail(self.content)
        self.assertIn('<details class="codex-disclosure"', rendered)
        self.assertIn("<summary>企業研究の詳細</summary>", rendered)
        self.assertNotIn("Company Research 詳細", rendered)
        self.assertIn("## AIサマリー", rendered)
        self.assertNotIn("# ダイヘン（6622）", rendered)

    def test_missing_freshness_is_explicit_and_unavailable(self) -> None:
        summary = company_cards.summarize_company(
            "Example",
            "Test",
            Path("example.md"),
            "# Example\n\n## Thesis\n\nText\n",
        )
        rendered = company_cards.render_company_page_summary(summary)
        self.assertIn("更新日未記録", rendered)
        self.assertIn('data-state="unavailable"', rendered)

    def test_index_card_is_compact_and_category_aware(self) -> None:
        rendered = company_cards.render_company_index_card(
            "ダイヘン（6622）",
            "Infrastructure",
            "/companies/infrastructure/6622-daihen/",
            "6622_Daihen.md",
        )
        self.assertIn("codex-summary-card", rendered)
        # #1362: the category heading sits right above the cards, so no duplicate tag.
        self.assertNotIn("Infrastructure", rendered)
        self.assertNotIn("インフラ", rendered)
        self.assertNotIn("codex-card-question", rendered)
        self.assertIn("<span>元ノート: 6622_Daihen.md</span>", rendered)

    def test_shared_labels_are_japanese_without_changing_states_or_links(self) -> None:
        # #1354 (#1336 S1c): shared generated labels read in Japanese.
        rendered = company_cards.render_company_page_summary(self.summary)
        self.assertIn("<h2>3節</h2>", rendered)
        self.assertNotIn("sections</h2>", rendered)
        self.assertIn("正本の指標", rendered)
        self.assertNotIn("Canonical metrics", rendered)
        self.assertIn(">企業研究の一覧へ</a>", rendered)
        self.assertNotIn("Companies一覧へ", rendered)
        # State values, category value, link targets and anchors are unchanged.
        self.assertIn("未接続値はUNAVAILABLE", rendered)
        self.assertIn('data-state="unavailable"', rendered)
        self.assertIn(">インフラ</span>", rendered)  # #1362: display name; summary.category value unchanged
        self.assertEqual(self.summary.category, "Infrastructure")
        self.assertIn('href="#company-detail"', rendered)
        self.assertIn("href=\"{{ '/companies/' | relative_url }}\"", rendered)

    def test_detail_button_matches_disclosure_heading_and_opens_it(self) -> None:
        # #1358 (#1336 S1e): button wording matches the disclosure summary and
        # clicking it opens #company-detail before jumping; href stays for no-JS.
        rendered = company_cards.render_company_page_summary(self.summary)
        self.assertIn(">企業研究の詳細を見る</a>", rendered)
        self.assertNotIn("詳細研究を見る", rendered)
        self.assertIn('href="#company-detail"', rendered)
        self.assertIn(
            "onclick=\"var d=document.getElementById('company-detail');if(d){d.open=true;}\"",
            rendered,
        )
        detail = company_cards.render_company_detail(self.content)
        self.assertIn('<details class="codex-disclosure" id="company-detail">', detail)
        self.assertIn("<summary>企業研究の詳細</summary>", detail)

    def test_category_display_names_follow_mina_table(self) -> None:
        # #1362 (#1336 S1f): Japanese-only display names; unknown keys stay as-is.
        for key, expected in (
            ("AI", "AI"),
            ("Infrastructure", "インフラ"),
            ("Mobility", "モビリティ"),
            ("Semiconductor", "半導体"),
            ("Space", "Space"),
            ("Energy", "Energy"),
        ):
            self.assertEqual(company_cards.category_display_name(key), expected, key)

    def test_company_page_category_chip_uses_display_name(self) -> None:
        rendered = company_cards.render_company_page_summary(self.summary)
        self.assertIn('<span class="codex-status-chip" data-state="normal">インフラ</span>', rendered)
        self.assertNotIn(">Infrastructure<", rendered)

    def test_strong_watch_empty_comparison_card_is_japanese_and_unknown(self) -> None:
        content = "# データセンター電源・通信インフラ関連3社 比較レビュー\n\nUpdated: 2026-08-12\n"
        summary = company_cards.summarize_company(
            "データセンター電源・通信インフラ関連3社 比較レビュー",
            "Infrastructure",
            Path("AI_DC_Strong_Watch.md"),
            content,
        )
        rendered = company_cards.render_company_page_summary(summary)
        self.assertIn(">3社比較</span>", rendered)
        self.assertNotIn(">Comparison</span>", rendered)
        self.assertIn("<h2>UNKNOWN</h2>", rendered)
        self.assertIn("STRONG WATCH / ENTRY REVIEW", rendered)
        self.assertIn(">企業研究の一覧へ</a>", rendered)


if __name__ == "__main__":
    unittest.main()
