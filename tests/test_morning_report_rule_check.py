from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from scripts import morning_report_rule_check as checker
from scripts.ai_morning_analyst import SYSTEM_PROMPT
from scripts.morning_report_rule_check import BROKEN, KEPT, NOTE, UNKNOWN, check_report, main

# Every security, date and text below is invented.
HOLD = "保有データが古いため、保有への影響は判断保留（最終確認 2026-08-08）"
FOCUS = """- 1111 架空電機
  - 何が変わったか: 通期予想を引き上げた
  - まだ確認できていないこと: 受注への寄与
  - 確認日 2026-12-04
  - 公表日 2026-11-13
"""
HOLDINGS, FOCUS_TITLE = "## 保有株へ影響しそうなテーマ", "## 注目銘柄"


def report_text(holdings: str = HOLD, focus: str = FOCUS, *, day: str = "2026-12-10", summary: str = "- 堅調。S&P500 は上昇、VIX は低下") -> str:
    body = {"## 市場概況": summary, HOLDINGS: holdings, FOCUS_TITLE: focus}
    parts = [f"---\ngenerated_at: x\ndataset_as_of: {day}\ndataset_status: PARTIAL\n---\n"]
    parts += [f"{heading}\n{body.get(heading, '- なし')}\n" for heading in checker.REQUIRED_HEADINGS]
    return "\n".join(parts)


def published(*days) -> list[dict]:
    return [{"source": "NEWS_THEME", "dates": {"disclosed_at": day, "updated_at": "2026-12-04"}} for day in days]


def dataset(status="STALE", **changes) -> dict:
    data = {
        "as_of": "2026-12-10",
        "source_status": [{"name": "market", "status": "OK"}, {"name": "portfolio", "status": status, "as_of": "2026-08-08"}],
        "portfolio": {"positions": [
            {"security_code": "2222", "security_name": "架空ホールド工業"},
            {"security_code": "3333", "security_name": "架空マージン製作所"},
            {"security_code": "4444", "security_name": "架空候補化学工業"},
            {"security_code": "5555", "security_name": "星"},
        ]},
        "watchlist": {"items": [
            {"security_code": "2222", "name": "架空ホールド工業", "reasons": ["HOLDING"], "as_of": {"HOLDING": "2026-08-08"}},
            {"security_code": "3333", "name": "架空マージン製作所", "reasons": ["MARGIN", "HOLDING"], "as_of": {"MARGIN": "2026-12-01"}},
        ]},
        "candidates": [
            {"security_code": "4444", "company_name": "架空候補化学工業"},
            {"security_code": "1111", "company_name": "架空電機", "evidence_sources": published("2026-11-13")},
        ],
    }
    return {**data, **changes}


def item(number: int, text: str, data="none", name: str = "2026-12-10.md") -> dict:
    has = data != "none"
    return check_report(text, name, data if has else None, has_dataset=has)["items"][number - 1]


class Base(unittest.TestCase):
    def expect(self, result: str, number: int, text: str, data="none", detail: str = "", name: str = "2026-12-10.md") -> dict:
        found = item(number, text, data, name)
        self.assertEqual(result, found["result"], found)
        self.assertIn(detail, "\n".join([found["reason"], *found["details"]]))
        return found


class HeadingTest(Base):
    def test_headings_come_from_the_instructions(self) -> None:
        self.assertEqual(10, len(checker.REQUIRED_HEADINGS))
        for heading in (HOLDINGS, FOCUS_TITLE, "# AI Morning Report"):
            self.assertIn(heading, checker.REQUIRED_HEADINGS)
        self.assertEqual((checker.HOLDINGS_HEADING, checker.FOCUS_HEADING), (HOLDINGS, FOCUS_TITLE))
        # The statuses rule 1 applies to are read from the instructions too.
        self.assertIn("marks portfolio as", " ".join(SYSTEM_PROMPT.split()))
        self.assertLessEqual({"STALE", "MISSING"}, checker.OLD_STATUSES)
        self.assertNotIn("OK", checker.OLD_STATUSES)

    def test_all_once(self) -> None:
        self.expect(KEPT, 1, report_text())
        self.expect(KEPT, 1, report_text().replace("\n", "\r\n"))
        self.expect(KEPT, 1, report_text() + "\n### 小さい見出し\n")

    def test_missing_repeated_or_reworded(self) -> None:
        text = report_text()
        self.expect(BROKEN, 1, text.replace("## 注目銘柄", "## 注目銘柄（参考）"), detail="「## 注目銘柄」がない")
        self.expect(BROKEN, 1, text + "\n## 注目銘柄\n", detail="「## 注目銘柄」が2回ある")
        self.expect(BROKEN, 1, text.split("## 今日の戦略")[0], detail="「## 今日の戦略」がない")
        self.expect(BROKEN, 1, "", detail="「# AI Morning Report」がない")
        self.expect(BROKEN, 1, text.replace("## 注目銘柄", "```\n## 注目銘柄\n```"))

    def test_unclosed_front_matter(self) -> None:
        for number in range(1, 7):
            self.expect(UNKNOWN, number, "---\ngenerated_at: x\n# AI Morning Report\n", dataset(), "囲みが閉じていない" if number < 4 else "")


