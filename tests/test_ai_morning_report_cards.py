from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / ".github" / "pages" / "build_ai_morning_reports.py"
SPEC = importlib.util.spec_from_file_location("build_ai_morning_reports", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


REPORT = """---
dataset_status: PARTIAL
model: gpt-5
---

# AI Morning Report

## 市場概況
- AI半導体は底堅い一方、金利上昇を警戒。

## リスク要因
- VIX上昇とイベント跨ぎに注意。

## 今日の戦略
- 押し目候補を優先し、追いかけ買いは避ける。

## 注目銘柄
- 4063 信越化学 / 5803 フジクラ
"""


class MorningReportCardTests(unittest.TestCase):
    def test_extracts_investment_summary_from_stable_sections(self):
        summary = MODULE.report_card_summary(REPORT)
        self.assertEqual(summary["market"], "AI半導体は底堅い一方、金利上昇を警戒。")
        self.assertEqual(summary["strategy"], "押し目候補を優先し、追いかけ買いは避ける。")
        self.assertEqual(summary["watch"], "4063 信越化学 / 5803 フジクラ")

    def test_card_detail_prioritizes_investment_content_over_api_diagnostics(self):
        detail = MODULE.card_detail(MODULE.report_card_summary(REPORT), "PARTIAL")
        self.assertIn("市場:", detail)
        self.assertIn("戦略:", detail)
        self.assertIn("注目:", detail)
        self.assertIn("データ状態: 一部取得できていません", detail)
        self.assertNotIn("Data quality", detail)
        self.assertNotIn("gpt-5", detail)
        self.assertNotIn("tokens", detail.lower())

    def test_falls_back_to_risk_when_watch_section_is_missing(self):
        report = REPORT.replace("## 注目銘柄\n- 4063 信越化学 / 5803 フジクラ\n", "")
        detail = MODULE.card_detail(MODULE.report_card_summary(report), "OK")
        self.assertIn("リスク: VIX上昇とイベント跨ぎに注意。", detail)

    def test_build_puts_latest_decision_summary_before_generation_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "reports"
            diag_dir = root / "diagnostics"
            site = root / "site"
            report_dir.mkdir()
            diag_dir.mkdir()
            (report_dir / "2026-08-09.md").write_text(REPORT, encoding="utf-8")
            diagnostics = {
                "model": "gpt-5",
                "total_tokens": 1234,
                "dataset_status": "PARTIAL",
                "input_tokens": 1000,
                "output_tokens": 234,
                "execution_seconds": 2.5,
                "estimated_cost_usd": 0.1,
                "cost_basis": "test",
            }
            (diag_dir / "2026-08-09.json").write_text(
                json.dumps(diagnostics), encoding="utf-8"
            )

            # #1579: no morning dataset here, so the list does not depend on the repo's data day.
            old_report_dir, old_diag_dir, old_site = MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE
            old_dataset = MODULE.MORNING_DATASET
            try:
                MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE = report_dir, diag_dir, site
                MODULE.MORNING_DATASET = root / "no-morning-dataset.json"
                MODULE.build()
            finally:
                MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE = old_report_dir, old_diag_dir, old_site
                MODULE.MORNING_DATASET = old_dataset

            index = (site / "reports" / "morning" / "index.md").read_text(encoding="utf-8")
            detail = (site / "reports" / "morning" / "2026-08-09" / "index.md").read_text(encoding="utf-8")

            self.assertIn("# 朝の市場レポート", index)
            self.assertIn("今日まず見る", index)
            self.assertIn("最新レポート 2026-08-09", index)
            self.assertIn("市場: AI半導体は底堅い", index)
            self.assertIn("戦略: 押し目候補を優先", index)
            # Legacy diagnostics have no candidate_focus record: fail closed.
            self.assertIn("注目: 今日の検証済み注目銘柄は未確定（未検証のAI候補メモは詳細ページで確認）", index)
            self.assertNotIn("注目: 4063 信越化学", index)
            self.assertIn("データ状態: 一部取得できていません", index)
            self.assertLess(index.index("今日まず見る"), index.index("このレポートについて"))
            self.assertLess(index.index("市場: AI半導体"), index.index("model / token / execution / cost"))
            self.assertNotIn("GitHub Actions が", index)
            self.assertNotIn("gpt-5", index)
            self.assertNotIn("tokens 1234", index)
            self.assertIn("## API Diagnostics", detail)
            self.assertIn("Model: `gpt-5`", detail)
            self.assertIn("Total tokens: `1234`", detail)

    def test_latest_report_is_not_duplicated_in_history(self):
        older = REPORT.replace("AI半導体は底堅い", "前営業日の市場")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir = root / "reports"
            diag_dir = root / "diagnostics"
            site = root / "site"
            report_dir.mkdir()
            diag_dir.mkdir()
            (report_dir / "2026-08-09.md").write_text(REPORT, encoding="utf-8")
            (report_dir / "2026-08-08.md").write_text(older, encoding="utf-8")

            # #1579: no morning dataset here, so the list does not depend on the repo's data day.
            old_report_dir, old_diag_dir, old_site = MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE
            old_dataset = MODULE.MORNING_DATASET
            try:
                MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE = report_dir, diag_dir, site
                MODULE.MORNING_DATASET = root / "no-morning-dataset.json"
                MODULE.build()
            finally:
                MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE = old_report_dir, old_diag_dir, old_site
                MODULE.MORNING_DATASET = old_dataset

            index = (site / "reports" / "morning" / "index.md").read_text(encoding="utf-8")
            self.assertEqual(index.count("最新レポート 2026-08-09"), 1)
            self.assertEqual(index.count("<strong>2026-08-08</strong>"), 1)
            self.assertNotIn("<strong>2026-08-09</strong>", index)


if __name__ == "__main__":
    unittest.main()
