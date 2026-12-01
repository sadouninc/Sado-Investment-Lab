from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.candidate_selector import build_selector
from scripts.candidate_selector_signal_sources import (
    build_all_candidate_sources,
    load_structured_candidates,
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


class CandidateSelectorSignalSourceTests(unittest.TestCase):
    def write_source(self, path: Path, rows: list[dict]) -> None:
        path.write_text(json.dumps({"schema_version": 1, "candidates": rows}, ensure_ascii=False), encoding="utf-8")

    def test_news_theme_maps_scores_and_reasons(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "news-theme.json"
            self.write_source(
                path,
                [{
                    "security_code": "5803",
                    "company_name": "フジクラ",
                    "reason": "AIデータセンター配線需要",
                    "signals": {"investment_relevance": 90, "change_signal": 70, "theme_relevance": 95},
                    "signal_reasons": {"theme_relevance": "AIインフラ重点テーマ"},
                }],
            )
            rows, status = load_structured_candidates(path, source="NEWS_THEME")
            self.assertEqual(status["status"], "OK")
            self.assertEqual(rows[0]["candidate_sources"], ["NEWS_THEME"])
            self.assertEqual(rows[0]["signals"]["theme_relevance"], 95.0)
            self.assertEqual(rows[0]["signal_reasons"]["theme_relevance"], ["AIインフラ重点テーマ"])
            self.assertIsNone(rows[0]["signals"]["valuation_interest"])

    def test_source_rejects_unowned_signal_axis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "news-theme.json"
            self.write_source(
                path,
                [{
                    "company_name": "テスト",
                    "reason": "test",
                    "signals": {"valuation_interest": 90},
                }],
            )
            rows, status = load_structured_candidates(path, source="NEWS_THEME")
            self.assertEqual(rows, [])
            self.assertEqual(status["status"], "MISSING")
            self.assertEqual(status["reason_code"], "INVALID_SOURCE")
            self.assertEqual(status["rejected_count"], 1)
            self.assertIn("unsupported signals", status["rejected"][0]["reason"])

    def test_missing_source_is_explicit_not_zero_score(self) -> None:
        rows, status = load_structured_candidates(Path("does-not-exist.json"), source="QUANT_VALUATION")
        self.assertEqual(rows, [])
        self.assertEqual(status["status"], "MISSING")
        self.assertEqual(status["reason_code"], "NOT_FOUND")
        self.assertEqual(status["rejected_count"], 0)

    def test_unsupported_source_argument_is_still_a_programming_error(self) -> None:
        with self.assertRaises(ValueError):
            load_structured_candidates(Path("does-not-exist.json"), source="NOT_A_SOURCE")


    def test_all_five_candidate_source_families_merge_by_security_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            companies = base / "03_Companies" / "optical"
            companies.mkdir(parents=True)
            (companies / "5803-fujikura.md").write_text(
                "# フジクラ（5803）\n\n最終更新: 2026-08-08\n",
                encoding="utf-8",
            )
            current = base / "Current_Status.md"
            current.write_text(
                "# Current Status\n\n"
                "## Portfolio\n\n> as_of: 2026-08-08\n\n- フジクラ（信用買い100株）\n\n"
                "## Current Focus\n\n> as_of: 2026-08-08\n\n- フジクラ\n",
                encoding="utf-8",
            )
            owners = base / "owner-picks.json"
            owners.write_text(json.dumps({"owner_picks": [{"security_code": "5803", "company_name": "フジクラ", "reason": "Owner Pick"}]}, ensure_ascii=False), encoding="utf-8")
            news = base / "news-theme.json"
            earnings = base / "earnings-change.json"
            quant = base / "quant-valuation.json"
            self.write_source(news, [{"security_code": "5803", "company_name": "フジクラ", "reason": "AI配線", "signals": {"theme_relevance": 95, "change_signal": 60}}])
            self.write_source(earnings, [{"security_code": "5803", "company_name": "フジクラ", "reason": "利益成長", "signals": {"change_signal": 80, "investment_relevance": 85}}])
            self.write_source(quant, [{"security_code": "5803", "company_name": "フジクラ", "reason": "valuation", "signals": {"valuation_interest": 70}}])

            rows, statuses = build_all_candidate_sources(
                current_status=current,
                research_root=base / "03_Companies",
                owner_picks=owners,
                news_theme=news,
                earnings_change=earnings,
                quant_valuation=quant,
                as_of=date(2026, 8, 9),
            )
            result = build_selector(rows, config=CONFIG, as_of=date(2026, 8, 9))
            candidate = [row for row in result["candidates"] if row.get("security_code") == "5803"][0]
            self.assertTrue(candidate["owner_pick"])
            self.assertEqual(
                candidate["candidate_sources"],
                ["EARNINGS_CHANGE", "NEWS_THEME", "OWNER_PICK", "PORTFOLIO", "QUANT_VALUATION", "RESEARCH_INDEX", "WATCHLIST"],
            )
            self.assertEqual(candidate["signals"]["change_signal"], 80.0)
            self.assertEqual(candidate["signals"]["theme_relevance"], 95.0)
            self.assertEqual(candidate["signals"]["valuation_interest"], 70.0)
            self.assertEqual(statuses["NEWS_THEME"]["status"], "OK")
            self.assertEqual(statuses["EARNINGS_CHANGE"]["status"], "OK")
            self.assertEqual(statuses["QUANT_VALUATION"]["status"], "OK")


VALID_ROW = {
    "security_code": "5803",
    "company_name": "フジクラ",
    "reason": "AI配線",
    "signals": {"investment_relevance": 90},
}


class StructuredSourceFailClosedTests(unittest.TestCase):
    """#1031: invalid structured input is dropped per row or per file, never crashes the build."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_text(self, text: str, name: str = "news-theme.json") -> Path:
        path = self.base / name
        path.write_text(text, encoding="utf-8")
        return path

    def write_rows(self, rows: list, name: str = "news-theme.json") -> Path:
        return self.write_text(json.dumps({"schema_version": 1, "candidates": rows}, ensure_ascii=False), name)

    def load(self, path: Path) -> tuple[list, dict]:
        return load_structured_candidates(path, source="NEWS_THEME")

    def assert_single_invalid_row_dropped(self, bad_row: object, reason_fragment: str) -> None:
        rows, status = self.load(self.write_rows([VALID_ROW, bad_row]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["company_name"], "フジクラ")
        self.assertEqual(rows[0]["signals"]["investment_relevance"], 90.0)
        self.assertEqual(status["status"], "PARTIAL")
        self.assertEqual(status["count"], 1)
        self.assertEqual(status["rejected_count"], 1)
        self.assertEqual(status["rejected"][0]["index"], 1)
        self.assertIn(reason_fragment, status["rejected"][0]["reason"])

    def signal_row(self, value: object) -> dict:
        return {"company_name": "テスト", "reason": "test", "signals": {"change_signal": value}}

    def test_bool_signal_is_rejected_not_scored_as_one(self) -> None:
        self.assert_single_invalid_row_dropped(self.signal_row(True), "change_signal")
        self.assert_single_invalid_row_dropped(self.signal_row(False), "change_signal")

    def test_out_of_range_and_string_signals_are_rejected(self) -> None:
        for value in (-1, 100.5, 101, "50", [], {}):
            with self.subTest(value=value):
                self.assert_single_invalid_row_dropped(self.signal_row(value), "change_signal")

    def test_huge_integer_signal_is_rejected_without_overflow(self) -> None:
        self.assert_single_invalid_row_dropped(self.signal_row(10**400), "change_signal")

    def test_overflowing_float_literal_is_rejected(self) -> None:
        text = '{"candidates": [%s, {"company_name": "x", "reason": "r", "signals": {"change_signal": 1e400}}]}' % json.dumps(
            VALID_ROW, ensure_ascii=False
        )
        rows, status = self.load(self.write_text(text))
        self.assertEqual(len(rows), 1)
        self.assertEqual(status["status"], "PARTIAL")
        self.assertIn("finite", status["rejected"][0]["reason"])

    def test_boundary_values_and_null_are_accepted(self) -> None:
        row = {"company_name": "境界", "reason": "r", "signals": {"investment_relevance": 0, "change_signal": 100, "theme_relevance": None}}
        rows, status = self.load(self.write_rows([row]))
        self.assertEqual(status["status"], "OK")
        self.assertEqual(rows[0]["signals"]["investment_relevance"], 0.0)
        self.assertEqual(rows[0]["signals"]["change_signal"], 100.0)
        self.assertIsNone(rows[0]["signals"]["theme_relevance"])

    def test_nan_and_infinity_constants_invalidate_the_file(self) -> None:
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                text = '{"candidates": [{"company_name": "x", "reason": "r", "signals": {"change_signal": %s}}]}' % constant
                rows, status = self.load(self.write_text(text))
                self.assertEqual(rows, [])
                self.assertEqual(status["status"], "MISSING")
                self.assertEqual(status["reason_code"], "INVALID_SOURCE")

    def test_invalid_json_returns_missing_invalid_source(self) -> None:
        rows, status = self.load(self.write_text("{bad"))
        self.assertEqual(rows, [])
        self.assertEqual(status["status"], "MISSING")
        self.assertEqual(status["reason_code"], "INVALID_SOURCE")
        self.assertIn("JSONDecodeError", status["reason"])

    def test_invalid_utf8_returns_missing_invalid_source(self) -> None:
        path = self.base / "news-theme.json"
        path.write_bytes(b'{"candidates": ["\xff\xfe"]}')
        rows, status = self.load(path)
        self.assertEqual(rows, [])
        self.assertEqual(status["status"], "MISSING")
        self.assertEqual(status["reason_code"], "INVALID_SOURCE")

    def test_wrong_top_level_type_returns_missing_invalid_source(self) -> None:
        for text in ('"text"', "42", '{"candidates": {"a": 1}}', '{"other": []}', "null"):
            with self.subTest(text=text):
                rows, status = self.load(self.write_text(text))
                self.assertEqual(rows, [])
                self.assertEqual(status["status"], "MISSING")
                self.assertEqual(status["reason_code"], "INVALID_SOURCE")

    def test_row_level_shape_errors_drop_only_that_row(self) -> None:
        cases = [
            ("not-an-object", "object"),
            ({"reason": "r"}, "company_name"),
            ({"company_name": "  ", "reason": "r"}, "company_name"),
            ({"company_name": "x"}, "reason"),
            ({"company_name": "x", "reason": "r", "signals": [90]}, "signals"),
            ({"company_name": "x", "reason": "r", "signal_reasons": ["why"]}, "signal_reasons"),
            ({"company_name": "x", "reason": "r", "signals": {"valuation_interest": 50}}, "unsupported signals"),
        ]
        for bad_row, fragment in cases:
            with self.subTest(bad_row=bad_row):
                self.assert_single_invalid_row_dropped(bad_row, fragment)

    def test_invalid_value_does_not_leave_a_partially_filled_row(self) -> None:
        bad = {"company_name": "x", "reason": "r", "signals": {"investment_relevance": 80, "change_signal": True}}
        rows, status = self.load(self.write_rows([bad]))
        self.assertEqual(rows, [])
        self.assertEqual(status["status"], "MISSING")

    def test_all_rows_rejected_is_missing_invalid_source(self) -> None:
        rows, status = self.load(self.write_rows([{"reason": "r"}, self.signal_row(True)]))
        self.assertEqual(rows, [])
        self.assertEqual(status["status"], "MISSING")
        self.assertEqual(status["reason_code"], "INVALID_SOURCE")
        self.assertEqual(status["count"], 0)
        self.assertEqual(status["rejected_count"], 2)
        self.assertEqual([entry["index"] for entry in status["rejected"]], [0, 1])

    def test_valid_empty_list_stays_ok(self) -> None:
        rows, status = self.load(self.write_rows([]))
        self.assertEqual(rows, [])
        self.assertEqual(status["status"], "OK")
        self.assertEqual(status["rejected_count"], 0)

    def test_all_valid_rows_are_ok_with_zero_rejections(self) -> None:
        rows, status = self.load(self.write_rows([VALID_ROW]))
        self.assertEqual(status["status"], "OK")
        self.assertIsNone(status["reason"])
        self.assertIsNone(status["reason_code"])
        self.assertEqual(status["count"], 1)
        self.assertEqual(status["rejected"], [])
        self.assertEqual(status["rejected_count"], 0)

    def test_rejected_details_are_capped_but_count_is_exact(self) -> None:
        bad = [{"reason": "r"} for _ in range(80)]
        rows, status = self.load(self.write_rows([VALID_ROW, *bad]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(status["status"], "PARTIAL")
        self.assertEqual(status["rejected_count"], 80)
        self.assertEqual(len(status["rejected"]), 50)

    # --- #1169: text fields must be strings, never stringified containers -----

    NON_STRING_VALUES = (["x"], {"a": "b"}, 1, 1.5, True, False)

    def test_non_string_company_name_and_reason_are_rejected(self) -> None:
        for field in ("company_name", "reason"):
            for value in self.NON_STRING_VALUES:
                with self.subTest(field=field, value=value):
                    bad = {"company_name": "x", "reason": "r", field: value}
                    self.assert_single_invalid_row_dropped(bad, f"{field} must be a string")

    def test_missing_null_and_blank_text_fields_keep_required_message(self) -> None:
        for field in ("company_name", "reason"):
            for value in (None, "", "   "):
                with self.subTest(field=field, value=value):
                    bad = {"company_name": "x", "reason": "r", field: value}
                    self.assert_single_invalid_row_dropped(bad, f"{field} is required")

    def test_non_string_updated_at_is_rejected(self) -> None:
        for value in (["2026-12-01"], {"d": "2026-12-01"}, 20261201, True):
            with self.subTest(value=value):
                bad = {"company_name": "x", "reason": "r", "updated_at": value}
                self.assert_single_invalid_row_dropped(bad, "updated_at must be a string")

    def test_non_string_security_code_is_rejected(self) -> None:
        for value in (["6758"], {"code": "6758"}, True, False, 6758.0, -1):
            with self.subTest(value=value):
                bad = {"company_name": "x", "reason": "r", "security_code": value}
                self.assert_single_invalid_row_dropped(bad, "security_code must be")

    def test_integer_security_code_is_accepted_as_decimal_text(self) -> None:
        rows, status = self.load(self.write_rows([{"company_name": "ソニー", "reason": "r", "security_code": 6758}]))
        self.assertEqual(status["status"], "OK")
        self.assertEqual(rows[0]["security_code"], "6758")

    def test_missing_null_and_blank_optional_fields_stay_none(self) -> None:
        for value in (None, "", "  "):
            with self.subTest(value=value):
                row = {"company_name": "x", "reason": "r", "security_code": value, "updated_at": value}
                rows, status = self.load(self.write_rows([row]))
                self.assertEqual(status["status"], "OK")
                self.assertIsNone(rows[0]["security_code"])
                self.assertIsNone(rows[0]["updated_at"])

    def test_non_string_signal_reason_for_scored_signal_is_rejected(self) -> None:
        for value in (["a", "b"], {"a": 1}, 1, True):
            with self.subTest(value=value):
                bad = {
                    "company_name": "x",
                    "reason": "r",
                    "signals": {"investment_relevance": 80},
                    "signal_reasons": {"investment_relevance": value},
                }
                self.assert_single_invalid_row_dropped(bad, "signal_reasons.investment_relevance must be a string")

    def test_signal_reason_falls_back_to_reason_when_missing_or_null(self) -> None:
        for reasons in ({}, {"investment_relevance": None}):
            with self.subTest(reasons=reasons):
                row = {"company_name": "x", "reason": "共通理由", "signals": {"investment_relevance": 80}, "signal_reasons": reasons}
                rows, status = self.load(self.write_rows([row]))
                self.assertEqual(status["status"], "OK")
                self.assertEqual(rows[0]["signal_reasons"]["investment_relevance"], ["共通理由"])

    def test_reason_attached_to_null_signal_is_ignored_as_before(self) -> None:
        row = {
            "company_name": "x",
            "reason": "r",
            "signals": {"investment_relevance": 80, "change_signal": None},
            "signal_reasons": {"change_signal": ["ignored"]},
        }
        rows, status = self.load(self.write_rows([row]))
        self.assertEqual(status["status"], "OK")
        self.assertEqual(rows[0]["signal_reasons"]["change_signal"], [])

    def test_build_all_sources_continues_when_one_source_is_broken(self) -> None:
        current = self.base / "Current_Status.md"
        current.write_text("# Current Status\n", encoding="utf-8")
        research = self.base / "03_Companies"
        research.mkdir()
        owners = self.base / "owner-picks.json"
        owners.write_text(
            json.dumps({"owner_picks": [{"security_code": "6501", "company_name": "日立", "reason": "Owner Pick"}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        news = self.write_text("{bad", "news-theme.json")
        earnings = self.write_rows([VALID_ROW, {"company_name": "", "reason": "r"}], "earnings-change.json")
        quant = self.write_rows([{"company_name": "量子", "reason": "割安", "signals": {"valuation_interest": 70}}], "quant-valuation.json")

        rows, statuses = build_all_candidate_sources(
            current_status=current,
            research_root=research,
            owner_picks=owners,
            news_theme=news,
            earnings_change=earnings,
            quant_valuation=quant,
            as_of=date(2026, 12, 1),
        )
        sources = sorted({source for row in rows for source in row["candidate_sources"]})
        self.assertEqual(sources, ["EARNINGS_CHANGE", "OWNER_PICK", "QUANT_VALUATION"])
        self.assertEqual(statuses["OWNER_PICK"]["status"], "OK")
        self.assertEqual(statuses["NEWS_THEME"]["status"], "MISSING")
        self.assertEqual(statuses["NEWS_THEME"]["reason_code"], "INVALID_SOURCE")
        self.assertEqual(statuses["EARNINGS_CHANGE"]["status"], "PARTIAL")
        self.assertEqual(statuses["EARNINGS_CHANGE"]["count"], 1)
        self.assertEqual(statuses["QUANT_VALUATION"]["status"], "OK")


if __name__ == "__main__":
    unittest.main()
