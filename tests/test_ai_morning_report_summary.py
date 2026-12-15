"""#1563: the morning report list shows the day's point, not a small heading word."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / ".github" / "pages" / "build_ai_morning_reports.py"
SPEC = importlib.util.spec_from_file_location("build_ai_morning_reports_summary", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

REPORTS = ROOT / "05_Daily_Reports" / "Morning"
REGRESSION_DAYS = ("2026-12-08", "2026-12-09")
# What the list showed before #1563 (Owner screen, 2026-12-15 00:50 JST).
OLD_HEADING_SUMMARIES = {"主要株価", "ファクト", "注記", "事実（最新バー基準）", "前提（事実）", "解釈"}


def _report(day: str) -> str:
    return (REPORTS / f"{day}.md").read_text(encoding="utf-8")


class RealReportRegressionTests(unittest.TestCase):
    def test_summary_rows_are_never_heading_words(self):
        for day in REGRESSION_DAYS:
            summary = MODULE.report_card_summary(_report(day))
            for key in ("market", "strategy", "watch", "headline"):
                with self.subTest(day=day, key=key):
                    self.assertTrue(summary[key])
                    self.assertNotIn(summary[key], OLD_HEADING_SUMMARIES)
                    self.assertIsNone(MODULE._heading(summary[key]))

    def test_headline_is_the_interpretation_sentence_of_that_day(self):
        self.assertEqual(
            MODULE.report_card_summary(_report("2026-12-08"))["headline"],
            "海外でテック・半導体弱含み、ボラ上昇。",
        )
        self.assertEqual(
            MODULE.report_card_summary(_report("2026-12-09"))["headline"],
            "広範はリスク選好（米主要3指数上昇・VIX低下）だが、半導体指数は逆行安。",
        )

    def test_headlines_differ_between_days(self):
        headlines = {MODULE.report_card_summary(_report(day))["headline"] for day in REGRESSION_DAYS}
        self.assertEqual(len(headlines), len(REGRESSION_DAYS))

    def test_latest_card_rows_take_the_first_body_line(self):
        summary = MODULE.report_card_summary(_report("2026-12-08"))
        self.assertEqual(summary["market"], "日経225 59,623.36（-0.54%）")
        self.assertTrue(summary["strategy"].startswith("米指標/FOMC前でボラ上昇、半導体弱い。"))
        summary = MODULE.report_card_summary(_report("2026-12-09"))
        self.assertEqual(summary["market"], "日経225: 60,012.33（+0.65%）[2026-12-08]")
        self.assertEqual(summary["strategy"], "データ品質 PARTIAL、portfolio/capital の最新性に欠落あり。")

    def test_no_published_report_yields_a_heading_word(self):
        for path in sorted(REPORTS.glob("*.md")):
            summary = MODULE.report_card_summary(path.read_text(encoding="utf-8"))
            with self.subTest(day=path.stem):
                self.assertLessEqual(len(summary["headline"]), MODULE.CARD_HEADLINE_LIMIT)
                for key in ("market", "strategy", "headline"):
                    if summary[key]:
                        self.assertIsNone(MODULE._heading(summary[key]))


def _section(market: str = "", strategy: str = "") -> str:
    return f"# Report\n\n## 市場概況\n{market}\n## 今日の戦略\n{strategy}\n## リスク要因\n- 注意。\n"


class ExtractionRuleTests(unittest.TestCase):
    def test_parent_bullets_that_only_introduce_children_are_skipped(self):
        text = "- 日本\n  - 米国\n    - S&P500 +0.5%\n"
        self.assertEqual(MODULE.compact_summary(text), "S&P500 +0.5%")

    def test_parent_with_a_sentence_is_kept(self):
        text = "- 半導体が主導して上昇した。\n  - SOX +2%\n"
        self.assertEqual(MODULE.compact_summary(text), "半導体が主導して上昇した。")

    def test_heading_word_with_colon_keeps_its_body(self):
        self.assertEqual(MODULE.compact_summary("- 解釈: 大型優位の地合い。\n"), "大型優位の地合い。")
        self.assertEqual(MODULE.compact_summary("- 注記（事実）： 日付がずれている。\n"), "日付がずれている。")

    def test_heading_word_alone_is_skipped_even_without_children(self):
        self.assertEqual(MODULE.compact_summary("- **ファクト**\n- 本文です。\n"), "本文です。")

    def test_bracket_tags_are_headings(self):
        self.assertEqual(MODULE.compact_summary("- [事実] 日経225 +1%\n"), "日経225 +1%")
        self.assertEqual(MODULE.compact_summary("- [事実] 日本\n  - 日経225 +1%\n"), "日経225 +1%")
        # A bracket that is not a heading word stays as written.
        self.assertEqual(MODULE.compact_summary("- [速報] 日経225 +1%\n"), "[速報] 日経225 +1%")
        # A bracket of separators only has no heading word (amazon-q review 6334606783).
        for tag in ("[/]", "[・]", "[,]", "[ ]"):
            with self.subTest(tag=tag):
                self.assertIsNone(MODULE._heading(f"{tag} 日経225 +1%"))
                self.assertEqual(MODULE.compact_summary(f"- {tag} 日経225 +1%\n"), f"{tag} 日経225 +1%")
        self.assertEqual(MODULE._heading("[前提/事実] 本文"), ("前提/事実", "本文"))

    def test_only_markdown_headings_are_skipped(self):
        # ❤️レイ P3-1 (#1573): a body line starting with "#" is not a heading.
        self.assertEqual(MODULE._section_items("#1 日銀会合を通過。\n"), [(0, "#1 日銀会合を通過。")])
        self.assertEqual(MODULE.compact_summary("## 見出し\n#1 日銀会合を通過。\n"), "#1 日銀会合を通過。")
        self.assertEqual(MODULE.card_headline(_section("#1 日銀会合を通過。\n")), "#1 日銀会合を通過。")
        for heading in ("# 見出し", "## 見出し", "###### 見出し", "#\t見出し"):
            with self.subTest(heading=heading):
                self.assertEqual(MODULE._section_items(f"{heading}\n- 本文。\n"), [(0, "本文。")])
        # Seven "#" is not an ATX heading; "#tag" without a space is body text.
        self.assertEqual(MODULE._section_items("####### 七つ\n"), [(0, "####### 七つ")])
        self.assertEqual(MODULE._section_items("#tag 本文\n"), [(0, "#tag 本文")])

    def test_empty_markdown_headings_are_skipped(self):
        # ❤️レイ P3-1 (#1575): "##" alone is an ATX heading, also with trailing spaces.
        for heading in ("#", "##", "###", "####", "#####", "######", "## ", "###   ", "#\t"):
            with self.subTest(heading=heading):
                self.assertEqual(MODULE._section_items(f"{heading}\n- 本文。\n"), [(0, "本文。")])
                self.assertEqual(MODULE.compact_summary(f"{heading}\n日銀会合を通過。\n"), "日銀会合を通過。")
        self.assertEqual(MODULE._section_items("#######\n"), [(0, "#######")])

    def test_headline_order_interpretation_then_market_then_strategy(self):
        both = _section("- 日経 +1%\n- 補足（解釈）\n  - グロース優位。\n", "- 押し目を待つ。\n")
        self.assertEqual(MODULE.card_headline(both), "グロース優位。")
        no_interpretation = _section("- 日経 +1%\n", "- 押し目を待つ。\n")
        self.assertEqual(MODULE.card_headline(no_interpretation), "日経 +1%")
        strategy_only = _section("- 主要株価\n", "- ファクト\n  - 押し目を待つ。\n")
        self.assertEqual(MODULE.card_headline(strategy_only), "押し目を待つ。")

    def test_headline_is_one_sentence_within_the_limit(self):
        text = _section("- 解釈: 一文目です。二文目です。\n")
        self.assertEqual(MODULE.card_headline(text), "一文目です。")
        long = _section("- 解釈: " + "あ" * 100 + "\n")
        headline = MODULE.card_headline(long)
        self.assertEqual(len(headline), MODULE.CARD_HEADLINE_LIMIT)
        self.assertTrue(headline.endswith("…"))

    def test_no_body_falls_back_to_a_short_pointer(self):
        self.assertEqual(MODULE.card_headline(_section("- 主要株価\n", "- ファクト\n")), "要約なし — 本文で確認")
        self.assertEqual(MODULE.card_headline("# empty\n"), "要約なし — 本文で確認")


class ListPageTests(unittest.TestCase):
    def test_past_cards_show_date_headline_focus_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_dir, diag_dir, site = root / "reports", root / "diag", root / "site"
            report_dir.mkdir()
            diag_dir.mkdir()
            for day in REGRESSION_DAYS:
                (report_dir / f"{day}.md").write_text(_report(day), encoding="utf-8")
            saved = MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE, MODULE.MORNING_DATASET
            try:
                MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE = report_dir, diag_dir, site
                MODULE.MORNING_DATASET = root / "no-morning-dataset.json"
                MODULE.build()
            finally:
                MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE, MODULE.MORNING_DATASET = saved
            index = (site / "reports" / "morning" / "index.md").read_text(encoding="utf-8")

        latest, history = index.split("## 過去のレポート", 1)
        # Latest card keeps its rows.
        self.assertIn("市場: 日経225: 60,012.33", latest)
        self.assertIn("戦略: データ品質 PARTIAL", latest)
        self.assertIn("注目: 今日の検証済み注目銘柄は未確定", latest)
        # Past card: date, one sentence in the body color, data state (#1573).
        start = history.index("<strong>2026-12-08</strong>")
        card = history[history.rindex("<a ", 0, start) :]
        card = card[: card.index("</a>")]
        self.assertIn(
            '<span><span style="color:var(--ink);">海外でテック・半導体弱含み、ボラ上昇。</span><br>'
            "データ状態: 確認できません</span>",
            card,
        )
        # No verified pairs that day: no focus row on the card (⭐️ミナ D-P2-1).
        self.assertNotIn("注目", card)
        # The list says once, under the past heading, that only verified days show focus.
        self.assertEqual(index.count(MODULE.PAST_FOCUS_NOTE), 1)
        self.assertLess(history.index(MODULE.PAST_FOCUS_NOTE), history.index('<div class="content-grid">'))
        self.assertNotIn(MODULE.PAST_FOCUS_NOTE, latest)
        self.assertNotIn("当日時点の検証済み注目銘柄は未確定", index)
        self.assertNotIn("市場:", card)
        self.assertNotIn("戦略:", card)
        self.assertIn("/reports/morning/2026-12-08/", card)
        for word in OLD_HEADING_SUMMARIES:
            self.assertNotIn(f"市場: {word}<", index)
            self.assertNotIn(f"戦略: {word}<", index)

    def test_past_card_shows_focus_only_for_verified_pairs(self):
        summary = {"headline": "半導体が主導。", "watch": "4063 信越化学工業"}
        verified = MODULE.past_card_detail(summary, "OK", verified_pairs=(("6622", "ダイヘン"),))
        self.assertEqual(
            verified,
            '<span style="color:var(--ink);">半導体が主導。</span><br>'
            "注目（候補データで検証済み・投資推奨ではありません）: 6622 ダイヘン<br>"
            "データ状態: 取得済み",
        )
        unverified = MODULE.past_card_detail(summary, "OK")
        self.assertEqual(unverified, '<span style="color:var(--ink);">半導体が主導。</span><br>データ状態: 取得済み')
        self.assertNotIn("信越", unverified)
        self.assertNotIn("注目", unverified)

    def test_past_card_headline_is_escaped_inside_the_lead_span(self):
        detail = MODULE.past_card_detail({"headline": "<b>A&B</b>"}, "OK")
        self.assertTrue(detail.startswith('<span style="color:var(--ink);">&lt;b&gt;A&amp;B&lt;/b&gt;</span><br>'))
        self.assertTrue(MODULE.past_card_detail({}, "OK").startswith(f'<span style="color:var(--ink);">{MODULE.NO_HEADLINE_LABEL}</span>'))

    def test_latest_card_is_unchanged(self):
        summary = {"market": "日経 +1%", "strategy": "押し目。", "watch": "x", "headline": "見出し。"}
        detail = MODULE.card_detail(summary, "OK", latest=True)
        self.assertEqual(
            detail,
            "市場: 日経 +1%<br>戦略: 押し目。<br>"
            "注目: 今日の検証済み注目銘柄は未確定（未検証のAI候補メモは詳細ページで確認）<br>データ状態: 取得済み",
        )
        self.assertNotIn("--ink", detail)


if __name__ == "__main__":
    unittest.main()
