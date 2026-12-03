from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "04_Market" / "Analysis" / "2026" / "Money_Flow_Detector.md"


class MoneyFlowPagesContractTests(unittest.TestCase):
    def test_page_is_published_by_existing_market_analysis_builder(self) -> None:
        self.assertTrue(PAGE.is_file())
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn("# 💸 Money Flow Detector", text)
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
        self.assertIn("Policy EvidenceはMoney Flow scoreへ混ぜず", text)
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
        self.assertIn("Policy Lead-Time v2はまだ公開されていません", text)
        self.assertIn("DATA UNAVAILABLE", text)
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
        self.assertIn("<strong>Latest: ${esc(newest)}</strong>", text)
        self.assertIn("WARMING・INFLOW candidate ${signals.length}件。", text)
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


if __name__ == "__main__":
    unittest.main()
