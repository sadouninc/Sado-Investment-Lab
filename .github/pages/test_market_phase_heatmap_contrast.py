"""#1423 S6: 相関ヒートマップの文字が、ライト・ダークのどちらでも読めることの契約テスト。

担当: 🪐ソラ（SORA_SCHEDULED）

``market-phase.js`` の ``renderHeatmap`` を node で実際に動かし、マスの背景色を ``book.css`` の
背景に重ねた色と、文字色との比を測る。
"""

from __future__ import annotations

import colorsys
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")
VALUES = [i / 10 for i in range(-10, 11)]


def _tokens(css: str, selector: str) -> dict[str, str]:
    body = re.search(rf"^{re.escape(selector)} \{{(.*?)\}}", css, flags=re.S | re.M).group(1)
    return dict(re.findall(r"--([a-z-]+):\s*([^;]+);", body))


def _rgb(value: str) -> list[float]:
    assert re.fullmatch(r"#[0-9a-f]{6}", value), value
    return [int(value[i:i + 2], 16) for i in (1, 3, 5)]


def _luminance(rgb: list[float]) -> float:
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in (c / 255 for c in rgb)]
    return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]


def _contrast(a: list[float], b: list[float]) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + .05) / (low + .05)


@unittest.skipUnless(NODE, "node is required to execute renderHeatmap")
class HeatmapContrastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        css = re.sub(r"/\*.*?\*/", "", (HERE / "book.css").read_text(encoding="utf-8"), flags=re.S)
        cls.css = css
        cls.themes = {"light": _tokens(css, ":root"), "dark": _tokens(css, ':root[data-theme="dark"]')}
        source = (HERE / "market-phase.js").read_text(encoding="utf-8")
        cls.function = re.search(r"^  function renderHeatmap\(\) \{.*?^  \}$", source, flags=re.S | re.M).group(0)

    def _cells(self, values: list[float | None]) -> list[tuple[float, float, float, float, str]]:
        """各値のマスを (色相, 彩度, 明度, 濃さ, 文字) で返す。"""
        # 2銘柄の表なら4マス。すべて同じ値にして、先頭のマスを読む。
        harness = f"""
const symbols = {{ A: {{ name: 'a' }}, B: {{ name: 'b' }} }};
const selectedCodes = new Set(['A', 'B']);
const esc = String, symbolLabel = String, selectedPairs = () => [], renderSelectedPairSummary = () => {{}};
const target = {{}};
const document = {{ getElementById: () => target }};
let current;
const correlationValue = () => current;
{self.function}
const out = {json.dumps(values)}.map(v => {{ current = v; renderHeatmap(); return target.innerHTML; }});
process.stdout.write(JSON.stringify(out));
"""
        pages = json.loads(subprocess.run([NODE, "-e", harness], capture_output=True, text=True, check=True, timeout=30).stdout)
        cells = []
        for page in pages:
            found = re.findall(r'<td style="background:hsla\(([\d.]+),([\d.]+)%,([\d.]+)%,([\d.]+)\)"[^>]*>([^<]*)</td>', page)
            self.assertEqual(4, len(found), page)
            cells.append((*map(float, found[0][:4]), found[0][4]))
        return cells

    def test_every_value_is_readable_in_both_themes(self):
        for value, (hue, saturation, lightness, alpha, _) in zip(VALUES, self._cells(VALUES)):
            paint = [c * 255 for c in colorsys.hls_to_rgb(hue / 360, lightness / 100, saturation / 100)]
            for theme, tokens in self.themes.items():
                with self.subTest(value=value, theme=theme):
                    cell = [alpha * p + (1 - alpha) * b for p, b in zip(paint, _rgb(tokens["paper"]))]
                    self.assertGreaterEqual(_contrast(cell, _rgb(tokens["ink"])), 4.5)

    def test_colours_still_tell_sign_and_strength(self):
        cells = dict(zip(VALUES, self._cells(VALUES)))
        for value, (hue, *_) in cells.items():
            self.assertEqual(210 if value >= 0 else 4, hue, value)
        for sign in (1, -1):
            alphas = [cells[sign * i / 10][3] for i in range(1, 11)]
            self.assertEqual(sorted(set(alphas)), alphas)

    def test_missing_value_is_unchanged(self):
        self.assertEqual([(0, 75, 50, .05, "—")], self._cells([None]))

    def test_the_table_is_drawn_on_the_paper_colour_with_the_ink_colour(self):
        # 上の計算の前提: 表の下地は --paper、文字は body の --ink。
        self.assertRegex(self.css, r"\.phase-heatmap \{[^}]*background: var\(--paper\);")
        self.assertRegex(self.css, r"(?m)^body \{[^}]*\n  color: var\(--ink\);")
        for selector, body in re.findall(r"([^{}]*\.phase-heatmap[^{}]*)\{([^}]*)\}", self.css):
            self.assertNotRegex(body, r"(?:^|[;\s])color:", selector)


if __name__ == "__main__":
    unittest.main()
