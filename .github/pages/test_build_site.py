from __future__ import annotations

import importlib.util
import json
import sys
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("build_site.py")
SPEC = importlib.util.spec_from_file_location("build_site", MODULE_PATH)
assert SPEC and SPEC.loader
build_site = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = build_site
SPEC.loader.exec_module(build_site)


class TradeJournalBuildTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        build_site.SITE = Path(self.temp_dir.name) / "site-src"
        self.entries = {
            entry.day.isoformat(): entry
            for entry in build_site.discover_journal_entries()
        }

    def page(self, day: str) -> str:
        return build_site.build_journal_page(self.entries[day])

    def test_2026_08_03_content_is_published(self) -> None:
        page = self.page("2026-08-03")

        for expected in (
            "## Market",
            "## Market Recognition",
            "住友電工",
            "安川電機",
            "テラドローン",
            "前日までにエントリー価格",
            "飯田グループHD",
            "原油・物流コスト",
        ):
            self.assertIn(expected, page)

    def test_2026_08_04_content_is_published_without_false_empty_messages(self) -> None:
        page = self.page("2026-08-04")

        for expected in (
            "## Market",
            "## Market Recognition",
            "日東紡",
            "住友電工",
            "富士通",
            "## Investment Ideas",
            "ダイヘン",
            "テラドローン",
            "## Reflection",
            "## Lessons Learned",
            "## Next Scenario",
        ):
            self.assertIn(expected, page)
        self.assertNotIn("記録されていません", page)
        self.assertNotIn("\n未記録\n", page)

    def test_2026_08_05_trade_and_review_are_published(self) -> None:
        page = self.page("2026-08-05")

        for expected in (
            "## Market",
            "## Market Recognition",
            "## Today's Trades",
            "JX金属",
            "4,285円",
            "## Investment Ideas",
            "日東紡",
            "Glass Core",
            "## Reflection",
            "## Lessons Learned",
            "## Next Scenario",
        ):
            self.assertIn(expected, page)

    def test_2026_08_13_confirmed_trades_are_rendered_exactly_once(self) -> None:
        source = build_site.ROOT / "01_Portfolio" / "Transactions" / "2026-08.md"
        text = source.read_text(encoding="utf-8")
        match = re.search(r"^## 2026-08-13\s*$", text, re.MULTILINE)
        assert match
        content = text[match.end():].strip()
        entry = build_site.JournalEntry(
            day=date(2026, 8, 13),
            source=source,
            content=content,
        )
        page = build_site.build_journal_page(entry)
        self.assertEqual(page.count('<details class="source-journal" markdown="1">'), 1)
        public_page = page.split('<details class="source-journal" markdown="1">', 1)[0]

        for expected in (
            "テラドローン（278A）",
            "日東紡（3110）",
            "オンコリスバイオ（4588）",
            "古河電工（5801）",
        ):
            self.assertEqual(public_page.count(expected), 1)

        self.assertEqual(public_page.count("## Today's Trades"), 1)

    def test_2026_08_07_trade_journal_is_published(self) -> None:
        page = self.page("2026-08-07")

        for expected in (
            "## Market",
            "## Market Recognition",
            "## Today's Trades",
            "テラドローン",
            "11,900円",
            "12,150円",
            "ソフトバンクグループ",
            "オンコリスバイオファーマ",
            "積水化学工業",
            "失効 / 未約定",
            "約 +58,000円",
            "Investor DNA",
            "信用買残の増減 × 株価反応",
            "## Reflection",
            "## Lessons Learned",
            "## Next Scenario",
        ):
            self.assertIn(expected, page)

    def test_japanese_headings_remain_supported(self) -> None:
        entry = build_site.JournalEntry(
            day=date(2026, 8, 5),
            source=Path("unused.md"),
            content=(
                "### 市場環境\n\n"
                "#### 事実\n\n選別相場。\n\n"
                "#### 解釈\n\n個別テーマを見る。\n\n"
                "### 総括\n\n判断を振り返る。\n\n"
                "### 旧形式メモ\n\n"
                "#### 改善\n\n条件を準備する。\n\n"
                "#### 仮説\n\n需要継続を確認する。\n\n"
                "### 翌日のシナリオ\n\n資金流入を確認する。\n"
            ),
        )
        page = build_site.build_journal_page(entry)

        for expected in (
            "選別相場",
            "個別テーマを見る",
            "判断を振り返る",
            "条件を準備する",
            "需要継続を確認する",
            "資金流入を確認する",
        ):
            self.assertIn(expected, page)

    def test_optional_empty_sections_are_hidden(self) -> None:
        entry = build_site.JournalEntry(
            day=date(2026, 8, 6),
            source=Path("unused.md"),
            content="### Market\n\n小動き。\n",
        )
        page = build_site.build_journal_page(entry)

        self.assertIn("## Market Recognition\n\n未記録", page)
        self.assertIn("## Today's Trades\n\n未記録", page)
        self.assertIn("## Reflection\n\n未記録", page)
        self.assertNotIn("## Investment Ideas", page)
        self.assertNotIn("## Lessons Learned", page)
        self.assertNotIn("## Next Scenario", page)

    def test_trade_analysis_includes_improvement_cycle(self) -> None:
        build_site.build_trade_analysis_landing()
        page = (
            build_site.SITE / "trade-analysis" / "index.md"
        ).read_text(encoding="utf-8")

        for expected in (
            "Today's Lesson",
            "AI先生コメント",
            "Next Action",
            "Framework Candidate",
            "Today's Score",
            "投資改善サイクル",
        ):
            self.assertIn(expected, page)
        self.assertNotIn("日東紡", page)
        self.assertNotIn("JX金属", page)

        for expected in (
            "全期間",
            "年別パフォーマンス",
            "月別パフォーマンス",
            "累積結果・ドローダウン",
            "データ品質",
            "2024",
            "2025",
            "2026-07",
        ):
            self.assertIn(expected, page)

        fixture = json.loads(
            build_site.TRADE_DATA_FIXTURE.read_text(encoding="utf-8")
        )
        july = next(
            item for item in fixture["months"] if item["label"] == "2026-07"
        )
        self.assertEqual(july["trade_count"], 3)
        self.assertEqual(july["win_count"], 2)

    def test_nittobo_company_report_is_published(self) -> None:
        build_site.build_companies()
        page = (
            build_site.SITE / "companies" / "semiconductor"
            / "3110-nittobo" / "index.md"
        ).read_text(encoding="utf-8")
        index = (
            build_site.SITE / "companies" / "index.md"
        ).read_text(encoding="utf-8")

        for expected in (
            "Sado投資レポート",
            "Investment Thesis",
            "Sado投資評価",
            "投資仮説タイムライン",
            "96 / 100",
        ):
            self.assertIn(expected, page)
        self.assertIn("3110-nittobo", index)

    def test_market_analysis_page_and_index_are_published(self) -> None:
        build_site.build_market_analysis()
        page = (
            build_site.SITE / "market-analysis" / "2026"
            / "2026-08-05" / "index.md"
        ).read_text(encoding="utf-8")
        index = (
            build_site.SITE / "market-analysis" / "index.md"
        ).read_text(encoding="utf-8")

        for expected in (
            "2026年8月5日 市場動向分析",
            "data:image/jpeg;base64,",
            "主要な下落要因を吹き出しで注釈した市場分析図",
            "## 分析の目的",
            "## 注意事項",
        ):
            self.assertIn(expected, page)
        self.assertNotIn("MARKET_CHART_DATA_URI", page)
        self.assertIn("/market-analysis/2026/2026-08-05/", index)

    def test_journal_source_classification_isolation(self) -> None:
        original_root = build_site.ROOT
        temp_root = Path(tempfile.mkdtemp())
        build_site.ROOT = temp_root
        self.addCleanup(setattr, build_site, "ROOT", original_root)

        tx_dir = temp_root / "01_Portfolio" / "Transactions"
        tx_dir.mkdir(parents=True, exist_ok=True)

        (tx_dir / "2026-08-03.md").write_text(
            "## 2026-08-03\n### Market\n\nDaily 03 content.\n", encoding="utf-8"
        )
        (tx_dir / "2026-08.md").write_text(
            "## 2026-08-03\n### Market\n\nMonthly content.\n", encoding="utf-8"
        )
        (tx_dir / "notes-2026-08-03.md").write_text(
            "## 2026-08-03\n### Market\n\nAmbiguous content.\n", encoding="utf-8"
        )
        (tx_dir / "2026-08-04.md").write_text(
            "## 2026-08-04\n### Market\n\nDaily 04 content.\n", encoding="utf-8"
        )

        entries = build_site.discover_journal_entries()

        aug_03_entries = [e for e in entries if e.day == date(2026, 8, 3)]
        self.assertEqual(len(aug_03_entries), 1)
        self.assertEqual(aug_03_entries[0].source.name, "2026-08-03.md")

        all_source_names = {e.source.name for e in entries}
        self.assertNotIn("2026-08.md", all_source_names)
        self.assertNotIn("notes-2026-08-03.md", all_source_names)

        self.assertEqual(len(entries), 2)
        self.assertEqual([e.day for e in entries], [date(2026, 8, 4), date(2026, 8, 3)])

    def _use_synthetic_market_phase_report(self) -> dict:
        """git-ignored な生成物に依存しないよう、合成レポートを一時パスへ差し込む（#1112）。

        素の checkout には ``data/generated/public/market-phase/ai-semiconductor.json`` が
        無く、実データの生成もしない。差し込んだ ``MARKET_PHASE_DATA`` はテスト後に戻す。
        """
        report = {
            "generated_at": "2099-01-31T00:00:00+00:00",
            "universe": {"id": "synthetic", "requested": 3},
            "data_quality": {
                "included": 2,
                "excluded": [{"code": "SYN3", "reason": "price_file_missing"}],
            },
            "symbols": [
                {"code": "SYN1", "group": "G0"},
                {"code": "SYN2", "group": "G1"},
            ],
            "clusters": {"SYN1": 0, "SYN2": 1},
        }
        path = Path(self.temp_dir.name) / "generated" / "ai-semiconductor.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        self.addCleanup(setattr, build_site, "MARKET_PHASE_DATA", build_site.MARKET_PHASE_DATA)
        build_site.MARKET_PHASE_DATA = path
        return report

    def test_market_phase_report_is_published(self) -> None:
        original_data_path = build_site.MARKET_PHASE_DATA
        self._use_synthetic_market_phase_report()
        build_site.build_market_phase()
        page = (
            build_site.SITE / "research" / "market-phase"
            / "ai-semiconductor" / "index.md"
        ).read_text(encoding="utf-8")
        for expected in (
            "Sado Market Phase Analyzer",
            "正規化比較チャート",
            "相関ヒートマップ",
            'id="phase-data"',
            "先行・遅行候補",
        ):
            self.assertIn(expected, page)
        # 合成 fixture から描画されたこと（リポジトリの生成物を読んでいないこと）を確認する。
        self.assertNotIn("分析データを生成中です", page)
        self.assertIn("<div><strong>2</strong><span>分析対象</span></div>", page)
        self.assertIn("SYN1", page)
        self.assertNotEqual(build_site.MARKET_PHASE_DATA, original_data_path)

    def _market_phase_page(self, **quality) -> str:
        report = self._use_synthetic_market_phase_report()
        report["data_quality"].update(quality)
        build_site.MARKET_PHASE_DATA.write_text(
            json.dumps(report, ensure_ascii=False), encoding="utf-8")
        build_site.build_market_phase()
        return (
            build_site.SITE / "research" / "market-phase"
            / "ai-semiconductor" / "index.md"
        ).read_text(encoding="utf-8")

    def test_market_phase_price_steps_are_shown_before_the_chart(self) -> None:
        steps = [{"code": f"SYN{i}", "date": f"2026-09-0{i}", "ratio": 0.2} for i in (1, 2, 3, 4)]
        page = self._market_phase_page(price_steps=[*steps, {**steps[0], "date": "2026-08-01"}])
        alert = page[page.index('<div class="codex-alert"'):page.index("## 正規化比較チャート")]
        self.assertIn("4銘柄の価格", alert)  # 同じ銘柄の2件は1銘柄と数える
        # 新しい順に3件まで
        self.assertEqual(alert.count('<span style="white-space:nowrap">'), 3)
        text = re.sub(r"</?span[^>]*>", "", alert)
        self.assertIn("（SYN4 2026-09-04、SYN3 2026-09-03、SYN2 2026-09-02 ほか2件）", text)
        self.assertIn("株式分割の調整漏れか、本物の値動きかは判定していません", alert)
        self.assertTrue(alert.endswith("</div>\n\n"))  # 次の見出しが Markdown として残る
        # データ品質欄には全件を新しい順に並べる
        line = self._step_line(page)
        self.assertEqual(
            re.sub(r"</?span[^>]*>", "", line),
            "- 価格の段差：5件（SYN4 2026-09-04、SYN3 2026-09-03、SYN2 2026-09-02、"
            "SYN1 2026-09-01、SYN1 2026-08-01）")
        self.assertEqual(line.count('<span style="white-space:nowrap">'), 5)

    def _step_line(self, page: str) -> str:
        lines = [line for line in page.splitlines() if line.startswith("- 価格の段差")]
        self.assertEqual(len(lines), 1)
        return lines[0]

    def test_market_phase_every_step_is_listed_in_data_quality(self) -> None:
        steps = [{"code": f"{1000 + i}", "date": "2026-09-29", "ratio": 0.2} for i in range(39)]
        page = self._market_phase_page(price_steps=[*steps, {"code": "<x>", "date": "2026-09-30", "ratio": 2.0}])
        alert = page[page.index('<div class="codex-alert"'):page.index("## 正規化比較チャート")]
        self.assertEqual(alert.count('<span style="white-space:nowrap">'), 3)
        self.assertIn("ほか37件）", alert)
        line = self._step_line(page)
        self.assertIn("：40件（", line)
        self.assertIn("&lt;x&gt; 2026-09-30", line)
        self.assertNotIn("<x>", line)
        for step in steps:
            self.assertIn(f"{step['code']} 2026-09-29</span>", line)

    def test_market_phase_three_price_steps_have_no_remainder(self) -> None:
        steps = [{"code": f"<{i}>", "date": "2026-09-01", "ratio": 2.0} for i in range(3)]
        page = self._market_phase_page(price_steps=steps)
        page = re.sub(r"</?span[^>]*>", "", page)
        self.assertIn("（&lt;0&gt; 2026-09-01、&lt;1&gt; 2026-09-01、&lt;2&gt; 2026-09-01）", page)

    def test_market_phase_no_price_step_has_no_notice(self) -> None:
        page = self._market_phase_page(price_steps=[])
        self.assertNotIn("codex-alert", page)
        self.assertIn("\n- 価格の段差：なし\n", page)

    def test_market_phase_old_json_does_not_claim_no_price_step(self) -> None:
        for quality in ({}, {"price_steps": None}):
            with self.subTest(quality=quality):
                report = self._market_phase_page(**quality)
                self.assertNotIn("codex-alert", report)
                self.assertIn("\n- 価格の段差：未確認\n", report)
                self.assertNotIn("価格の段差：なし", report)

    # ---------------------------------------------------------------- #1423 S4 価格の最新日

    def _symbols(self, *ends) -> dict:
        return {f"SYN{i}": {"rows": 10, "start": "2026-01-05", "end": end} for i, end in enumerate(ends, 1)}

    def _late_parts(self, page: str) -> tuple[str, str]:
        """（チャートの前の遅れの注意、データ品質欄の行）。span は外す。"""
        before_chart = page[:page.index("## 正規化比較チャート")]
        alerts = re.findall(r'<div class="codex-alert" data-state="stale">.*?</div>\n\n', before_chart, flags=re.S)
        self.assertLessEqual(len(alerts), 1)
        (line,) = [line for line in page.splitlines() if line.startswith("- 最新日が遅れている銘柄：")]
        strip = lambda text: re.sub(r"</?span[^>]*>", "", text)  # noqa: E731
        return strip(alerts[0]) if alerts else "", strip(line).split("：", 1)[1]

    def test_market_phase_latest_price_date_is_shown_apart_from_the_page_date(self) -> None:
        page = self._market_phase_page(symbols=self._symbols("2026-11-30", "2026-11-30"))
        self.assertIn("<div><strong>2026-11-30</strong><span>価格の最新日</span></div>", page)
        self.assertNotIn("更新日（UTC）", page)

    def test_market_phase_generated_date_is_shown_once_in_jst(self) -> None:
        # #1423 S5: 朝の公開では UTC と JST の日付がずれるため、生成日は JST の1つだけ出す。
        path = build_site.SITE / "research/market-phase/ai-semiconductor/index.md"
        for symbols, label in ((self._symbols("2026-11-30"), "2026-11-30"), ({}, "不明")):
            with self.subTest(label=label):
                self._market_phase_page(symbols=symbols)
                build_site.build_market_phase(date(2026, 12, 3))
                page = path.read_text(encoding="utf-8")
                shown = re.sub(r"<script\b.*?</script>", "", page, flags=re.S)
                self.assertNotIn("UTC", shown)
                self.assertNotIn("2099-01-31", shown)  # 合成レポートの generated_at
                self.assertEqual(shown.count("生成日"), 1)
                self.assertIn("生成日 2026-12-03 時点", shown)
                # 見出しは語の途中で折り返さない。
                self.assertIn("<style>.metric-grid span { display: inline-block; }</style>\n\n<div", shown)
                grid = shown.split('<div class="metric-grid">', 1)[1].split("</div>\n\n", 1)[0]
                self.assertEqual(
                    re.findall(r"<span>(.*?)</span>", grid), ["分析対象", "候補銘柄", "自動クラスタ", "価格の最新日"])
                self.assertIn(f"<strong>{label}</strong><span>価格の最新日</span>", grid)

    def test_market_phase_shows_the_age_of_the_latest_price_date(self) -> None:
        # 全銘柄がそろって古いとき: 遅れている銘柄はないが、日付と経過日数で分かる。
        self._market_phase_page(symbols=self._symbols("2026-11-01", "2026-11-01"))
        build_site.build_market_phase(date(2026, 12, 3))
        page = (build_site.SITE / "research/market-phase/ai-semiconductor/index.md").read_text(encoding="utf-8")
        self.assertEqual(page.count('<p class="codex-data-date">'), 1)
        part = page.split('<p class="codex-data-date">', 1)[1].split("</p>", 1)[0]
        self.assertIn("価格の最新日: ", part)
        self.assertIn('<time datetime="2026-11-01">', part)
        self.assertIn("32日前", part)
        self.assertIn("生成日 2026-12-03 時点", part)
        self.assertLess(page.index("codex-data-date"), page.index("## 正規化比較チャート"))
        self.assertEqual(("", "なし"), self._late_parts(page))

    def test_market_phase_no_late_symbol(self) -> None:
        page = self._market_phase_page(symbols=self._symbols("2026-12-09", "2026-12-09"), price_steps=[])
        self.assertEqual(("", "なし"), self._late_parts(page))
        self.assertNotIn("codex-alert", page)

    def test_market_phase_one_late_symbol(self) -> None:
        page = self._market_phase_page(symbols=self._symbols("2026-12-09", "2026-12-08", "2026-12-09"))
        notice, line = self._late_parts(page)
        self.assertIn("<strong>1銘柄の価格の最新日が、ほかの銘柄より遅れています</strong>", notice)
        self.assertIn("遅れている銘柄と最新日：SYN2 2026-12-08。", notice)
        self.assertIn("この銘柄を含むチャート・相関の値は、ほかの銘柄と期間がそろっていません。", notice)
        self.assertNotIn("ほか1件", notice)
        self.assertEqual("1件（SYN2 2026-12-08）", line)
        self.assertIn('<span style="white-space:nowrap">SYN2 2026-12-08</span>', page)

    def test_market_phase_many_late_symbols_are_oldest_first(self) -> None:
        late = ["2026-12-04", "2026-12-01", "2026-12-08", "2026-12-01", "2026-11-28"]
        page = self._market_phase_page(symbols=self._symbols("2026-12-09", *late))
        notice, line = self._late_parts(page)
        self.assertIn("SYN6 2026-11-28、SYN3 2026-12-01、SYN5 2026-12-01 ほか2件。", notice)
        self.assertEqual("5件（SYN6 2026-11-28、SYN3 2026-12-01、SYN5 2026-12-01、SYN2 2026-12-04、"
                         "SYN4 2026-12-08）", line)
        page = self._market_phase_page(symbols=self._symbols("2026-12-09", *late[:3]))
        self.assertNotIn("ほか0件", page)

    def test_market_phase_late_and_step_notices_are_both_shown(self) -> None:
        steps = [{"code": f"SYN{i}", "date": "2026-09-29", "ratio": 0.2} for i in (1, 2, 3)]
        page = self._market_phase_page(
            symbols=self._symbols("2026-12-09", "2026-12-08", "2026-12-07"), price_steps=steps)
        notice, line = self._late_parts(page)
        self.assertIn("2銘柄の価格の最新日", notice)
        self.assertTrue(line.startswith("2件（"))
        self.assertIn("3銘柄の価格に、大きな段差があります", page)
        self.assertEqual(page[:page.index("## 正規化比較チャート")].count('<div class="codex-alert"'), 2)
        self.assertIn("</div>\n\n## 正規化比較チャート", page)

    def test_market_phase_without_symbol_dates_never_says_none(self) -> None:
        for quality in ({}, {"symbols": None}, {"symbols": []}, {"symbols": {}, "included": 0},
                        {"symbols": {"SYN1": {"rows": 1}, "SYN2": None}}, {"symbols": self._symbols("2026-02-30")}):
            with self.subTest(quality=quality):
                page = self._market_phase_page(**quality)
                self.assertEqual(("", "未確認"), self._late_parts(page))
                self.assertIn("<div><strong>不明</strong><span>価格の最新日</span></div>", page)
                self.assertIn("不明（新しいとは限りません）", page)

    def test_market_phase_symbol_without_a_date_is_reported(self) -> None:
        page = self._market_phase_page(symbols=self._symbols("2026-12-09", None, "2026-12-09"))
        self.assertEqual(("", "未確認（1銘柄は最新日を確認できません）"), self._late_parts(page))
        page = self._market_phase_page(symbols=self._symbols("2026-12-09", None, "2026-12-08"))
        self.assertEqual("1件（SYN3 2026-12-08）。ほかに1銘柄は最新日を確認できません", self._late_parts(page)[1])

    def test_market_phase_late_symbol_code_is_escaped(self) -> None:
        page = self._market_phase_page(symbols={"A": {"end": "2026-12-09"}, "<x>": {"end": "2026-12-08"}})
        self.assertNotIn("<x> 2026", page)
        self.assertEqual("1件（&lt;x&gt; 2026-12-08）", self._late_parts(page)[1])

    def test_market_phase_gets_the_page_date_from_main(self) -> None:
        source = MODULE_PATH.read_text(encoding="utf-8")
        self.assertIn("    build_market_phase(generated_on)\n", source[source.index("def main() -> None:"):])

    def test_synthetic_market_phase_path_is_restored_after_test(self) -> None:
        original_data_path = build_site.MARKET_PHASE_DATA
        inner = TradeJournalBuildTest("test_market_phase_report_is_published")
        result = unittest.TestResult()
        inner.run(result)
        self.assertEqual(result.failures + result.errors, [])
        self.assertEqual(build_site.MARKET_PHASE_DATA, original_data_path)



