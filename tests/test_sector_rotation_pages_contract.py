from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "04_Market" / "Analysis" / "2026" / "Sector_Rotation.md"
HOME_ENRICH = ROOT / ".github" / "pages" / "enrich_home_today.py"


def _load_home_enrich():
    spec = importlib.util.spec_from_file_location("enrich_home_today_for_sector_page", HOME_ENRICH)
    assert spec is not None, f"Cannot locate {HOME_ENRICH}"
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _js_object(text: str, name: str) -> dict[str, str]:
    match = re.search(r"const " + re.escape(name) + r" = \{(.*?)\n  \};", text, re.S)
    if match is None:
        raise AssertionError(f"{name} not found")
    pairs = re.findall(r"^\s*'?([\w:-]+)'?: '([^']*)',$", match.group(1), re.M)
    return dict(pairs)


class SectorRotationPagesContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = PAGE.read_text(encoding="utf-8")

    def test_reads_canonical_sector_history_separately(self) -> None:
        self.assertIn("data/generated/public/money-flow/sector-history.jsonl", self.text)
        self.assertIn("row.kind === 'SECTOR'", self.text)
        self.assertNotIn("data/generated/public/money-flow/history.jsonl", self.text)

    def test_previous_to_current_transition_is_visible(self) -> None:
        self.assertIn("previous_state", self.text)
        self.assertIn("COLD->WARMING", self.text)
        self.assertIn("WARMING->INFLOW", self.text)
        self.assertIn("前回 → 現在", self.text)

    def test_missing_axes_are_not_zero_filled(self) -> None:
        self.assertIn("value == null", self.text)
        self.assertIn("? '—'", self.text)
        self.assertIn("騰落の広がり（Breadth）—", self.text)
        self.assertIn("0へ変換しません", self.text)

    def test_latest_confirmed_as_of_only_and_no_demo_signal(self) -> None:
        self.assertIn("String(row.as_of) === newest", self.text)
        self.assertIn("最新確定営業日", self.text)
        self.assertIn("データなし（NO DATA）", self.text)
        self.assertNotIn("sampleSnapshots", self.text)
        self.assertNotIn("DEMO_", self.text)

    def test_page_is_read_only_not_trade_advice(self) -> None:
        self.assertIn("BUY / SELLを生成しません", self.text)
        self.assertIn("Detector thresholdやscoreをブラウザ側で再計算せず", self.text)

    def test_state_and_sector_names_match_home(self) -> None:
        home = _load_home_enrich()
        self.assertEqual(_js_object(self.text, "STATE_LABELS"), home.SECTOR_STATE_LABELS)
        self.assertEqual(_js_object(self.text, "SECTOR_NAME_JA"), home.SECTOR_NAME_JA)
        # Known states show the Japanese name with the raw value; unknown values pass through.
        self.assertIn("label ? `${label}（${value}）` : String(value)", self.text)
        self.assertIn("SECTOR_NAME_JA[row.id] || row.name || row.id", self.text)

    def test_cold_meaning_is_explained_like_home(self) -> None:
        home = _load_home_enrich()
        self.assertIn('id="sector-rotation-cold-explanation"', self.text)
        # Same meaning as Home; only the last sentence points back to Home's TOPIX比
        # because this page has no TOPIX比 column (⭐️ミナ Design Gate 6236231272 B2).
        first_two, sep, _last = home.SECTOR_COLD_EXPLANATION.rpartition("どちらかは")
        self.assertTrue(sep)
        self.assertIn(first_two, self.text)
        self.assertIn("どちらかは、Home の「市場・テーマの動き」にある各業種の「TOPIX比」で確認してください。", self.text)
        self.assertNotIn("どちらかは各業種の「TOPIX比」で確認してください", self.text)
        self.assertIn("静穏を弱気・売り推奨とは解釈しません", self.text)

    def test_state_caveat_matches_home_and_follows_cold_explanation(self) -> None:
        # #1538 (#1466 S2): same sentence as Home, placed right after the COLD note.
        home = _load_home_enrich()
        match = re.search(
            r'<p id="sector-rotation-state-caveat" class="muted">(.*?)</p>', self.text, re.DOTALL
        )
        self.assertIsNotNone(match)
        assert match is not None
        inner = match.group(1)
        self.assertEqual(re.sub(r"<[^>]+>", "", inner), home.SECTOR_STATE_CAVEAT)
        self.assertIn(
            f'<a href="{home.SECTOR_STATE_CAVEAT_ISSUE_URL}">{home.SECTOR_STATE_CAVEAT_LINK_TEXT}</a>',
            inner,
        )
        self.assertTrue(home.SECTOR_STATE_CAVEAT_ISSUE_URL.endswith("/issues/1466"))
        cold_at = self.text.index('id="sector-rotation-cold-explanation"')
        caveat_at = self.text.index('id="sector-rotation-state-caveat"')
        focus_at = self.text.index('id="sector-rotation-focus"')
        self.assertLess(cold_at, caveat_at)
        self.assertLess(caveat_at, focus_at)
        self.assertEqual(self.text[cold_at:caveat_at].count("<p "), 1)

    def test_no_english_only_labels_remain(self) -> None:
        for english_only in (
            "<th>Sector</th>",
            "<th>Flow</th>",
            "<th>RS</th>",
            "<th>Activity</th>",
            "<th>Breadth</th>",
            "<th>Heat</th>",
            "<th>Acceleration</th>",
            "<th>As of</th>",
            "Latest confirmed",
            "<strong>NO DATA</strong>",
            "<strong>DATA UNAVAILABLE</strong>",
            "`<span class=\"muted\">As of ",
        ):
            self.assertNotIn(english_only, self.text)
        for japanese in ("<th>業種</th>", "流入スコア（Flow）", "相対強度（RS）", "出来高（Activity）",
                         "過熱度（Heat）", "加速（Acceleration）", "<th>基準日</th>"):
            self.assertIn(japanese, self.text)

    def test_sector_name_and_meaning_columns_do_not_wrap_per_character(self) -> None:
        # ⭐️ミナ Design Gate 6236231272 B1.
        self.assertIn("word-break:keep-all", self.text)
        self.assertIn("min-width:7em", self.text)
        self.assertIn("replaceAll('・', '・<wbr>')", self.text)
        self.assertIn("<td>${sectorNameCell(row)}</td>", self.text)
        self.assertIn('<td style="${NOWRAP_STYLE}">${esc(transitionClass(row))}</td>', self.text)
        self.assertIn("const NOWRAP_STYLE = 'white-space:nowrap';", self.text)

    def test_as_of_column_does_not_wrap(self) -> None:
        # #1528 C（⭐️ミナ）: 基準日の列（最終列）の「2026-12-11」を途中で折らない。表は .table-scroll 内で横スクロールしてよい。
        self.assertIn('+ `<td style="${NOWRAP_STYLE}">${esc(row.as_of)}</td></tr>`;', self.text)
        self.assertNotIn("+ `<td>${esc(row.as_of)}</td></tr>`;", self.text)
        self.assertIn('<div id="sector-rotation-table" class="table-scroll"></div>', self.text)

    def test_sort_order_and_transition_rules_unchanged(self) -> None:
        self.assertIn("const stateOrder = ['WARMING', 'INFLOW', 'COLD', 'HOT', 'OVERHEATED'];", self.text)
        self.assertIn("String(a.name || a.id).localeCompare(String(b.name || b.id), 'ja')", self.text)
        self.assertIn("(row.previous_state === 'COLD' && row.state === 'WARMING')", self.text)


if __name__ == "__main__":
    unittest.main()
