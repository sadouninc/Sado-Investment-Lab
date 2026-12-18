from __future__ import annotations

import copy
import html
import importlib.util
import json
import re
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

from scripts.cockpit_ref_resolver import resolve_cockpit_ref  # noqa: E402

# 表示のテストに使う固定の記録（#1435 S3）。本物の記録（MODULE.load_model()）は株価・前回の判断・
# 足りない理由などが埋まれば変わるので、値や状態を決め打ちする検査はこちらで行う。
_SECTION = {"status": "PARTIAL", "freshness": "CURRENT", "source_refs": ["company-research:6622:2026-08-09"]}
SYNTHETIC_RECORD = {
    "security_code": "6622",
    "company_name": "ダイヘン",
    "review_context": {**_SECTION, "why_now": ["合成: 今日見る理由"], "last_material_change_at": "2026-10-29T15:00:00+09:00",
                       "next_checkpoint_refs": ["company-research:6622:FY2027-Q2"]},
    "earnings_driver": {**_SECTION, "base_profit": {"value": 17000, "unit": "million_jpy", "target_fiscal_year": "FY2027"},
                        "base_eps": {"value": 144.02, "unit": "jpy", "target_fiscal_year": "FY2027"},
                        "company_guidance": {"net_income_million_jpy": 20000, "target_fiscal_year": "FY2027"},
                        "explanation_coverage": "PARTIAL", "driver_refs": ["company-research:6622:earnings-engine"],
                        "warnings": ["DRIVER_COVERAGE_PARTIAL"]},
    "valuation": {**_SECTION, "price_as_of": "2026-10-30", "target_fiscal_year": "FY2027", "reference_price": 2402,
                  "share_basis": {"diluted_shares": 118039880, "as_of": "2026-06-30", "split_adjustment": {
                      "ratio": 5, "effective_date": "2026-10-01", "source_ref": "https://example.com/split.pdf"}},
                  "bear": {"eps": 114.37, "forward_per": 21},
                  "base": {"eps": 144.02, "forward_per": 16.68, "implied_price_per20": 2880.38},
                  "bull": {"eps": 169.43, "forward_per": 14.18}, "warnings": [], "reason_codes": []},
    "expectations": {**_SECTION, "metric": "EPS", "unit": "JPY", "consensus_value": 161.2, "analyst_count": 5,
                     "consensus_low": 144.87, "consensus_high": 178.27, "company_guidance_value": 169.42,
                     "sado_base_value": 144.02, "company_vs_consensus_pct": 0.0508684864,
                     "sado_vs_consensus_pct": -0.1065756824, "direction": "UP",
                     "warnings": ["SECONDARY_SOURCE", "CONSENSUS_IS_PROXY_NOT_TRUTH"]},
    "hypothesis": {**_SECTION, "health": "INTACT", "supporting_evidence_refs": ["company-research:6622:FY2027-Q1"],
                   "challenging_evidence_refs": [], "must_happen": ["合成: 成り立つ条件"],
                   "invalidation_conditions": ["合成: 崩れる条件"],
                   "next_checkpoint_refs": ["company-research:6622:FY2027-Q2"]},
    "portfolio_preflight": {"status": "NOT_RUN", "freshness": "UNKNOWN", "latest_snapshot_ref": None,
                            "unknown_dimensions": ["trade_intent_not_supplied"], "unset_limits": [], "source_refs": []},
    "decision_history": {**_SECTION, "latest_decision_ref": "decision:6622:latest",
                         "latest_episode_ref": "episode:6622:current",
                         "comparison_ref": "decision-comparison:6622:current-vs-latest",
                         "historical_snapshot_ref": "decision-snapshot:6622:latest:immutable",
                         "previous_snapshot": {"ref": "decision-snapshot:6622:latest:immutable", "scenario": "Base",
                                               "as_of": "2026-08-09", "basis": "split_adjusted_2026-10-01",
                                               "eps": 144.02, "price": 2380, "forward_per": 16.53}},
}


def _model():
    """SYNTHETIC_RECORD を、本物の記録と同じ read model に通す（呼ぶたびに別のコピー）。"""
    return MODULE.build_daihen_operational_read_model(copy.deepcopy(SYNTHETIC_RECORD), generated_at=MODULE.GENERATED_AT)


