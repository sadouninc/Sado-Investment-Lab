"""#1189 slice I2: Investor DNA の先頭に「取引データの日付」と経過日数を出す（生成日は引数で固定する）。"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
SPEC = importlib.util.spec_from_file_location("build_investor_dna", HERE / "build_investor_dna.py")
assert SPEC and SPEC.loader
build_investor_dna = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_investor_dna)

GENERATED_ON = date(2026, 12, 3)


def _payload(**overrides: object) -> dict:
    payload: dict = {
        "generated_at": "2026-12-03T02:13:01+00:00",
        "source_updated_date": "2026-08-06",
        "investor_profile": {
            "sample_count": 12,
            "win_rate": 0.5,
            "profit_factor": 1.2,
            "median_holding_days": 3.0,
        },
        "securities": [],
        "price_followup_available": False,
        "limitations": [],
    }
    payload.update(overrides)
    return payload


class InvestorDnaDataDateTest(unittest.TestCase):
    def render(self, **overrides: object) -> str:
        return build_investor_dna.render_page(_payload(**overrides), GENERATED_ON)

    def test_source_updated_date_and_age_are_shown(self) -> None:
        page = self.render()
        self.assertIn("取引データの日付: </span>", page)
        self.assertIn('<time datetime="2026-08-06">2026-08-06</time>', page)
        self.assertIn("119日前", page)
        self.assertIn("生成日 2026-12-03 時点", page)
        # パターン1: 上流の判定チップは出さない。閾値の言葉も出さない。
        self.assertNotIn("codex-status-chip", page)
        for word in ("古い", "注意"):
            self.assertNotIn(word, page.split('<p class="codex-data-date">')[1].split("</p>")[0])

    def test_placed_after_description_and_before_metric_cards(self) -> None:
        page = self.render()
        marker = '<p class="codex-data-date">'
        self.assertEqual(page.count(marker), 1)
        self.assertLess(page.index("Capital feasibility"), page.index(marker))
        self.assertLess(page.index(marker), page.index('<div class="metric-grid">'))

    def test_page_does_not_add_its_own_design_system_link(self) -> None:
        # design-system.css は build_architecture.publish_navigation_shell() が共通 layout に読み込む。
        # ページ側で重ねて読み込まない（#1189 I2 の AC「読み込んでいなければ」）。
        self.assertNotIn("design-system.css", self.render())

    def test_generated_at_is_not_used_as_data_date(self) -> None:
        page = self.render(source_updated_date=None)
        self.assertNotIn("2026-12-03</time>", page)
        self.assertNotIn('<time datetime="2026-12-03"', page)

    def test_unreadable_dates_show_unknown_pattern(self) -> None:
        for value in (None, "UNKNOWN", "2026-02-30", "", "2026/08/06", 20260806):
            with self.subTest(value=value):
                page = self.render(source_updated_date=value)
                self.assertIn('data-state="unknown">日付不明</span>', page)
                self.assertIn("取引データの日付: </span>不明（新しいとは限りません）", page)
                self.assertNotIn("<time", page)

    def test_missing_key_shows_unknown_pattern(self) -> None:
        payload = _payload()
        del payload["source_updated_date"]
        page = build_investor_dna.render_page(payload, GENERATED_ON)
        self.assertIn("不明（新しいとは限りません）", page)

    def test_main_writes_page_with_fixed_generated_on(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "investor-dna.json"
            report.write_text(json.dumps(_payload(), ensure_ascii=False), encoding="utf-8")
            site = Path(tmp) / "site"
            original = (build_investor_dna.REPORT, build_investor_dna.SITE)
            try:
                build_investor_dna.REPORT = report
                build_investor_dna.SITE = site
                build_investor_dna.main(GENERATED_ON)
            finally:
                build_investor_dna.REPORT, build_investor_dna.SITE = original
            page = (site / "index.md").read_text(encoding="utf-8")
        self.assertIn("生成日 2026-12-03 時点", page)
        self.assertIn("119日前", page)

    def test_main_without_report_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            original = (build_investor_dna.REPORT, build_investor_dna.SITE)
            try:
                build_investor_dna.REPORT = Path(tmp) / "missing.json"
                build_investor_dna.SITE = Path(tmp) / "site"
                build_investor_dna.main(GENERATED_ON)
            finally:
                build_investor_dna.REPORT, build_investor_dna.SITE = original
            self.assertFalse((Path(tmp) / "site").exists())


if __name__ == "__main__":
    unittest.main()