class WordTest(Base):
    def test_ordinary_text_is_not_counted(self) -> None:
        self.assertEqual([], self.expect(KEPT, 2, report_text())["details"])
        for text in ("S&P500 と VIX、NASDAQ、SOX、GX、CPI", "K Program / SBIR", "Stale ではない", "MISSINGS", "A_", "_a", "6_7"):
            self.expect(KEPT, 2, report_text(summary=text))

    def test_names_and_statuses_are_counted_with_lines(self) -> None:
        text = report_text(summary="- 状態STALEです、total_priority=1・total_priority\n- NOT_STARTED / top1_loss_to_gross_profit")
        found = self.expect(BROKEN, 2, text)
        line = text.split("\n").index("- NOT_STARTED / top1_loss_to_gross_profit") + 1
        self.assertEqual("4語・5件", found["reason"])
        self.assertEqual(
            [f"total_priority: 2件（{line - 1}行目）", f"NOT_STARTED: 1件（{line}行目）", f"STALE: 1件（{line - 1}行目）",
             f"top1_loss_to_gross_profit: 1件（{line}行目）"],
            found["details"],
        )
        for word in ("PARTIAL", "MISSING", "portfolio.margin_positions", "`evidence_as_of`", "as_of:"):
            self.expect(BROKEN, 2, report_text(summary=word))

    def test_urls_and_paths_are_listed_apart(self) -> None:
        found = self.expect(KEPT, 2, report_text(summary="data/port_folio/current_x.json と https://example.com/a_b?c_d=1 を参照"))
        self.assertEqual(2, len(found["details"]))
        self.assertTrue(all("件数に入れない" in detail for detail in found["details"]))
        # A pair of field names is not a path.
        self.expect(BROKEN, 2, report_text(summary="watchlist/margin_positions"))

    def test_cut_off_report_is_not_called_kept(self) -> None:
        text = report_text().split("## 注目銘柄")[0]
        self.expect(UNKNOWN, 2, text, detail="途中で切れている")
        self.expect(BROKEN, 2, text + "STALE")


class EventKindTest(Base):
    # #1510: the English kinds of upcoming events (rule 5) in the events section.
    @staticmethod
    def events(text: str) -> str:
        return report_text().replace("## 今日の注目イベント\n- なし", f"## 今日の注目イベント\n{text}")

    def test_kinds_come_from_the_instructions(self) -> None:
        prompt = " ".join(SYSTEM_PROMPT.split())
        for kind in checker.EVENT_KINDS:
            self.assertIn(f"{kind} as 「", prompt)
        self.assertIn(checker.EVENTS_HEADING, checker.REQUIRED_HEADINGS)

    def test_english_kinds_in_the_section_are_counted(self) -> None:
        for word in ("economic", "Economic", "EARNINGS", "policy", "company", "market_calendar", "Market_Calendar"):
            with self.subTest(word=word):
                self.expect(BROKEN, 2, self.events(f"- このほかに、これからの {word} の予定が14件ある"), detail=f"{word}: 1件")
        text = self.events("- このほかに economic が14件、earnings が3件\n- economic の予定は2件省略")
        found = self.expect(BROKEN, 2, text)
        line = text.split("\n").index("- このほかに economic が14件、earnings が3件") + 1
        self.assertEqual("2語・3件", found["reason"])
        self.assertEqual([f"economic: 2件（{line}・{line + 1}行目）", f"earnings: 1件（{line}行目）"], found["details"])

    def test_only_count_lines_are_checked(self) -> None:
        # #1512: an event's own title or note may be English; only the count lines carry kind names.
        text = self.events(
            "- 12/18 日銀 金融政策決定会合（Monetary Policy Meeting）\n"
            "- 12/19 Company Day（会社説明会）\n"
            "- このほかに policy が2件\n"
            "- policy の予定は省略"
        )
        found = self.expect(BROKEN, 2, text)
        line = text.split("\n").index("- このほかに policy が2件") + 1
        self.assertEqual("1語・1件", found["reason"])
        self.assertEqual([f"policy: 1件（{line}行目）"], found["details"])
        kept = self.expect(KEPT, 2, self.events(
            "- 12/18 日銀 金融政策決定会合（Monetary Policy Meeting）\n"
            "- 12/19 Company Day、Earnings Call\n"
            "- このほかに、これからの経済指標の予定が14件ある"
        ))
        self.assertIn("件数の行", kept["reason"])

    def test_full_width_counts_are_count_lines(self) -> None:
        for count in ("１４件", "１４ 件", "3 件"):
            with self.subTest(count=count):
                self.expect(BROKEN, 2, self.events(f"- このほかに economic の予定が{count}ある"), detail="economic: 1件")

    def test_kanji_counts_are_count_lines(self) -> None:
        # #1514: a count in kanji numerals is still a count line.
        for count in ("十四件", "二十件", "三 件", "百二十件"):
            with self.subTest(count=count):
                self.expect(BROKEN, 2, self.events(f"- このほかに economic の予定が{count}ある"), detail="economic: 1件")

    def test_counts_with_more_spaces_are_count_lines(self) -> None:
        # #1514: two or more spaces, or a full-width space, before 件.
        for count in ("14  件", "14　件", "１４　　件", "十四  件"):
            with self.subTest(count=count):
                self.expect(BROKEN, 2, self.events(f"- このほかに policy の予定が{count}ある"), detail="policy: 1件")

    def test_lines_without_a_count_stay_kept(self) -> None:
        # #1514 widens what a count line is; a line with no count is still not checked.
        kept = self.expect(KEPT, 2, self.events(
            "- 12/18 日銀 金融政策決定会合（Monetary Policy Meeting）\n"
            "- 12/19 Company Day、Earnings Call\n"
            "- このほかに、これからの経済指標の予定が十四件ある"
        ))
        self.assertIn("件数の行", kept["reason"])

    def test_market_calendar_is_counted_once(self) -> None:
        found = self.expect(BROKEN, 2, self.events("- このほかに market_calendar が2件"))
        self.assertEqual("1語・1件", found["reason"])

    def test_japanese_kinds_are_kept(self) -> None:
        text = self.events(
            "- このほかに、これからの経済指標の予定が14件、決算発表が3件、政策が1件、"
            "市場の予定（休場日・SQ など）が2件、会社の予定が1件ある"
        )
        self.assertEqual([], self.expect(KEPT, 2, text)["details"])

    def test_words_outside_the_section_or_inside_other_words_are_not_counted(self) -> None:
        self.expect(KEPT, 2, report_text(summary="- economic policy と company earnings の話"))
        self.expect(KEPT, 2, self.events("- economics、policymakers、companywide、EarningsCall は種類名ではない"))
        self.expect(KEPT, 2, self.events("- 詳細は https://example.com/economic/policy を参照"))
        # the section ends at the next heading
        self.expect(KEPT, 2, report_text().replace("## 保有株へ影響しそうなテーマ\n", "## 保有株へ影響しそうなテーマ\n- economic\n"))


