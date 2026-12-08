"""Framework Candidate 注記（.candidate-note）のコントラスト契約テスト（#1379、#320）。

ライトテーマで `--muted`（#6f695e）を `--paper-deep`（#e8e0d1）の上に置くと 4.15:1 で
WCAG AA（4.5:1）未満になる。注記は背景を持たず、親 `.framework-candidate` のカードの上に置く。
"""

from pathlib import Path
import re
import unittest


CSS = Path(__file__).resolve().with_name("book.css")


def _hex_to_rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _luminance(rgb):
    def channel(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg, bg):
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _over(rgba, base):
    *rgb, alpha = rgba
    return tuple(round(alpha * c + (1 - alpha) * b) for c, b in zip(rgb, base))


class CandidateNoteContrastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = CSS.read_text(encoding="utf-8")
        cls.css = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        cls.themes = {}
        for name, selector in (("light", r":root"), ("dark", r':root\[data-theme="dark"\]')):
            match = re.search(r"(?:^|\})\s*" + selector + r"\s*\{([^}]*)\}", cls.css)
            if match is None:
                raise AssertionError(f"テーマのトークン定義が見つからない: {selector!r}")
            block = match.group(1)
            cls.themes[name] = dict(re.findall(r"--([\w-]+)\s*:\s*([^;]+);", block))

    def _rule(self):
        rules = re.findall(r"(?:^|\})\s*\.candidate-note\s*\{([^}]*)\}", self.css)
        self.assertEqual(len(rules), 1)
        return rules[0]

    def test_note_does_not_combine_muted_with_paper_deep(self):
        rule = self._rule()
        self.assertIn("color: var(--muted)", rule)
        self.assertNotIn("--paper-deep", rule)
        self.assertNotRegex(rule, r"background")

    def test_note_uses_existing_tokens_only(self):
        rule = self._rule()
        self.assertNotRegex(rule, r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(")
        allowed = {"paper", "paper-deep", "ink", "muted", "line", "card"}
        self.assertTrue(set(re.findall(r"var\(--([\w-]+)\)", rule)) <= allowed)

    def test_note_contrast_is_aa_on_card_for_both_themes(self):
        # 注記は .framework-candidate（background: var(--card)）の上に乗る。
        # カードの下地は body（--paper と、左上だけ --paper-deep の放射グラデーション）なので、
        # 下地が --paper / --paper-deep のどちらでも 4.5:1 以上であることを確かめる。
        for name, tokens in self.themes.items():
            fg = _hex_to_rgb(tokens["muted"].strip())
            card_match = re.match(r"rgba\(([^)]*)\)", tokens["card"].strip())
            self.assertIsNotNone(card_match, f"{name} の --card が rgba() ではない")
            card = card_match.group(1)
            r, g, b, a = (float(x) for x in card.split(","))
            for under in ("paper", "paper-deep"):
                bg = _over((r, g, b, a), _hex_to_rgb(tokens[under].strip()))
                with self.subTest(theme=name, under=under):
                    self.assertGreaterEqual(_contrast(fg, bg), 4.5)

    def test_framework_candidate_card_background_is_card_token(self):
        match = re.search(r"\.insight-panel,\s*\.framework-candidate\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(match, ".insight-panel, .framework-candidate の規則が見つからない")
        rule = match.group(1)
        self.assertIn("background: var(--card)", rule)


if __name__ == "__main__":
    unittest.main()