class TradeJournalIndexDataDateTest(unittest.TestCase):
    """#1189 I2: Trade Journal 一覧の先頭に「最新の記録の日付」と経過日数を出す（生成日は引数で固定）。"""

    GENERATED_ON = date(2026, 12, 3)

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.original_site = build_site.SITE
        self.original_discover = build_site.discover_journal_entries
        self.addCleanup(setattr, build_site, "SITE", self.original_site)
        self.addCleanup(setattr, build_site, "discover_journal_entries", self.original_discover)
        build_site.SITE = Path(self.temp_dir.name) / "site-src"

    def index(self) -> str:
        build_site.build_trade_journal(self.GENERATED_ON)
        return (build_site.SITE / "trade-journal" / "index.md").read_text(encoding="utf-8")

    def test_latest_entry_date_and_age_are_shown_after_description(self) -> None:
        entries = self.original_discover()
        latest = max(entry.day for entry in entries)
        page = self.index()

        expected_days = (self.GENERATED_ON - latest).days
        self.assertIn("最新の記録の日付: </span>", page)
        self.assertIn(f'<time datetime="{latest.isoformat()}">{latest.isoformat()}</time>', page)
        self.assertIn(f"{expected_days}日前", page)
        self.assertIn("生成日 2026-12-03 時点", page)
        # design-system.css は共通 layout が読み込む（build_architecture）。ページ側で重ねない。
        self.assertNotIn("design-system.css", page)
        # 説明文の直後・年見出しの前に置く。
        self.assertLess(page.index("自動生成されます。"), page.index('<p class="codex-data-date">'))
        self.assertLess(page.index('<p class="codex-data-date">'), page.index(f"\n## {max(e.day.year for e in entries)}\n"))
        self.assertEqual(page.count('<p class="codex-data-date">'), 1)

    def test_latest_is_max_date_regardless_of_discovery_order(self) -> None:
        entries = self.original_discover()
        build_site.discover_journal_entries = lambda: list(reversed(entries))
        latest = max(entry.day for entry in entries)
        self.assertIn(f'<time datetime="{latest.isoformat()}">', self.index())

    def test_zero_entries_show_unknown_pattern(self) -> None:
        build_site.discover_journal_entries = list
        page = self.index()

        self.assertIn('data-state="unknown">日付不明</span>', page)
        self.assertIn("最新の記録の日付: </span>不明（新しいとは限りません）", page)
        self.assertIn("生成日 2026-12-03 時点", page)
        self.assertNotIn("<time", page)
        self.assertIn("公開中の投資日誌はありません。", page)

    def test_individual_journal_pages_are_unchanged(self) -> None:
        self.index()
        pages = [
            path
            for path in (build_site.SITE / "trade-journal").rglob("index.md")
            if path.parent != build_site.SITE / "trade-journal"
        ]
        self.assertTrue(pages)
        for path in pages:
            self.assertNotIn("codex-data-date", path.read_text(encoding="utf-8"))
            self.assertNotIn("codex-alert", path.read_text(encoding="utf-8"))

    # #1600: 記録の空白を「未反映」と明示する（最新の記録が生成日より7日を超えて古いとき）。
    GAP_NOTICE = '<div class="codex-alert" data-state="stale">'

    def use_entries(self, *days: date) -> None:
        build_site.discover_journal_entries = lambda: [
            build_site.JournalEntry(day=day, content=f"# {day}\n", source=Path(f"{day}.md"))
            for day in days
        ]

    def test_gap_notice_shown_once_right_after_data_date_when_older_than_7_days(self) -> None:
        self.use_entries(date(2026, 11, 20), date(2026, 11, 25))  # 生成日の8日前が最新
        page = self.index()

        self.assertEqual(page.count(self.GAP_NOTICE), 1)
        self.assertIn("<strong>2026-11-26 以降の売買は未反映</strong>", page)
        self.assertIn("記録が無いことは、売買が無かったことを意味しません。", page)
        data_date = page.index('<p class="codex-data-date">')
        notice = page.index(self.GAP_NOTICE)
        self.assertLess(data_date, notice)
        self.assertLess(notice, page.index("\n## 2026\n"))
        # data-date の段落と注意書きの間にほかの要素を挟まない。
        between = page[data_date:notice]
        self.assertEqual(between.count("<p"), 1)
        self.assertNotIn("<div", between)
        # 既存の data-date 表示は変わらない（8日前）。
        self.assertIn("8日前", page)

    def test_gap_notice_with_real_entries_follows_7_day_rule(self) -> None:
        # 実データ（リポジトリ内の日誌）で生成する。件数・日付が変わっても落ちないよう、
        # どちらの分岐を通ったかは assertion メッセージに出す（#1603、❤️レイ P3-2）。
        latest = max(entry.day for entry in self.original_discover())
        days = (self.GENERATED_ON - latest).days
        page = self.index()
        if days > build_site.TRADE_JOURNAL_STALE_DAYS:
            since = (latest + timedelta(days=1)).isoformat()
            self.assertEqual(
                page.count(self.GAP_NOTICE),
                1,
                msg=f"分岐: 出る（実データの最新 {latest} は生成日の {days} 日前 > 7日）",
            )
            self.assertIn(
                f"<strong>{since} 以降の売買は未反映</strong>",
                page,
                msg=f"分岐: 出る（見出しの日付は最新の翌日 {since}）",
            )
        else:
            self.assertNotIn(
                self.GAP_NOTICE,
                page,
                msg=f"分岐: 出ない（実データの最新 {latest} は生成日の {days} 日前 <= 7日）",
            )

    def test_gap_notice_not_shown_within_7_days(self) -> None:
        for latest in (date(2026, 11, 26), date(2026, 12, 3)):  # ちょうど7日前・当日
            with self.subTest(latest=latest):
                self.use_entries(date(2026, 11, 1), latest)
                page = self.index()
                self.assertNotIn(self.GAP_NOTICE, page)
                self.assertNotIn("以降の売買は未反映", page)

    def test_gap_notice_not_shown_for_zero_entries(self) -> None:
        build_site.discover_journal_entries = list
        page = self.index()
        self.assertNotIn(self.GAP_NOTICE, page)
        self.assertNotIn("以降の売買は未反映", page)