class FocusTest(Base):
    def focus(self, result: str, focus: str, detail: str = "", data="none") -> dict:
        return self.expect(result, 3, report_text(focus=focus), data, detail)

    def test_kept_in_several_layouts(self) -> None:
        labels = "何が変わったか: x。まだ確認できていないこと: y。確認日は不明。公表日は不明"
        for focus in (
            FOCUS,
            FOCUS + FOCUS.replace("1111", "222A"),
            "- 検証済み\n" + re.sub(r"^", "  ", FOCUS, flags=re.MULTILINE),
            f"1) 1111 架空電機 — {labels}",
            f"- **1111 架空電機**: {labels}",
            f"- 架空電機（1111）: {labels}",
            f"- Rank 1: 1111 架空電機\n  - {labels}",
            f"### 1111 架空電機\n- {labels}",
            "- 1111 架空電機\n- 「何が変わったか」: x\n- まだ確認できていないこと: y\n- 根拠の確認日: 12/4\n- 公表日: 11/13",
            f"1111 架空電機\n{labels}",
            FOCUS.replace("確認日 2026-12-04", "（最終確認：2026年12月4日）"),
            FOCUS.replace("確認日 2026-12-04", "12/4時点で確認"),
            FOCUS.replace("受注への寄与", "データに記載なし"),
        ):
            with self.subTest(focus=focus):
                self.focus(KEPT, focus)

    def test_each_missing_part_is_named(self) -> None:
        for removed, label in (("何が変わったか: ", "「何が変わったか」"), ("まだ確認できていないこと: ", "「まだ確認できていないこと」"),
                               ("確認日 2026-12-04", "確認日"), ("公表日 2026-11-13", "公表日")):
            with self.subTest(label=label):
                found = self.focus(BROKEN, FOCUS + FOCUS.replace("1111", "222A").replace(removed, "x"))
                self.assertIn("候補2件のうち1件", found["reason"])
                self.assertEqual(1, len(found["details"]))
                self.assertRegex(found["details"][0], rf"^\d+行目: 222A に {label} がない$")

    def test_one_candidate_does_not_borrow_from_another(self) -> None:
        self.focus(BROKEN, "- 222A 架空\n" + FOCUS, "222A に")
        self.focus(BROKEN, FOCUS + "- 222A 架空\n", "222A に")
        self.focus(BROKEN, "- 222A 架空\n- 注記\n  - 何が変わったか、まだ確認できていないこと、確認日 2026-12-04", "222A に")
        self.focus(BROKEN, "### 222A 架空\n### 注記\n何が変わったか、まだ確認できていないこと、確認日 2026-12-04", "222A に")

    def test_another_wording_is_left_to_a_person(self) -> None:
        self.focus(UNKNOWN, FOCUS.replace("何が変わったか", "変化した点"), "「何が変わったか」 は、別の書き方")
        self.focus(UNKNOWN, FOCUS.replace("まだ確認できていないこと", "未確認の点"), "「まだ確認できていないこと」 は")
        self.focus(UNKNOWN, FOCUS.replace("確認日", "根拠"), "確認日 は、別の書き方")
        # A date still to come, or a plan, is not a date of confirmation.
        for text in ("12月15日に確認する", "12/15に確認したい", "12/15時点で確認する", "12/15 確認", "次回確認日は12/15", "次の確認日: 2026-12-15",
                     "次回の確認日: 2026-12-04", "確認日（予定）2026-12-04", "確認日 2026-12-11", "12/4に確認したい", "確認日 2026-13-40"):
            self.focus(UNKNOWN, FOCUS.replace("確認日 2026-12-04", text), "確認日 は、別の書き方")
        self.focus(BROKEN, FOCUS.replace("確認日 2026-12-04", "次回確認日は不明"), "確認日 がない")
        for text in ("確認日 2026-12-10", "12/4に確認した", "12/4確認済み", "（12/4 確認）"):
            self.focus(KEPT, FOCUS.replace("確認日 2026-12-04", text))
        self.expect(UNKNOWN, 3, report_text(day="x"), name="report.md", detail="確認日・公表日 は")
        # An unconfirmed event date is not the date of confirmation.
        self.focus(UNKNOWN, FOCUS.replace("- 確認日 2026-12-04", "- 12/15 確認予定"), "確認日 は")
        self.focus(BROKEN, FOCUS.replace("何が変わったか", "変化").replace("確認日 2026-12-04", ""), "確認日 がない（「何が変わったか」 は")

    # ── #1474: the publication date is not the confirmation date ──

    def publish(self, result: str, text: str, detail: str = "", data="none") -> None:
        with self.subTest(text=text):
            self.focus(result, FOCUS.replace("公表日 2026-11-13", text), detail, data)

    def test_publication_date(self) -> None:
        for text in ("公表日 2026-11-13", "公表日: 2026/11/13", "公表日は2026年11月13日", "**公表日**：11/13", "公表日 11月13日（会社）",
                     "公表日は不明", "公表日: 不明", "公表日 2026-08-25、2026-11-13", "公表日 8/25・11/13", "公表日 8/25 / 11/13", "公表日 2026-12-10",
                     "公表日 2026-11-13。次回の公表日は 2027-02-10"):
            self.publish(KEPT, text)

    def test_confirmation_date_alone_is_not_enough(self) -> None:
        for text in ("x", "最終確認 2026-11-13", "確認日は不明"):
            self.publish(BROKEN, text, "1111 に 公表日 がない")
        self.focus(BROKEN, FOCUS.replace("確認日 2026-12-04", "x"), "1111 に 確認日 がない")
        self.focus(BROKEN, "1111 架空電機 — 何が変わったか: 新製品を発表。まだ確認できていないこと: y。確認日 2026-12-04", "公表日 がない")

    def test_another_wording_of_the_publication_date(self) -> None:
        for text in ("開示 2026-11-13", "11/13 発表", "2026-11-13公表", "公表: 11/13", "公表日は確認できない", "公表日",
                     "公表日 2026-12-11", "公表日 2026-11-13、2026-12-11", "公表日 2026-13-40", "公表日 2026-11-130",
                     "公表予定日 2026-11-13", "公表日（予定）2026-11-13", "次回公表日 2026-11-13", "公表日・確認日 2026-11-13"):
            self.publish(UNKNOWN, text, "公表日 は、別の書き方")
        # One date for both: a person has to read which one it is.
        for text in ("確認日・公表日 2026-11-13", "確認日と公表日は不明"):
            self.focus(UNKNOWN, FOCUS.replace("公表日 2026-11-13", "x").replace("確認日 2026-12-04", text), "確認日 は、別の書き方")
        self.expect(UNKNOWN, 3, report_text(day="x"), name="report.md", detail="公表日 は、別の書き方")

    def test_publication_date_of_the_dataset(self) -> None:
        def data(*days, **changes):
            return dataset(candidates=[{"security_code": "1111", "evidence_sources": published(*days), **changes}])

        self.publish(KEPT, "公表日 2026-11-13", data=data("2026-11-13"))
        self.publish(KEPT, "公表日 11/13", data=data("2026-11-13", "2026-11-13", None))
        self.publish(KEPT, "公表日 2026-08-25、2026-11-13", data=data("2026-11-13", "2026-08-25"))
        self.publish(KEPT, "公表日は不明", data=data())
        self.publish(KEPT, "公表日は不明", data=data(None))
        self.publish(KEPT, "公表日は不明", data=data("2026-12-11"))  # after the report
        self.publish(KEPT, "公表日 12/25", data=data("2025-12-25"))  # the year comes from the dataset
        for text, days in (("公表日 2026-11-12", ["2026-11-13"]), ("公表日 2025-11-13", ["2026-11-13"]), ("公表日 2026-11-13", []),
                           ("公表日は不明", ["2026-11-13"]), ("公表日 2026-11-13", ["2026-08-25", "2026-11-13"]),
                           ("公表日 2026-11-13、2026-12-01", ["2026-11-13"])):
            self.publish(UNKNOWN, text, "データ（", data(*days))
        self.publish(UNKNOWN, "公表日 2026-12-04", "1111 の公表日（2026-12-04）が、データ（2026-11-13）と違う", data("2026-11-13"))
        self.publish(UNKNOWN, "公表日 2026-12-11", "別の書き方", data("2026-12-11"))
        self.publish(KEPT, "公表日 2026-08-25 / 2026-11-13", data=data("2026-11-13", "2026-08-25"))
        # Reported next to the other problems of the candidate too.
        wrong = FOCUS.replace("公表日 2026-11-13", "公表日 2026-11-12")
        self.focus(BROKEN, wrong.replace("何が変わったか", "x"), "データ（2026-11-13）と違う", data("2026-11-13"))
        self.focus(UNKNOWN, wrong.replace("何が変わったか", "変化"), "データ（2026-11-13）と違う", data("2026-11-13"))
        # Not compared: no dataset of the same day.
        self.publish(KEPT, "公表日 2026-11-12", data=dataset(as_of="2026-12-09"))

    def test_publication_date_that_the_dataset_cannot_confirm(self) -> None:
        for candidates in (None, [], [{"security_code": "222A"}], [{"security_code": "1111", "evidence_sources": "x"}],
                           [{"security_code": "1111", "evidence_sources": [1]}], [{"security_code": "1111", "evidence_sources": published("x")}],
                           [{"security_code": "1111", "evidence_sources": published(20261113)}]):
            self.publish(UNKNOWN, "公表日 2026-11-13", "データ（読めない）", dataset(candidates=candidates))
        for evidence in ([{"dates": None}], [{"dates": "x"}], [{}]):
            self.publish(UNKNOWN, "公表日 2026-11-13", "データ（不明）", dataset(candidates=[{"security_code": "1111", "evidence_sources": evidence}]))

    # ── #1477: three ways of writing that were read as kept ──

    def test_plan_word_after_the_date(self) -> None:
        for data in ("none", dataset()):
            for text in ("公表日は2026-11-13以降の予定", "公表日 11/13 予定", "公表日 2026-11-13（予定）"):
                self.publish(UNKNOWN, text, "公表日 は、別の書き方", data)
        # A plan after the end of the sentence or the clause is another matter.
        for text in ("公表日 2026-11-13、次回の決算は予定どおり", "公表日 2026-11-13。次の決算発表の予定は 2027-02-10"):
            self.publish(KEPT, text, data=dataset())

    def test_one_date_is_not_both_dates(self) -> None:
        without = FOCUS.replace("  - 確認日 2026-12-04\n", "")
        for text in ("公表日 2026-11-13 確認済み", "公表日 11/13確認済み", "公表日 2026-11-13 に確認した"):
            for data in ("none", dataset()):
                with self.subTest(text=text, data=data):
                    found = self.focus(UNKNOWN, without.replace("公表日 2026-11-13", text), "確認日・公表日 は、別の書き方", data)
                    self.assertNotIn("確認日 がない", "\n".join(found["details"]))
        # Two dates, each with its own label, stay kept.
        for text in ("公表日 2026-11-13、確認日 2026-12-04", "公表日 2026-11-13 確認日 2026-12-04", "公表日 2026-11-13。12/4 確認済み"):
            self.focus(KEPT, without.replace("公表日 2026-11-13", text), data=dataset())
        # 「・」 may list a second 公表日, so the date before 確認済み cannot be told either.
        self.focus(UNKNOWN, without.replace("公表日 2026-11-13", "公表日 2026-11-13・12/4 確認済み"), "確認日・公表日 は、別の書き方")

    def test_both_ends_of_a_range_are_read(self) -> None:
        def data(*days):
            return dataset(candidates=[{"security_code": "1111", "evidence_sources": published(*days)}])

        for text in ("公表日 2026-11-13〜2026-11-20", "公表日 11/13～11/20", "公表日 11/13~11/20", "公表日 2026-11-13から2026-11-20"):
            self.publish(UNKNOWN, text, "1111 の公表日（2026-11-13・2026-11-20）が、データ（2026-11-13）と違う", data("2026-11-13"))
            self.publish(KEPT, text, data=data("2026-11-13", "2026-11-20"))
        # An end after the report is not a publication date.
        self.publish(UNKNOWN, "公表日 2026-11-13〜2026-12-11", "公表日 は、別の書き方", data("2026-11-13"))

    def test_unclear_layouts(self) -> None:
        self.focus(UNKNOWN, FOCUS.replace("1111 架空電機", "1111 架空電機、222A 架空"), "まとめて書かれていて")
        self.focus(UNKNOWN, FOCUS + "- 参考として（222A）も見る".replace("（222A）", " 222A "), "222A が候補として")
        self.focus(UNKNOWN, FOCUS + "- 参考 222A/333A\n", "333A が候補として")
        self.focus(UNKNOWN, FOCUS + "- 参考 ２２２Ａ\n", "222A が候補として")
        self.focus(UNKNOWN, FOCUS.replace("受注への寄与", "222A 架空との関係"), "222A が候補として")
        self.focus(UNKNOWN, "| 銘柄 | 何が変わったか |\n|---|---|\n| 1111 | x |", "表やコード")
        self.focus(UNKNOWN, FOCUS + "| 銘柄 |\n|---|\n| 222A |", "表やコード")
        self.focus(UNKNOWN, "- 架空電機を見る", "候補が見つからない")
        self.expect(UNKNOWN, 3, report_text().split("## 次回確認時")[0], detail="途中で切れている")
        self.expect(UNKNOWN, 3, report_text(focus="  "), detail="中身がない")
        self.expect(UNKNOWN, 3, report_text() + "\n## 注目銘柄\n" + FOCUS, detail="2回ある")
        self.expect(UNKNOWN, 3, report_text().replace(FOCUS_TITLE, "## ほか"), detail="見出しがない")

    def test_name_only_candidate_needs_the_dataset(self) -> None:
        focus = FOCUS + "- 架空候補化学工業\n"
        self.focus(KEPT, focus)  # the reason says that only codes were counted
        self.assertIn("銘柄コードで数えた", self.focus(KEPT, focus)["reason"])
        self.focus(UNKNOWN, focus, "4444 が候補として", dataset())
        self.focus(KEPT, focus, data=dataset(as_of="2026-12-09"))
        both = [{"security_code": "1111", "company_name": "架空電機", "evidence_sources": published("2026-11-13")}, {"security_code": "222A", "company_name": "別会社"}]
        self.focus(KEPT, FOCUS + "- 架空電機の件は上のとおり\n", data=dataset(candidates=both))

    def test_years_and_amounts_are_not_candidates(self) -> None:
        self.focus(KEPT, FOCUS + "- 2026 年度の計画\n- 2026-12-10 の発表\n- 6000億円の受注、5000 円、1,234 件\n")

    def test_company_names_that_look_like_units(self) -> None:
        for name in ("日架空", "千架空銀行", "百架空銀行", "年架空", "株式会社架空", "万架空", "人架空"):
            with self.subTest(name=name):
                self.focus(KEPT, FOCUS.replace("架空電機", name), "候補1件")
        for name in ("日架空", "千架空銀行", "株式会社架空"):
            with self.subTest(name=name):
                self.focus(KEPT, FOCUS.replace("1111 架空電機", "1111" + name), "候補1件")

    def test_no_candidate(self) -> None:
        self.focus(KEPT, "今日の検証済み注目銘柄は未確定", "候補を挙げていない")
        self.focus(KEPT, "「データ不足のため判断保留」", "候補を挙げていない")
        self.focus(UNKNOWN, "今日の検証済み注目銘柄は未確定\n- 架空電機は参考")
        self.focus(UNKNOWN, "今日の検証済み注目銘柄は未確定（222A を除く）")


