"""#1461: 朝のレポートの日別ページに、候補を見る理由をデータのまま日本語の見出しで出す。

担当: 🪐ソラ
"""
from __future__ import annotations

import copy
import html
import importlib.util
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "build_ai_morning_reports_1461", ROOT / ".github" / "pages" / "build_ai_morning_reports.py"
)
assert SPEC and SPEC.loader
PAGES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PAGES)

DAY = "2026-12-10"
TITLE = "候補と見る理由（データから）"
LEAD = "調べる順の目安です。買い候補の順位でも、今の保有でもありません。"
UNVERIFIED = "当日時点の検証済み注目銘柄は未確定"
REPORT = "# AI Morning Report\n\n## 市場概況\n- 横ばい\n\n## 注目銘柄\n- AIのメモ\n\n## 次回確認時に見る条件\n- 決算\n"
REASON = (
    "investment_relevance 85 — 受注が続いている。ただし売上に結び付くかは未確認。; "
    "change_signal 70.5 — 売上高 2,294百万円（+84.0%）; 営業利益は赤字。; "
    "theme_relevance 100 — 防衛ドローン"
)


def _row(code="6232", name="ACSL", rank=1, **extra):
    return {
        "security_code": code,
        "company_name": name,
        "rank": rank,
        "status": "NOT_STARTED",
        "total_priority": 82.86,
        "selection_reason": REASON,
        "last_researched_at": None,
        "evidence_as_of": "2026-12-04",
        "evidence_has_undated": False,
        **extra,
    }


def _dataset(*rows, status="OK", as_of=DAY, earnings=()):
    return {
        "as_of": as_of,
        "source_status": [{"name": "market", "status": "STALE"}, {"name": "candidates", "status": status}],
        "candidates": list(rows),
        "events": {"earnings": list(earnings)},
    }


def _section(dataset, day=DAY):
    return PAGES.candidate_reasons_section(dataset, day)


