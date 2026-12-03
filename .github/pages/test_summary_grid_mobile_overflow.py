"""#1289: 320px で共通グリッドがページを横にはみ出させないことの静的確認。

design-system.css の 640px 以下の指定を読み、
- 3つの共通グリッドが ``minmax(0, 1fr)``（列の最小幅を中身にしない）
- カードに ``min-width: 0``
- ``overflow-wrap: anywhere`` はカード内の値の要素だけで、見出し（h2 / h3）やカード全体には付けない
を確かめる。描画での確認は PR に記録する。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parent / "design-system.css"
GRIDS = (".codex-summary-grid", ".codex-scenario-grid", ".codex-status-grid")
CARDS = (".codex-summary-card", ".codex-scenario-card")


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _media_blocks(css: str, query: str) -> list[str]:
    """Return the bodies of every ``@media <query>`` block (brace matched)."""
    bodies: list[str] = []
    for match in re.finditer(r"@media\s*" + re.escape(query) + r"\s*\{", css):
        depth = 1
        index = match.end()
        while depth and index < len(css):
            if css[index] == "{":
                depth += 1
            elif css[index] == "}":
                depth -= 1
            index += 1
        bodies.append(css[match.end() : index - 1])
    return bodies


def _rules(block: str) -> list[tuple[list[str], dict[str, str]]]:
    """Flat rules of a block: (selectors, declarations)."""
    rules = []
    for selector_text, body in re.findall(r"([^{}]+)\{([^{}]*)\}", block):
        selectors = [s.strip() for s in selector_text.split(",") if s.strip()]
        declarations = {}
        for declaration in body.split(";"):
            if ":" in declaration:
                name, value = declaration.split(":", 1)
                declarations[name.strip()] = " ".join(value.split())
        rules.append((selectors, declarations))
    return rules


class SummaryGridMobileOverflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.css = _strip_comments(CSS_PATH.read_text(encoding="utf-8"))
        cls.mobile = [rule for body in _media_blocks(cls.css, "(max-width: 640px)") for rule in _rules(body)]
        cls.all_rules = _rules(re.sub(r"@media[^{]*\{", "", cls.css))

    def _mobile_value(self, selector: str, prop: str) -> str | None:
        value = None
        for selectors, declarations in self.mobile:
            if selector in selectors and prop in declarations:
                value = declarations[prop]
        return value

    def test_grids_use_minmax_zero_at_640px_and_below(self) -> None:
        for grid in GRIDS:
            with self.subTest(grid=grid):
                self.assertEqual(self._mobile_value(grid, "grid-template-columns"), "minmax(0, 1fr)")

    def test_cards_can_shrink_below_content_width(self) -> None:
        for card in CARDS:
            with self.subTest(card=card):
                self.assertEqual(self._mobile_value(card, "min-width"), "0")

    def test_long_tokens_wrap_inside_card_values(self) -> None:
        wrapped = {
            selector
            for selectors, declarations in self.mobile
            if declarations.get("overflow-wrap") == "anywhere"
            for selector in selectors
        }
        self.assertIn(".codex-summary-card dd", wrapped)  # Developing Signals の値
        self.assertIn(".codex-summary-card > span", wrapped)  # Companies 一覧のファイル名

    def test_overflow_wrap_anywhere_not_on_headings_or_whole_cards(self) -> None:
        for selectors, declarations in self.all_rules:
            if declarations.get("overflow-wrap") != "anywhere" and declarations.get("word-break") != "break-all":
                continue
            for selector in selectors:
                with self.subTest(selector=selector):
                    self.assertNotRegex(selector, r"(^|[\s>+~])h[23]\b")
                    self.assertNotIn(selector, CARDS)


if __name__ == "__main__":
    unittest.main()