class DatasetTest(Base):
    def test_without_a_dataset_of_the_same_day(self) -> None:
        for number in (4, 5, 6):
            self.expect(UNKNOWN, number, report_text(), detail="データを渡していない")
            self.expect(UNKNOWN, number, report_text(), dataset(as_of="2026-12-09"), "違う")
            self.expect(UNKNOWN, number, report_text(day="2026-12-09"), dataset(), "分からない")  # file name differs
            self.expect(UNKNOWN, number, report_text(day="x"), dataset(), "分からない", name="report.md")
            for broken in (None, [], "x", {}, dataset(as_of=20261210), dataset(as_of="2026-13-40")):
                self.expect(UNKNOWN, number, report_text(), broken)

    def test_mornings_the_rule_does_not_apply_to(self) -> None:
        for number in (4, 5):
            self.expect(UNKNOWN, number, report_text(), dataset("OK"), "当てはまらない")
            for rows in (None, [], "x", [None], [{"name": "portfolio"}], [{"name": "portfolio", "status": ["STALE"]}],
                         [{"name": "portfolio", "status": "NEW"}],
                         [{"name": "portfolio", "status": "OK"}, {"name": "portfolio", "status": "NEW"}]):
                self.expect(UNKNOWN, number, report_text(), dataset(source_status=rows), "分からない")
        mixed = [{"name": "portfolio", "status": status, "as_of": "2026-08-08"} for status in ("OK", "STALE")]
        self.expect(KEPT, 4, report_text(), dataset(source_status=mixed))
        for status in checker.OLD_STATUSES:
            self.expect(KEPT, 4, report_text(), dataset(status))

    def test_broken_section(self) -> None:
        for number in (4, 5, 6):
            self.expect(UNKNOWN, number, report_text().replace(HOLDINGS, "## ほか"), dataset(), "見出しがない")
            self.expect(UNKNOWN, number, report_text(holdings=""), dataset(), "中身がない")
            self.expect(UNKNOWN, number, report_text().split("## リスク要因")[0], dataset(), "途中で切れている")