class DaihenCockpitPageTests(unittest.TestCase):
    def test_model_preserves_partial_current_expectation_and_portfolio_not_run(self):
        self.assertEqual(MODULE.load_model()["security_code"], "6622")
        model = _model()
        self.assertEqual(model["overall_status"], "PARTIAL")
        self.assertEqual(model["valuation"]["freshness"], "CURRENT")
        self.assertEqual(model["expectations"]["status"], "PARTIAL")
        self.assertEqual(model["portfolio_preflight"]["status"], "NOT_RUN")

    def test_page_is_japanese_first_and_surfaces_first_viewport_questions(self):
        page = MODULE.page_content(MODULE.load_model())
        self.assertIn("なぜ今日見る？", page)
        self.assertIn("前回から何が変わった？", page)
        self.assertIn("市場期待との差は？", page)
        self.assertIn("今の投資仮説は？（注意点と仮説の健全性）", page)
        self.assertIn("株価情報が古い場合", page)
        self.assertIn("二次データから観測できる代わりの指標", page)
        self.assertIn("この画面は売買指示を生成しません", page)

    def test_approved_first_view_hierarchy_is_preserved(self):
        page = MODULE.page_content(MODULE.load_model())
        identity = page.index("ダイヘン / 6622")
        delta = page.index("前回から何が変わった？")
        expectations = page.index("市場期待との差は？")
        thesis = page.index("今の投資仮説は？（注意点と仮説の健全性）")
        self.assertLess(identity, delta)
        self.assertLess(delta, expectations)
        self.assertLess(expectations, thesis)
        self.assertIn("情報鮮度:", page)
        self.assertIn("株価基準日:", page)

    def test_partial_expectation_proxy_is_visible_and_not_presented_as_truth(self):
        page = MODULE.page_content(_model())
        self.assertIn("161.20円", page)
        self.assertIn("一部情報不足 <code>PARTIAL</code>", page)
        self.assertIn("二次データから観測できる代わりの指標", page)
        self.assertNotIn("gap=0", page.split("## 3. 市場期待との差", 1)[0])

    def test_page_preserves_historical_snapshot_and_no_auto_trade_language(self):
        model = MODULE.load_model()
        snapshot = model["decision_history"]["historical_snapshot_ref"]
        page = MODULE.page_content(model)
        self.assertIn(snapshot, page)
        self.assertIn("過去の記録（snapshot）を、今の研究や株価評価で書き換えません", page)
        self.assertNotIn("買い推奨", page)
        self.assertNotIn("売り推奨", page)

    def test_page_uses_canonical_values_without_recalculation(self):
        page = MODULE.page_content(_model())
        self.assertIn("144.02円", page)
        self.assertIn("16.68倍", page)
        self.assertIn("21.00倍", page)
        self.assertIn("14.18倍", page)
        # 本物の記録も、記録された値がそのまま出る。
        model = MODULE.load_model()
        page = MODULE.page_content(model)
        for scenario in ("bear", "base", "bull"):
            self.assertIn(f"{model['valuation'][scenario]['forward_per']:,.2f}倍", page)
        self.assertIn(f"{model['valuation']['base']['eps']:,.2f}円", page)

    def test_scenario_delta_is_in_first_view_and_reuses_read_model(self):
        model = _model()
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
        self.assertIn("シナリオ: Base維持", page)
        self.assertIn("業績見通し", page)
        # #1623 (#1336 D5, ⭐️ミナ D-P4-3): 行見出しは要約文と同じ「割安余地」に揃えた
        # （旧「株価評価の余地」は同じ概念の別名で、要約の分岐文と同じカードに並んでいた）。
        self.assertIn("<div><strong>割安余地</strong>", page)
        self.assertIn("前回と今回の記録の詳細値", page)
        self.assertIn("progressive-disclosure", page)
        self.assertIn("delta-indicator", page)

    def test_incompatible_previous_snapshot_basis_fails_closed(self):
        model = copy.deepcopy(_model())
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
        model = _model()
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

    def test_delta_card_uses_one_name_for_valuation_headroom(self):
        # #1623 (#1336 D5, ⭐️ミナ D-P4-3): 「前回から何が変わった？」カードの行見出しと
        # 要約の分岐文が同じ概念を別名で呼ばない。要約文（scenario_delta._summary_ja）は変えず、
        # 行見出しを「割安余地」に揃える。分岐文が出る3つの組み合わせを合成データで作る。
        cases = (
            # (前回 EPS, 前回株価, 前回PER) → 期待する要約文
            ((140.00, 2000, 15.00), "業績見通しは改善しましたが、株価上昇が大きく、割安余地は縮小しています。"),
            ((140.00, 2402, 18.00), "業績見通しが改善し、割安余地も拡大しています。"),
            ((150.00, 2402, 15.00), "業績見通しが悪化し、割安余地も縮小しています。"),
        )
        for (eps, price, per), summary in cases:
            with self.subTest(summary=summary):
                model = _model()
                model["decision_history"]["previous_snapshot"].update({"eps": eps, "price": price, "forward_per": per})
                self.assertEqual(MODULE._scenario_delta(model).summary_ja, summary)
                card = MODULE._scenario_delta_html(model)
                self.assertIn(summary, card)
                self.assertIn("<div><strong>割安余地</strong>", card)
                self.assertNotIn("株価評価の余地", card)
                self.assertNotIn("株価評価の余地", MODULE.page_content(model))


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
        model = _model()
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
        model = _model()
        # 4節「仮説の状態（台帳）」は生成日を集計の基準にする（#130 H-B2）ので、ここでは同じ read model を渡して固定する
        hyp = MODULE.load_hypothesis_status(GENERATED_ON)
        before = MODULE.page_content(model, GENERATED_ON, hyp)
        part = before.split('<p class="codex-data-date">', 1)[1].split("</p>", 1)[0]
        for word in ("古い", "注意"):
            self.assertNotIn(word, part)
        self.assertIn("- 株価基準日: **2026-10-30**", before)
        self.assertIn("- 情報鮮度: ", before)
        self.assertIn("**株価情報が古い場合、現在の割安度として無警告では使用しません。**", before)
        # 部品の行を除けば、生成日を変えてもページは同じ（他の行・順序は生成日に依存しない）
        other = MODULE.page_content(model, date(2027, 1, 1), hyp)
        self.assertEqual(_without_data_date(before), _without_data_date(other))

    def test_publish_workflow_check_strings_still_present(self):
        page = MODULE.page_content(MODULE.load_model(), GENERATED_ON)
        self.assertIn("前回から何が変わった？", page)
        self.assertIn("シナリオ: Base維持", page)

    def _build_into(self, tmp: str, generated_on=None):
        site = Path(tmp) / "site-src"
        site.mkdir()
        (site / "index.md").write_text("home\n", encoding="utf-8")
        with mock.patch.object(MODULE, "SITE", site), mock.patch.object(MODULE, "load_model", _model):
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

    # --- #1375 / #1336 D4: 第7節「次に確認する場所」 ---

    def _section7(self, model=None):
        model = model if model is not None else MODULE.load_model()
        page = MODULE.page_content(model, GENERATED_ON)
        section = page.split("## 7. 次に確認する場所", 1)[1].split("\n---\n", 1)[0]
        self.assertEqual(section.count("<details"), 1)
        body, rest = section.split("<details", 1)
        details = rest.split("</details>", 1)[0]
        return body, details

    def test_section7_body_has_no_internal_refs_or_raw_urls(self):
        body, _ = self._section7()
        text = re.sub(r'href="[^"]*"', "", body)
        for raw in ("company-research:", "hypothesis:", "decision-snapshot:", "decision:", "forward-per:",
                    "expectation:", "issue:", "https://", "<code>"):
            self.assertNotIn(raw, text)

    def test_section7_items_say_what_and_why(self):
        body, _ = self._section7()
        for label in ("利益予想の根拠", "次の決算で確かめること", "投資仮説", "一次資料"):
            self.assertIn(f"**{label}**", body)
        self.assertGreaterEqual(body.count("何を:"), 3)
        self.assertGreaterEqual(body.count("なぜ:"), 3)
        # hypothesis: は専用ページが無いのでリンクを作らず、どこで見られるかを書く (#1607)
        hypothesis_line = next(line for line in body.splitlines() if "**投資仮説**" in line)
        self.assertNotIn("<a ", hypothesis_line)
        self.assertIn("このページの第4節で確認できます", hypothesis_line)
        self.assertNotIn("専用ページはまだありません", body)

    def test_section7_links_are_resolver_hrefs_or_primary_sources_only(self):
        model = MODULE.load_model()
        body, _ = self._section7(model)
        hrefs = re.findall(r'href="([^"]*)"', body)
        self.assertTrue(hrefs)
        resolver_hrefs = {
            resolve_cockpit_ref(ref).href
            for ref in (
                list(model["earnings_driver"].get("driver_refs") or [])
                + list(model["review_context"].get("next_checkpoint_refs") or [])
                + list(model["hypothesis"].get("source_refs") or [])
            )
        } - {None}
        primary = {ref for ref in model["source_refs"] if str(ref).startswith("https://")}
        allowed = {f"{{{{ '{href}' | relative_url }}}}" if href.startswith("/") else href for href in resolver_hrefs}
        allowed |= {html.escape(url, quote=True) for url in primary}
        for href in hrefs:
            self.assertIn(href, allowed)
        # 一次資料はすべてリンクとして出る
        for url in primary:
            self.assertIn(f'href="{html.escape(url, quote=True)}"', body)

    def test_section7_unsafe_site_path_is_not_linked(self):
        from scripts.cockpit_ref_resolver import ResolvedRef

        unsafe = ResolvedRef(ref="company-research:6622:x", href="/companies/it's/{{ x }}/", kind="COMPANY_RESEARCH", label="企業研究")
        with mock.patch.object(MODULE, "resolve_cockpit_ref", return_value=unsafe):
            html_out = MODULE._ref_links(["company-research:6622:x"])
        self.assertNotIn("<a ", html_out)
        self.assertNotIn("it's", html_out)
        self.assertIn("参照なし（専用の画面は未接続）", html_out)
        self.assertNotIn("専用ページはまだありません", html_out)
        self.assertTrue(MODULE._is_linkable_href("/companies/infrastructure/6622-daihen/"))
        self.assertFalse(MODULE._is_linkable_href("javascript:alert(1)"))

    def test_ref_links_names_the_section_only_for_unrouted_refs(self):
        # #1609 (⭐️ミナ D-P3-1 / ❤️レイ P3-1): name the section of this page.
        from scripts.cockpit_ref_resolver import ResolvedRef

        unrouted = ResolvedRef(ref="hypothesis:6622:x", href=None, kind="HYPOTHESIS", label="投資仮説")
        with mock.patch.object(MODULE, "resolve_cockpit_ref", return_value=unrouted):
            named = MODULE._ref_links(["hypothesis:6622:x"], "第4節")
            unnamed = MODULE._ref_links(["hypothesis:6622:x"])
        self.assertEqual(named, '<span class="muted">このページの第4節で確認できます</span>')
        self.assertEqual(unnamed, '<span class="muted">参照なし（専用の画面は未接続）</span>')
        self.assertNotIn("第", unnamed)
        # A line with a real link gets no section note.
        linked = MODULE._ref_links(["company-research:6622:FY2027-Q3"], "第6節")
        self.assertIn("<a ", linked)
        self.assertNotIn("で確認できます", linked)
        # Empty refs keep the existing 「参照なし」.
        self.assertEqual(MODULE._ref_links([], "第1節"), '<span class="muted">参照なし</span>')
        # The hint is escaped like any other text.
        with mock.patch.object(MODULE, "resolve_cockpit_ref", return_value=unrouted):
            self.assertNotIn("<b>", MODULE._ref_links(["hypothesis:6622:x"], "<b>"))

    def test_section7_names_the_section_that_shows_each_item(self):
        # #1609: if none of a line's refs has a page, each line names the
        # numbered section of this page that shows that content.
        from scripts.cockpit_ref_resolver import ResolvedRef

        unrouted = ResolvedRef(ref="x", href=None, kind="CANONICAL_UNROUTED", label="専用ページ未生成")
        with mock.patch.object(MODULE, "resolve_cockpit_ref", return_value=unrouted):
            body = MODULE._next_check_places(MODULE.load_model())
        expected = {"**利益予想の根拠**": "第1節", "**次の決算で確かめること**": "第6節", "**投資仮説**": "第4節"}
        for label, section in expected.items():
            line = next(line for line in body.splitlines() if label in line)
            self.assertIn(f"このページの{section}で確認できます", line)

    def test_section7_does_not_invent_a_checkpoint_date(self):
        body, _ = self._section7()
        line = next(line for line in body.splitlines() if "**次の決算で確かめること**" in line)
        self.assertIn("予定日はデータにありません", line)
        self.assertNotIn("FY2027-Q2", line)
        self.assertIsNone(re.search(r"\d{4}-\d{2}-\d{2}", line))
        # read model に日付がある場合だけ出す
        model = copy.deepcopy(MODULE.load_model())
        model["review_context"]["next_checkpoint_at"] = "2027-02-01"
        body, _ = self._section7(model)
        line = next(line for line in body.splitlines() if "**次の決算で確かめること**" in line)
        self.assertIn("予定日 2027-02-01", line)

    def test_section7_details_keep_all_refs(self):
        model = MODULE.load_model()
        _, details = self._section7(model)
        self.assertIn("<summary>出典・監査用の参照（内部ID）</summary>", details)
        self.assertNotIn(" open", details.split(">", 1)[0])
        codes = re.findall(r"<code>([^<]*)</code>", details)
        groups = (
            model["earnings_driver"].get("driver_refs"),
            model["review_context"].get("next_checkpoint_refs"),
            model["hypothesis"].get("source_refs"),
            model["source_refs"],
        )
        expected = [html.escape(str(ref), quote=True) for group in groups for ref in list(group or [])]
        self.assertEqual(codes, expected)
        self.assertIn(f"全 source refs（{len(model['source_refs'])}件）", details)

    def test_today_jst_is_the_jst_calendar_date(self):
        from datetime import datetime, timezone

        class _Fixed(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 2, 15, 30, tzinfo=timezone.utc).astimezone(tz)

        with mock.patch.object(MODULE, "datetime", _Fixed):
            self.assertEqual(MODULE._today_jst(), date(2026, 12, 3))  # UTC 15:30 = JST 翌日 00:30


