from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.candidate_selector import build_selector
from scripts.candidate_selector_sources import (
    build_source_candidates,
    load_owner_picks,
    normalize_name,
    research_index_candidates,
    research_name_map,
)


CONFIG = {
    "schema_version": 1,
    "freshness_days": 90,
    "major_change_threshold": 80,
    "weights": {
        "investment_relevance": 0.30,
        "change_signal": 0.25,
        "research_gap": 0.20,
        "theme_relevance": 0.15,
        "valuation_interest": 0.10,
    },
}


class CandidateSelectorSourceTests(unittest.TestCase):
    def test_research_index_extracts_code_name_and_date(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "semiconductor"
            root.mkdir(parents=True)
            (root / "4063-shinetsu.md").write_text(
                "# 信越化学工業（4063）\n\n最終更新: 2026-08-08\n",
                encoding="utf-8",
            )
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["security_code"], "4063")
            self.assertEqual(rows[0]["company_name"], "信越化学工業")
            self.assertEqual(rows[0]["research_status"], "CURRENT")
            self.assertEqual(rows[0]["last_researched_at"], "2026-08-08")

    def test_year_prefixed_theme_note_is_not_a_security_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "themes"
            root.mkdir(parents=True)
            (root / "2026_data_center_comparison.md").write_text(
                "# データセンター電源通信インフラ比較\n"
                "更新日: 2026-11-20\n"
                "比較対象 4063 / 6622\n",
                encoding="utf-8",
            )
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual(1, len(rows))
            self.assertIsNone(rows[0]["security_code"])
            self.assertEqual("データセンター電源通信インフラ比較", rows[0]["company_name"])

    def test_explicit_heading_ticker_is_not_suppressed_by_year_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "companies"
            root.mkdir(parents=True)
            (root / "2026_report.md").write_text(
                "# サンプル企業（2026）\n最終更新: 2026-11-20\n",
                encoding="utf-8",
            )
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual("2026", rows[0]["security_code"])

    def test_legitimate_20xx_filename_codes_are_not_suppressed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "food"
            root.mkdir(parents=True)
            for code in ("2002", "2060"):
                (root / f"{code}-company.md").write_text(
                    f"# Company {code}\n最終更新: 2026-11-23\n",
                    encoding="utf-8",
                )
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual({"2002", "2060"}, {row["security_code"] for row in rows})

    def test_parenthesized_year_in_theme_heading_is_not_security_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "research"
            root.mkdir(parents=True)
            (root / "market_research.md").write_text(
                "# データセンター比較（2026）\n最終更新: 2026-11-23\n",
                encoding="utf-8",
            )
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual(1, len(rows))
            self.assertIsNone(rows[0]["security_code"])

    def test_ticker_filename_in_theme_directory_is_not_company(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "themes"
            root.mkdir(parents=True)
            (root / "2060_theme_notes.md").write_text(
                "# 食料産業の比較\n最終更新: 2026-11-23\n",
                encoding="utf-8",
            )
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertIsNone(rows[0]["security_code"])

    def test_research_without_freshness_is_conservatively_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "power"
            root.mkdir(parents=True)
            (root / "6622-daihen.md").write_text("# ダイヘン（6622）\n", encoding="utf-8")
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual(rows[0]["research_status"], "STALE")
            self.assertIsNone(rows[0]["last_researched_at"])

    def test_name_map_uses_nfkc_and_does_not_guess_ambiguous_codes(self) -> None:
        rows = [
            {"company_name": "ＡＢＣ", "security_code": "1111"},
            {"company_name": "ABC", "security_code": "2222"},
        ]
        self.assertEqual(normalize_name("ＡＢＣ"), "ABC")
        self.assertNotIn("ABC", research_name_map(rows))

    def test_owner_pick_is_explicit_structured_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "owner-picks.json"
            path.write_text(
                json.dumps({"owner_picks": [{"security_code": "5803", "company_name": "フジクラ", "reason": "比較したい"}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            rows, status = load_owner_picks(path)
            self.assertTrue(rows[0]["owner_pick"])
            self.assertEqual(rows[0]["candidate_sources"], ["OWNER_PICK"])
            self.assertEqual(status["status"], "OK")

    def test_stale_portfolio_reason_names_historical_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            current = base / "Current_Status.md"
            current.write_text(
                "# Current Status\n\n"
                "## Portfolio\n\n"
                "> as_of: 2026-08-08\n\n"
                "- 信越化学工業（信用買い100株）\n",
                encoding="utf-8",
            )
            rows, statuses = build_source_candidates(
                current_status=current,
                research_root=base / "not-found",
                owner_picks=None,
                as_of=date(2026, 11, 28),
            )
            self.assertEqual("STALE", statuses["PORTFOLIO"]["status"])
            self.assertEqual("2026-08-08", statuses["PORTFOLIO"]["as_of"])
            self.assertEqual(1, len(rows))
            reason = rows[0]["source_reasons"]["PORTFOLIO"][0]
            self.assertIn("Portfolio snapshot holding", reason)
            self.assertIn("as_of=2026-08-08", reason)
            self.assertIn("source_status=STALE", reason)
            self.assertIn("NOT current-position verification", reason)
            self.assertIn("信用買い100株", reason)
            self.assertNotIn("Current portfolio holding", reason)

    def test_repository_sources_merge_by_resolved_security_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            companies = base / "03_Companies" / "semiconductor"
            companies.mkdir(parents=True)
            (companies / "4063-shinetsu.md").write_text(
                "# 信越化学工業（4063）\n\n最終更新: 2026-08-08\n",
                encoding="utf-8",
            )
            current = base / "Current_Status.md"
            current.write_text(
                "# Current Status\n\n"
                "## Portfolio\n\n"
                "> as_of: 2026-08-08\n\n"
                "- 信越化学工業（信用買い100株）\n\n"
                "## Current Focus\n\n"
                "> as_of: 2026-08-08\n\n"
                "- 信越化学工業\n",
                encoding="utf-8",
            )
            owners = base / "owner-picks.json"
            owners.write_text('{"owner_picks": []}\n', encoding="utf-8")
            rows, statuses = build_source_candidates(
                current_status=current,
                research_root=base / "03_Companies",
                owner_picks=owners,
                as_of=date(2026, 8, 9),
            )
            result = build_selector(rows, config=CONFIG, as_of=date(2026, 8, 9))
            candidates = [row for row in result["candidates"] if row.get("security_code") == "4063"]
            self.assertEqual(len(candidates), 1)
            self.assertEqual(
                candidates[0]["candidate_sources"],
                ["PORTFOLIO", "RESEARCH_INDEX", "WATCHLIST"],
            )
            self.assertEqual(statuses["PORTFOLIO"]["status"], "OK")
            self.assertEqual(statuses["WATCHLIST"]["status"], "OK")
            self.assertIsNone(candidates[0]["total_priority"])


class ComparisonResearchLinkTests(unittest.TestCase):
    """#1122 slice A: explicit comparison-note links, never CURRENT promotion."""

    @staticmethod
    def _write(root: Path, directory: str, name: str, text: str) -> None:
        folder = root / "03_Companies" / directory
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")

    @staticmethod
    def _comparison(rows: list[dict]) -> list[dict]:
        return [row for row in rows if row["candidate_sources"] == ["RESEARCH_COMPARISON"]]

    COMPARISON_NOTE = (
        "---\n"
        "title: ACSL vs Terra Drone — 比較\n"
        "as_of: 2026-08-13\n"
        "{subjects}"
        "---\n\n"
        "# 🚁 ACSL vs Terra Drone — 成長エンジン比較\n\n"
        "ACSL（6232）と Terra Drone（278A）、2026年度の見通し。9999 も本文に出る。\n"
    )

    def test_explicit_list_links_each_declared_code_as_comparison_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp), "Mobility", "6232_ACSL_vs_278A_Terra_Drone.md",
                        self.COMPARISON_NOTE.format(subjects='subject_securities: ["6232", "278A"]\n'))
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            theme = [row for row in rows if row["candidate_sources"] == ["RESEARCH_INDEX"]]
            self.assertEqual(1, len(theme))
            self.assertIsNone(theme[0]["security_code"])
            links = self._comparison(rows)
            self.assertEqual(["6232", "278A"], [row["security_code"] for row in links])
            for row in links:
                self.assertEqual("NOT_STARTED", row["research_status"])
                self.assertIsNone(row["last_researched_at"])
                reason = row["source_reasons"]["RESEARCH_COMPARISON"][0]
                self.assertIn("6232_ACSL_vs_278A_Terra_Drone.md", reason)
                self.assertIn("as_of=2026-08-13", reason)
                self.assertIn("Comparison research only", reason)

    def test_without_explicit_list_no_code_is_inferred_from_prose_or_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp), "Mobility", "6232_ACSL_vs_278A_Terra_Drone.md",
                        self.COMPARISON_NOTE.format(subjects=""))
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual([], self._comparison(rows))
            self.assertEqual([None], [row["security_code"] for row in rows])

    def test_block_list_and_alphanumeric_codes_are_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp), "themes", "drone_comparison.md",
                        self.COMPARISON_NOTE.format(subjects="subject_securities:\n  - 278A\n  - '6232'\n"))
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual(["278A", "6232"], [row["security_code"] for row in self._comparison(rows)])

    def test_invalid_duplicate_and_non_list_elements_are_dropped_individually(self) -> None:
        cases = {
            'subject_securities: ["6232", "6232", "27a8", "62320", "", "abcd", "278A"]\n': ["6232", "278A"],
            'subject_securities: "6232"\n': [],
            "subject_securities: []\n": [],
            "subject_securities:\n": [],
        }
        for subjects, expected in cases.items():
            with self.subTest(subjects=subjects), tempfile.TemporaryDirectory() as tmp:
                self._write(Path(tmp), "Mobility", "a_vs_b.md",
                            self.COMPARISON_NOTE.format(subjects=subjects))
                rows = research_index_candidates(Path(tmp) / "03_Companies")
                self.assertEqual(expected, [row["security_code"] for row in self._comparison(rows)])
                self.assertEqual(1, sum(1 for row in rows if "RESEARCH_INDEX" in row["candidate_sources"]))

    def test_year_is_not_revived_unless_explicitly_listed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp), "themes", "2026_data_center_comparison.md",
                        self.COMPARISON_NOTE.format(subjects='subject_securities: ["6232"]\n'))
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            codes = {row["security_code"] for row in rows}
            self.assertNotIn("2026", codes)
            self.assertEqual({None, "6232"}, codes)

    def test_missing_or_invalid_as_of_is_reported_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp), "themes", "x_comparison.md",
                        '---\nas_of: 2026-13-40\nsubject_securities: ["6232"]\n---\n# 比較\n')
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            reason = self._comparison(rows)[0]["source_reasons"]["RESEARCH_COMPARISON"][0]
            self.assertIn("as_of=UNKNOWN", reason)

    def test_company_note_with_subject_list_does_not_emit_comparison_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp), "power", "6622-daihen.md",
                        '---\nsubject_securities: ["6232"]\n---\n# ダイヘン（6622）\n最終更新: 2026-11-20\n')
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual(["6622"], [row["security_code"] for row in rows])

    def test_merge_keeps_individual_research_and_comparison_only_is_not_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._write(base, "Mobility", "6232_ACSL_vs_278A_Terra_Drone.md",
                        self.COMPARISON_NOTE.format(subjects='subject_securities: ["6232", "278A"]\n'))
            self._write(base, "Mobility", "6232-acsl.md", "# ACSL（6232）\n\n最終更新: 2026-11-20\n")
            current = base / "Current_Status.md"
            current.write_text("# Current Status\n", encoding="utf-8")
            rows, statuses = build_source_candidates(
                current_status=current,
                research_root=base / "03_Companies",
                owner_picks=None,
                as_of=date(2026, 11, 30),
            )
            self.assertEqual(2, statuses["RESEARCH_INDEX"]["count"])
            result = build_selector(rows, config=CONFIG, as_of=date(2026, 11, 30))
            by_code = {row["security_code"]: row for row in result["candidates"] if row.get("security_code")}

            acsl = by_code["6232"]
            self.assertEqual(["RESEARCH_COMPARISON", "RESEARCH_INDEX"], acsl["candidate_sources"])
            self.assertEqual("CURRENT", acsl["research_status"])
            self.assertEqual("2026-11-20", acsl["last_researched_at"])
            self.assertEqual("ACSL", acsl["company_name"])

            terra = by_code["278A"]
            self.assertEqual(["RESEARCH_COMPARISON"], terra["candidate_sources"])
            self.assertEqual("NOT_STARTED", terra["research_status"])
            self.assertIsNone(terra["last_researched_at"])

    def test_comparison_rows_do_not_feed_name_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp), "Mobility", "a_vs_b.md",
                        self.COMPARISON_NOTE.format(subjects='subject_securities: ["278A"]\n'))
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual({}, research_name_map(rows))