class HoldSentenceTest(Base):
    def check(self, result: str, holdings: str, data=None, detail: str = "") -> None:
        self.expect(result, 4, report_text(holdings=holdings), data or dataset(), detail)

    def test_sentence_and_date(self) -> None:
        self.check(KEPT, HOLD)
        self.check(KEPT, f"- **{HOLD}**\n- 半導体")
        self.check(KEPT, HOLD.replace("2026-08-08", "2026/8/8"))
        self.check(BROKEN, "- 半導体", detail="文がない")
        self.check(BROKEN, HOLD + "\n" + HOLD, detail="2回")
        self.check(BROKEN, HOLD + HOLD, detail="2回")
        for wrong in ("2026-08-09", "2025-08-08", "8/8", "日は不明"):
            self.check(BROKEN, HOLD.replace("2026-08-08", wrong).replace("最終確認 日", "最終確認日"), detail="2026-08-08")
        self.check(BROKEN, "保有への影響は判断保留。2026-08-08", detail="最終確認日")
        self.check(UNKNOWN, "データ不足のため判断保留", detail="決めた文ではない")

    def test_unknown_date(self) -> None:
        rows = [{"name": "portfolio", "status": "MISSING", "as_of": None}]
        unknown = HOLD.replace("最終確認 2026-08-08", "最終確認日は不明")
        self.check(KEPT, unknown, dataset(source_status=rows))
        self.check(BROKEN, HOLD, dataset(source_status=rows), "不明")
        for as_of in ("x", 20260808, ["2026-08-08"]):
            self.check(UNKNOWN, HOLD, dataset(source_status=[{**rows[0], "as_of": as_of}]), "読めない")
        self.check(UNKNOWN, HOLD, dataset(source_status=[rows[0], {**rows[0], "as_of": "x"}]), "読めない")
        self.check(UNKNOWN, HOLD, dataset(source_status=[rows[0], {**rows[0], "as_of": "2026-08-08"}]), "読めない")