def _hyp_row(**over):
    row = {
        "hypothesis_id": "hyp-6622-multi-driver-profit",
        "version": 2,
        "status": "ACTIVE",
        "evidence_state": "UNDETERMINED",
        "supporting": 0,
        "contradicting": 0,
        "latest_observation_date": None,
        "evidence_age_days": None,
        "next_check_date": None,
        "incomplete_fields": ["discovery.why_now"],
    }
    row.update(over)
    return row


def _observation_scope(card):
    """1枚目の仮説カードのうち「仮説状態:」から「確認すべき注意点」の手前まで（#1627 P3-3）。"""
    return card.split("仮説状態:", 1)[1].split("確認すべき注意点", 1)[0]


def _hyp_status(rows, status="OK", reason=None):
    return {"schema": "investment_hypothesis_status_v1", "status": status, "reason": reason,
            "as_of": "2026-12-03T23:59:59+09:00", "securities": {"6622": rows} if rows is not None else {},
            "unlinked": [], "disclaimer": "x"}


class HypothesisStatusSectionTests(unittest.TestCase):
    """#130 H-B2: 4節「仮説の状態（台帳）」。"""

    def _section4(self, hyp_status=None):
        page = MODULE.page_content(MODULE.load_model(), GENERATED_ON, hyp_status)
        return page.split("## 4. 投資仮説は生きているか", 1)[1].split("## 5.", 1)[0]

    def test_repo_ledger_row_for_6622_is_shown_in_section4(self):
        section = self._section4()  # 実際の台帳・仮説ファイルを読む
        self.assertIn("### 仮説の状態（台帳）", section)
        # 版・状態は記録の更新で変わるので、読んだ値がそのまま出ることを見る（#1435 S3）。
        rows = MODULE.load_hypothesis_status(GENERATED_ON)["securities"]["6622"]
        self.assertIn("hyp-6622-multi-driver-profit", [row["hypothesis_id"] for row in rows])
        for row in rows:
            self.assertIn(f"<caption>仮説 <code>{row['hypothesis_id']}</code> 第{row['version']}版</caption>", section)
            self.assertRegex(section, rf'<tr><th scope="row">状態</th><td>[^<]* <code>{row["status"]}</code></td></tr>')
        fixed = self._section4(_hyp_status([_hyp_row()]))
        self.assertIn("<caption>仮説 <code>hyp-6622-multi-driver-profit</code> 第2版</caption>", fixed)
        self.assertIn('<tr><th scope="row">状態</th><td>監視中 <code>ACTIVE</code></td></tr>', fixed)
        self.assertIn("未設定: 今見る理由（discovery.why_now）", fixed)
        for header in ("状態", "支持・反証の件数", "最新の観測日", "根拠の古さ", "次の確認日", "未設定の項目"):
            self.assertIn(f'<th scope="row">{header}</th>', section)

    def test_each_hypothesis_is_a_two_column_table_for_phone_width(self):
        # ⭐️ミナ P2-1: 7列の表は 320/390px で1文字ずつ縦に折れたため、仮説1件=「項目 | 値」の2列にする
        section = self._section4(_hyp_status([_hyp_row()]))
        table = section.split("<table>", 1)[1].split("</table>", 1)[0]
        self.assertNotIn("<thead>", table)
        for line in table.splitlines():
            if line.startswith("<tr>"):
                self.assertEqual(line.count("<th"), 1)
                self.assertEqual(line.count("<td>"), 1)

    def test_existing_section4_parts_are_kept_before_the_ledger_table(self):
        section = self._section4(_hyp_status([_hyp_row()]))
        for part in ("### 起きる必要があること（Must happen）", "### 反証・無効化条件", "支える根拠:", "反する根拠:"):
            self.assertIn(part, section)
            self.assertLess(section.index(part), section.index("### 仮説の状態（台帳）"))

    def test_zero_observations_are_not_shown_as_fine(self):
        section = self._section4(_hyp_status([_hyp_row()]))
        self.assertIn("観測なし（0件）", section)
        self.assertIn("分類済みの観測なし <code>UNDETERMINED</code>", section)
        self.assertIn('<th scope="row">最新の観測日</th><td>観測なし</td>', section)
        self.assertIn('<th scope="row">根拠の古さ</th><td>観測なし</td>', section)
        for word in ("問題なし", "<td>—</td>", "<td>0日</td>"):
            self.assertNotIn(word, section)

    def test_no_dated_checkpoint_says_so(self):
        section = self._section4(_hyp_status([_hyp_row()]))
        self.assertIn('<th scope="row">次の確認日</th><td>日付の決まった確認点なし</td>', section)
        dated = self._section4(_hyp_status([_hyp_row(next_check_date="2027-02-10")]))
        self.assertIn("<td>2027-02-10</td>", dated)
        self.assertNotIn("日付の決まった確認点なし", dated)

    def test_observed_row_shows_counts_date_and_age(self):
        section = self._section4(_hyp_status([_hyp_row(
            evidence_state="BOTH_PRESENT", supporting=2, contradicting=1,
            latest_observation_date="2026-11-30", evidence_age_days=3, incomplete_fields=[])]))
        self.assertIn("支持 2件 / 反証 1件", section)
        self.assertIn("<td>2026-11-30</td>", section)
        self.assertIn("<td>3日</td>", section)
        self.assertIn("<td>未設定の項目なし</td>", section)

    def test_each_hypothesis_is_its_own_row_never_summed(self):
        rows = [_hyp_row(hypothesis_id="hyp-6622-a", supporting=3, evidence_state="SUPPORTING_ONLY"),
                _hyp_row(hypothesis_id="hyp-6622-b", contradicting=2, evidence_state="CONTRADICTING_ONLY")]
        section = self._section4(_hyp_status(rows))
        self.assertEqual(section.count("<table>"), 2)
        self.assertIn("<code>hyp-6622-a</code>", section)
        self.assertIn("<code>hyp-6622-b</code>", section)
        self.assertIn("支持 3件 / 反証 0件", section)
        self.assertIn("支持 0件 / 反証 2件", section)
        self.assertNotIn("支持 3件 / 反証 2件", section)

    def test_label_column_has_the_same_fixed_width_in_every_table(self):
        # #1413（⭐️ミナ P3-1）: 長い仮説ID・未設定5項目の表と短い表で、行見出し列の幅が揃う
        long_missing = ["discovery.why_now", "discovery.must_happen", "discovery.invalidation",
                        "discovery.time_horizon", "discovery.watch_triggers"]
        rows = [_hyp_row(hypothesis_id="hyp-6622-a"),
                _hyp_row(hypothesis_id="hyp-6622-" + "very-long-hypothesis-identifier-" * 3,
                         incomplete_fields=long_missing)]
        section = self._section4(_hyp_status(rows))
        tables = re.findall(r"<table>(.*?)</table>", section, flags=re.S)
        self.assertEqual(len(tables), 2)
        colgroups = [re.search(r"<colgroup>.*?</colgroup>", table, flags=re.S) for table in tables]
        self.assertTrue(all(colgroups), tables)
        expected = '<colgroup><col style="width: 8em"><col></colgroup>'
        self.assertEqual([m.group(0) for m in colgroups], [expected, expected])
        for table in tables:
            # colgroup は caption の後、tbody の前（HTML の内容モデル）
            self.assertLess(table.index("</caption>"), table.index("<colgroup>"))
            self.assertLess(table.index("</colgroup>"), table.index("<tbody>"))

    def test_note_names_the_hypothesis_status_table_as_subject(self):
        # #1413（⭐️ミナ P3-2）: 注記の主語は「仮説の状態の表は」
        section = self._section4(_hyp_status([_hyp_row()]))
        self.assertIn("仮説の状態の表は、人や Research が分類済みの観測を仮説ごとに並べたものです。", section)
        self.assertNotIn("この表は", section)

    def test_status_not_ok_shows_reason_and_page_still_builds(self):
        section = self._section4(_hyp_status(None, status="UNKNOWN", reason="ledger payload invalid"))
        # ⭐️ミナ P3-1: 読めたが判定できない UNKNOWN は「確認できませんでした」、読み込み失敗 ERROR とは分ける
        self.assertIn("仮説の状態を確認できませんでした（ledger payload invalid）。観測の有無・件数は確認できません。", section)
        self.assertNotIn("読み込めませんでした", section)
        error = self._section4(_hyp_status(None, status="ERROR", reason="OSError: x"))
        self.assertIn("仮説台帳を読み込めませんでした（OSError: x）", error)
        self.assertNotIn("<table>", section)
        self.assertIn("### 起きる必要があること（Must happen）", section)

    def test_unreadable_ledger_becomes_error_not_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "ledger-v1.json"
            bad.write_text("{not json", encoding="utf-8")
            with mock.patch.object(MODULE, "LEDGER_PATH", bad):
                status = MODULE.load_hypothesis_status(GENERATED_ON)
                page = MODULE.page_content(MODULE.load_model(), GENERATED_ON)
        from scripts.investment_hypotheses import STATUS_KEYS

        self.assertEqual(tuple(status), STATUS_KEYS)  # 失敗時も read model と同じキー
        self.assertEqual(status["status"], "ERROR")
        self.assertEqual(status["reason"], "JSONDecodeError: ledger-v1.json")  # リポジトリ外はファイル名だけ
        self.assertNotIn(tmp, status["reason"])
        self.assertIn("仮説台帳を読み込めませんでした（JSONDecodeError", page)
        self.assertIn("## 5. 売買前のポートフォリオ影響", page)

    def test_missing_file_reason_has_no_absolute_path(self):
        # ❤️レイ / ⭐️ミナ P3-2: 公開ページに runner の絶対パスを出さない
        missing = MODULE.ROOT / "data" / "research" / "evidence" / "no-such-ledger.json"
        with mock.patch.object(MODULE, "LEDGER_PATH", missing):
            status = MODULE.load_hypothesis_status(GENERATED_ON)
        self.assertEqual(status["reason"], "FileNotFoundError: data/research/evidence/no-such-ledger.json")
        self.assertNotIn(str(MODULE.ROOT), status["reason"])

    def test_unexpected_exception_still_does_not_stop_the_page(self):
        # ❤️レイ P3-1: TypeError / KeyError でもページ生成を止めない
        for exc in (TypeError("bad type"), KeyError("hypothesis_id")):
            with mock.patch.object(MODULE, "build_hypothesis_status", side_effect=exc):
                status = MODULE.load_hypothesis_status(GENERATED_ON)
                page = MODULE.page_content(MODULE.load_model(), GENERATED_ON)
            self.assertEqual(status["status"], "ERROR")
            self.assertTrue(status["reason"].startswith(type(exc).__name__))
            self.assertIn("仮説台帳を読み込めませんでした", page)
            self.assertIn("## 5. 売買前のポートフォリオ影響", page)

    def test_no_rows_for_6622_is_not_read_as_no_problem(self):
        section = self._section4(_hyp_status([]))
        self.assertIn("まだ登録されていません", section)
        self.assertIn("問題がないことを意味しません", section)

    def test_no_verdict_or_trade_words(self):
        section = self._section4()
        self.assertIn("仮説が正しいかどうかは判定せず、投資推奨でもありません", section)
        ledger_part = section.split("### 仮説の状態（台帳）", 1)[1]
        for word in ("正しい仮説", "崩れた", "崩れている", "BUY", "SELL", "HOLD", "買い", "売り"):
            self.assertNotIn(word, ledger_part)

    def test_as_of_is_jst_end_of_generated_day(self):
        as_of = MODULE.hypothesis_as_of(date(2026, 12, 3))
        self.assertEqual(as_of.isoformat(), "2026-12-03T23:59:59+09:00")
        self.assertEqual(MODULE.load_hypothesis_status(date(2026, 12, 3))["as_of"], "2026-12-03T23:59:59+09:00")

    def test_build_between_jst_midnight_and_9am_uses_the_jst_day(self):
        from datetime import datetime, timezone

        class _Fixed(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 2, 15, 30, tzinfo=timezone.utc).astimezone(tz)  # JST 12/3 00:30

        seen = []
        real = MODULE.build_hypothesis_status

        def spy(ledger, hypotheses, *, as_of):
            seen.append(as_of)
            return real(ledger, hypotheses, as_of=as_of)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(MODULE, "datetime", _Fixed), \
                mock.patch.object(MODULE, "build_hypothesis_status", spy):
            site = Path(tmp) / "site-src"
            site.mkdir()
            (site / "index.md").write_text("home\n", encoding="utf-8")
            with mock.patch.object(MODULE, "SITE", site):
                MODULE.build()
            page = (site / "decision-cockpit" / "daihen" / "index.md").read_text(encoding="utf-8")
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].date(), date(2026, 12, 3))
        self.assertEqual(seen[0].utcoffset().total_seconds(), 9 * 3600)
        self.assertIn("集計の基準: 2026-12-03（日本時間）", page)


