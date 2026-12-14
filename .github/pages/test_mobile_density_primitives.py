from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
CSS = ROOT / ".github" / "pages" / "book.css"


class MobileDensityPrimitivesContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = CSS.read_text(encoding="utf-8")
        marker = "@media (max-width: 640px) {"
        start = cls.css.index(marker)
        # The first mobile block is the shared cross-page contract. Stop before
        # page-specific feature rules begin so the test cannot pass accidentally.
        end = cls.css.index("\n.phase-controls", start)
        cls.mobile = cls.css[start:end]

    def test_mobile_hero_is_content_height_not_viewport_height(self):
        self.assertIn(".book-hero { min-height: 0;", self.mobile)
        self.assertNotIn("min-height: 72vh", self.mobile)
        self.assertIn("padding: 2rem 0 2.25rem", self.mobile)

    def test_shared_heading_scale_and_vertical_rhythm_are_compact(self):
        self.assertIn("font-size: clamp(1.9rem, 8.8vw, 2.2rem)", self.mobile)
        self.assertIn("h2 { margin-top: 2.1em", self.mobile)
        self.assertIn("h3 { margin-top: 1.8em", self.mobile)
        self.assertIn(".breadcrumb { margin: 1rem 0 1.5rem;", self.mobile)
        self.assertIn(".section-index { padding: 2.5rem 0 1.5rem;", self.mobile)

    def test_shared_cards_are_dense_without_page_specific_css(self):
        self.assertIn(".card-grid, .content-grid", self.mobile)
        self.assertIn("gap: .75rem; margin: 1.25rem 0 2rem", self.mobile)
        self.assertIn(".nav-card, .content-card { min-height: 0; gap: .45rem; padding: 1rem;", self.mobile)
        for page_selector in ("companies", "trade-journal", "home-page"):
            self.assertNotIn(page_selector, self.mobile.lower())

    def test_mobile_shell_and_overflow_guards_cover_390_and_small_widths(self):
        self.assertIn("width: min(100% - 24px, 840px)", self.mobile)
        self.assertIn("table { display: block; max-width: 100%; overflow-x: auto; }", self.mobile)
        self.assertIn("pre { max-width: 100%; padding: .9rem; }", self.mobile)
        self.assertIn("@media (max-width: 360px)", self.css)
        self.assertIn("width: min(100% - 20px, 840px)", self.css)

    def test_inline_code_wraps_without_hiding_document_overflow(self):
        self.assertIn("main.book-shell code {", self.css)
        self.assertIn("overflow-wrap: anywhere", self.css)
        self.assertIn("word-break: break-word", self.css)
        self.assertIn("main.book-shell pre code {", self.css)
        self.assertNotIn("overflow-x: hidden", self.css)

    def test_long_list_identifiers_wrap_without_hiding_content(self):
        self.assertIn("main.book-shell li {", self.css)
        self.assertIn("overflow-wrap: anywhere", self.css)
        self.assertNotIn("text-overflow: clip", self.css)

    def test_narrow_fixed_controls_stay_within_visual_viewport(self):
        start_anchor = "@media (max-width: 360px) {"
        end_anchor = "@media print"
        self.assertIn(start_anchor, self.css)
        self.assertIn(end_anchor, self.css)
        narrow_start = self.css.index(start_anchor) + len(start_anchor)
        narrow_end = self.css.index(end_anchor, narrow_start)
        narrow = self.css[narrow_start:narrow_end]
        self.assertIn("width: 100vw", narrow)
        self.assertIn("max-width: 100%", narrow)
        self.assertIn("right: 10px", narrow)
        self.assertIn("max-width: calc(100vw - 20px)", narrow)

    def test_theme_toggle_has_mobile_clearance(self):
        # #1536: 108px では本文の右端に重なっていたため、ヘッダーのブランド行の右端へ移した。
        # #1544: 641〜760px でも同じ位置にするため、規則を 640px ブロックの直前の 760px ブロックへ移した。
        marker = "@media (max-width: 760px) {"
        start = self.css.index(marker)
        tablet = self.css[start:self.css.index("@media (max-width: 640px) {")]
        self.assertIn(".theme-toggle { top: 0; right: 10px; z-index: 16; }", tablet)
        self.assertNotIn("top: 108px", self.mobile)
        self.assertNotIn(".theme-toggle", self.mobile)
        self.assertIn(".site-header", self.mobile)
        self.assertIn("gap: .4rem", self.mobile)


if __name__ == "__main__":
    unittest.main()
