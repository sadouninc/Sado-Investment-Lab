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
    related: nodes['phase-related-discovery'].innerHTML, focused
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

    def run_steps(self, *steps, drop_ids: tuple[str, ...] = ()) -> list[dict]:
        shown = re.sub(r"(<script[^>]*>).*?</script>", r"\1</script>", self.page, flags=re.S)
        ids = [i for i in re.findall(r'\bid="([^"]+)"', shown) if i not in drop_ids]
        harness = (
            f"const IDS = {json.dumps(ids)}, DATA = {json.dumps(_report(), ensure_ascii=False)}, STEPS = {json.dumps(steps)};\n"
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


if __name__ == "__main__":
    unittest.main()
