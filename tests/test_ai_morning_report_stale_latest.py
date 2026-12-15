"""#1579: the morning report list must not show an old newest report as today's."""

from __future__ import annotations

import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / ".github" / "pages" / "build_ai_morning_reports.py"
SPEC = importlib.util.spec_from_file_location("build_ai_morning_reports_stale", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


REPORT = """# 朝の市場レポート

## 市場概況
- 日経225は小動き。

## 今日の戦略
- 様子見を優先する。

## 注目銘柄
- 架空電機
"""

NOTE = "本日（2026-12-15）の朝レポートは生成されていません。以下は 2026-12-11 の内容です。"
TODAY_FOCUS = "注目: 今日の検証済み注目銘柄は未確定（未検証のAI候補メモは詳細ページで確認）"
STALE_HEADING = '最新のレポート<span style="white-space:nowrap;">（本日分は未生成）</span>'
DATED_FOCUS = "注目: 当日時点の検証済み注目銘柄は未確定（未検証のAI候補メモは詳細ページで確認）"
_MISSING = object()


def build_index(report_day: str, dataset: object = _MISSING, *, raw: str | None = None) -> str:
    """Build the list from one synthetic report and a morning dataset in a temp dir.

    ``dataset``: a dict written as JSON, or _MISSING for no file. ``raw`` writes the
    file as given text instead (broken JSON).
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        report_dir, diag_dir, site = root / "reports", root / "diag", root / "site"
        report_dir.mkdir()
        diag_dir.mkdir()
        (report_dir / f"{report_day}.md").write_text(REPORT, encoding="utf-8")
        dataset_path = root / "morning-dataset.json"
        if raw is not None:
            dataset_path.write_text(raw, encoding="utf-8")
        elif dataset is not _MISSING:
            dataset_path.write_text(json.dumps(dataset), encoding="utf-8")
        saved = MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE, MODULE.MORNING_DATASET
        try:
            MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE = report_dir, diag_dir, site
            MODULE.MORNING_DATASET = dataset_path
            MODULE.build()
        finally:
            MODULE.REPORT_DIR, MODULE.DIAG_DIR, MODULE.SITE, MODULE.MORNING_DATASET = saved
        return (site / "reports" / "morning" / "index.md").read_text(encoding="utf-8")


class StaleLatestReportTests(unittest.TestCase):
    def assert_current_display(self, index: str, day: str) -> None:
        self.assertIn('<h2 id="morning-latest">今日まず見る</h2>', index)
        self.assertIn(f"最新レポート {day}", index)
        self.assertIn(TODAY_FOCUS, index)
        self.assertNotIn("本日分は未生成", index)
        self.assertNotIn("朝レポートは生成されていません", index)
        self.assertNotIn(DATED_FOCUS, index)

    def test_older_report_than_dataset_is_marked_as_not_today(self):
        index = build_index("2026-12-11", {"as_of": "2026-12-15"})
        self.assertNotIn("今日まず見る", index)
        self.assertIn(f'<h2 id="morning-latest">{STALE_HEADING}</h2>', index)
        self.assertIn(NOTE, index)
        self.assertIn("最新レポート 2026-12-11", index)
        self.assertIn(DATED_FOCUS, index)
        self.assertNotIn(TODAY_FOCUS, index)
        # The notice is the first line of the card, before the date and the rows.
        card = index[index.index('<a class="content-card"') : index.index("</a>")]
        self.assertLess(card.index(NOTE), card.index("最新レポート 2026-12-11"))
        self.assertLess(card.index(NOTE), card.index("市場: 日経225は小動き。"))
        # Existing body-color token only; no new class.
        self.assertIn(f'<span style="color:var(--ink);">{NOTE}</span>', card)

    def test_stale_heading_keeps_the_bracketed_part_on_one_line(self):
        # #1584: the bracketed part is wrapped so a phone-width heading breaks before it,
        # and the readable text (the accessible name of the section) does not change.
        index = build_index("2026-12-11", {"as_of": "2026-12-15"})
        start = index.index('<h2 id="morning-latest">')
        heading = index[start : index.index("</h2>", start)]
        self.assertIn('<span style="white-space:nowrap;">（本日分は未生成）</span>', heading)
        self.assertNotIn("<wbr>", heading)
        self.assertNotIn("class=", heading)
        self.assertEqual(re.sub(r"<[^>]+>", "", heading), "最新のレポート（本日分は未生成）")

    def test_same_day_report_keeps_current_display(self):
        self.assert_current_display(build_index("2026-12-15", {"as_of": "2026-12-15"}), "2026-12-15")

    def test_report_newer_than_dataset_keeps_current_display(self):
        self.assert_current_display(build_index("2026-12-16", {"as_of": "2026-12-15"}), "2026-12-16")

    def test_missing_or_unreadable_as_of_keeps_current_display(self):
        cases = {
            "no file": {"dataset": _MISSING},
            "broken json": {"raw": "{not json"},
            "not an object": {"dataset": ["2026-12-15"]},
            "no as_of": {"dataset": {"source_status": []}},
            "null": {"dataset": {"as_of": None}},
            "number": {"dataset": {"as_of": 20261215}},
            "bad string": {"dataset": {"as_of": "12/15/2026"}},
            "impossible date": {"dataset": {"as_of": "2026-13-45"}},
            "timestamp": {"dataset": {"as_of": "2026-12-15T07:00:00+09:00"}},
        }
        for name, kwargs in cases.items():
            with self.subTest(name):
                self.assert_current_display(build_index("2026-12-11", **kwargs), "2026-12-11")

    def test_note_uses_only_the_dataset_day(self):
        self.assertEqual(MODULE.stale_latest_note("2026-12-11", "2026-12-15"), NOTE)
        self.assertEqual(MODULE.stale_latest_note("2026-12-15", "2026-12-15"), "")
        self.assertEqual(MODULE.stale_latest_note("2026-12-16", "2026-12-15"), "")
        self.assertEqual(MODULE.stale_latest_note("not-a-date", "2026-12-15"), "")
        self.assertEqual(MODULE.stale_latest_note("2026-12-11", None), "")


if __name__ == "__main__":
    unittest.main()