class FixedRecordDisplayTests(unittest.TestCase):
    """#1435（#1336 D2・D3）: 固定の記録を今の状態に見せない。"""

    def _page(self, model=None, hyp=None):
        return MODULE.page_content(model or _model(), GENERATED_ON, hyp or _hyp_status([_hyp_row()]))

    def _basis(self, model=None, hyp=None):
        page = self._page(model, hyp)
        self.assertEqual(page.count("cockpit-record-basis"), 1)
        return page.split('<div class="notice-card cockpit-record-basis">', 1)[1].split("</div>", 1)[0]

    # 仕様1
    def test_record_basis_is_once_near_the_top(self):
        page = self._page()
        self.assertEqual(page.count("自動では更新されません"), 1)
        self.assertLess(page.index("codex-data-date"), page.index("cockpit-record-basis"))
        self.assertLess(page.index("cockpit-record-basis"), page.index("30秒で分かる判断材料"))
        # #1520: 日付は単位（span/time）に入ったので、見える文言はタグを除いて比べる（文言は不変）。
        self.assertIn("株価の日付: 2026-10-30 / 前回の判断の日付: 2026-08-09", re.sub(r"<[^>]+>", "", self._basis()))

    def test_record_basis_without_dates_says_unknown(self):
        model = _model()
        model["valuation"].pop("price_as_of")
        model["decision_history"].pop("previous_snapshot")
        self.assertIn("株価の日付: 日付不明 / 前回の判断の日付: 日付不明", re.sub(r"<[^>]+>", "", self._basis(model)))

    # #1520: ラベル＋日付を1単位にしてスマホ幅でラベルの途中で折らない。
    def test_record_basis_dates_are_nowrap_units(self):
        self.assertIn(
            '<span class="cockpit-date" style="white-space: nowrap">株価の日付: <time datetime="2026-10-30">2026-10-30</time></span>'
            ' / '
            '<span class="cockpit-date" style="white-space: nowrap">前回の判断の日付: <time datetime="2026-08-09">2026-08-09</time></span>',
            self._basis(),
        )

    def test_record_basis_unknown_dates_stay_inside_units(self):
        model = _model()
        model["valuation"]["price_as_of"] = "not-a-date"
        model["decision_history"].pop("previous_snapshot")
        basis = self._basis(model)
        self.assertIn('<span class="cockpit-date" style="white-space: nowrap">株価の日付: 日付不明</span>', basis)
        self.assertIn('<span class="cockpit-date" style="white-space: nowrap">前回の判断の日付: 日付不明</span>', basis)
        self.assertNotIn("not-a-date", basis)

    # 仕様2
    def test_comparison_table_has_dates_from_data_and_japanese_rows(self):
        model = _model()
        model["valuation"].update(price_as_of="2026-11-13", target_fiscal_year="FY2099")
        model["decision_history"]["previous_snapshot"]["as_of"] = "2026-07-07"
        table = MODULE._scenario_delta_html(model)
        self.assertIn("<th>前回（2026-07-07 の判断）</th><th>今回の記録（株価 2026-11-13）</th>", table)
        for row in ("シナリオ", "EPS（FY2099）", "予想PER"):
            self.assertIn(f"<tr><th>{row}</th>", table)
        self.assertIn("今回は最新の株価ではありません", table)
        for word in ("Previous", "Current", "Forward PER"):
            self.assertNotIn(word, table)

    def test_comparison_table_without_dates_says_unknown(self):
        model = _model()
        model["valuation"].update(price_as_of=None, target_fiscal_year=None)
        model["decision_history"]["previous_snapshot"]["as_of"] = "2026-02-30"  # 存在しない日
        table = MODULE._scenario_delta_html(model)
        self.assertIn("<th>前回（日付不明 の判断）</th><th>今回の記録（株価 日付不明）</th>", table)
        self.assertIn("EPS（対象年度不明）", table)

    # 仕様3
    def _item(self, html_text, name):
        return re.search(rf"<li><strong>{name}</strong>.*?</li>", html_text, flags=re.S).group(0)

    def _groups(self, out):
        """（理由がある項目の名前, 「理由の記録がない項目」の名前）。"""
        head, _, tail = out.partition("<p><strong>理由の記録がない項目")
        return tuple(re.findall(r"<li><strong>(.*?)</strong>", part) for part in (head, tail))

    def test_breakdown_puts_items_without_a_reason_together_at_the_end(self):
        names = [name for _, name, _ in MODULE.SECTION_IMPACT_JA]

        def build(with_reason):
            model = MODULE.load_model()
            for key, name, _ in MODULE.SECTION_IMPACT_JA:
                model[key].update(status="PARTIAL", warnings=["SECONDARY_SOURCE"] if name in with_reason else [],
                                  reason_codes=[], unknown_dimensions=[])
            return MODULE._section_breakdown(model)

        for with_reason in ([], names[:1], ["投資仮説", "前回の判断"], names[1:], names):
            with self.subTest(with_reason=with_reason):
                out = build(with_reason)
                without = [name for name in names if name not in with_reason]
                # 元の順のまま、どの項目もどちらか一方に1回だけ出る。
                self.assertEqual(self._groups(out), (with_reason, without))
                for _, name, impact in MODULE.SECTION_IMPACT_JA:
                    item = self._item(out, name)
                    self.assertIn("一部情報不足 <code>PARTIAL</code>", item)
                    self.assertIn(f"影響する場所: {html.escape(impact)}", item)
                    self.assertEqual("足りないもの: " in item, name in with_reason)
                # 「記録されていません」の文は、理由のない項目があるときだけ1回。
                self.assertEqual(out.count("データに記録されていません"), 1 if without else 0)
                self.assertEqual(f"理由の記録がない項目（{len(without)}件）" in out, bool(without))
                self.assertNotIn("<ul>\n</ul>", out)
                self.assertEqual(out.count("<ul>"), out.count("</ul>"))

    def test_breakdown_lists_status_missing_and_impact_per_section(self):
        names = [name for _, name, _ in MODULE.SECTION_IMPACT_JA]
        # 本物の記録は、理由が全部埋まっても・全部なくなっても正しい。全項目が1回だけ出ることを見る（#1435 S3）。
        for label, model in (("本物の記録", MODULE.load_model()), ("合成の記録", _model())):
            with self.subTest(label):
                out = MODULE._section_breakdown(model)
                self.assertEqual(out.count("<li>"), len(names))
                reasons, unexplained = self._groups(out)
                self.assertEqual(sorted(reasons + unexplained), sorted(names))
                self.assertEqual(out.count("足りないもの: "), len(reasons))
                self.assertEqual(out.count("影響する場所: "), len(names))
        self.assertTrue(reasons and unexplained)  # 合成の記録は理由あり・なしの混在
        item = self._item(out, "利益予想")
        self.assertIn("一部情報不足 <code>PARTIAL</code>", item)
        self.assertIn("事業別の根拠の一部", item)
        self.assertNotIn("DRIVER_COVERAGE_PARTIAL", item)
        self.assertIn("検討中の売買の条件", self._item(out, "保有資産への影響"))
        self.assertIn("情報不足の内訳", self._page())

    def test_breakdown_reads_all_three_fields_and_dedupes(self):
        model = _model()
        model["valuation"].update(warnings=["PRICE_STALE_FOR_E2E"], reason_codes=["PRICE_STALE_FOR_E2E", "NEW_<CODE>"],
                                  unknown_dimensions="dim_x")
        item = self._item(MODULE._section_breakdown(model), "予想PER")
        self.assertEqual(item.count("新しい株価"), 1)
        self.assertIn("その他（<code>NEW_&lt;CODE&gt;</code>）", item)
        self.assertIn("その他（<code>dim_x</code>）", item)  # 文字列1つでも1文字ずつに割らない

    def test_breakdown_without_reason_does_not_guess(self):
        model = _model()
        model["hypothesis"].update(status="PARTIAL")
        model["decision_history"].update(status="OK")
        model.pop("review_context")
        out = MODULE._section_breakdown(model)
        reasons, unexplained = self._groups(out)
        self.assertIn("投資仮説", unexplained)
        self.assertIn("前回の判断", reasons)  # OK は「理由の記録がない」に入れない
        self.assertIn("足りないもの: 記録なし", self._item(out, "前回の判断"))
        missing = self._item(out, "今日見る理由")
        self.assertIn("<code>UNKNOWN</code>", missing)
        self.assertIn("今日見る理由", unexplained)

    # 仕様4
    def test_fixed_current_is_not_shown_as_todays_state(self):
        model = _model()
        model["freshness"]["overall"] = "CURRENT"
        page = self._page(model)
        self.assertNotIn("現在確認できる情報", page)
        section2 = page.split("## 2. ", 1)[1].split("## 3.", 1)[0]
        self.assertIn("鮮度: 株価は 2026-10-30 時点の記録", section2)
        self.assertNotIn("CURRENT", section2)
        codes = page.split('<details class="cockpit-attention-codes">', 1)[1].split("</details>", 1)[0]
        self.assertIn("記録上の鮮度 全体: CURRENT", codes)
        self.assertIn("記録上の鮮度 valuation: CURRENT", codes)
        self.assertNotIn("CURRENT", page.replace(codes, ""))

    def test_not_current_freshness_is_still_visible(self):
        model = _model()
        for code, label in (("STALE", "情報が古いため再確認が必要"), ("UNKNOWN", "鮮度を確認できません"),
                            (None, "鮮度を確認できません")):
            with self.subTest(code=code):
                model["valuation"]["freshness"] = code
                section2 = self._page(model).split("## 2. ", 1)[1].split("## 3.", 1)[0]
                self.assertIn(label, section2)

    def test_raw_codes_stay_available_when_nothing_needs_attention(self):
        model = _model()
        model["overall_status"] = "OK"
        model["freshness"] = {"overall": "CURRENT", "stale_components": [], "unknown_components": []}
        for name in ("earnings_driver", "valuation", "expectations"):
            model[name]["warnings"] = []
        self.assertIn("記録上の鮮度 全体: CURRENT", MODULE._attention_summary(model))

    # 仕様5
    def test_next_check_comes_from_refs_and_does_not_assert_publication(self):
        model = _model()
        model["review_context"]["next_checkpoint_refs"] = ["company-research:6622:FY2031-Q3"]
        model["hypothesis"]["next_checkpoint_refs"] = ["company-research:6622:FY2031-Q3", "event:<x>"]
        for text in (MODULE._judgment_summary(model), MODULE._decision_history_summary(model)):
            self.assertIn("記録上の確認点: FY2031 Q3 の決算、<code>event:&lt;x&gt;</code>", text)
            self.assertIn("公表済みかどうかは、このページのデータでは分かりません", text)
            self.assertNotIn("FY2027", text)
            self.assertNotIn("利益転換、最新株価", text)

    def test_next_check_without_refs_says_no_record(self):
        model = _model()
        model["review_context"].pop("next_checkpoint_refs")
        model["hypothesis"]["next_checkpoint_refs"] = []
        self.assertIn("<strong>次に確認すること:</strong> 記録なし", MODULE._judgment_summary(model))

    # 仕様6
    def test_observation_after_the_price_date_is_announced_with_link(self):
        hyp = _hyp_status([_hyp_row(supporting=1, latest_observation_date="2026-11-05"),
                           _hyp_row(hypothesis_id="hyp-6622-b", supporting=1, latest_observation_date="2026-11-20"),
                           _hyp_row(hypothesis_id="hyp-6622-c")])
        page = self._page(hyp=hyp)
        basis = self._basis(hyp=hyp)
        self.assertIn("仮説の観測があります（最新 2026-11-20）", basis)
        self.assertIn("ページの数値には反映されていません", basis)
        self.assertIn('href="#hypothesis-status"', basis)
        self.assertEqual(page.count('id="hypothesis-status"'), 1)
        self.assertLess(page.index('id="hypothesis-status"'), page.index("### 仮説の状態（台帳）"))
        self.assertGreater(page.index('id="hypothesis-status"'), page.index("## 4. "))

    def test_no_later_observation_adds_nothing(self):
        for latest in (None, "2026-10-29", "2026-10-30"):  # 同じ日は「後」ではない
            with self.subTest(latest=latest):
                basis = self._basis(hyp=_hyp_status([_hyp_row(latest_observation_date=latest)]))
                self.assertNotIn("観測", basis)
        self.assertNotIn("観測", self._basis(hyp=_hyp_status(None)))  # 仮説の登録なし

    def test_unreadable_ledger_is_distinct_from_zero(self):
        for status in ("ERROR", "UNKNOWN"):
            basis = self._basis(hyp=_hyp_status(None, status=status, reason="x"))
            self.assertIn("確認できませんでした", basis)
            self.assertNotIn("観測があります", basis)

    def test_uncomparable_dates_are_not_read_as_zero(self):
        self.assertIn("確認できませんでした",
                      self._basis(hyp=_hyp_status([_hyp_row(latest_observation_date="2026/11/05")])))
        model = _model()
        model["valuation"]["price_as_of"] = None
        self.assertIn("確認できませんでした",
                      self._basis(model, _hyp_status([_hyp_row(latest_observation_date="2026-11-05")])))

    # 仕様7
    def test_health_is_shown_as_a_recorded_value(self):
        page = self._page()
        self.assertIn("INTACT（記録上の値・判定日の記録なし）", page)
        card = page.split("cockpit-thesis-summary", 1)[1].split("</div>", 1)[0]
        # #1625: 1枚目の文言は「台帳の観測の要約＋第4節へのリンク」に変わった（第4節へのリンクは残す）。
        self.assertIn('<a href="#hypothesis-status">第4節</a>', card)

    def test_missing_health_is_not_labelled_as_recorded(self):
        model = _model()
        model["hypothesis"]["health"] = None
        page = self._page(model)
        self.assertIn("仮説の健全性: <code>取得できません</code>", page)
        self.assertNotIn("記録上の値・判定日", page)


