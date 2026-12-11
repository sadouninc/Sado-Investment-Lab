"""#1458: AI半導体40銘柄ページで、見たい銘柄だけに絞れることの契約テスト。

担当: 🪐ソラ（SORA_SCHEDULED）

``build_market_phase`` が作ったページにある要素だけを用意し、``market-phase.js`` を node で
そのまま動かして、ボタンとチェック欄を実際に操作する。データは合成。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

import build_site


HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")
EMPTY = "銘柄を選んでください"
CODES = ["A1", "B1", "A2", "B2", "A3"]
DAYS = ["2026-12-01", "2026-12-02", "2026-12-03"]


def _report() -> dict:
    clusters = {code: 1 for code in CODES}
    return {
        "universe": {"requested": 5},
        "data_quality": {"included": 5, "excluded": []},
        "symbols": [{"code": c, "name": f"合成{c}", "group": f"分類{c[0]}", "cluster": 1} for c in CODES],
        "clusters": clusters,
        "clusters_by_period": {period: clusters for period in ("3m", "6m", "1y")},
        "normalized": {c: {d: 100 + i * n for i, d in enumerate(DAYS)} for n, c in enumerate(CODES, 1)},
        "correlation": {"pearson": {
            left: {right: 1.0 if left == right else 0.5 for right in CODES} for left in CODES}},
        "top_positive_pairs": [], "top_negative_pairs": [], "lead_lag": [],
    }


def _page() -> str:
    with tempfile.TemporaryDirectory() as temporary:
        original = (build_site.SITE, build_site.MARKET_PHASE_DATA)
        build_site.SITE = Path(temporary) / "site"
        build_site.MARKET_PHASE_DATA = Path(temporary) / "report.json"
        try:
            build_site.MARKET_PHASE_DATA.write_text(json.dumps(_report(), ensure_ascii=False), encoding="utf-8")
            build_site.build_market_phase(date(2026, 12, 10))
            return (build_site.SITE / "research/market-phase/ai-semiconductor/index.md").read_text(encoding="utf-8")
        finally:
            build_site.SITE, build_site.MARKET_PHASE_DATA = original


# ページの生成物にある id だけを持つ、最小の DOM の代わり。
DOM = """
const nodes = {};
let focused = null;
function Node(id) { this.id = id; this.on = {}; this.dataset = {}; this.value = ''; this.isConnected = false; }
Node.prototype = {
  html: '', choices: null, textContent: '',
  set innerHTML(v) { this.html = v; this.choices = null; },
  get innerHTML() { return this.html; },
  addEventListener(k, f) { this.on[k] = f; },
  fire(k) { this.on[k]({ currentTarget: this }); },
  focus() { focused = this.dataset.phaseCode; },
  before(n) { n.isConnected = true; nodes[n.id] = n; },
  after(n) { n.isConnected = true; nodes[n.id] = n; },
  querySelectorAll(selector) {
    if (selector !== 'input[data-phase-code]') throw new Error(selector);
    return this.choices ||= [...this.html.matchAll(/data-phase-code="([^"]*)"( checked)?>/g)].map(m => {
      const n = new Node(); n.dataset.phaseCode = m[1]; n.checked = !!m[2]; return n;
    });
  }
};
for (const id of IDS) nodes[id] = new Node(id);
globalThis.document = {
  getElementById: id => Object.hasOwn(nodes, id) ? nodes[id] : null,
  createElement: () => new Node()
};
globalThis.window = { matchMedia: () => ({ matches: false }) };
nodes['phase-data'].textContent = JSON.stringify(DATA);
nodes['phase-period'].value = '252';
nodes['phase-group'].value = 'all';
"""

STEPS = """
const inputs = () => nodes['phase-legend'].querySelectorAll('input[data-phase-code]');
const toggle = code => {
  const input = inputs().find(n => n.dataset.phaseCode === code);
  focused = null;
  input.checked = !input.checked;
  input.fire('change');
};
const out = [];
for (const [kind, value] of STEPS) {
  if (kind === 'toggle') toggle(value);
  else if (kind === 'click') nodes[value].fire('click');
  else { nodes[kind].value = value; nodes[kind].fire('change'); }
  out.push({
    count: nodes['phase-selection-count']?.textContent,
    checked: inputs().filter(n => n.checked).map(n => n.dataset.phaseCode),
    choices: inputs().length,
    lines: (nodes['phase-chart'].innerHTML.match(/<polyline/g) || []).length,
    labels: [...nodes['phase-chart'].innerHTML.matchAll(/<text[^>]*data-phase-code="([^"]*)"/g)].map(m => m[1]).sort(),
    chart: nodes['phase-chart'].innerHTML, note: nodes['phase-range'].textContent,
    heatmap: nodes['phase-heatmap'].innerHTML, pairs: nodes['phase-selected-pairs'].innerHTML,
    related: nodes['phase-related-discovery'].innerHTML, legend: nodes['phase-legend'].innerHTML, focused
  });
}
process.stdout.write(JSON.stringify(out));
"""

NONE = ("click", "phase-select-none")
ALL = ("click", "phase-select-all")
START = ("phase-period", "252")  # 何も変えない操作（最初の表示を読む）


@unittest.skipUnless(NODE, "node is required to execute market-phase.js")
class SelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = _page()
        cls.source = (HERE / "market-phase.js").read_text(encoding="utf-8")

    def run_steps(self, *steps, drop_ids: tuple[str, ...] = (), report: dict | None = None) -> list[dict]:
        shown = re.sub(r"(<script[^>]*>).*?</script>", r"\1</script>", self.page, flags=re.S)
        ids = [i for i in re.findall(r'\bid="([^"]+)"', shown) if i not in drop_ids]
        harness = (
            f"const IDS = {json.dumps(ids)}, DATA = {json.dumps(report or _report(), ensure_ascii=False)}, STEPS = {json.dumps(steps)};\n"
            + DOM + self.source + "\n" + STEPS
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "harness.js"
            path.write_text(harness, encoding="utf-8")
            done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(0, done.returncode, done.stderr)
        return json.loads(done.stdout)

    def assert_all(self, state: dict, codes: list[str] = CODES) -> None:
        self.assertEqual(f"{len(codes)} / {len(codes)} 銘柄を表示中", state["count"])
        self.assertEqual((codes, len(codes), len(codes)), (state["checked"], state["choices"], state["lines"]))
        self.assertEqual(len(codes), state["heatmap"].count("<th title="))

    def assert_empty(self, state: dict, total: int = len(CODES)) -> None:
        self.assertEqual(f"0 / {total} 銘柄を表示中", state["count"])
        self.assertEqual(([], total, ""), (state["checked"], state["choices"], state["chart"]))
        self.assertEqual(EMPTY, state["note"])
        for part in ("heatmap", "pairs", "related"):
            self.assertIn(f"<p>{EMPTY}</p>", state[part], part)
            self.assertNotIn("<table", state[part], part)
            self.assertNotIn("データがありません", state[part], part)

    def test_all_symbols_are_shown_first(self):
        self.assert_all(self.run_steps(START)[0])

    def test_clear_then_pick_two_then_select_all(self):
        first, empty, _, two, every = self.run_steps(START, NONE, ("toggle", "B1"), ("toggle", "A3"), ALL)
        self.assert_empty(empty)
        self.assertEqual("2 / 5 銘柄を表示中", two["count"])
        self.assertEqual((["B1", "A3"], 5), (two["checked"], two["choices"]))
        self.assertEqual((2, ["A3", "B1"]), (two["lines"], two["labels"]))
        self.assertEqual("表示期間: 2026/12/01 — 2026/12/03", two["note"])
        self.assertEqual(["B1", "A3"], re.findall(r"<th title=[^>]*>([^<]*)</th>", two["heatmap"]))
        self.assertIn("合成B1 (B1) × 合成A3 (A3)", two["pairs"])
        self.assertEqual(2, two["pairs"].count("<tr>"))  # 見出しと1組だけ
        # 選んだ銘柄は「関連候補」に出ない。
        self.assertNotIn("<td>合成A3 (A3)</td><td>合成B1 (B1)</td>", two["related"])
        self.assert_all(every)
        for part in ("chart", "note", "heatmap", "pairs", "related"):
            self.assertEqual(first[part], every[part], part)

    def test_the_last_choice_can_be_removed(self):
        one, empty, again = self.run_steps(NONE, ("toggle", "A2"), ("toggle", "A2"), ("toggle", "B2"))[1:]
        self.assertEqual((["A2"], 1, "1 / 5 銘柄を表示中"), (one["checked"], one["lines"], one["count"]))
        self.assertIn("2銘柄以上選択してください", one["heatmap"])
        self.assertNotIn(EMPTY, one["heatmap"] + one["pairs"] + one["related"] + one["note"])
        self.assert_empty(empty)
        self.assertEqual((["B2"], 1), (again["checked"], again["lines"]))

    def test_changing_the_period_keeps_an_empty_selection(self):
        self.assert_empty(self.run_steps(NONE, ("phase-period", "22"))[1])

    def test_buttons_work_on_the_group_being_shown(self):
        group = ("phase-group", "分類A")
        shown, empty, one, every, back = self.run_steps(group, NONE, ("toggle", "A2"), ALL, ("phase-group", "all"))
        codes = ["A1", "A2", "A3"]
        self.assert_all(shown, codes)
        self.assert_empty(empty, 3)
        self.assertEqual(("1 / 3 銘柄を表示中", ["A2"]), (one["count"], one["checked"]))
        self.assert_all(every, codes)
        # 分類を変えると、これまでどおり、その分類の全銘柄になる。
        self.assert_all(back)
        self.assert_all(self.run_steps(NONE, group)[1], codes)

    def test_focus_stays_on_the_choice(self):
        # チェック欄は操作のたびに描き直される。続けてキーボードで選べること。
        for state, code in zip(self.run_steps(("toggle", "A2"), ("toggle", "B2")), ("A2", "B2")):
            self.assertEqual(code, state["focused"])

    def test_an_older_page_without_the_buttons_still_draws(self):
        ids = ("phase-select-none", "phase-select-all", "phase-selection-count")
        self.assertEqual((CODES, 5), tuple(self.run_steps(START, drop_ids=ids)[0][k] for k in ("checked", "lines")))

    def test_buttons_are_placed_before_the_choices(self):
        order = [self.page.index(f'id="{i}"') for i in (
            "phase-chart", "phase-select-none", "phase-select-all", "phase-selection-count", "phase-legend")]
        self.assertEqual(sorted(order), order)
        buttons = re.findall(r"<button ([^>]*)>([^<]*)</button>", self.page)
        self.assertEqual(["すべて外す", "すべて選ぶ"], [text for _, text in buttons])
        for attributes, _ in buttons:
            self.assertIn('type="button" class="codex-action codex-action--secondary"', attributes)
        # 押しやすい高さ（44px = 2.75rem）は Design System の部品が持つ。
        css = (HERE / "design-system.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"(?m)^\.codex-action \{[^}]*min-height: 2\.75rem;")


UNIVERSE = HERE.parents[1] / "data/market/universes/ai-semiconductor-40.json"
PALETTE = 10


def _universe_report() -> dict:
    """#1479: 実際の40銘柄の並び・分類のまま、値だけ合成したデータ。"""
    symbols = [
        {"code": s["code"], "name": s["name"], "group": s["group"], "cluster": 1}
        for s in json.loads(UNIVERSE.read_text(encoding="utf-8"))["symbols"]
    ]
    codes = [s["code"] for s in symbols]
    clusters = {code: 1 for code in codes}
    return {
        "universe": {"requested": len(codes)},
        "data_quality": {"included": len(codes), "excluded": []},
        "symbols": symbols,
        "clusters": clusters,
        "clusters_by_period": {period: clusters for period in ("3m", "6m", "1y")},
        "normalized": {c: {d: 100 + i * (n % 7 + 1) for i, d in enumerate(DAYS)} for n, c in enumerate(codes, 1)},
        "correlation": {"pearson": {left: {right: 1.0 if left == right else 0.5 for right in codes} for left in codes}},
        "top_positive_pairs": [], "top_negative_pairs": [], "lead_lag": [],
    }


