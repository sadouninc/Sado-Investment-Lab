from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).with_name("build_morning_dataset.py")
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
AI_MORNING_WORKFLOW = REPOSITORY_ROOT / ".github" / "workflows" / "ai-morning-analyst.yml"
PUBLISH_WORKFLOW = REPOSITORY_ROOT / ".github" / "workflows" / "publish-site.yml"
spec = importlib.util.spec_from_file_location("build_morning_dataset", MODULE_PATH)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)


class MorningDatasetPageTest(unittest.TestCase):
    def build_payload(self) -> dict:
        return {
            "schema_version": "1.0",
            "generated_at": "2026-08-07T08:40:00+09:00",
            "as_of": "2026-08-07",
            "data_quality": {
                "status": "PARTIAL",
                "completeness": 1 / 7,
                "ok_sources": 1,
                "total_sources": 7,
                "completeness_label": "1 / 7",
            },
            "market": {"phase": None},
            "portfolio": None,
            "capital": None,
            "candidates": [],
            "investor_dna": {
                "sample_count": 394,
                "win_rate": 0.802,
                "profit_factor": 1.82,
                "native_dna": {"swing": "strong"},
                "environment_fit": {"risk_on": 0.8},
                "large_private_evidence_blob": [
                    {"trade_id": f"trade-{index}", "note": "diagnostic evidence"}
                    for index in range(100)
                ],
            },
            "events": None,
            "watchlist": None,
            "warnings": ["capital source is missing"],
            "source_status": [
                {
                    "name": "market",
                    "status": "OK",
                    "as_of": "2026-08-07",
                    "source": "market-test",
                    "reason": "fresh",
                },
                {
                    "name": "investor_dna",
                    "status": "OK",
                    "as_of": "2026-08-06",
                    "source_reference": "dna-test",
                    "reason": "latest verified snapshot",
                },
                {"name": "capital", "status": "MISSING", "as_of": None, "source": None},
            ],
        }

    def test_diagnostics_page_contains_contract_and_status(self) -> None:
        page = module.build_page(self.build_payload())
        self.assertIn("Morning Dataset Diagnostics", page)
        self.assertIn("PARTIAL", page)
        self.assertIn("capital source is missing", page)
        self.assertIn("morning-dataset.json", page)
        self.assertIn("1 / 7 sources", page)
        self.assertIn("14.3%", page)
        self.assertNotIn("714.3%", page)
        self.assertNotIn("Today Strategy", page)

    def test_source_ok_explains_confirmed_session_not_intraday(self) -> None:
        page = module.build_page(self.build_payload())
        self.assertIn("各ソース固有の鮮度・検証契約", page)
        self.assertIn("当日リアルタイムや売買判断への利用許可を意味しません", page)
        self.assertIn("Sector Rotationは前の日本市場営業日の確定値", page)
        self.assertNotIn("`OK` は当日判断に利用可能", page)

    def test_completeness_explanation_uses_reported_eight_source_total(self) -> None:
        payload = self.build_payload()
        payload["data_quality"].update({
            "total_sources": 8,
            "ok_sources": 4,
            "completeness": 0.5,
            "completeness_label": "4 / 8",
        })
        page = module.build_page(payload)
        self.assertIn("4 / 8 sources", page)
        self.assertIn("OK のソース数 / 全8ソース", page)
        self.assertNotIn("全7ソース", page)

    def test_completeness_explanation_unknown_total_does_not_invent_count(self) -> None:
        payload = self.build_payload()
        payload["data_quality"].pop("total_sources")
        payload["data_quality"].pop("completeness_label")
        page = module.build_page(payload)
        self.assertIn("OK のソース数 / 全ソース", page)
        self.assertNotIn("全7ソース", page)

    def test_source_sections_are_summary_first_with_collapsed_raw_json(self) -> None:
        page = module.build_page(self.build_payload())
        self.assertIn("## Source Summaries", page)
        self.assertIn("### investor_dna — OK", page)
        self.assertIn("- As of: 2026-08-06", page)
        self.assertIn("- Source: dna-test", page)
        self.assertIn("- Reason: latest verified snapshot", page)
        self.assertIn("- sample_count: 394", page)
        self.assertIn("- win_rate: 80.2%", page)
        self.assertIn("- profit_factor: 1.82", page)
        self.assertIn('<details class="raw-json-details"><summary>Raw JSONを見る — investor_dna</summary>', page)
        self.assertNotIn("```json", page)
        self.assertLess(page.index("- sample_count: 394"), page.index("Raw JSONを見る — investor_dna"))

    # --- #1051 slice E: timestamps shown in JST (same rule as slice D) ---------

    def test_display_time_rule(self) -> None:
        cases = {
            "2026-12-01T23:47:45Z": "2026-12-02 08:47 JST（2026-12-01T23:47:45Z）",
            "2026-12-01T23:47:45+00:00": "2026-12-02 08:47 JST（2026-12-01T23:47:45+00:00）",
            "2026-12-01T18:47:45-05:00": "2026-12-02 08:47 JST（2026-12-01T18:47:45-05:00）",
            "2026-12-01T23:47:45": "2026-12-01T23:47:45",
            "2026-12-02": "2026-12-02",
            "not-a-date": "not-a-date",
            "": "—",
            None: "—",
            True: "—",
            False: "—",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(module.display_time(raw), expected)

    def test_source_table_and_sections_show_jst_with_original(self) -> None:
        payload = self.build_payload()
        payload["as_of"] = "2026-12-01T23:47:45+00:00"
        payload["source_status"][0]["as_of"] = "2026-12-01T23:47:45Z"
        payload["source_status"][1]["as_of"] = "2026-12-01T18:47:45-05:00"
        page = module.build_page(payload)
        self.assertIn("<strong>2026-12-02 08:47 JST（2026-12-01T23:47:45+00:00）</strong>", page)
        self.assertIn("| 2026-12-02 08:47 JST（2026-12-01T23:47:45Z） |", page)
        self.assertIn("| 2026-12-02 08:47 JST（2026-12-01T18:47:45-05:00） |", page)
        self.assertIn("- As of: 2026-12-02 08:47 JST（2026-12-01T18:47:45-05:00）", page)
        for line in page.splitlines():
            if "T23:47:45" in line or "T18:47:45" in line:
                with self.subTest(line=line[:80]):
                    self.assertIn("JST", line)

    def test_naive_date_only_invalid_and_empty_stay_verbatim(self) -> None:
        payload = self.build_payload()
        payload["as_of"] = "2026-12-01T23:47:45"
        payload["source_status"][0]["as_of"] = "2026-12-02"
        payload["source_status"][1]["as_of"] = "<b>bad</b>"
        page = module.build_page(payload)
        self.assertIn("<strong>2026-12-01T23:47:45</strong>", page)
        self.assertIn("| 2026-12-02 |", page)
        self.assertIn("| &lt;b&gt;bad&lt;/b&gt; |", page)
        self.assertIn("- As of: &lt;b&gt;bad&lt;/b&gt;", page)
        self.assertNotIn("<b>bad</b>", page)
        self.assertNotIn("JST", page)
        capital_section = page.split("### capital", 1)[1].split("###", 1)[0]
        self.assertIn("- As of: —", capital_section)

    def test_missing_section_does_not_render_raw_payload(self) -> None:
        page = module.build_page(self.build_payload())
        capital_start = page.index("### capital — MISSING")
        candidates_start = page.index("### candidates", capital_start)
        capital_section = page[capital_start:candidates_start]
        self.assertIn("- Data: MISSING", capital_section)
        self.assertNotIn("Raw JSONを見る — capital", capital_section)

    def test_main_consumes_persisted_report_when_primary_missing(self) -> None:
        import json
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            primary_report = temp_path / "data" / "generated" / "public" / "morning-dataset.json"
            persisted_report = temp_path / "data" / "generated" / "diagnostics" / "openai" / "optimized-morning-dataset.json"
            persisted_report.parent.mkdir(parents=True, exist_ok=True)
            persisted_report.write_text(json.dumps(self.build_payload()), encoding="utf-8")
            site_dir = temp_path / "site-src" / "research" / "morning-dataset"

            with patch.object(module, "REPORT", primary_report), \
                 patch.object(module, "PERSISTED_REPORT", persisted_report), \
                 patch.object(module, "SITE", site_dir), \
                 patch.object(module, "build_intraday_market"):
                module.main()

            self.assertTrue((site_dir / "index.md").exists())
            self.assertTrue((site_dir / "morning-dataset.json").exists())
            self.assertTrue(primary_report.exists())

    def test_main_fails_closed_when_all_reports_missing(self) -> None:
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            missing_primary = temp_path / "data" / "generated" / "public" / "morning-dataset.json"
            missing_persisted = temp_path / "data" / "generated" / "diagnostics" / "openai" / "optimized-morning-dataset.json"
            site_dir = temp_path / "site-src" / "research" / "morning-dataset"

            with patch.object(module, "REPORT", missing_primary), \
                 patch.object(module, "PERSISTED_REPORT", missing_persisted), \
                 patch.object(module, "SITE", site_dir):
                with self.assertRaises(FileNotFoundError):
                    module.main()


    def test_ai_morning_persists_canonical_dataset_for_pages_handoff(self) -> None:
        workflow = AI_MORNING_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "git add -f data/generated/public/morning-dataset.json",
            workflow,
        )

    def test_pages_publish_runs_after_successful_ai_morning_completion(self) -> None:
        workflow = PUBLISH_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("workflow_run:", workflow)
        self.assertRegex(workflow, r'workflows: \[[^\]\n]*"AI Morning Analyst"[^\]\n]*\]')
        self.assertIn("types: [completed]", workflow)
        self.assertIn(
            "github.event.workflow_run.conclusion == 'success'",
            workflow,
        )
        self.assertIn(
            "github.event_name == 'workflow_run' && 'main' || github.sha",
            workflow,
        )


if __name__ == "__main__":
    unittest.main()
