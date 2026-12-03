from __future__ import annotations

import copy
import importlib.util
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).with_name("build_daihen_cockpit.py")
SPEC = importlib.util.spec_from_file_location("build_daihen_cockpit", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class DaihenCockpitPageTests(unittest.TestCase):
    def test_model_preserves_partial_current_expectation_and_portfolio_not_run(self):
        model = MODULE.load_model()
        self.assertEqual(model["security_code"], "6622")
        self.assertEqual(model["overall_status"], "PARTIAL")
        self.assertEqual(model["valuation"]["freshness"], "CURRENT")
        self.assertEqual(model["expectations"]["status"], "PARTIAL")
        self.assertEqual(model["portfolio_preflight"]["status"], "NOT_RUN")

    def test_page_is_japanese_first_and_surfaces_first_viewport_questions(self):
        page = MODULE.page_content(MODULE.load_model())
        self.assertIn("なぜ今日見る？", page)
        self.assertIn("前回から何が変わった？", page)
        self.assertIn("市場期待との差は？", page)
        self.assertIn("Warning / Thesis Health", page)
        self.assertIn("株価情報が古い場合", page)
        self.assertIn("二次データによる観測可能なproxy", page)
        self.assertIn("この画面は売買指示を生成しません", page)

    def test_approved_first_view_hierarchy_is_preserved(self):
        page = MODULE.page_content(MODULE.load_model())
        identity = page.index("ダイヘン / 6622")
        delta = page.index("前回から何が変わった？")
        expectations = page.index("市場期待との差は？")
        thesis = page.index("Warning / Thesis Health")
        self.assertLess(identity, delta)
        self.assertLess(delta, expectations)
        self.assertLess(expectations, thesis)
        self.assertIn("情報鮮度:", page)
        self.assertIn("株価基準日:", page)

    def test_partial_expectation_proxy_is_visible_and_not_presented_as_truth(self):
        page = MODULE.page_content(MODULE.load_model())
        self.assertIn("161.20円", page)
        self.assertIn("一部情報不足 <code>PARTIAL</code>", page)
        self.assertIn("二次データによる観測可能なproxy", page)
        self.assertNotIn("gap=0", page.split("## 3. 市場期待との差", 1)[0])

    def test_page_preserves_historical_snapshot_and_no_auto_trade_language(self):
        model = MODULE.load_model()
        snapshot = model["decision_history"]["historical_snapshot_ref"]
        page = MODULE.page_content(model)
        self.assertIn(snapshot, page)
        self.assertIn("過去snapshotを現在のResearch / Valuationで書き換えません", page)
        self.assertNotIn("買い推奨", page)
        self.assertNotIn("売り推奨", page)

    def test_page_uses_canonical_values_without_recalculation(self):
        model = MODULE.load_model()
        page = MODULE.page_content(model)
        self.assertIn("144.02円", page)
        self.assertIn("16.68倍", page)
        self.assertIn("21.00倍", page)
        self.assertIn("14.18倍", page)

    def test_scenario_delta_is_in_first_view_and_reuses_read_model(self):
        model = MODULE.load_model()
        delta = MODULE._scenario_delta(model)
        page = MODULE.page_content(model)
        self.assertEqual(delta.current.eps, 144.02)
        self.assertEqual(delta.current.forward_per, 16.68)
        self.assertEqual(delta.previous.eps, 144.02)
        self.assertEqual(delta.previous.price, 2380)
        self.assertEqual(delta.previous.forward_per, 16.53)
        self.assertEqual(delta.current.price, 2402)
        self.assertEqual(delta.earnings_direction, "UNCHANGED")
        self.assertEqual(delta.price_direction, "IMPROVED")
        self.assertEqual(delta.valuation_direction, "NARROWED")
        self.assertIn("Scenario: Base維持", page)
        self.assertIn("業績見通し", page)
        self.assertIn("Valuation余地", page)
        self.assertIn("Previous / Current の詳細値", page)
        self.assertIn("progressive-disclosure", page)
        self.assertIn("delta-indicator", page)

    def test_incompatible_previous_snapshot_basis_fails_closed(self):
        model = copy.deepcopy(MODULE.load_model())
        model["decision_history"]["previous_snapshot"].update({
            "basis": "pre_split",
            "eps": 720.10,
            "price": 11900,
            "forward_per": 16.53,
        })
        delta = MODULE._scenario_delta(model)
        self.assertEqual(delta.previous.scenario, "UNKNOWN")
        self.assertIsNone(delta.previous.eps)
        self.assertIsNone(delta.previous.price)
        self.assertIsNone(delta.previous.forward_per)
        self.assertEqual(delta.earnings_direction, "UNKNOWN")
        self.assertEqual(delta.valuation_direction, "UNKNOWN")

    def test_missing_previous_snapshot_fails_closed_instead_of_reconstructing_history(self):
        model = MODULE.load_model()
        model["decision_history"].pop("previous_snapshot")
        delta = MODULE._scenario_delta(model)
        self.assertEqual(delta.previous.scenario, "UNKNOWN")
        self.assertIsNone(delta.previous.eps)
        self.assertIsNone(delta.previous.price)
        self.assertIsNone(delta.previous.forward_per)
        self.assertEqual(delta.earnings_direction, "UNKNOWN")
        self.assertEqual(delta.valuation_direction, "UNKNOWN")
        page = MODULE.page_content(model)
        self.assertIn("前回との差分を確定するための情報が不足しています。", page)
        self.assertIn("現在値から過去値を逆算しません", page)
        self.assertIn(model["decision_history"]["comparison_ref"], page)


GENERATED_ON = date(2026, 12, 3)


def _without_data_date(page: str) -> str:
    parts = page.split('<p class="codex-data-date">', 1)
    assert len(parts) == 2, "codex-data-date element not found in page"
    head, rest = parts
    return head + rest.split("</p>", 1)[1]


class DaihenCockpitDataDateTests(unittest.TestCase):
    """#1189 I4: 共通部品「データの日付と経過日数」を H1 の直後・判断サマリーの前に1回だけ出す。"""

    def test_data_date_is_once_right_after_h1_and_before_judgment_summary(self):
        model = MODULE.load_model()
        page = MODULE.page_content(model, GENERATED_ON)
        self.assertEqual(page.count('<p class="codex-data-date">'), 1)
        h1 = page.index("# 🎯 ダイヘン 投資判断コックピット")
        part = page.index('<p class="codex-data-date">')
        summary = page.index(MODULE._judgment_summary(model).strip()[:40])
        self.assertLess(h1, part)
        self.assertLess(part, summary)
        between = page[h1:part].replace("# 🎯 ダイヘン 投資判断コックピット", "").strip()
        self.assertEqual(between, "")  # 直後（間に他の要素なし）

    def test_shows_price_as_of_and_days_from_generated_on(self):
        model = MODULE.load_model()
        self.assertEqual(model["valuation"]["price_as_of"], "2026-10-30")
        page = MODULE.page_content(model, GENERATED_ON)
        part = page.split('<p class="codex-data-date">', 1)[1].split("</p>", 1)[0]
        self.assertIn("株価基準日: ", part)
        self.assertIn('<time datetime="2026-10-30">2026-10-30</time>', part)
        self.assertIn("34日前", part)
        self.assertIn("生成日 2026-12-03 時点", part)
        self.assertNotIn("data-state=", part)  # upstream_status は渡さない（チップなし）

    def test_missing_or_unreadable_price_as_of_is_unknown(self):
        for value in (None, "", "2026-02-30", "2026/10/30", "2026-10-30T15:00:00+09:00", 20261030):
            with self.subTest(value=value):
                model = MODULE.load_model()
                if value is None:
                    model["valuation"].pop("price_as_of", None)
                else:
                    model["valuation"]["price_as_of"] = value
                page = MODULE.page_content(model, GENERATED_ON)
                part = page.split('<p class="codex-data-date">', 1)[1].split("</p>", 1)[0]
                self.assertIn("日付不明", part)
                self.assertIn("不明（新しいとは限りません）", part)
                self.assertNotIn("<time", part)

    def test_price_as_of_after_generated_on_is_flagged_as_after(self):
        model = MODULE.load_model()
        model["valuation"]["price_as_of"] = "2026-12-05"
        page = MODULE.page_content(model, GENERATED_ON)
        self.assertIn("生成日より2日後（要確認）", page)

    def test_no_judgment_words_added_and_existing_rows_kept(self):
        model = MODULE.load_model()
        before = MODULE.page_content(model, GENERATED_ON)
        part = before.split('<p class="codex-data-date">', 1)[1].split("</p>", 1)[0]
        for word in ("古い", "注意"):
            self.assertNotIn(word, part)
        self.assertIn("- 株価基準日: **2026-10-30**", before)
        self.assertIn("- 情報鮮度: ", before)
        self.assertIn("**株価情報が古い場合、現在の割安度として無警告では使用しません。**", before)
        # 部品の行を除けば、生成日を変えてもページは同じ（他の行・順序は生成日に依存しない）
        other = MODULE.page_content(model, date(2027, 1, 1))
        self.assertEqual(_without_data_date(before), _without_data_date(other))

    def test_publish_workflow_check_strings_still_present(self):
        page = MODULE.page_content(MODULE.load_model(), GENERATED_ON)
        self.assertIn("前回から何が変わった？", page)
        self.assertIn("Scenario: Base維持", page)

    def _build_into(self, tmp: str, generated_on=None):
        site = Path(tmp) / "site-src"
        site.mkdir()
        (site / "index.md").write_text("home\n", encoding="utf-8")
        with mock.patch.object(MODULE, "SITE", site):
            if generated_on is None:
                MODULE.build()
            else:
                MODULE.build(generated_on)
        return (site / "decision-cockpit" / "daihen" / "index.md").read_text(encoding="utf-8")

    def test_build_uses_given_generated_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = self._build_into(tmp, GENERATED_ON)
        self.assertIn("生成日 2026-12-03 時点", page)
        self.assertIn("34日前", page)

    def test_build_without_argument_uses_jst_today_once(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            MODULE, "_today_jst", return_value=date(2026, 11, 30)
        ) as today:
            page = self._build_into(tmp)
        today.assert_called_once_with()
        self.assertIn("生成日 2026-11-30 時点", page)
        self.assertIn("31日前", page)

    def test_today_jst_is_the_jst_calendar_date(self):
        from datetime import datetime, timezone

        class _Fixed(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 2, 15, 30, tzinfo=timezone.utc).astimezone(tz)

        with mock.patch.object(MODULE, "datetime", _Fixed):
            self.assertEqual(MODULE._today_jst(), date(2026, 12, 3))  # UTC 15:30 = JST 翌日 00:30


if __name__ == "__main__":
    unittest.main()