def _colors(state: dict) -> dict[str, dict[str, str]]:
    """銘柄ごとに、チェック欄の印・線・端の点・引き出し線の色。"""
    names = {s["name"]: s["code"] for s in _universe_report()["symbols"]}
    out: dict[str, dict[str, str]] = {}
    for code, color in re.findall(r'data-phase-code="([^"]*)"[^>]*><i style="background:([^"]+)"></i>', state["legend"]):
        out.setdefault(code, {})["mark"] = color
    for color, name in re.findall(r'<polyline [^>]*stroke="([^"]+)"[^>]*><title>([^<]*)</title>', state["chart"]):
        out.setdefault(names[name], {})["line"] = color
    for color, code, leader in re.findall(
        r'<circle [^>]*fill="([^"]+)"[^>]*><title>[^<]*\(([^)]+)\)</title></circle><line [^>]*stroke="([^"]+)"', state["chart"]
    ):
        out.setdefault(code, {}).update(point=color, leader=leader)
    return out


@unittest.skipUnless(NODE, "node is required to execute market-phase.js")
class ColorTests(unittest.TestCase):
    """#1479: 選んだ銘柄どうしで色が重ならず、印・線・端の点・引き出し線で一致する。"""

    @classmethod
    def setUpClass(cls):
        cls.page = _page()
        cls.source = (HERE / "market-phase.js").read_text(encoding="utf-8")

    run_steps = SelectionTests.run_steps

    def picked(self, *codes, group: str = "all") -> dict:
        steps = [("phase-group", group), NONE] + [("toggle", code) for code in codes]
        return self.run_steps(*steps, report=_universe_report())[-1]

    def assert_distinct_and_matching(self, state: dict, codes: list[str]) -> None:
        colors = _colors(state)
        self.assertEqual(sorted(codes), sorted(code for code, parts in colors.items() if "line" in parts))
        for code in codes:
            parts = colors[code]
            self.assertEqual({"mark", "line", "point", "leader"}, set(parts), code)
            self.assertEqual(1, len(set(parts.values())), f"{code}: {parts}")
        chosen = [colors[code]["line"] for code in codes]
        self.assertEqual(len(codes), len(set(chosen)), chosen)

    def test_electronics_and_communications_do_not_share_a_color(self):
        group = "電子部品・高速通信"
        for codes in (["5801", "6762"], ["5801", "6762", "6981"], ["6981", "6976", "6762", "5801"]):
            with self.subTest(codes=codes):
                self.assert_distinct_and_matching(self.picked(*codes, group=group), codes)
                self.assert_distinct_and_matching(self.picked(*codes), codes)

    def test_two_to_ten_symbols_that_shared_a_color_before(self):
        # 全体の並びで10個おき（以前は同じ色）の銘柄を混ぜて、2〜10銘柄を選ぶ。
        symbols = [s["code"] for s in _universe_report()["symbols"]]
        pool = ["5801", "6762", "6981"] + [symbols[i] for i in (0, 10, 20, 30, 9, 19, 29)]
        for size in range(2, PALETTE + 1):
            codes = pool[:size]
            with self.subTest(size=size):
                self.assert_distinct_and_matching(self.picked(*codes), codes)

    def test_colors_follow_the_order_shown_not_the_click_order(self):
        first = _colors(self.picked("5801", "6981"))
        second = _colors(self.picked("6981", "5801"))
        self.assertEqual(first["6981"]["line"], second["6981"]["line"])
        self.assertEqual(first["5801"]["line"], second["5801"]["line"])

    def palette(self) -> list[str]:
        palette = re.search(r"const colors = \[([^\]]*)\]", self.source).group(1)
        palette = re.findall(r'"(#[0-9a-f]{6})"', palette)
        self.assertEqual(PALETTE, len(palette))  # 新しい色は作らない
        return palette

    def assert_marks_only_for_lines(self, state: dict, chosen: list[str], shown: list[str]) -> None:
        """#1483: 選んだ銘柄の印は線の色、選んでいない銘柄の印は var(--line)（パレットの色を使わない）。"""
        colors = _colors(state)
        self.assertEqual(sorted(shown), sorted(code for code, parts in colors.items() if "mark" in parts))
        palette = self.palette()
        for code in shown:
            mark = colors[code]["mark"]
            if code in chosen:
                self.assertEqual(colors[code]["line"], mark, code)
                self.assertIn(mark, palette, code)
            else:
                self.assertEqual("var(--line)", mark, code)
                self.assertNotIn("line", colors[code], code)

    def test_unselected_marks_use_the_line_color_not_the_palette(self):
        symbols = [s["code"] for s in _universe_report()["symbols"]]
        state = self.picked("5801")
        self.assertEqual(40, len(_colors(state)))
        self.assert_marks_only_for_lines(state, ["5801"], symbols)
        self.assertEqual(self.palette()[0], _colors(state)["5801"]["line"])

    def test_mina_operation_a_in_a_group_and_in_all(self):
        # ⭐️ミナの操作A: 「電子部品・高速通信」→ すべて外す → 5801・6762・6981 を選ぶ。
        group = "電子部品・高速通信"
        chosen = ["5801", "6762", "6981"]
        in_group = [s["code"] for s in _universe_report()["symbols"] if s["group"] == group]
        state = self.picked(*chosen, group=group)
        self.assert_marks_only_for_lines(state, chosen, in_group)
        self.assertEqual("var(--line)", _colors(state)["6976"]["mark"])  # 太陽誘電（以前は TDK の線と同じ赤）
        everything = [s["code"] for s in _universe_report()["symbols"]]
        self.assert_marks_only_for_lines(self.picked(*chosen), chosen, everything)

    def test_marks_follow_the_selection_after_it_changes(self):
        group = "電子部品・高速通信"
        in_group = [s["code"] for s in _universe_report()["symbols"] if s["group"] == group]
        steps = [("phase-group", group), NONE, ("toggle", "5801"), ("toggle", "6762"), ("toggle", "6981"),
                 ("toggle", "6762"), ("toggle", "6976")]
        states = self.run_steps(*steps, report=_universe_report())
        self.assert_marks_only_for_lines(states[-2], ["5801", "6981"], in_group)  # TDK を外した
        self.assert_marks_only_for_lines(states[-1], ["5801", "6981", "6976"], in_group)  # 太陽誘電を足した
        self.assertEqual("var(--line)", _colors(states[-1])["6762"]["mark"])
        # 「すべて選ぶ」で全部の印が線の色になり、「すべて外す」で全部 var(--line) に戻る。
        states = self.run_steps(("phase-group", group), ALL, NONE, report=_universe_report())
        self.assert_marks_only_for_lines(states[1], in_group, in_group)
        self.assert_marks_only_for_lines(states[2], [], in_group)

    def test_mark_is_visible_in_the_css(self):
        css = (HERE / "book.css").read_text(encoding="utf-8")
        rule = re.search(r"(?m)^\.phase-legend i \{([^}]*)\}", css).group(1)
        self.assertIn("display: inline-block;", rule)
        self.assertIn("flex: none;", rule)
        self.assertIn("width: .65rem;", rule)


if __name__ == "__main__":
    unittest.main()