class ProgressDashboardBuildTest(unittest.TestCase):
    """Optional dashboard must not break the existing Pages build."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old_pages, self.old_site = build_site.PAGES, build_site.SITE
        self.addCleanup(setattr, build_site, "PAGES", self.old_pages)
        self.addCleanup(setattr, build_site, "SITE", self.old_site)
        root = Path(self.tmp.name)
        build_site.PAGES = root / "pages"
        build_site.SITE = root / "site"
        build_site.PAGES.mkdir()
        build_site.SITE.mkdir()
        (build_site.SITE / "index.md").write_text("existing home", encoding="utf-8")

    def test_missing_source_skips_without_touching_existing_pages(self) -> None:
        build_site.build_progress_dashboard()
        self.assertEqual(
            (build_site.SITE / "index.md").read_text(encoding="utf-8"),
            "existing home",
        )
        self.assertFalse((build_site.SITE / "ops" / "progress").exists())

    def test_existing_source_is_published_without_touching_home(self) -> None:
        content = "---\nlayout: site\npermalink: /ops/progress/\n---\n# Progress\n"
        (build_site.PAGES / "progress-dashboard.md").write_text(
            content, encoding="utf-8"
        )
        build_site.build_progress_dashboard()
        self.assertEqual(
            (build_site.SITE / "ops" / "progress" / "index.md").read_text(
                encoding="utf-8"
            ),
            content,
        )
        self.assertEqual(
            (build_site.SITE / "index.md").read_text(encoding="utf-8"),
            "existing home",
        )


    def test_progress_dashboard_contract_preserves_unknown_and_all_tasks(self) -> None:
        """Snapshot must not claim completion when canonical evidence is absent."""
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        for marker in (
            "scope_version",
            "newly_passed",
            "regressed",
            "new_blockers",
            "resolved_blockers",
            "remaining_blockers",
            "scope_delta",
            "UNKNOWN",
            "criteria PASS / 確定総数",
            "完全成功セット",
            "work_ref",
            "lease_id",
            "PV867-T",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)
        self.assertIn("i<9?'当初マージ前候補':'後続候補'", source)
        self.assertIn("taskNames.forEach", source)
        self.assertIn("loopNames.forEach", source)
        self.assertIn("進捗率は確定母数がないためUNKNOWN", source)
        self.assertIn("過去headのCI成功は現在headのPASSに流用しません", source)
        self.assertNotIn("30%", source)

    def test_progress_dashboard_declares_manual_snapshot_not_live_api(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("静的な手動スナップショット", source)
        self.assertIn("追加2セットは推奨", source)
        self.assertIn("本番実証とは別", source)
        self.assertNotIn("fetch(", source)


    def test_progress_dashboard_metrics_are_evidence_safe(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        for marker in (
            "const snapshot={scope_version:",
            "criteria:[],previous:null",
            "if(!entries.length||entries.some",
            "return 'UNKNOWN'",
            "c.finalized===true&&c.state==='PASS'&&Boolean(c.evidence_url)",
            "previous.scope_version!==current.scope_version",
            "status:'SCOPE_CHANGED',scope_delta:",
            "metrics[i].textContent=snapshotValid?metricFor(dimension):'UNKNOWN'",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)


    def test_progress_dashboard_delta_verified_pass_transitions(self) -> None:
        """Execute the actual dashboard JS; provisional PASS must not count."""
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js unavailable for dashboard JavaScript regression")
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        js = source.split("function deltaFor(previous,current){", 1)[1].split(
            "const metrics=document.querySelectorAll", 1
        )[0]
        function = "function deltaFor(previous,current){" + js
        scenario = """
