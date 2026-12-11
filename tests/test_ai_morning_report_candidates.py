"""#1461: 朝のレポートの日別ページに、候補を見る理由をデータのまま日本語の見出しで出す。

#1480: 確認日（Lab）と公表日を分け、断り書きを直し、「変わったこと」「テーマ」を折りたたむ。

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
PARTIAL = "。日付のある根拠のうち最新"  # #1484
LEAD = "調べる順の目安です。買い候補の順位ではありません。保有の記述は記録した時点のもので、今の保有は確かめていません。"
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


def _text(markup):
    """Text as the reader sees it: tags (for example the no-wrap date span) removed."""
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


def _pairs(body):
    return [(dt, _text(dd)) for dt, dd in re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", body)]


def _items(section):
    """[(heading, [(label, text), ...]), ...] as the reader sees them, open items first, then folded ones."""
    return [(_text(heading), _pairs(body)) for heading, body in re.findall(r"<article[^>]*><h4>(.*?)</h4>(.*?)</article>", section)]


def _cards(section):
    """[(open pairs, folded pairs, summary or None), ...] (#1480)."""
    out = []
    for body in re.findall(r"<article[^>]*>(.*?)</article>", section):
        opened, _, folded = body.partition('<details class="codex-disclosure">')
        summary = re.search(r"<summary>(.*?)</summary>", folded)
        out.append((_pairs(opened), _pairs(folded), summary.group(1) if summary else None))
    return out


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
        # Only the signal labels (#1480: the date rows sit between the open and the folded reasons).
        signals = set(PAGES.SIGNAL_LABELS.values())
        return [item for item in _items(_section(_dataset(_row(selection_reason=text))))[0][1] if item[0] in signals]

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
        # #1480: "変わったこと" is folded after the open items, so look it up by label.
        opened, folded, _ = _cards(section)[0]
        self.assertEqual([("変わったこと", shown)], folded)
        self.assertEqual(("決算の予定", f"{DAY} {shown}"), opened[-1])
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
                self.assertEqual(expected, self._last(_dataset(row))["確認日（Lab）"])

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


class DisclosedDateTests(unittest.TestCase):
    """#1480 仕様1: 公表日はページの日以前で最も新しい disclosed_at だけ。"""

    def _shown(self, *dates, extra_sources=()):
        sources = [{"source": "NEWS_THEME", "dates": {"disclosed_at": d, "updated_at": "2026-12-04"}} for d in dates]
        row = _row(evidence_sources=sources + list(extra_sources))
        return dict(_items(_section(_dataset(row)))[0][1])

    def test_past_only(self):
        self.assertEqual("2026-11-13", self._shown("2026-07-30", "2026-11-13", "2026-10-01")["公表日"])

    def test_past_and_future(self):
        # #1484 仕様1: 未来の日付は使えない根拠なので、添え書きが付く（以前は日付だけ）。
        self.assertEqual(f"2026-11-13{PARTIAL}", self._shown("2026-12-11", "2026-11-13", "2027-01-05")["公表日"])

    def test_page_day_itself_counts(self):
        self.assertEqual(DAY, self._shown(DAY, "2026-11-13")["公表日"])

    def test_future_only(self):
        self.assertEqual("公表日は不明", self._shown("2026-12-11", "2027-02-10")["公表日"])

    def test_none(self):
        self.assertEqual("公表日は不明", self._shown()["公表日"])
        undated = {"source": "OWNER_PICK", "observed_at": None, "date_state": "UNDATED", "dates": {}}
        self.assertEqual("公表日は不明", self._shown(extra_sources=[undated])["公表日"])
        for sources in (None, "x", [], {}, ["x", 1, None], [{"dates": None}], [{"dates": ["2026-11-13"]}]):
            with self.subTest(sources=sources):
                self.assertEqual("公表日は不明", dict(_items(_section(_dataset(_row(evidence_sources=sources))))[0][1])["公表日"])
        self.assertEqual("公表日は不明", dict(_items(_section(_dataset(_row())))[0][1])["公表日"])

    def test_broken_date_shapes_are_ignored(self):
        broken = ("2026-02-30", "2026-11-13T00:00:00Z", "2026/11/13", "20261113", "", None, 20261113, True)
        self.assertEqual("公表日は不明", self._shown(*broken)["公表日"])
        # #1484 仕様1: 壊れた形の根拠が残るので、添え書きが付く（以前は日付だけ）。
        self.assertEqual(f"2026-07-30{PARTIAL}", self._shown(*broken, "2026-07-30")["公表日"])

    def test_other_dates_are_not_a_disclosure(self):
        other = {"source": "RESEARCH_INDEX", "dates": {"last_researched_at": "2026-12-01", "updated_at": "2026-12-09"}}
        self.assertEqual("公表日は不明", self._shown(extra_sources=[other])["公表日"])

    def test_only_one_date_and_no_count(self):
        section = _section(_dataset(_row(evidence_sources=[
            {"dates": {"disclosed_at": "2026-11-13"}},
            {"dates": {"disclosed_at": "2026-11-06"}},
        ])))
        self.assertEqual(1, section.count("<dt>公表日</dt>"))
        self.assertNotIn("2026-11-06", section)
        self.assertNotIn("件", section)

    def test_confirmed_and_disclosed_are_separate_rows(self):
        items = _items(_section(_dataset(_row(evidence_sources=[{"dates": {"disclosed_at": "2026-07-30"}}]))))[0][1]
        labels = [label for label, _ in items]
        self.assertNotIn("根拠の確認日", labels)
        self.assertEqual(labels.index("確認日（Lab）") + 1, labels.index("公表日"))
        self.assertEqual("2026-12-04（6日前）", dict(items)["確認日（Lab）"])
        self.assertEqual("2026-07-30", dict(items)["公表日"])

    def test_published_dataset_shows_the_newest_past_disclosure(self):
        """今の実データで、上位5件の公表日が evidence_sources の disclosed_at と一致する。"""
        dataset = PAGES.load_morning_dataset()
        day = dataset.get("as_of")
        section = _section(dataset, day)
        if not section:
            self.skipTest("published dataset has no candidate section today")
        as_of = PAGES._iso_date(day)
        for row, (heading, items) in zip(PAGES.ranked_candidates(dataset), _items(section)):
            with self.subTest(code=row["security_code"]):
                self.assertTrue(heading.startswith(row["security_code"]))
                dates = [
                    s["dates"]["disclosed_at"]
                    for s in row.get("evidence_sources") or []
                    if isinstance(s, dict) and isinstance(s.get("dates"), dict)
                    and PAGES._iso_date(s["dates"].get("disclosed_at")) not in (None,)
                    and PAGES._iso_date(s["dates"]["disclosed_at"]) <= as_of
                ]
                # #1484: 日付の使えない根拠が残るときだけ添え書きが付く。
                sources = [s for s in row.get("evidence_sources") or [] if isinstance(s, dict)]
                suffix = PARTIAL if dates and len(dates) < len(sources) else ""
                self.assertEqual(max(dates) + suffix if dates else "公表日は不明", dict(items)["公表日"])



class PartialDisclosureTests(unittest.TestCase):
    """#1484: 公表日の分からない根拠を黙って除かず、日付のある根拠のうち最新だと添える。"""

    def _shown(self, *sources):
        return dict(_items(_section(_dataset(_row(evidence_sources=list(sources)))))[0][1])["公表日"]

    @staticmethod
    def _dated(day):
        return {"source": "NEWS_THEME", "dates": {"disclosed_at": day, "updated_at": "2026-12-04"}}

    def test_all_dated_is_just_the_date(self):
        self.assertEqual("2026-11-13", self._shown(self._dated("2026-07-30"), self._dated("2026-11-13")))
        self.assertEqual(DAY, self._shown(self._dated(DAY)))

    def test_some_without_a_date(self):
        for undated in (
            {"source": "OWNER_PICK", "observed_at": None, "date_state": "UNDATED", "dates": {}},
            {"source": "OWNER_PICK"},
            {"source": "OWNER_PICK", "dates": None},
            {"source": "OWNER_PICK", "dates": ["2026-11-13"]},
            {"source": "OWNER_PICK", "dates": "2026-11-13"},
            {"source": "RESEARCH_INDEX", "dates": {"last_researched_at": "2026-12-01", "updated_at": "2026-12-09"}},
        ):
            with self.subTest(undated=undated):
                self.assertEqual(f"2026-11-13{PARTIAL}", self._shown(self._dated("2026-11-13"), undated))
                self.assertEqual(f"2026-11-13{PARTIAL}", self._shown(undated, self._dated("2026-11-13")))

    def test_some_in_the_future(self):
        self.assertEqual(f"2026-11-13{PARTIAL}", self._shown(self._dated("2026-11-13"), self._dated("2026-12-11")))
        self.assertEqual(f"2026-11-13{PARTIAL}", self._shown(self._dated("2027-01-05"), self._dated("2026-11-13")))

    def test_some_with_a_broken_shape(self):
        for broken in ("2026-02-30", "2026-11-13T00:00:00Z", "2026/11/13", "20261113", "", None, 20261113, True):
            with self.subTest(broken=broken):
                self.assertEqual(f"2026-11-13{PARTIAL}", self._shown(self._dated("2026-11-13"), self._dated(broken)))

    def test_none_usable_stays_unknown(self):
        self.assertEqual("公表日は不明", self._shown(self._dated("2026-12-11"), {"source": "OWNER_PICK", "dates": {}}))
        self.assertEqual("公表日は不明", self._shown(self._dated("2026-02-30")))
        self.assertEqual("公表日は不明", self._shown())
        for sources in (None, "x", {}, 1):
            with self.subTest(sources=sources):
                row = _row(evidence_sources=sources)
                self.assertEqual("公表日は不明", dict(_items(_section(_dataset(row)))[0][1])["公表日"])

    def test_entries_that_are_not_sources_do_not_count(self):
        # list の中の dict でない値は根拠として扱わない（今の読み方 `_dict_rows` のまま）。
        row = _row(evidence_sources=["x", 1, None, self._dated("2026-11-13")])
        self.assertEqual("2026-11-13", dict(_items(_section(_dataset(row)))[0][1])["公表日"])

    def test_no_count_and_the_date_is_kept_whole(self):
        section = _section(_dataset(_row(evidence_sources=[
            self._dated("2026-11-13"), self._dated("2026-11-06"), {"source": "OWNER_PICK", "dates": {}},
        ])))
        self.assertEqual(1, section.count("<dt>公表日</dt>"))
        self.assertNotIn("2026-11-06", section)
        self.assertNotIn("件", section)
        self.assertIn(
            '<dt>公表日</dt><dd><span class="codex-data-date__fact">2026-11-13</span>。日付のある根拠のうち最新</dd>',
            section,
        )

class LeadAndFoldTests(unittest.TestCase):
    """#1480 仕様2・3。"""

    def test_lead_no_longer_contradicts_holding_text(self):
        section = _section(_dataset(_row()))
        self.assertIn(f"<p>{LEAD}</p>", section)
        self.assertNotIn("今の保有でもありません", section)

    def test_only_change_and_theme_are_folded(self):
        reason = (
            "investment_relevance 85 — 見る。; change_signal 70 — 変化。; theme_relevance 100 — 防衛; "
            "valuation_interest 40 — 割安。; research_gap 30 — 未確認。"
        )
        event = {"security_code": "6232", "date": "2026-12-15", "title": "決算"}
        dataset = _dataset(_row(selection_reason=reason, evidence_sources=[{"dates": {"disclosed_at": "2026-11-13"}}]),
                           earnings=[event])
        opened, folded, summary = _cards(_section(dataset))[0]
        self.assertEqual([("変わったこと", "変化。"), ("テーマ", "防衛")], folded)
        self.assertEqual(
            ["見る理由", "割安さ", "調べ足りない点", "確認日（Lab）", "公表日", "決算の予定"], [label for label, _ in opened]
        )
        self.assertEqual("変わったこと・テーマ", summary)

    def test_disclosure_is_closed_and_uses_the_existing_part(self):
        section = _section(_dataset(_row()))
        self.assertEqual(1, section.count('<details class="codex-disclosure">'))
        self.assertNotIn("<details open", section)
        self.assertNotIn(" open", section.split("<details")[1].split(">")[0])
        self.assertIn('<div class="codex-disclosure__body">', section)
        # The section itself is not folded.
        self.assertTrue(section.startswith("<section"))
        self.assertLess(section.index("<h3"), section.index("<details"))

    def test_one_disclosure_per_card(self):
        rows = [_row(f"100{n}", f"会社{n}", rank=n) for n in (1, 2, 3)]
        section = _section(_dataset(*rows))
        for body in re.findall(r"<article[^>]*>(.*?)</article>", section):
            self.assertEqual(1, body.count("<details"))

    def test_summary_names_only_what_is_inside(self):
        self.assertEqual("テーマ", _cards(_section(_dataset(_row(selection_reason="theme_relevance 5 — T"))))[0][2])
        self.assertEqual("変わったこと", _cards(_section(_dataset(_row(selection_reason="change_signal 5 — C"))))[0][2])

    def test_no_disclosure_without_change_or_theme(self):
        for text in ("investment_relevance 85 — A", "RESEARCH_INDEX: Company Research exists", None):
            with self.subTest(text=text):
                section = _section(_dataset(_row(selection_reason=text)))
                self.assertNotIn("<details", section)

    def test_text_is_not_changed_by_folding(self):
        opened, folded, _ = _cards(_section(_dataset(_row())))[0]
        self.assertEqual(
            [
                ("見る理由", "受注が続いている。ただし売上に結び付くかは未確認。"),
                ("変わったこと", "売上高 2,294百万円（+84.0%）; 営業利益は赤字。"),
                ("テーマ", "防衛ドローン"),
            ],
            [opened[0]] + folded,
        )


class DateWrapTests(unittest.TestCase):
    """#1480 仕様4: 日付は既存の .codex-data-date__fact（inline-block）で囲み、CSS は足さない。

    ``.codex-data-date time`` は ``.codex-data-date`` の中でしか効かず、``.watch-card time`` が
    日付を小さなアクセント表示に変えるため、``<time>`` は使わない。
    """

    WRAPPED = '<span class="codex-data-date__fact">{0}</span>'

    def test_dates_in_rows_and_text_are_kept_whole(self):
        reason = "investment_relevance 85 — 2026-11-13 に開示。; change_signal 5 — 前回 2026-08-08 から変化"
        event = {"security_code": "6232", "date": "2026-12-15", "title": "決算 2026-12-15 予定"}
        section = _section(_dataset(_row(selection_reason=reason, evidence_sources=[{"dates": {"disclosed_at": "2026-07-30"}}]),
                                    earnings=[event]))
        for day in ("2026-12-04", "2026-07-30", "2026-12-15", "2026-11-13", "2026-08-08"):
            self.assertIn(self.WRAPPED.format(day), section)
        self.assertEqual(2, section.count(self.WRAPPED.format("2026-12-15")))

    def test_no_time_element_inside_the_card(self):
        # .watch-card time (book.css) would turn the date into a small accent label.
        section = _section(_dataset(_row(selection_reason="investment_relevance 85 — 2026-02-30 と記録")))
        self.assertIn('<span class="codex-data-date__fact">2026-02-30</span>', section)
        self.assertNotIn("<time", section)

    def test_longer_digit_runs_are_not_dates(self):
        section = _section(_dataset(_row(selection_reason="investment_relevance 85 — 12026-11-130 は番号")))
        self.assertIn("12026-11-130 は番号", section)
        self.assertNotIn("codex-data-date__fact\">12026", section)
        self.assertEqual(1, section.count("codex-data-date__fact"))  # only the confirmation date

    def test_existing_class_is_inline_block_and_no_css_is_added(self):
        css = (ROOT / ".github" / "pages" / "design-system.css").read_text(encoding="utf-8")
        self.assertIn(".codex-data-date__fact { display: inline-block; }", css)
        self.assertNotIn("<style", _section(_dataset(_row())))


if __name__ == "__main__":
    unittest.main()
