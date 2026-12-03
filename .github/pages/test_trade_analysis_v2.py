import inspect
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import build_site

# #1189 I5: 生成日は固定する（ページ側で今日を取らない）。
GENERATED_ON = date(2026, 12, 3)
DATA_DATE_MARKER = '<p class="codex-data-date">'


def _build_page(payload_path: Path | None = None) -> str:
    """Trade Analysis を一時ディレクトリに生成して返す。公開データファイルは変更しない。"""
    with tempfile.TemporaryDirectory() as temporary:
        original = (build_site.SITE, build_site.PUBLIC_TRADE_DATA)
        build_site.SITE = Path(temporary)
        if payload_path is not None:
            build_site.PUBLIC_TRADE_DATA = payload_path
        try:
            build_site.build_trade_analysis_v2(GENERATED_ON)
            return (build_site.SITE / "trade-analysis" / "index.md").read_text(encoding="utf-8")
        finally:
            build_site.SITE, build_site.PUBLIC_TRADE_DATA = original


class TradeAnalysisV2BuildTest(unittest.TestCase):
    def test_raw_dashboard_contains_filters_and_embedded_trades(self):
        payload = json.loads(build_site.PUBLIC_TRADE_DATA.read_text(encoding="utf-8"))
        self.assertGreaterEqual(payload["schema_version"], 2)
        self.assertTrue(payload["trades"])
        sample = payload["trades"][0]
        for key in (
            "security_name", "security_code", "quantity",
            "average_open_price", "average_close_price", "net_pnl",
        ):
            self.assertIn(key, sample)
        serialized = json.dumps(payload, ensure_ascii=False)
        for key in ("episode_key", "first_execution_id", "final_execution_id"):
            self.assertNotIn(f'"{key}"', serialized)
        self.assertNotIn('"account":', serialized)

        with tempfile.TemporaryDirectory() as temporary:
            original = build_site.SITE
            build_site.SITE = Path(temporary)
            try:
                build_site.build_trade_analysis_v2(GENERATED_ON)
                page = (
                    build_site.SITE / "trade-analysis" / "index.md"
                ).read_text(encoding="utf-8")
            finally:
                build_site.SITE = original
        self.assertIn('id="ta-year"', page)
        self.assertIn('id="ta-symbol"', page)
        self.assertIn('id="ta-theme"', page)
        self.assertIn('id="ta-trades"', page)
        self.assertIn("trade-analysis-data", page)
        self.assertIn(sample["security_name"], page)


class TradeAnalysisDataDateTest(unittest.TestCase):
    """#1189 slice I5: 先頭に「取引データの日付」と経過日数を出す（判定はしない）。"""

    def synthetic_page(self, **overrides: object) -> str:
        payload = json.loads(build_site.PUBLIC_TRADE_DATA.read_text(encoding="utf-8"))
        delete = [key for key, value in overrides.items() if value is KeyError]
        payload.update({k: v for k, v in overrides.items() if v is not KeyError})
        for key in delete:
            payload.pop(key, None)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "trade-analysis-summary.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return _build_page(path)

    def data_date_html(self, page: str) -> str:
        return page.split(DATA_DATE_MARKER, 1)[1].split("</p>", 1)[0]

    def test_updated_date_and_age_are_shown(self):
        page = self.synthetic_page(updated_date="2026-08-06")
        self.assertIn("取引データの日付: </span>", page)
        self.assertIn('<time datetime="2026-08-06">2026-08-06</time>', page)
        self.assertIn("119日前", page)
        self.assertIn("生成日 2026-12-03 時点", page)
        # パターン1: 上流の判定チップは出さない。閾値の言葉も出さない。
        fragment = self.data_date_html(page)
        self.assertNotIn("codex-status-chip", fragment)
        for word in ("古い", "注意"):
            self.assertNotIn(word, fragment)

    def test_placed_once_after_description_before_breadcrumb_and_filters(self):
        page = self.synthetic_page(updated_date="2026-08-06")
        self.assertEqual(page.count(DATA_DATE_MARKER), 1)
        self.assertLess(page.index("# 📈 Trade Analysis"), page.index(DATA_DATE_MARKER))
        self.assertLess(page.index("投資分析に不要な個人情報は公開しません。"), page.index(DATA_DATE_MARKER))
        self.assertLess(page.index(DATA_DATE_MARKER), page.index('<p class="breadcrumb">'))
        self.assertLess(page.index(DATA_DATE_MARKER), page.index('<section class="trade-filters"'))

    def test_existing_description_breadcrumb_and_sections_are_unchanged(self):
        page = self.synthetic_page(updated_date="2026-08-06")
        self.assertIn(
            "# 📈 Trade Analysis\n\n"
            "銘柄、数量、価格、実現損益を含む実取引データから、投資判断の再現性を検証します。\n"
            "口座番号、認証情報、住所など、投資分析に不要な個人情報は公開しません。\n\n",
            page,
        )
        headings = [line for line in page.splitlines() if line.startswith("## ")]
        self.assertEqual(headings, ["## 累積実現損益", "## 集計", "## 個別取引", "## データ品質"])
        self.assertIn('<div id="ta-quality"></div>', page)

    def test_unreadable_or_missing_dates_show_unknown_pattern(self):
        for value in (None, "", "2026-02-30", "2026/08/06", KeyError):
            with self.subTest(value=value):
                page = self.synthetic_page(updated_date=value)
                fragment = self.data_date_html(page)
                self.assertIn('data-state="unknown">日付不明</span>', fragment)
                self.assertIn("取引データの日付: </span>不明（新しいとは限りません）", fragment)
                self.assertNotIn("<time", fragment)

    def test_date_after_generated_on_is_flagged_for_review(self):
        page = self.synthetic_page(updated_date="2026-12-05")
        self.assertIn("生成日より2日後（要確認）", self.data_date_html(page))

    def test_public_data_page_shows_its_updated_date(self):
        payload = json.loads(build_site.PUBLIC_TRADE_DATA.read_text(encoding="utf-8"))
        page = _build_page()
        self.assertIn(f'<time datetime="{payload["updated_date"]}">', self.data_date_html(page))

    def test_main_passes_the_single_generated_on(self):
        source = inspect.getsource(build_site.main)
        self.assertIn("build_trade_analysis_v2(generated_on)", source)
        self.assertEqual(source.count("generated_on = "), 1)


if __name__ == "__main__":
    unittest.main()