const row=(state,finalized)=>({criterion_id:'a',dimension:'implementation',
  state,finalized,evidence_url:'https://example.org/evidence'});
const snap=(criterion)=>({scope_version:'v1',criteria:[criterion]});
const cases=[
  [row('UNKNOWN',false),row('PASS',false),[],[]],
  [row('PASS',false),row('PASS',true),['a'],[]],
  [row('PASS',true),row('PASS',false),[],['a']],
  [row('PASS',true),row('PASS',true),[],[]]
];
for(const [before,after,newly,regressed] of cases){
  const actual=deltaFor(snap(before),snap(after));
  if(JSON.stringify(actual.newly_passed)!==JSON.stringify(newly)||
     JSON.stringify(actual.regressed)!==JSON.stringify(regressed)){
    throw new Error('verified PASS delta regression: '+JSON.stringify(actual));
  }
}
"""
        result = subprocess.run(
            [node, "-e", function + scenario],
            capture_output=True, text=True, check=False, timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_progress_dashboard_delta_keeps_scope_and_blockers_separate(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        for marker in (
            "const oldMap=new Map(",
            "const newMap=new Map(",
            "status:'SCOPE_CHANGED',scope_delta:",
            "newly_passed:changed(",
            "regressed:changed(",
            "new_blockers:changed(",
            "resolved_blockers:changed(",
            "remaining_blockers:changed(",
            "delta.status==='COMPARABLE'",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)


    def test_progress_dashboard_rejects_invalid_criterion_data(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        for marker in (
            "throw new Error('duplicate criterion_id')",
            "throw new Error('invalid state')",
            "['PASS','FAIL','BLOCKED','UNKNOWN']",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)


    def test_progress_dashboard_latest_head_ci_contract(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        for marker in (
            "function latestHeadCI(",
            "reason:'MISSING_EVIDENCE'",
            "reason:'STALE_HEAD'",
            "reason:'LATEST_HEAD_SUCCESS'",
            "reason:'LATEST_HEAD_NOT_SUCCESS'",
            "reason:'RUN_NOT_COMPLETE'",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)


    def test_progress_dashboard_validates_snapshot_before_render(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        for marker in (
            "function validateSnapshot(data)",
            "throw new Error('missing scope_version')",
            "throw new Error('criteria must be a list')",
            "throw new Error('missing criterion_id')",
            "throw new Error('duplicate criterion_id')",
            "throw new Error('invalid dimension')",
            "throw new Error('invalid state')",
            "throw new Error('finalized must be boolean')",
            "throw new Error('invalid evidence_url')",
            "try{validateSnapshot(snapshot)}catch(error)",
            "snapshotValid=false",
            "snapshotValid?metricFor(dimension):'UNKNOWN'",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)
        self.assertLess(
            source.index("try{validateSnapshot(snapshot)}catch(error)"),
            source.index("const metrics=document.querySelectorAll"),
        )


    def test_progress_dashboard_mobile_overflow_contract(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        for marker in (
            ".pv .card{min-width:0}",
            "font-size:clamp(1.1rem,4.2vw,1.6rem)",
            "overflow-wrap:anywhere",
            "@media(max-width:350px){.pv .cards{grid-template-columns:minmax(0,1fr)}",
            "@media(min-width:700px){.pv .cards{grid-template-columns:repeat(4,minmax(0,1fr))}",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)


    def test_progress_dashboard_previous_snapshot_fails_closed(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        for marker in (
            "let previousValid=snapshotValid;",
            "if(snapshotValid&&snapshot.previous!==null)",
            "try{validateSnapshot(snapshot.previous)}catch(error)",
            "previousValid=false",
            "const delta=previousValid?deltaFor(snapshot.previous,snapshot):{status:'UNKNOWN'};",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)
        self.assertLess(
            source.index("try{validateSnapshot(snapshot.previous)}catch(error)"),
            source.index("const delta=previousValid?deltaFor("),
        )


    def test_progress_dashboard_pr860_merge_proof_not_closed_loop_proof(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "ac378e389e1cd0f3ae6d85a1d37bfc4b99fe2e7a", source
        )
        self.assertIn("PR #860は2026-10-17 22:36 JSTにマージ済み", source)
        self.assertIn("マージ確認は自然closed-loopの全段階実証を意味しません", source)
        self.assertNotIn("PR #860は未確認（OPEN時点）", source)


    def test_progress_dashboard_baseline_not_current_blocker_count(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("当初マージ前候補", source)
        self.assertIn("現在の未完了数を示すものではありません", source)
        self.assertNotIn("<div>マージ前課題</div>", source)
        self.assertNotIn("<strong>merge SHA:</strong> PR #860", source)


    def test_progress_dashboard_rows_do_not_claim_pr860_open(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("#860（MERGED、criterion別PASSは未判定）", source)
        self.assertIn("PR単位 ac378e389e1c（criterion別の帰属は未確認）", source)
        self.assertNotIn("（OPEN時点）", source)


    def test_progress_dashboard_wraps_long_mobile_code(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            ".pv code{overflow-wrap:anywhere;word-break:break-word;white-space:normal}",
            source,
        )


    def test_progress_dashboard_evidence_candidates_are_not_pass(self) -> None:
        source = Path(__file__).with_name("progress-dashboard.md").read_text(
            encoding="utf-8"
        )
        section = source.split('id="pv-evidence-candidates"', 1)[1].split(
            'id="pv-contract"', 1
        )[0]
        self.assertEqual(section.count("（証跡候補・判定UNKNOWN）"), 9)
        self.assertIn("T10・T11 後続候補", section)
        self.assertIn("自然closed-loop実証を意味しません", section)
        self.assertIn("ac378e389e1cd0f3ae6d85a1d37bfc4b99fe2e7a", section)
        self.assertNotIn("（証跡候補・判定PASS）", section)


if __name__ == "__main__":
    unittest.main()
