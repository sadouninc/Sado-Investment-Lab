from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


BUILDER = _load("build_daihen_cockpit_for_link_test", "build_daihen_cockpit.py")
ENHANCER = _load("enhance_daihen_cockpit_links", "enhance_daihen_cockpit_links.py")


def _drilldown_block(page: str) -> str:
    return page.split(ENHANCER.START, 1)[1].split(ENHANCER.END, 1)[0]


class DaihenCockpitLinkTests(unittest.TestCase):
    def test_adds_only_known_stable_research_route(self):
        model = BUILDER.load_model()
        page = ENHANCER.enhance_page(BUILDER.page_content(model), model)
        self.assertIn("## 🔎 根拠を確かめる", page)
        self.assertIn("/companies/infrastructure/6622-daihen/", page)
        block = _drilldown_block(page)
        self.assertIn("このページの第2節（Bear / Base / Bull とForward PER）にあります", block)
        self.assertIn("このページの第6節にあります", block)

    def test_drilldown_is_japanese_without_internal_terms(self):
        # #1605: the public block must say what is where, without internal words.
        model = BUILDER.load_model()
        page = ENHANCER.enhance_page(BUILDER.page_content(model), model)
        block = _drilldown_block(page)
        for word in ("Canonical", "route", "Valuation", "Decision History", "専用ページはまだありません", "根拠へ降りる"):
            self.assertNotIn(word, block)
        # "ref" as a word (not part of "href").
        self.assertIsNone(re.search(r"(?<![hH])ref", block))

    def test_hypothesis_line_links_to_section_four_anchor(self):
        model = BUILDER.load_model()
        page = ENHANCER.enhance_page(BUILDER.page_content(model), model)
        hypothesis_line = next(line for line in _drilldown_block(page).splitlines() if line.startswith("- 投資仮説: "))
        # #1607 (D-P3-1): the link text matches where it lands (the ledger
        # status table), and the line says where the conditions are.
        self.assertIn('<a href="#hypothesis-status">仮説の状態</a>', hypothesis_line)
        self.assertIn("このページの第4節にあります", hypothesis_line)
        self.assertIn("成立条件・反証条件は節の冒頭", hypothesis_line)
        self.assertNotIn('<a href="#hypothesis-status">第4節</a>', hypothesis_line)
        # The anchor already exists on the page; the enhancer adds no new id.
        self.assertEqual(page.count('id="hypothesis-status"'), 1)
        self.assertNotIn(" id=", _drilldown_block(page))

    def test_thirty_second_check_footer_is_japanese(self):
        model = BUILDER.load_model()
        page = ENHANCER.enhance_page(BUILDER.page_content(model), model)
        footer = page.split("## 30秒チェック", 1)[1]
        self.assertNotIn("Presentation layer only", page)
        self.assertNotIn("Generated from", page)
        self.assertIn("この画面は記録の表示だけで、元のデータは書き換えません。", footer)

    def test_resolvable_dedicated_page_is_linked_next_to_guide(self):
        # If a dedicated page is published later, the existing resolver mechanism
        # still adds the link; the in-page guide stays.
        original = ENHANCER.first_resolved_href
        try:
            ENHANCER.first_resolved_href = lambda refs: "/example/" if refs else None
            line = ENHANCER._guide_with_optional_link("案内", "詳細を開く", ["x"])
            self.assertTrue(line.startswith("案内 / [詳細を開く]("))
            self.assertIn("'/example/' | relative_url", line)
            self.assertEqual(ENHANCER._guide_with_optional_link("案内", "詳細を開く", []), "案内")
        finally:
            ENHANCER.first_resolved_href = original

    def test_adds_accessible_in_context_concept_help(self):
        model = BUILDER.load_model()
        page = ENHANCER.enhance_page(BUILDER.page_content(model), model)
        self.assertTrue(ENHANCER.CONCEPT_GUIDE_SOURCE.is_file())
        self.assertIn("画面の見方", page)
        self.assertIn("この画面の見方・判断コックピットの読み方", page)
        self.assertIn(ENHANCER.CONCEPT_GUIDE_ROUTE, page)

    def test_concept_help_fails_closed_when_guide_is_missing(self):
        original = ENHANCER.CONCEPT_GUIDE_SOURCE
        try:
            ENHANCER.CONCEPT_GUIDE_SOURCE = HERE / "fixtures" / "missing-concept-guide.md"
            self.assertEqual(
                ENHANCER._concept_help_link(),
                '<span class="muted">見方ガイドは現在利用できません</span>',
            )
        finally:
            ENHANCER.CONCEPT_GUIDE_SOURCE = original

    def test_does_not_guess_unpublished_routes(self):
        model = BUILDER.load_model()
        page = ENHANCER.enhance_page(BUILDER.page_content(model), model)
        self.assertNotIn("/forward-per/6622", page)
        self.assertNotIn("/hypothesis/6622", page)
        self.assertNotIn("/decision-history/6622", page)

    def test_enhancement_is_idempotent(self):
        model = BUILDER.load_model()
        original = BUILDER.page_content(model)
        once = ENHANCER.enhance_page(original, model)
        twice = ENHANCER.enhance_page(once, model)
        self.assertEqual(once, twice)
        self.assertEqual(once.count(ENHANCER.START), 1)
        self.assertEqual(once.count(ENHANCER.END), 1)

    def test_historical_snapshot_remains_visible(self):
        model = BUILDER.load_model()
        page = ENHANCER.enhance_page(BUILDER.page_content(model), model)
        self.assertIn(model["decision_history"]["historical_snapshot_ref"], page)


if __name__ == "__main__":
    unittest.main()
