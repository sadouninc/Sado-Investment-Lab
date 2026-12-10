"""ページ内リンクの飛び先が固定ヘッダーに隠れないための CSS 規則の契約テスト（#1435 S2）。"""

from pathlib import Path
import re
import unittest


HERE = Path(__file__).resolve().parent


class BookCssAnchorOffsetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = re.sub(r"/\*.*?\*/", "", (HERE / "book.css").read_text(encoding="utf-8"), flags=re.S)

    def _margin(self, selector):
        found = []
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", self.css):
            if selector in [part.strip() for part in selectors.split(",")]:
                found += re.findall(r"scroll-margin-top:\s*([^;]+)", body)
        return found

    def test_daihen_anchors_use_the_same_offset_as_the_watch_cards(self):
        for selector in ("#hypothesis-status", "#market-expectations", ".watch-card", ".watch-person"):
            self.assertEqual(self._margin(selector), ["6rem"], selector)

    def test_the_anchors_exist_only_in_the_daihen_cockpit(self):
        source = (HERE / "build_daihen_cockpit.py").read_text(encoding="utf-8")
        for anchor in ("hypothesis-status", "market-expectations"):
            self.assertIn(f'<div id="{anchor}"></div>', source)
            others = [path.name for path in HERE.iterdir() if path.suffix in {".py", ".md", ".html"}
                      and not path.name.startswith("test_") and f'id="{anchor}"' in path.read_text(encoding="utf-8")]
            self.assertEqual(others, ["build_daihen_cockpit.py"])

    def test_the_offset_of_every_other_page_is_unchanged(self):
        # 別のセレクターに余白を足すのは正しい変更なので、出現数は固定しない（#1435 S3）。
        # 今ある余白の値は、上のテストと次の行で固定する。
        self.assertEqual(re.findall(r"scroll-padding(?:-top)?:\s*([^;}]+)", self.css), ["2rem"])


if __name__ == "__main__":
    unittest.main()