def _items(section):
    """[(heading, [(label, text), ...]), ...] as the reader sees them."""
    return [
        (html.unescape(heading), [(dt, html.unescape(dd)) for dt, dd in re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", body)])
        for heading, body in re.findall(r"<article[^>]*><h4>(.*?)</h4><dl>(.*?)</dl></article>", section)
    ]


def _build(dataset_text, days=(DAY,)):
    """Run the real build() in a temporary tree. ``dataset_text=None`` means no file."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "reports").mkdir()
        (root / "diag").mkdir()
        for day in days:
            (root / "reports" / f"{day}.md").write_text(REPORT, encoding="utf-8")
        dataset = root / "morning-dataset.json"
        if dataset_text is not None:
            dataset.write_bytes(dataset_text if isinstance(dataset_text, bytes) else dataset_text.encode())
        with (
            patch.object(PAGES, "REPORT_DIR", root / "reports"),
            patch.object(PAGES, "DIAG_DIR", root / "diag"),
            patch.object(PAGES, "SITE", root / "site"),
            patch.object(PAGES, "MORNING_DATASET", dataset),
        ):
            PAGES.build()
        base = root / "site" / "reports" / "morning"
        return {
            **{day: (base / day / "index.md").read_text(encoding="utf-8") for day in days},
            "index": (base / "index.md").read_text(encoding="utf-8"),
        }


class PageTests(unittest.TestCase):
    def test_default_dataset_is_the_published_one(self):
        self.assertEqual(ROOT / "data/generated/public/morning-dataset.json", PAGES.MORNING_DATASET)

    def test_reasons_come_before_the_notice_and_the_ai_memo(self):
        page = _build(json.dumps(_dataset(_row())))[DAY]
        order = [page.index(text) for text in ("## 注目銘柄", TITLE, LEAD, "6232 ACSL", UNVERIFIED, "AIのメモ", "## 次回確認時")]
        self.assertEqual(sorted(order), order)
        # Markdown needs a blank line to leave the HTML block.
        self.assertIn("</section>\n\n> **" + UNVERIFIED, page)
        self.assertIn("## 注目銘柄\n\n<section", page)

    def test_only_the_page_of_the_same_day(self):
        pages = _build(json.dumps(_dataset(_row())), days=("2026-12-09", DAY, "2026-12-11"))
        self.assertIn(TITLE, pages[DAY])
        for other in ("2026-12-09", "2026-12-11", "index"):
            self.assertNotIn(TITLE, pages[other])
        without = _build(None, days=("2026-12-09", DAY, "2026-12-11"))
        for same in ("2026-12-09", "2026-12-11", "index"):
            self.assertEqual(without[same], pages[same])

    def test_missing_or_broken_file_changes_nothing_and_does_not_stop_the_build(self):
        baseline = _build(None)
        self.assertIn(UNVERIFIED, baseline[DAY])
        for text in ("", "{", "[]", "null", "1", b"\xff\xfe", "[" * 100_000, json.dumps({"as_of": DAY})):
            with self.subTest(text=text[:10]):
                self.assertEqual(baseline, _build(text))

    def test_report_without_the_section_is_left_alone(self):
        text = "# AI Morning Report\n\n## 市場概況\n- 横ばい\n"
        self.assertEqual(text, PAGES.annotate_watch_section(text, {}, DAY, _dataset(_row())))

    def test_verified_focus_is_not_touched(self):
        focus = {
            "candidate_focus": {
                "as_of": DAY,
                "verified_focus_available": True,
                "verified_candidates": [{"security_code": "4063", "company_name": "信越化学工業"}],
            }
        }
        page = PAGES.annotate_watch_section(REPORT, focus, DAY, _dataset(_row()))
        self.assertIn("検証済み・投資推奨ではありません）: 4063 信越化学工業", page)
        self.assertNotIn("6232", page.split("</section>")[1])


class SelectionTests(unittest.TestCase):
    def _codes(self, dataset):
        return [heading.split()[0] for heading, _ in _items(_section(dataset))]

    def test_at_most_five_in_rank_order(self):
        rows = [_row(f"100{n}", f"会社{n}", rank=n) for n in (6, 3, 1, 5, 2, 4)]
        self.assertEqual(["1001", "1002", "1003", "1004", "1005"], self._codes(_dataset(*rows)))

    def test_rows_without_rank_or_priority_are_skipped(self):
        bad = [{"rank": v} for v in (None, 0, -1, 1.5, True, "1", float("nan"), float("inf"))]
        bad += [{"total_priority": v} for v in (None, True, "80", float("nan"), float("inf"), 10**400)]
        for extra in bad:
            with self.subTest(extra=str(extra)[:40]):
                self.assertEqual(["7011"], self._codes(_dataset(_row(**extra), _row("7011", "三菱重工業", rank=2))))
                self.assertEqual("", _section(_dataset(_row(**extra))))

    def test_no_section_when_candidates_are_not_ok(self):
        for status in ("PARTIAL", "STALE", "MISSING", "ok", None):
            self.assertEqual("", _section(_dataset(_row(), status=status)))
        conflicting = _dataset(_row())
        conflicting["source_status"].append({"name": "candidates", "status": "STALE"})
        self.assertEqual("", _section(conflicting))
        self.assertEqual("", _section({**_dataset(_row()), "source_status": []}))

    def test_no_section_for_nothing_to_show(self):
        self.assertEqual("", _section(_dataset()))
        for dataset in (None, [], {}, {**_dataset(), "candidates": None}, _dataset("x", None, 1)):
            self.assertEqual("", _section(dataset))

    def test_day_must_be_the_dataset_day_and_a_real_date(self):
        self.assertEqual("", _section(_dataset(_row()), "2026-12-09"))
        self.assertEqual("", _section(_dataset(_row(), as_of=None)))
        self.assertEqual("", _section(_dataset(_row(), as_of="2026-13-40"), "2026-13-40"))

    def test_row_without_a_security_code_is_skipped(self):
        for code in (None, "", 6232, "62321", "<b>"):
            self.assertEqual("", _section(_dataset(_row(code))))

    def test_name_is_not_repeated_when_it_is_only_the_code(self):
        for name in ("278A", "", None):
            self.assertEqual("278A", _items(_section(_dataset(_row("278A", name))))[0][0])


class ReasonTests(unittest.TestCase):
    def _reason(self, text):
        return _items(_section(_dataset(_row(selection_reason=text))))[0][1][:-1]  # without the evidence date

    def test_split_by_signal_without_changing_the_text(self):
        self.assertEqual(
            [
                ("見る理由", "受注が続いている。ただし売上に結び付くかは未確認。"),
                ("変わったこと", "売上高 2,294百万円（+84.0%）; 営業利益は赤字。"),
                ("テーマ", "防衛ドローン"),
            ],
            self._reason(REASON),
        )

    def test_all_five_labels(self):
        labels = {
            "investment_relevance": "見る理由",
            "change_signal": "変わったこと",
            "theme_relevance": "テーマ",
            "valuation_interest": "割安さ",
            "research_gap": "調べ足りない点",
        }
        for name, label in labels.items():
            self.assertEqual([(label, "本文")], self._reason(f"{name} 50 — 本文"))

    def test_not_split_inside_the_text(self):
        for body in (
            "A; B; C",
            "A;change_signal 5 — B",
            "A change_signal 5 — B",
            "A; change_signal — B",
            "A; change_signal 5回 — B",
            "A; unknown_signal 5 — B",
        ):
            self.assertEqual([("見る理由", body)], self._reason(f"investment_relevance 85 — {body}"))

    def test_unknown_shape_is_shown_whole(self):
        for text in (
            "RESEARCH_INDEX: Company Research exists",
            "前置き; change_signal 5 — B",
            "評価可能なシグナルなし",
            "investment_relevance 高い — A",
        ):
            self.assertEqual([("見る理由", text)], self._reason(text))

    def test_signal_without_text_and_missing_reason(self):
        self.assertEqual(
            [("変わったこと", "説明の記録がありません"), ("テーマ", "T")], self._reason("change_signal 5; theme_relevance 6 — T")
        )
        self.assertEqual([("見る理由", "説明の記録がありません")], self._reason("investment_relevance 5"))
        for text in (None, "", " ", 5):
            self.assertEqual([("見る理由", "理由の記録がありません")], self._reason(text))

    def test_scores_and_internal_names_are_not_shown(self):
        section = _section(_dataset(_row()))
        for text in ("82.86", " 85", "70.5", "NOT_STARTED", "investment_relevance", "change_signal", "theme_relevance",
                     "total_priority", "rank", "last_researched_at", "evidence_as_of", "null", "None"):
            self.assertNotIn(text, section)

    def test_outside_text_cannot_break_the_page(self):
        hostile = "<script>x</script> & \"q\" {{ page.title }} {% raw %} a|b **c** _d_ `e` [f](g) ~~h~~ \\i $j$\n\n## k\n---"
        dataset = _dataset(
            _row(name=hostile, selection_reason=f"change_signal 5 — {hostile}"),
            _row("7011", hostile, rank=2, selection_reason=hostile),
            earnings=[{"security_code": "6232", "date": DAY, "title": hostile}],
        )
        section = _section(dataset)
        shown = " ".join(hostile.split())
        cards = _items(section)
        self.assertEqual([f"6232 {shown}", f"7011 {shown}"], [heading for heading, _ in cards])
        self.assertEqual(("変わったこと", shown), cards[0][1][0])
        self.assertEqual(("決算の予定", f"{DAY} {shown}"), cards[0][1][-1])
        for char in "{}|*`[]\\~":
            self.assertNotIn(char, section)
        self.assertNotIn("<script", section)
        self.assertNotIn("_d_", section)
        self.assertNotIn("\n\n", section.rstrip("\n"))  # a blank line could end the HTML block
        self.assertIn("mathjax_ignore", section)


class EvidenceAndEarningsTests(unittest.TestCase):
    def _last(self, dataset):
        return dict(_items(_section(dataset))[0][1])

    def test_evidence_date(self):
        for value, undated, expected in (
            ("2026-12-04", False, "2026-12-04（6日前）"),
            (DAY, False, "2026-12-10（当日）"),
            ("2026-12-04", True, "2026-12-04（6日前）。日付のない根拠を含む"),
            (None, False, "確認日は不明"),
            (None, True, "確認日は不明。日付のない根拠を含む"),
            ("2026-12-04", "true", "2026-12-04（6日前）"),
            ("2026-12-11", False, "確認日は不明"),  # a date after the dataset is not a confirmation
            ("2026-02-30", False, "確認日は不明"),
            ("2026-12-04T00:00:00Z", False, "確認日は不明"),
            (20261204, False, "確認日は不明"),
        ):
            with self.subTest(value=value, undated=undated):
                row = _row(evidence_as_of=value, evidence_has_undated=undated)
                self.assertEqual(expected, self._last(_dataset(row))["根拠の確認日"])

    def test_upcoming_earnings_of_the_same_code(self):
        event = {"security_code": "6232", "date": "2026-12-15", "title": "第3四半期決算発表"}
        self.assertEqual("2026-12-15 第3四半期決算発表", self._last(_dataset(_row(), earnings=[event]))["決算の予定"])
        self.assertIn("決算の予定", self._last(_dataset(_row(), earnings=[{**event, "date": DAY}])))

    def test_several_earnings_are_in_date_order(self):
        events = [{"security_code": "6232", "date": d, "title": "決算"} for d in ("2027-02-10", "2026-12-15")]
        items = _items(_section(_dataset(_row(), earnings=events)))[0][1]
        self.assertEqual(["2026-12-15 決算", "2027-02-10 決算"], [text for label, text in items if label == "決算の予定"])

    def test_nothing_is_written_without_a_schedule(self):
        event = {"security_code": "6232", "date": "2026-12-15", "title": "決算"}
        for change in ({"date": "2026-12-09"}, {"security_code": "7011"}, {"date": None}, {"title": ""}, {"title": None}):
            with self.subTest(change=change):
                section = _section(_dataset(_row(), earnings=[{**event, **change}]))
                self.assertIn(TITLE, section)
                self.assertNotIn("予定", section)
        for events in (None, [], {}, {"earnings": None}, {"earnings": ["x"]}):
            dataset = copy.deepcopy(_dataset(_row()))
            dataset["events"] = events
            self.assertNotIn("予定", _section(dataset))


if __name__ == "__main__":
    unittest.main()
