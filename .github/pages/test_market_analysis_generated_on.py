"""#1189 I6: Market Analysis の本文の生成日プレースホルダを Pages の生成日に置き換える。"""

import inspect
import tempfile
import unittest
from datetime import date
from pathlib import Path

import build_site

GENERATED_ON = date(2026, 12, 3)
PLACEHOLDER = "__PAGES_GENERATED_ON__"


def _build(pages: dict[str, str], generated_on: date | None) -> dict[str, str]:
    """一時 ROOT の 04_Market/Analysis/2026/*.md から Market Analysis を生成し、出力本文を返す。"""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "root"
        source_dir = root / "04_Market" / "Analysis" / "2026"
        source_dir.mkdir(parents=True)
        for name, body in pages.items():
            (source_dir / name).write_text(body, encoding="utf-8")
        original = (build_site.ROOT, build_site.SITE)
        build_site.ROOT = root
        build_site.SITE = Path(temporary) / "site"
        try:
            if generated_on is None:
                build_site.build_market_analysis()
            else:
                build_site.build_market_analysis(generated_on)
            outputs = {}
            for name in pages:
                stem = build_site.slug(Path(name).stem)
                path = build_site.SITE / "market-analysis" / "2026" / stem / "index.md"
                outputs[name] = path.read_text(encoding="utf-8")
            return outputs
        finally:
            build_site.ROOT, build_site.SITE = original


class MarketAnalysisGeneratedOnTest(unittest.TestCase):
    def test_constant_matches_page_placeholder(self):
        self.assertEqual(build_site.MARKET_GENERATED_ON_PLACEHOLDER, PLACEHOLDER)
        page = build_site.ROOT / "04_Market" / "Analysis" / "2026" / "Money_Flow_Detector.md"
        self.assertIn(f"'{PLACEHOLDER}'", page.read_text(encoding="utf-8"))

    def test_placeholder_is_replaced_with_generated_on(self):
        body = f"# Money Flow\n\n<script>const PAGES_GENERATED_ON = '{PLACEHOLDER}';</script>\n"
        output = _build({"Money_Flow_Detector.md": body}, GENERATED_ON)["Money_Flow_Detector.md"]
        self.assertIn("const PAGES_GENERATED_ON = '2026-12-03';", output)
        self.assertNotIn(PLACEHOLDER, output)

    def test_page_without_placeholder_is_unchanged(self):
        body = "# 2026年8月5日 市場動向分析\n\n本文 2026-08-05 と {{ site.baseurl }}。\n"
        with_date = _build({"2026-08-05.md": body}, GENERATED_ON)["2026-08-05.md"]
        without_date = _build({"2026-08-05.md": body}, None)["2026-08-05.md"]
        self.assertEqual(with_date, without_date)
        self.assertTrue(with_date.endswith(body))

    def test_without_generated_on_the_placeholder_is_left_for_fail_closed_unknown(self):
        body = f"<script>const PAGES_GENERATED_ON = '{PLACEHOLDER}';</script>\n"
        output = _build({"Money_Flow_Detector.md": body}, None)["Money_Flow_Detector.md"]
        self.assertIn(PLACEHOLDER, output)

    def test_main_passes_the_single_generated_on(self):
        source = inspect.getsource(build_site.main)
        self.assertIn("build_market_analysis(generated_on)", source)
        self.assertEqual(source.count("generated_on = "), 1)


if __name__ == "__main__":
    unittest.main()