class FirstViewObservationSummaryTests(unittest.TestCase):
    """#1625（#1336 D5、🌙ルナ #1247 7833306506）: 1枚目の仮説カードに台帳の観測の要約を、
    「仮説の健全性」と同じカード内に出す。INTACT を「観測0件」と同じ視野に置き、健全と確認済みに読ませない。"""

    def _card(self, hyp):
        page = MODULE.page_content(_model(), GENERATED_ON, hyp)
        self.assertEqual(page.count("cockpit-thesis-summary"), 1)
        return page.split("cockpit-thesis-summary", 1)[1].split("</div>", 1)[0]

    # (a) 今の実データ相当（仮説1件・支持0・反証0・次の確認日なし）
    def test_zero_observations_are_beside_health_in_the_card(self):
        card = self._card(_hyp_status([_hyp_row()]))
        self.assertIn("仮説の健全性: <code>INTACT（記録上の値・判定日の記録なし）</code>", card)
        self.assertIn("台帳の観測: 観測なし（0件）", card)
        self.assertIn("次の確認日: 日付の決まった確認点なし", card)

    def test_dated_next_check_is_shown(self):
        card = self._card(_hyp_status([_hyp_row(next_check_date="2027-02-10")]))
        self.assertIn("次の確認日: 2027-02-10", card)
        self.assertNotIn("日付の決まった確認点なし", card)

    def test_health_wording_is_not_rewritten(self):
        # 観測0件でも健全性を「未判定」等に言い換えない（read model に判定の有無がないため）
        card = self._card(_hyp_status([_hyp_row()]))
        self.assertIn("<code>INTACT（記録上の値・判定日の記録なし）</code>", card)
        self.assertNotIn("未判定", card)

    # (b) 支持・反証あり
    def test_supporting_and_contradicting_counts(self):
        card = self._card(_hyp_status([_hyp_row(supporting=2, contradicting=1, evidence_state="BOTH_PRESENT",
                                                next_check_date="2027-02-10")]))
        self.assertIn("台帳の観測: 支持 2件 / 反証 1件", card)
        self.assertNotIn("観測なし", card)

    # (c) 仮説2件は合算・相殺しない
    def test_multiple_hypotheses_are_not_summed(self):
        rows = [_hyp_row(hypothesis_id="hyp-6622-a", supporting=3, evidence_state="SUPPORTING_ONLY"),
                _hyp_row(hypothesis_id="hyp-6622-b", contradicting=2, evidence_state="CONTRADICTING_ONLY")]
        card = self._card(_hyp_status(rows))
        self.assertIn("台帳の仮説: 2件（観測あり 2件）", card)
        for summed in ("支持 3件 / 反証 2件", "5件", "支持 3件", "反証 2件"):
            self.assertNotIn(summed, card)
        mixed = self._card(_hyp_status([_hyp_row(hypothesis_id="hyp-6622-a", supporting=1),
                                        _hyp_row(hypothesis_id="hyp-6622-b")]))
        self.assertIn("台帳の仮説: 2件（観測あり 1件）", mixed)

    # (d) read model が OK でない、または 6622 の行がない → 0件と書かない
    def test_unreadable_or_missing_is_not_zero(self):
        cases = {"ERROR": _hyp_status(None, status="ERROR", reason="x"),
                 "UNKNOWN": _hyp_status([_hyp_row()], status="UNKNOWN", reason="x"),
                 "no_row": _hyp_status(None),
                 "empty_rows": _hyp_status([])}
        for name, hyp in cases.items():
            with self.subTest(name):
                card = self._card(hyp)
                self.assertIn("台帳の観測: 観測の有無を確認できません", card)
                # #1627（❤️レイ P3-3）: 検索範囲は「仮説状態:」から「確認すべき注意点」の手前まで。
                # カード末尾の「確認すべき注意点: N件」が 10件・20件… のとき誤って失敗しないため。
                self.assertNotIn("0件", _observation_scope(card))
                self.assertNotIn("観測なし", card)

    # (e) 第4節へのリンクが残る
    def test_link_to_section4_is_kept(self):
        for hyp in (_hyp_status([_hyp_row()]), _hyp_status(None, status="ERROR", reason="x"),
                    _hyp_status([_hyp_row(hypothesis_id="a"), _hyp_row(hypothesis_id="b")])):
            with self.subTest(hyp=hyp["status"]):
                self.assertIn('<a href="#hypothesis-status">第4節</a>', self._card(hyp))

    def test_section4_words_match_the_card(self):
        # 1枚目と第4節で同じ語（「観測なし（0件）」「日付の決まった確認点なし」）を使う
        page = MODULE.page_content(_model(), GENERATED_ON, _hyp_status([_hyp_row()]))
        section4 = page.split("### 仮説の状態（台帳）", 1)[1]
        self.assertIn("観測なし（0件）", section4)
        self.assertIn("日付の決まった確認点なし", section4)

    def test_no_new_tokens_or_trade_words(self):
        card = self._card(_hyp_status([_hyp_row()]))
        for word in ("買い", "売り", "推奨", "点数", "class="):
            self.assertNotIn(word, card.split("仮説状態:", 1)[1].split("確認すべき注意点", 1)[0])

    # #1627（❤️レイ P3-3）: 注意点が 10件のとき「確認すべき注意点: 10件」が出るが、(d) の検査はそれを拾わない。
    def test_unreadable_check_ignores_ten_warnings_in_card_tail(self):
        model = _model()
        model["earnings_driver"]["warnings"] = [f"SYNTHETIC_WARNING_{i}" for i in range(10)]
        model["valuation"]["warnings"] = []
        model["expectations"]["warnings"] = []
        page = MODULE.page_content(model, GENERATED_ON, _hyp_status(None, status="ERROR", reason="x"))
        card = page.split("cockpit-thesis-summary", 1)[1].split("</div>", 1)[0]
        self.assertIn("確認すべき注意点: 10件", card)  # 合成データが想定どおり 10件になっていること
        self.assertIn("台帳の観測: 観測の有無を確認できません", card)
        self.assertNotIn("0件", _observation_scope(card))
        # 範囲内に「0件」が出れば引き続き検出する（検査は緩めていない）
        self.assertIn("0件", _observation_scope(card.replace("観測の有無を確認できません", "観測なし（0件）")))

    # #1627（⭐️ミナ D-P4-6）: 「詳しくは第4節」を1つの keep-all 単位にして、
    # スマートフォン幅で「詳／しくは」「第4／節」と語の途中で折れないようにする。
    def test_see_section4_link_is_one_keep_all_unit(self):
        for hyp in (_hyp_status([_hyp_row()]), _hyp_status(None, status="ERROR", reason="x")):
            card = self._card(hyp)
            self.assertIn(
                '<span style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;">'
                '詳しくは<a href="#hypothesis-status">第4節</a></span>',
                card,
            )