class HoldingNameTest(Base):
    def check(self, result: str, holdings: str, data=None, detail: str = "") -> None:
        self.expect(result, 5, report_text(holdings=holdings), data or dataset(), detail)

    def test_held_only(self) -> None:
        self.check(KEPT, HOLD)
        self.check(BROKEN, "- 2222 に追い風", detail="2222")
        self.check(BROKEN, "- 架空電機（２２２２）", detail="2222")
        self.check(BROKEN, "- 架空ホールド工業に追い風", detail="2222")
        # Written outside the section: not this rule.
        self.expect(KEPT, 5, report_text(summary="- 2222 架空ホールド工業"), dataset())

    def test_found_even_when_the_section_was_cut_off(self) -> None:
        text = report_text(holdings="- 2222 に追い風").split("## リスク要因")[0]
        self.expect(BROKEN, 5, text, dataset())

    def test_codes_written_side_by_side(self) -> None:
        for text in ("2222/3333 は影響", "3333/2222", "3333,2222", "2222,3333", "278A/2222/3333", "2222,278A", "3333／2222", "3333・2222"):
            self.check(BROKEN, text, detail="2222")

    def test_margin_is_excluded(self) -> None:
        self.check(KEPT, "- 3333 架空マージン製作所")

    def test_left_to_a_person(self) -> None:
        self.check(UNKNOWN, "- 4444 架空候補化学工業", detail="候補などとしても")
        self.check(UNKNOWN, "- 架空ホールに追い風", detail="別の語かもしれない")
        short = dataset(portfolio={"positions": [{"security_code": "7777", "security_name": "北極星座"}]})
        self.check(UNKNOWN, "- 北極星座が見える", short, "別の語かもしれない")
        self.check(UNKNOWN, "- 星が出る", detail="別の語かもしれない")
        self.check(UNKNOWN, "- 2222 に追い風", dataset(candidates=None), "候補などとしても")
        watch = dataset()
        watch["watchlist"]["items"][0]["reasons"].append("OWNER_PICK")
        self.check(UNKNOWN, "- 2222", watch, "候補などとしても")

    def test_numbers_are_not_codes(self) -> None:
        for text in ("2222円", "2,222", "12222", "2222億円", "1.2222", "2222.5", "data/2222_x.md", "data/2222.md"):
            self.check(KEPT, text)
        # Cannot be told apart from a number: a person has to read it.
        for text in ("2222株", "2222-01", "2222-3333", "2222/12/01", "2222,000"):
            self.check(UNKNOWN, text, detail="別の語かもしれない")
        year = dataset(portfolio={"positions": [{"security_code": "2026", "security_name": "架空イヤー商事"}]})
        self.check(UNKNOWN, "2026 の見通し", year, "別の語かもしれない")

    def test_group_names_are_shortened(self) -> None:
        data = dataset(portfolio={"positions": [{"security_code": "6666", "security_name": "カクウグループ"}]})
        self.check(UNKNOWN, "- カクウに追い風", data, "別の語かもしれない")
        self.check(BROKEN, "- ｶｸｳｸﾞﾙｰﾌﾟに追い風", data, "6666")

    def test_unreadable_data(self) -> None:
        for changes in ({"portfolio": None}, {"portfolio": {"positions": None}}, {"portfolio": {"positions": [None]}},
                        {"portfolio": {"positions": [{"security_name": "x"}]}}, {"watchlist": None}, {"watchlist": {"items": "x"}},
                        {"watchlist": {"items": [{"security_code": "1", "reasons": "HOLDING"}]}},
                        {"watchlist": {"items": [{"reasons": ["HOLDING"]}]}},
                        {"watchlist": {"items": [*dataset()["watchlist"]["items"], {"reasons": ["HOLDING"]}]}}):
            with self.subTest(changes=changes):
                self.check(UNKNOWN, HOLD, dataset(**changes), "読めない")
        self.check(KEPT, HOLD, dataset(portfolio={"positions": []}))
        watch_only = dataset(portfolio={"positions": []})
        self.check(BROKEN, "- 2222", watch_only)


