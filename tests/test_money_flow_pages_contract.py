from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "04_Market" / "Analysis" / "2026" / "Money_Flow_Detector.md"
ENRICH = ROOT / ".github" / "pages" / "enrich_home_today.py"


class MoneyFlowPagesContractTests(unittest.TestCase):
    def test_page_is_published_by_existing_market_analysis_builder(self) -> None:
        self.assertTrue(PAGE.is_file())
        text = PAGE.read_text(encoding="utf-8")
        # #1384: H1 は日本語名＋元の名前の括弧併記（build_site の生成日テストは H1 に依存しない）。
        self.assertIn("# 💸 テーマ別の資金の動き（Money Flow Detector）", text)
        self.assertIn("data/generated/public/money-flow/history.jsonl", text)
        self.assertIn("data/generated/public/money-flow/evaluation.json", text)

    def test_page_preserves_detector_safety_contract(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        for state in ("COLD", "WARMING", "INFLOW", "HOT", "OVERHEATED"):
            self.assertIn(state, text)
        self.assertIn("NO DATA", text)
        self.assertIn("0%", text)
        self.assertIn("null", text)
        self.assertIn("selection_signal", text)
        self.assertNotIn('const DEMO_', text)
        self.assertNotIn('sampleSnapshots', text)

    def test_page_uses_raw_ssot_and_no_embedded_market_snapshot(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn("raw.githubusercontent.com/sadouninc/Sado-Investment-Lab/main/", text)
        self.assertIn("cache: 'no-store'", text)
        self.assertNotIn('"theme:gaming"', text)
        self.assertNotIn('"sector:foods"', text)

    def test_page_reads_policy_lead_time_v2_without_reclassifying(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn("policy-lead-time-ai-dc-v2.json", text)
        self.assertIn("policy-lead-time-defense-drone-v2.json", text)
        self.assertIn("policy-lead-time-physical-ai-v2.json", text)
        self.assertIn("policy-lead-time-fusion-v2.json", text)
        self.assertIn("classification", text)
        self.assertIn("data_quality", text)
        self.assertIn("limitations", text)
        # ⭐️ミナ Design Gate 6237910352 B2: 文言は日本語化。「スコアに混ぜない」の明記は残す。
        self.assertIn("**政策の根拠（Policy Evidence）は資金流入スコア（Money Flow score）に混ぜず**", text)
        self.assertIn("ここで再判定はしません", text)
        self.assertIn("REACCELERATION_AFTER_POLICY", text)
        self.assertIn("MARKET_LEADS", text)
        self.assertNotIn("calculatePolicyClassification", text)
        self.assertNotIn("policyScore", text)

    def test_fusion_limitations_are_human_readable_and_causality_is_not_claimed(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn("政策が原因とまでは判定していません", text)
        self.assertIn("現在のmembershipを過去へ遡及適用", text)
        self.assertIn("上場component supply-chain proxy", text)
        self.assertIn("複合企業を含みFusion以外の株価要因が大きい", text)
        self.assertIn("少数銘柄basketで産業全体を完全代表しない", text)
        for limitation in (
            "RETROSPECTIVE_MEMBERSHIP",
            "THEME_SCOPE_PROXY",
            "CONGLOMERATE_EXPOSURE",
            "NARROW_MEMBERSHIP",
        ):
            self.assertIn(limitation, text)

    def test_page_fail_closes_when_policy_artifact_is_missing(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn("政策と市場の先後判定（Policy Lead-Time v2）はまだ公開されていません", text)
        self.assertIn("取得できません（DATA UNAVAILABLE）", text)
        self.assertIn("データなし（NO DATA）", text)
        self.assertIn("response.status === 404", text)

    def test_as_of_age_uses_pages_generated_on_not_browser_today(self) -> None:
        """#1189 I6: 行ごとの As of に経過日数。基準は Pages の生成日で、ページ側で今日を取らない。"""
        text = PAGE.read_text(encoding="utf-8")
        script = text[text.index("<script>"):]
        self.assertEqual(script.count("'__PAGES_GENERATED_ON__'"), 1)
        self.assertNotIn("new Date()", script)
        self.assertNotIn("Date.now() -", script)
        self.assertNotIn("toLocaleDateString", script)
        # data_date.py と同じ文言（判定・閾値の文言は足さない）。
        for phrase in ("今日", "日前", "生成日より", "日後（要確認）", "不明（新しいとは限りません）"):
            self.assertIn(phrase, script)
        # 仕様の「最も古い行: 」以外に判定の文言を出さない。
        judged = script.replace("最も古い行: ", "")
        for judgement in ("古い", "注意", "停止"):
            self.assertNotIn(judgement, judged)
        self.assertIn('<time datetime="${parsed.iso}">', script)
        self.assertIn("<td>${renderDateWithAge(row.as_of)}</td>", script)

    def test_summary_card_keeps_latest_and_adds_generated_on_and_oldest_row(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn("<strong>最新の基準日: ${esc(newest)}</strong>", text)
        self.assertIn("温まり始め・資金流入の候補 ${signals.length}件。", text)
        self.assertIn("生成日 ${generatedOn.iso} 時点", text)
        self.assertIn("最も古い行: ", text)
        # 最新との比較は正規化した日付同士（生の as_of 文字列と比べない）。
        self.assertIn("const newestParsed = parseDataDate(newest);", text)
        self.assertIn("oldest.iso !== newestParsed.iso", text)
        self.assertNotIn("oldest.iso !== newest ", text)

    def test_dates_use_shared_data_date_component_classes(self) -> None:
        """⭐️ミナ Design Gate B1: 日付は共通部品のクラスで描き、スマートフォン幅で途中で割れない。"""
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn('<span class="codex-data-date__fact">', text)
        self.assertIn('（<span class="codex-data-date__age">${age}</span>）', text)
        self.assertIn('<span class="codex-data-date">${renderDateFact(value)}</span>', text)
        self.assertIn('<p class="codex-data-date">${oldestNote}${basis}</p>', text)
        self.assertIn('<span class="codex-data-date__basis">', text)
        self.assertIn("renderDateFact(oldest.iso, '最も古い行: ')", text)


class MoneyFlowJapaneseLabelsTests(unittest.TestCase):
    """#1384（#1336 M1①c）: 表示の言葉を Home と同じ日本語にそろえる。データ・判定は変えない。"""

    def setUp(self) -> None:
        self.text = PAGE.read_text(encoding="utf-8")
        self.script = self.text[self.text.index("<script>"):]

    def _js_object(self, name: str) -> dict[str, str]:
        start = self.script.index(f"const {name} = {{")
        body = self.script[start:self.script.index("};", start)]
        return dict(re.findall(r"'?([\w:-]+)'?: '([^']*)'", body.split("{", 1)[1]))

    def test_state_and_theme_labels_match_home(self) -> None:
        spec = importlib.util.spec_from_file_location("enrich_home_today", ENRICH)
        assert spec is not None and spec.loader is not None
        home = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(home)
        self.assertEqual(self._js_object("STATE_LABELS"), home.SECTOR_STATE_LABELS)
        self.assertEqual(self._js_object("THEME_NAMES_JA"), home.THEME_NAMES_JA)

    def test_known_state_shows_japanese_with_original_and_unknown_passes_through(self) -> None:
        self.assertIn("return label ? `${label}（${value}）` : String(value);", self.script)
        self.assertIn("const entityName = (row) => THEME_NAMES_JA[row?.id] || row?.name || row?.id || '—';", self.script)
        for label in ("静穏（COLD）", "温まり始め（WARMING）", "資金流入（INFLOW）", "高温（HOT）", "過熱（OVERHEATED）"):
            self.assertIn(label, self.text)

    def test_headings_and_columns_are_japanese(self) -> None:
        for heading in (
            "## 状態の見方（State Guide）",
            "## 最新の状態（Latest Snapshot）",
            "## 政策と市場、どちらが先に動いたか（Policy Lead-Time）",
            "## 状態の安定性とその後の値動き（Stability / Evaluation）",
            "## データの契約（Data Contract）",
        ):
            self.assertIn(heading, self.text)
        for column in (
            "流入スコア（Flow）", "相対強度（RS）", "出来高（Activity）", "騰落の広がり（Breadth）",
            "過熱度（Heat）", "加速（Acceleration）", "<th>基準日</th>", "nowrapTh('種別')", "nowrapTh('5営業日後')",
        ):
            self.assertIn(column, self.script)
        for english in (
            "<th>Kind</th>", "<th>Sector / Theme</th>", "<th>State</th>", "<th>As of</th>", "5 sessions",
            "History stability", "State change rate", "<th>Theme</th>", "<th>Policy date</th>",
            "Market state around policy", "Latest: ", "candidate ${signals.length}",
        ):
            self.assertNotIn(english, self.text)

    def test_state_guide_candidate_column_stays_on_one_line(self) -> None:
        """⭐️ミナ Design Gate 6237910352 B1: 「初動候補」列の見出しと値は1行。表の内容は不変。"""
        guide = self.text[self.text.index("## 状態の見方（State Guide）"):self.text.index("## 最新の状態（Latest Snapshot）")]
        rows = [line for line in guide.splitlines() if line.startswith("| ") and "---" not in line]
        self.assertEqual(len(rows), 6)
        nowrap = '<span style="white-space:nowrap">{}</span>'
        self.assertTrue(rows[0].endswith("| " + nowrap.format("初動候補") + " |"))
        expected = {"静穏（COLD）": False, "温まり始め（WARMING）": True, "資金流入（INFLOW）": True, "高温（HOT）": False, "過熱（OVERHEATED）": False}
        for row in rows[1:]:
            state = row.split("|")[1].strip()
            value = "**" + nowrap.format("対象") + "**" if expected.pop(state) else nowrap.format("対象外")
            self.assertTrue(row.endswith("| " + value + " |"), row)
        self.assertEqual(expected, {})

    def test_name_column_does_not_break_per_character(self) -> None:
        """PR #1382 ⭐️ミナ B1 と同じ型。"""
        self.assertIn("word-break:keep-all;overflow-wrap:normal", self.script)
        self.assertIn(".replaceAll('・', '・<wbr>')", self.script)
        self.assertIn("const NOWRAP_STYLE = 'white-space:nowrap';", self.script)
        self.assertEqual(self.script.count("esc(row.name || row.id)"), 0)

    def test_calculations_and_sort_order_are_unchanged(self) -> None:
        self.assertIn("(states.indexOf(a.state) - states.indexOf(b.state)) || String(a.name || a.id).localeCompare(String(b.name || b.id), 'ja')", self.script)
        self.assertIn("if (items[i - 1].state !== items[i].state) transitions++;", self.script)
        self.assertIn("if (len <= 2 && j < items.length && items[j].state === 'COLD') shortReversals++;", self.script)
        self.assertIn("const signals = latest.filter((row) => row.selection_signal === true);", self.script)
        self.assertIn("${pct(r.return_5d)}", self.script)


class MoneyFlowMissingValueFormatTests(unittest.TestCase):
    """#1389（#1385 レビュー N3）: 欠損（null 等）を 0.0 / 0.00% と表示しない。"""

    def setUp(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        self.script = text[text.index("<script>"):]
        start = self.script.index("  const num = (value, digits = 1) => {")
        end = self.script.index("\n", self.script.index("  const pct = (value, digits = 2) =>", start))
        self.helpers = self.script[start:end]

    def test_forward_table_uses_pct_without_trailing_percent_on_missing(self) -> None:
        forward = self.script[self.script.index("const r = row.forward_returns_pct || {};"):]
        forward = forward[:forward.index("</tr>`;")]
        for key in ("return_5d", "return_20d", "return_60d"):
            self.assertIn(f"<td>${{pct(r.{key})}}</td>", forward)
        self.assertNotIn(")}%</td>", forward)
        self.assertIn("return text === '—' ? text : `${text}%`;", self.helpers)
        # 旧実装（Number(null) === 0 で 0.0 になる）に戻っていない。
        self.assertNotIn("Number.isFinite(Number(value)) ? Number(value).toFixed(digits)", self.script)

    @unittest.skipUnless(shutil.which("node"), "node が無い環境では実行確認を省略")
    def test_num_and_pct_behaviour_in_node(self) -> None:
        cases = {
            "num(null)": "—", "num(undefined)": "—", "num('')": "—", "num('  ')": "—",
            "num(NaN)": "—", "num(Infinity)": "—", "num('abc')": "—", "num(true)": "—", "num([])": "—",
            "num(0)": "0.0", "num(1.234, 2)": "1.23", "num('2.5')": "2.5", "num(-0.04, 2)": "-0.04",
            "pct(null)": "—", "pct(undefined)": "—", "pct('')": "—",
            "pct(0)": "0.00%", "pct(1.234)": "1.23%", "pct(-3.456)": "-3.46%",
        }
        exprs = ", ".join(f"{json.dumps(k)}: {k}" for k in cases)
        program = self.helpers + f"\nprocess.stdout.write(JSON.stringify({{{exprs}}}));\n"
        result = subprocess.run(["node", "-e", program], capture_output=True, text=True, check=True, timeout=30)
        self.assertEqual(json.loads(result.stdout), cases)


class MoneyFlowMissingLegendAndDateWrapTests(unittest.TestCase):
    """#1392（⭐️ミナ Design Gate N1・N2、PR #1390 review 6241805057）。"""

    NOTE = "「—」は欠損・未評価を表し、0 ではありません。"

    def setUp(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        self.script = text[text.index("<script>"):]
        history = self.script.index("  function renderHistory(rows) {")
        evaluation = self.script.index("  function renderEvaluation(payload) {")
        policy = self.script.index("  function renderPolicyLeadTime(payloads) {")
        self.history = self.script[history:evaluation]
        self.evaluation = self.script[evaluation:policy]

    def test_note_is_defined_once_without_new_color_or_token(self) -> None:
        self.assertIn(f"const MISSING_NOTE = '<p>{self.NOTE}</p>';", self.script)
        self.assertEqual(self.script.count(self.NOTE), 1)
        note_line = next(line for line in self.script.splitlines() if "const MISSING_NOTE" in line)
        for forbidden in ("style=", "class=", "color", "var(--"):
            self.assertNotIn(forbidden, note_line)

    def test_note_follows_each_table_only_when_the_table_is_drawn(self) -> None:
        # N1: 最新の状態表・その後の値動き表を描いた直後にだけ出す。
        self.assertEqual(self.history.count("'</tbody></table>' + MISSING_NOTE;"), 1)
        self.assertEqual(self.evaluation.count("'</tbody></table>' + MISSING_NOTE;"), 1)
        self.assertEqual(self.script.count("MISSING_NOTE"), 3)  # 定義1 + 2表
        # 表を描かない分岐（履歴なし・評価できる履歴なし）では出さない。
        self.assertIn("stateTable.innerHTML = '';", self.history)
        empty_branch = self.evaluation[:self.evaluation.index("forward.innerHTML = '<table>")]
        self.assertNotIn("MISSING_NOTE", empty_branch)
        # 政策の先後判定の表には付けない（範囲外）。
        policy = self.script[self.script.index("  function renderPolicyLeadTime(payloads) {"):]
        self.assertNotIn("MISSING_NOTE", policy)

    def test_forward_table_date_does_not_wrap(self) -> None:
        # N2: 「その後の値動き」表の基準日の見出しとセルを nowrap にする。
        self.assertIn("forward.innerHTML = '<table><thead><tr>' + nowrapTh('基準日') + '<th>業種・テーマ</th>'", self.evaluation)
        self.assertIn("return `<tr>${nowrapTd(esc(row.as_of))}<td>${nameCell(row)}</td>", self.evaluation)
        self.assertNotIn("<th>基準日</th>", self.evaluation)
        self.assertNotIn("<td>${esc(row.as_of)}</td>", self.evaluation)

    def test_values_and_columns_are_unchanged(self) -> None:
        # 計算・並び順・ラベル・num / pct は変えない（最新の状態表の基準日列も既存のまま）。
        self.assertIn("<th>基準日</th></tr></thead><tbody>'", self.history)
        self.assertIn("<td>${renderDateWithAge(row.as_of)}</td></tr>`;", self.history)
        for key in ("return_5d", "return_20d", "return_60d"):
            self.assertIn(f"<td>${{pct(r.{key})}}</td>", self.evaluation)
        self.assertIn("nowrapTh('5営業日後') + nowrapTh('20営業日後') + nowrapTh('60営業日後')", self.evaluation)

    @unittest.skipUnless(shutil.which("node"), "node が無い環境では実行確認を省略")
    def test_render_evaluation_in_node(self) -> None:
        start = self.script.index("  const esc = (value) =>")
        end = self.script.index("  const renderLimitation")
        helpers = self.script[start:end]
        program = (
            "const THEME_NAMES_JA = {}; const KIND_LABELS = {}; const STATE_LABELS = {};\n"
            "const PAGES_GENERATED_ON = '2026-12-08'; const UNKNOWN_DATE = '—';\n"
            "const forward = { innerHTML: '' };\n"
            + helpers + self.evaluation
            + "\nrenderEvaluation([]); const empty = forward.innerHTML;"
            + "\nrenderEvaluation([{ as_of: '2026-10-01', id: 'x', name: 'X', state: 'COLD', forward_returns_pct: { return_5d: null, return_20d: 1.5 } }]);"
            + "\nprocess.stdout.write(JSON.stringify({ empty, table: forward.innerHTML }));\n"
        )
        result = subprocess.run(["node", "-e", program], capture_output=True, text=True, check=True, timeout=30)
        out = json.loads(result.stdout)
        self.assertNotIn(self.NOTE, out["empty"])
        self.assertTrue(out["table"].endswith(f"</tbody></table><p>{self.NOTE}</p>"))
        self.assertIn('<td style="white-space:nowrap">2026-10-01</td>', out["table"])
        self.assertIn('<th style="white-space:nowrap">基準日</th>', out["table"])
        self.assertIn("<td>—</td>", out["table"])


if __name__ == "__main__":
    unittest.main()