# #1501: 「次に確認すること」に添える、最新の決算開示・次回の決算日・購入前リスクチェックへの導線。
# 合成データ（一時ディレクトリ）だけで検査し、本番データに依存させない。
_CHANGE_ROW = {
    "security_code": "6622",
    "company_name": "ダイヘン",
    "reason": "合成: 理由の文言（出してはいけない）",
    "signals": {"investment_relevance": 55},
    "signal_reasons": {"investment_relevance": "合成: 保有に触れる文言（出してはいけない）"},
    "source_url": "https://example.com/tanshin-6622.pdf",
    "source_checked_at": "2026-12-01T14:20:00Z",
    "disclosed_at": "2026-11-05",
}


def _plain(text):
    return re.sub(r"<[^>]+>", "", text)


class NextCheckSourcesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, name, payload):
        path = self.dir / name
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def _context(self, change=None, events=None):
        change_path = self._write("change.json", {"candidates": [_CHANGE_ROW]} if change is None else change)
        events_path = self._write("events.json", {"events": []} if events is None else events)
        return {**MODULE.load_earnings_context(change_path, events_path), "generated_on": GENERATED_ON}

    def _both(self, context):
        model = _model()
        return (MODULE._judgment_summary(model, context), MODULE._decision_history_summary(model, context))

    # (a)
    def test_disclosure_row_shows_date_source_and_checked_date_only(self):
        for text in self._both(self._context()):
            self.assertIn("最新の決算開示（業績の変化データ）: 公表日 2026-11-05", _plain(text))
            self.assertIn('<a href="https://example.com/tanshin-6622.pdf">出典を開く</a>', text)
            self.assertIn("確認日 2026-12-01", _plain(text))
            self.assertNotIn("出してはいけない", text)
            self.assertNotIn("investment_relevance", text)
            # 確認点の文言・断定しない注記はそのまま、開示とは結び付けない
            self.assertIn("記録上の確認点: FY2027 Q2 の決算（公表済みかどうかは、このページのデータでは分かりません）", text)
            self.assertIn("結び付けていません", text)

    def test_unlinkable_source_url_is_not_a_link(self):
        row = {**_CHANGE_ROW, "source_url": "javascript:alert(1)"}
        text = MODULE._judgment_summary(_model(), self._context(change={"candidates": [row]}))
        self.assertNotIn("javascript:", text)
        self.assertIn("出典リンクなし", text)

    # (b)
    def test_no_row_for_6622_says_no_record(self):
        other = {**_CHANGE_ROW, "security_code": "7203"}
        for text in self._both(self._context(change={"candidates": [other]})):
            self.assertIn("業績の変化データに記録なし", text)
            self.assertNotIn("公表日", text)

    # (c)
    def test_broken_files_do_not_stop_page_generation(self):
        context = self._context(change="{not json", events={"no_events": True})
        for text in self._both(context):
            self.assertIn("業績の変化データを読み込めませんでした（JSONDecodeError: change.json）", text)
            self.assertIn("決算予定データを読み込めませんでした（ValueError", text)
        page = MODULE.page_content(_model(), GENERATED_ON, _hyp_status([_hyp_row()]), context)
        self.assertIn("## 7. 次に確認する場所", page)
        self.assertNotIn(str(self.dir), page)  # 絶対パスは出さない

    def test_missing_file_is_reported_as_unreadable(self):
        context = MODULE.load_earnings_context(self.dir / "none.json", self.dir / "none2.json")
        text = MODULE._judgment_summary(_model(), context)
        self.assertIn("業績の変化データを読み込めませんでした（FileNotFoundError: none.json）", text)
        self.assertIn("決算予定データを読み込めませんでした（FileNotFoundError: none2.json）", text)

    # (d)
    def test_next_earnings_date_with_and_without_schedule(self):
        for text in self._both(self._context(events={"events": [{"security_code": "278A", "date": "2026-12-15"}]})):
            self.assertIn("次回の決算日:</strong> 決算予定データに記録なし（未確認）", text)
            self.assertNotIn("2026-12-15", text)
        scheduled = {"events": [{"security_code": "6622", "date": "2027-02-04"}]}
        for text in self._both(self._context(events=scheduled)):
            self.assertIn("次回の決算日: 2027-02-04（決算予定データの記録）", _plain(text))
            self.assertNotIn("未確認", text)

    def test_past_schedule_is_not_shown_as_next(self):
        # 生成日 2026-12-03 より前の予定は「次回」にしない（❤️レイ P2）。同じ日は残す。
        mixed = {"events": [{"security_code": "6622", "date": "2025-11-05"},
                            {"security_code": "6622", "date": "2026-12-03"},
                            {"security_code": "6622", "date": "2027-02-05"}]}
        for text in self._both(self._context(events=mixed)):
            self.assertIn("次回の決算日: 2026-12-03、2027-02-05（決算予定データの記録）", _plain(text))
            self.assertNotIn("2025-11-05", text)
        past = {"events": [{"security_code": "6622", "date": "2026-11-05"}]}
        for text in self._both(self._context(events=past)):
            self.assertIn("次回の決算日:</strong> 決算予定データに今後の記録なし（未確認）", text)
        page = MODULE.page_content(_model(), date(2027, 3, 1), _hyp_status([_hyp_row()]),
                                   self._context(events=mixed))
        self.assertIn("決算予定データに今後の記録なし（未確認）", page)

    def test_source_url_with_liquid_braces_is_not_a_link(self):
        for url in ("https://example.com/{{ site.x }}.pdf", "https://example.com/{% raw %}.pdf"):
            row = {**_CHANGE_ROW, "source_url": url}
            text = MODULE._judgment_summary(_model(), self._context(change={"candidates": [row]}))
            self.assertNotIn("example.com", text)
            self.assertIn("出典リンクなし", text)

    def test_dates_and_labels_do_not_wrap_in_the_middle(self):
        # ⭐️ミナ B1: ラベルと日付をひとまとまりにし、スマートフォン幅でも途中で折らない。
        nowrap = '<span class="cockpit-date" style="white-space: nowrap">'
        scheduled = {"events": [{"security_code": "6622", "date": "2027-02-04"}]}
        for text in self._both(self._context(events=scheduled)):
            self.assertIn(f'{nowrap}公表日 <time datetime="2026-11-05">2026-11-05</time></span>', text)
            self.assertIn(f'{nowrap}確認日 <time datetime="2026-12-01">2026-12-01</time></span>', text)
            self.assertIn(f'{nowrap}<time datetime="2027-02-04">2027-02-04</time></span>', text)
        row = {**_CHANGE_ROW, "source_checked_at": "not-a-date"}
        text = MODULE._judgment_summary(_model(), self._context(change={"candidates": [row]}))
        self.assertIn(f"{nowrap}確認日 日付不明</span>", text)

    def _freshness_line(self, model):
        text = MODULE._judgment_summary(model, self._context())  # 決算データは固定の context（リポジトリの実ファイルに依存しない）
        return text.split("<p><strong>情報の古さ:</strong> ", 1)[1].split(" / 全体状態:", 1)[0]

    def test_price_as_of_in_freshness_does_not_wrap_in_the_middle(self):
        # #1516（⭐️ミナ #1502 N2）(a): 「株価基準日: <日付>」がひとまとまり。区切りと「最新株価は要確認」は単位の外。
        nowrap = '<span class="cockpit-date" style="white-space: nowrap">'
        line = self._freshness_line(_model())
        self.assertEqual(
            line,
            f'{nowrap}株価基準日: <time datetime="2026-10-30">2026-10-30</time></span> / 最新株価は要確認',
        )
        self.assertEqual(_plain(line), "株価基準日: 2026-10-30 / 最新株価は要確認")  # 見える文字は従来どおり

    def test_missing_price_as_of_in_freshness_keeps_text_without_unit(self):
        # (b) 日付なし → 文言は今と同じで、単位は出さない。
        for value in (None, ""):
            with self.subTest(value=value):
                model = _model()
                if value is None:
                    model["valuation"].pop("price_as_of", None)
                else:
                    model["valuation"]["price_as_of"] = value
                line = self._freshness_line(model)
                self.assertEqual(line, "株価基準日を取得できないため、最新株価は要確認")
                self.assertNotIn("cockpit-date", line)

    def test_unreadable_price_as_of_in_freshness_is_escaped_inside_unit(self):
        # (c) 日付でない値 → エスケープして単位の中に出し、生成は失敗しない。<time> は付けない。
        nowrap = '<span class="cockpit-date" style="white-space: nowrap">'
        for value, shown in (("<b>x</b>", "&lt;b&gt;x&lt;/b&gt;"), ("2026/10/30", "2026/10/30"), (20261030, "20261030")):
            with self.subTest(value=value):
                model = _model()
                model["valuation"]["price_as_of"] = value
                line = self._freshness_line(model)
                self.assertEqual(line, f"{nowrap}株価基準日: {shown}</span> / 最新株価は要確認")
                self.assertNotIn("<b>", line)
                self.assertNotIn("<time", line)
                MODULE.page_content(model, GENERATED_ON)  # 生成は成功する

    # (e)
    # #1555: 銘柄コード入り（フラグメント #code=6622）で開き、再入力を求めない。クエリは付けない。
    def test_risk_check_link_carries_code_in_fragment_only(self):
        for text in self._both(self._context()):
            links = re.findall(r'<a href="([^"]*risk-check[^"]*)"', text)
            self.assertEqual(links, ["{{ '/risk-check/' | relative_url }}#code=6622"])
            self.assertNotIn("?", links[0])
            self.assertIn("購入前リスクチェックで 6622 の直接の根拠を確認する", _plain(text))
            self.assertNotIn("入れると", text)

    def test_both_risk_check_links_on_the_page_carry_the_code(self):
        page = MODULE.page_content(_model(), GENERATED_ON, _hyp_status([_hyp_row()]), self._context())
        links = re.findall(r'<a href="([^"]*risk-check[^"]*)"', page)
        self.assertEqual(links, ["{{ '/risk-check/' | relative_url }}#code=6622"] * 2)
        self.assertNotIn("を入れると", page)

    def test_page_uses_one_context_for_both_places(self):
        page = MODULE.page_content(_model(), GENERATED_ON, _hyp_status([_hyp_row()]), self._context())
        self.assertEqual(page.count('class="cockpit-next-check-sources"'), 2)
        self.assertEqual(_plain(page).count("公表日 2026-11-05"), 2)


if __name__ == "__main__":
    unittest.main()