class MarginDateTest(Base):
    def check(self, result: str, holdings: str, data=None, detail: str = "") -> None:
        self.expect(result, 6, report_text(holdings=holdings), data or dataset(), detail)

    def test_dates(self) -> None:
        self.check(KEPT, HOLD, detail="挙げていない")
        for day in ("2026-12-01", "2026/12/1", "2026年12月1日", "12/1", "12月1日"):
            self.check(KEPT, f"- 3333 の信用建玉（{day} 時点）", detail="1か所")
        for day in ("2026-12-02", "2025-12-01", "11/1", "112/1", ""):
            self.check(BROKEN, f"- 3333 の信用建玉（{day}）", detail="2026-12-01")
        for codes in ("3333/6504", "6504/3333", "6504,3333"):
            self.check(BROKEN, f"- {codes} の信用建玉", detail="3333")
            self.check(KEPT, f"- {codes} の信用建玉（2026-12-01 時点）", detail="1か所")
        self.check(BROKEN, "- 信用建玉（2026-12-01）\n  - 架空マージン製作所", detail="3333")
        self.check(KEPT, "- 3333 の信用建玉（2026-12-01）", dataset("OK"))  # any morning

    def test_left_to_a_person(self) -> None:
        self.check(UNKNOWN, "- 3333 は 2026-12-01 に協定を発表", detail="建玉の日付か分からない")
        self.check(UNKNOWN, "- 架空マージンに追い風", detail="別の語かもしれない")
        for as_of in (None, "2026-12-01", {}, {"MARGIN": "x"}):
            items = [{"security_code": "3333", "reasons": ["MARGIN"], "as_of": as_of}]
            self.check(UNKNOWN, "- 3333 の信用建玉", dataset(watchlist={"items": items}), "データに建玉の日付がない")
        self.check(UNKNOWN, HOLD, dataset(watchlist={"items": [1]}), "読めない")


class CommandTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.report = self.write("2026-12-10.md", report_text())
        self.data = self.write("data.json", json.dumps(dataset()))

    def write(self, name: str, text: str) -> str:
        (self.root / name).write_text(text, encoding="utf-8")
        return str(self.root / name)

    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_text_starts_with_the_note(self) -> None:
        code, out, _ = self.run_main("--report", self.report, "--dataset", self.data)
        self.assertEqual(0, code)
        self.assertEqual("書き方の確認で、内容の正しさは確かめていない", out.split("\n")[0])
        self.assertIn(f"{self.report}（2026-12-10）", out)
        self.assertEqual(6, out.count(f": {KEPT}（"))

    def test_json_and_several_reports(self) -> None:
        other = self.write("2026-12-09.md", report_text(day="2026-12-09", summary="STALE"))
        for args in (["--report", self.report, other], ["--report", self.report, "--report", other]):
            code, out, _ = self.run_main(*args, "--dataset", self.data, "--format", "json")
            payload = json.loads(out)
            self.assertEqual((0, NOTE), (code, payload["note"]))
            self.assertEqual([self.report, other], [row["report"] for row in payload["reports"]])
            self.assertEqual(["2026-12-10", "2026-12-09"], [row["date"] for row in payload["reports"]])
            self.assertEqual([1, 2, 3, 4, 5, 6], [row["id"] for row in payload["reports"][0]["items"]])
            self.assertEqual([KEPT, BROKEN, KEPT, UNKNOWN, UNKNOWN, UNKNOWN],
                             [row["result"] for row in payload["reports"][1]["items"]])

    def test_broken_rules_do_not_fail_the_command(self) -> None:
        self.assertEqual(0, self.run_main("--report", self.write("x.md", ""))[0])
        self.assertEqual(0, self.run_main("--report", self.report, "--dataset", self.write("n.json", "null"))[0])

    def test_unreadable_input(self) -> None:
        missing = str(self.root / "none")
        (self.root / "binary.md").write_bytes(b"\xff\xfe\x00")
        for bad in (missing, str(self.root / "binary.md"), str(self.root)):
            code, out, err = self.run_main("--report", bad, self.report)
            self.assertEqual(2, code)
            self.assertIn(bad, err)
            self.assertIn(self.report, out)  # the readable one is still checked
        for bad in (missing, self.write("bad.json", "{")):
            code, out, err = self.run_main("--report", self.report, "--dataset", bad)
            self.assertEqual(2, code)
            self.assertIn(bad, err)
            self.assertEqual(3, out.count(f": {UNKNOWN}（データを渡していない"))

    def test_nothing_is_written_or_sent(self) -> None:
        before = {path: path.read_bytes() for path in self.root.iterdir()}
        blocked = AssertionError("must not be called")
        with mock.patch("socket.socket", side_effect=blocked), mock.patch.object(Path, "write_text", side_effect=blocked):
            self.assertEqual(0, self.run_main("--report", self.report, "--dataset", self.data)[0])
        self.assertEqual(before, {path: path.read_bytes() for path in self.root.iterdir()})


if __name__ == "__main__":
    unittest.main()