class ResearchDateContractTests(unittest.TestCase):
    """#1122 slice C: only explicitly declared dates are research dates."""

    def _row(self, text: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "sector"
            root.mkdir(parents=True)
            (root / "6758_Sony.md").write_text(text, encoding="utf-8")
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            self.assertEqual(1, len(rows))
            return rows[0]

    def assertCurrent(self, row: dict, expected: str) -> None:
        self.assertEqual("CURRENT", row["research_status"])
        self.assertEqual(expected, row["last_researched_at"])

    def assertUnavailable(self, row: dict) -> None:
        self.assertEqual("STALE", row["research_status"])
        self.assertIsNone(row["last_researched_at"])
        self.assertIn("(freshness date unavailable)", row["source_reasons"]["RESEARCH_INDEX"][0])

    def test_front_matter_as_of_is_used(self) -> None:
        self.assertCurrent(self._row("---\nas_of: 2026-09-01\n---\n# ソニー（6758）\n"), "2026-09-01")

    def test_front_matter_wins_over_different_labelled_date(self) -> None:
        row = self._row("---\nas_of: '2026-09-01'\n---\n# ソニー（6758）\n最終更新: 2026-10-05\n")
        self.assertCurrent(row, "2026-09-01")

    def test_labelled_date_without_front_matter(self) -> None:
        self.assertCurrent(self._row("# ソニー（6758）\n更新日：2026-10-05\n"), "2026-10-05")

    def test_evaluation_date_label_with_emphasis(self) -> None:
        row = self._row("# 信越化学工業（4063）\n\n**評価日：2026-08-02**\n")
        self.assertCurrent(row, "2026-08-02")
        row = self._row("# 信越化学工業（4063）\n\n**評価日**: 2026-08-02\n")
        self.assertCurrent(row, "2026-08-02")

    def test_unlabelled_source_date_is_not_a_research_date(self) -> None:
        # Sony-type note: the only date is the source (IR) date in prose.
        row = self._row(
            "# ソニーグループ（6758）\n\n"
            "業績は2026-07-31公式IR時点の数値。発行済株式数は 2026-06-30 基準。\n"
        )
        self.assertUnavailable(row)

    def test_invalid_calendar_dates_are_skipped(self) -> None:
        row = self._row(
            "---\nas_of: 2026-02-30\n---\n# ソニー（6758）\n"
            "最終更新: 2026-13-45\n更新日: 2026-10-05\n"
        )
        self.assertCurrent(row, "2026-10-05")

    def test_only_invalid_dates_is_unavailable(self) -> None:
        self.assertUnavailable(self._row("---\nas_of: 2026-02-30\n---\n# ソニー（6758）\n最終更新: 2026-13-45\n"))

    def test_no_date_is_stale(self) -> None:
        self.assertUnavailable(self._row("# ソニー（6758）\n本文のみ。\n"))

    def test_label_inside_a_longer_word_is_not_a_research_date(self) -> None:
        # #1122 slice C2: labels that are the tail of another word.
        for line in (
            "dataset_as_of: 2026-10-05",
            "source_as_of: 2026-10-05",
            "price_as_of: 2026-10-05",
            "last_updated: 2026-10-05",
            "次回更新日：2026-10-05",
            "再評価日：2026-10-05",
            "前回評価日: 2026-10-05",
        ):
            with self.subTest(line=line):
                self.assertUnavailable(self._row(f"# ソニー（6758）\n{line}\n"))

    def test_label_after_separator_is_still_a_research_date(self) -> None:
        for line in (
            "**評価日：2026-10-05**",
            "- 最終更新: 2026-10-05",
            "as_of: 2026-10-05",
            "| 更新日: 2026-10-05 |",
            "最終更新日：2026-10-05",
            "> Updated: 2026-10-05",
        ):
            with self.subTest(line=line):
                self.assertCurrent(self._row(f"# ソニー（6758）\n{line}\n"), "2026-10-05")

    def test_correct_label_after_rejected_one_is_used(self) -> None:
        row = self._row(
            "# ソニー（6758）\n"
            "price_as_of: 2026-11-20\n次回更新日：2026-12-15\n"
            "- 最終更新: 2026-10-05\n"
        )
        self.assertCurrent(row, "2026-10-05")

    def test_comparison_reason_as_of_uses_same_parser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "03_Companies" / "Mobility"
            root.mkdir(parents=True)
            (root / "a_vs_b.md").write_text(
                "---\nas_of: 2026-02-30\nsubject_securities: [\"278A\"]\n---\n"
                "# A と B の比較\n最終更新: 2026-08-13\n",
                encoding="utf-8",
            )
            rows = research_index_candidates(Path(tmp) / "03_Companies")
            comparison = [r for r in rows if "RESEARCH_COMPARISON" in r["candidate_sources"]]
            self.assertEqual(1, len(comparison))
            self.assertIn("(as_of=UNKNOWN)", comparison[0]["source_reasons"]["RESEARCH_COMPARISON"][0])
            self.assertEqual("NOT_STARTED", comparison[0]["research_status"])
            self.assertIsNone(comparison[0]["last_researched_at"])


if __name__ == "__main__":
    unittest.main()
