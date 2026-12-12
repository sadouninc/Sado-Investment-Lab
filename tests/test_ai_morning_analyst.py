from __future__ import annotations

import os
import re
import unittest
from unittest.mock import patch
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.ai_morning_analyst import SYSTEM_PROMPT, estimate_cost, extract_output_text, render_report


class AIMorningAnalystTest(unittest.TestCase):
    def test_extract_output_text(self) -> None:
        payload = {
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "# AI Morning Report\nOK"}],
                }
            ]
        }
        self.assertIn("# AI Morning Report", extract_output_text(payload))

    def test_render_report_preserves_dataset_quality(self) -> None:
        rendered = render_report(
            "# AI Morning Report\n## データ品質\nPARTIAL",
            {"as_of": "2026-08-07", "data_quality": {"status": "PARTIAL"}},
            "test-model",
        )
        self.assertIn("dataset_as_of: 2026-08-07", rendered)
        self.assertIn("dataset_status: PARTIAL", rendered)
        self.assertIn("model: test-model", rendered)

    def test_report_instructions_keep_unscored_historical_candidates_unverified(self) -> None:
        self.assertIn("今日の検証済み注目銘柄は未確定", SYSTEM_PROMPT)
        self.assertIn("total_priority", SYSTEM_PROMPT)
        self.assertIn("last_researched_at", SYSTEM_PROMPT)
        self.assertIn("historical portfolio holdings", SYSTEM_PROMPT)
        self.assertIn("candidate-specific source_status", SYSTEM_PROMPT)

    # ── #1462: rules added to the instructions; every earlier rule stays ──

    def _instructions(self) -> str:
        """Line wrapping is not part of the contract."""
        return " ".join(SYSTEM_PROMPT.split())

    def _section_rules(self) -> dict[str, str]:
        """The numbered rules, so that a phrase is checked inside its own rule."""
        _, rules = SYSTEM_PROMPT.split("Additional rules for the report text:\n")
        parts = re.split(r"^(\d)\. ", rules, flags=re.MULTILINE)
        self.assertEqual("", parts[0])
        self.assertEqual(["1", "2", "3", "4", "5"], parts[1::2])
        return {number: " ".join(body.split()) for number, body in zip(parts[1::2], parts[2::2])}

    def test_report_headings_are_unchanged(self) -> None:
        headings = re.findall(r"^##? .+$", SYSTEM_PROMPT, flags=re.MULTILINE)
        self.assertEqual(
            [
                "# AI Morning Report",
                "## データ品質",
                "## 市場概況",
                "## 前日の重要ポイント",
                "## 今日の注目イベント",
                "## 保有株へ影響しそうなテーマ",
                "## リスク要因",
                "## 今日の戦略",
                "## 注目銘柄",
                "## 次回確認時に見る条件",
            ],
            headings,
        )

    def test_earlier_rules_stay_in_the_instructions(self) -> None:
        instructions = self._instructions()
        for rule in (
            "Use only the supplied optimized Morning Dataset as factual input.",
            "Never invent missing market data, prices, events, portfolio facts, or news.",
            "Clearly distinguish facts from interpretation.",
            "If data quality is PARTIAL, MISSING, or STALE, say so prominently.",
            "Do not place orders and do not present output as guaranteed investment advice.",
            "Write concise Japanese Markdown with these sections exactly:",
            "For sections unsupported by the dataset, write 「データ不足のため判断保留」.",
            "For ## 注目銘柄, use candidate-specific source_status and each candidate's status, "
            "total_priority, rank, and last_researched_at.",
            "A freshly generated candidate snapshot or an OK provider status does not prove "
            "an individual company is fresh.",
            "Never treat historical portfolio holdings, stale company research, or a null rank or "
            "total_priority as today's verified stock pick, current holding, or top rank.",
            "If there is no candidate with a finite numeric total_priority AND current independently "
            "dated evidence, say 「今日の検証済み注目銘柄は未確定」 and identify which dated evidence "
            "is missing; do not promote an arbitrary row.",
            "Do not interpret a theme name or 4-digit calendar year as a tradable ticker.",
            "Keep historical notes labelled as history, never silently rewrite them.",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, instructions)

    def test_old_holdings_are_not_named_as_impacted(self) -> None:
        rule = self._section_rules()["1"]
        for phrase in (
            "If source_status marks portfolio as STALE, PARTIAL or MISSING, do not name any security "
            "from portfolio.positions in ## 保有株へ影響しそうなテーマ, by code or by name",
            "not even as a possible impact or a historical note.",
            "Write once in that section: 「保有データが古いため、保有への影響は判断保留（最終確認 YYYY-MM-DD）」",
            "the portfolio as_of in source_status",
            "「最終確認日は不明」",
            "when you mention a margin position from watchlist, always add the date in its as_of",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rule)

    def test_margin_positions_may_be_named_with_their_date(self) -> None:
        # #1465: the 12/1 margin snapshot is newer than the old holdings, so it is not silenced.
        rule = self._section_rules()["1"]
        self.assertIn("A margin position in watchlist may still be named, even in that section:", rule)
        self.assertIn("call it 「信用建玉」, never 「保有」.", rule)
        self.assertNotIn("because it also appears in", rule)

    def test_internal_names_are_not_printed(self) -> None:
        rule = self._section_rules()["2"]
        self.assertIn("Never print JSON field names or English status values", rule)
        for name in ("total_priority", "NOT_STARTED", "evidence_as_of", "STALE", "PARTIAL", "MISSING"):
            with self.subTest(name=name):
                self.assertIn(name, rule)
        self.assertIn("including the signal names inside selection_reason.", rule)
        self.assertIn("write their meaning in natural Japanese", rule)

    def test_focus_explains_what_changed_and_what_is_unconfirmed(self) -> None:
        rule = self._section_rules()["3"]
        for phrase in (
            "In ## 注目銘柄, for each candidate",
            "「何が変わったか」",
            "「まだ確認できていないこと」",
            "both taken from its selection_reason",
            "the date its evidence was last confirmed (evidence_as_of; if missing, 「確認日は不明」)",
            "Do not print scores or priority points.",
            "Do not add reasons that are not in selection_reason",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rule)

    def test_focus_tells_the_publication_date_from_the_confirmation_date(self) -> None:
        # #1474: evidence confirmed this week may have been published months ago.
        rule = self._section_rules()["3"]
        for phrase in (
            "Also write 「公表日」, the disclosed_at dates in its evidence_sources that are on or before "
            "the dataset's as_of: every such date when they differ.",
            "The 確認日 is the day the Lab checked the evidence, not the day the news came out.",
            "For evidence whose 公表日 is more than 30 days before as_of, do not use wording that makes it "
            "sound like a new change, such as 「直近」 or 「新たに」.",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rule)

    def test_publication_dates_after_the_report_day_are_not_written(self) -> None:
        # #1477: disclosed_at may hold past and future dates; only the past ones are 公表日, as the CLI reads them.
        rule = self._section_rules()["3"]
        for phrase in (
            # past and future dates: write the past ones only
            "the disclosed_at dates in its evidence_sources that are on or before the dataset's as_of",
            # future dates only: none of them is written
            "Never write a disclosed_at date that is after as_of.",
            # no date on or before as_of (none at all, or future only): 「公表日は不明」
            "Only if there is no date on or before as_of, write 「公表日は不明」.",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rule)
        self.assertNotIn("every date when they differ", rule)

    def test_omitted_upcoming_events_are_counted_once(self) -> None:
        # #1477: the events not passed to the AI must not read as "there are no more events".
        rule = self._section_rules()["5"]
        for phrase in (
            "If events.upcoming_omitted_count is present, write once in ## 今日の注目イベント how many "
            "more upcoming events of each kind there are besides the ones supplied",
            "Never write as if the supplied events were all of the upcoming events.",
            "If it is not present, write nothing about it.",
            "Do not print the field name or the English kind names (rule 2).",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rule)
        # the count is about upcoming events only, in the section for today's events
        self.assertNotIn("## 注目銘柄", rule)

    def test_event_kinds_are_written_in_japanese(self) -> None:
        # #1510: the counts are keyed by English kinds; the report must name them in Japanese.
        rule = self._section_rules()["5"]
        self.assertIn("Write each kind in Japanese, never its English key:", rule)
        for kind, japanese in (
            ("earnings", "「決算発表」"),
            ("economic", "「経済指標」"),
            ("policy", "「政策」"),
            ("market_calendar", "「市場の予定（休場日・SQ など）」"),
            ("company", "「会社の予定」"),
        ):
            with self.subTest(kind=kind):
                self.assertIn(f"{kind} as {japanese}", rule)

    def test_no_trading_instruction_or_price_prediction(self) -> None:
        self.assertEqual(
            "Do not write buy or sell instructions, recommendations, or price predictions.",
            self._section_rules()["4"],
        )

    def test_estimated_cost_requires_explicit_pricing(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENAI_INPUT_COST_PER_MILLION", None)
            os.environ.pop("OPENAI_OUTPUT_COST_PER_MILLION", None)
            cost, basis = estimate_cost({"input_tokens": 100, "output_tokens": 50})
        self.assertIsNone(cost)
        self.assertEqual("pricing_not_configured", basis)

    def test_estimated_cost_uses_repository_rates(self) -> None:
        with patch.dict(
            os.environ,
            {"OPENAI_INPUT_COST_PER_MILLION": "2", "OPENAI_OUTPUT_COST_PER_MILLION": "8"},
            clear=False,
        ):
            cost, basis = estimate_cost({"input_tokens": 1000, "output_tokens": 500})
        self.assertEqual(0.006, cost)
        self.assertEqual("estimated_from_repository_variables", basis)


if __name__ == "__main__":
    unittest.main()
