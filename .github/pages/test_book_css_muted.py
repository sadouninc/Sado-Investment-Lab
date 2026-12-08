"""補足の表示（class="muted"）の CSS 規則の契約テスト（#1377、#320）。"""

from pathlib import Path
import re
import unittest


CSS = Path(__file__).resolve().with_name("book.css")


class BookCssMutedRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = CSS.read_text(encoding="utf-8")
        # コメントの中の ".muted" を規則として数えない。
        cls.css = re.sub(r"/\*.*?\*/", "", text, flags=re.S)

    def _muted_rules(self):
        # セレクタがちょうど ".muted" の規則（他のセレクタとの組み合わせ・子孫セレクタは含めない）。
        # 規則の先頭（ファイル先頭か直前の "}" の後）から ".muted {" までの間に別のセレクタが無いものだけ。
        return re.findall(r"(?:^|\})\s*\.muted\s*\{([^}]*)\}", self.css)

    def test_muted_rule_pattern_ignores_descendant_selectors(self):
        # ❤️レイ P3-1（PR #1378）: ".panel .muted {" のような子孫セレクタを単独規則として数えない。
        sample = ".a { color: red; }\n.panel .muted { color: red; }\n.muted { color: blue; }"
        original, self.css = self.css, sample
        try:
            self.assertEqual(self._muted_rules(), [" color: blue; "])
        finally:
            self.css = original

    def test_exactly_one_muted_rule(self):
        self.assertEqual(len(self._muted_rules()), 1)

    def test_muted_rule_uses_existing_token_only(self):
        body = self._muted_rules()[0].strip().rstrip(";").strip()
        self.assertEqual(body, "color: var(--muted)")

    def test_muted_rule_does_not_change_font_size(self):
        self.assertNotIn("font-size", self._muted_rules()[0])

    def test_muted_token_is_defined_for_light_and_dark(self):
        self.assertIn("--muted: #6f695e;", self.css)
        self.assertIn("--muted: #aaa398;", self.css)
        self.assertEqual(len(re.findall(r"--muted\s*:", self.css)), 2)


if __name__ == "__main__":
    unittest.main()
