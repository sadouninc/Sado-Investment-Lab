"""#1530 E4（最小版）: 💰ユメの仮想運用 /yume/ の生成テスト。

担当: 🪐ソラ（SORA_SCHEDULED）

合成の要約（yume-summary-v1）と、実際の ``data/yume/summary.json`` を使う。
成績の数値・金額・約定値を出さないこと、要約に無いものを他から計算しないことを固定する。
"""

from __future__ import annotations

import contextlib
import copy
import io
import importlib
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
spec = importlib.util.spec_from_file_location("build_yume", HERE / "build_yume.py")
by = importlib.util.module_from_spec(spec)
spec.loader.exec_module(by)


def load_ledger():
    """``scripts/yume/ledger.py`` を読み込む（標準ライブラリとこのリポジトリの scripts だけを使う）。

    ledger.py は ``from scripts import corporate_actions`` を使うので、リポジトリ直下を
    ``sys.path`` に入れてからパッケージとして読み込む（.github/pages の build_* と同じ方法）。
    """
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module("scripts.yume.ledger")


SUMMARY = {
    "schema": "yume-summary-v1",
    "contract": "docs/platform/yume-virtual-trading-v1.md",
    "status": "OK",
    "status_reasons": [],
    "as_of": "2026-12-19",
    "market_data_as_of": "2026-12-18",
    "notes": ["配当・税 未計上（合成）", "仮想運用であり、実資金・実発注・投資助言ではない"],
    "start": {"decision_id": "YD-20261213-01", "start_date": "2026-12-13", "start_trading_day": "2026-12-14"},
    "order_counts": {"total": 2, "by_status": {"FILLED": 1, "PENDING": 1}},
    "orders": [
        {
            "decision_id": "YD-20261214-01", "side": "BUY", "code": "285A", "quantity": 100,
            "order_type": "LIMIT", "status": "FILLED", "effective_from": "2026-12-15",
            "closed_on": "2026-12-15", "fill_date": "2026-12-15", "fill_quantity": 100,
        },
        {
            "decision_id": "YD-20261218-02", "side": "SELL", "code": "7011", "quantity": 200,
            "order_type": "MARKET_NEXT_OPEN", "status": "PENDING", "effective_from": "2026-12-19",
            "closed_on": None, "fill_date": None, "fill_quantity": None,
        },
    ],
}


WARNING_PREFIX = "::warning::/yume/"


def build_page_with_warnings(summary) -> tuple[str, list[str]]:
    """build を呼び、ページと、stdout・stderr に出た ``::warning::`` の行を返す。

    #1886: テスト中の ``::warning::`` は GitHub Actions が本番 Publish の注釈として拾うので、
    出力を捕まえてテストの外へ出さない（捕まえた行は呼び出し側で数を確かめる）。
    """
    out, err = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "summary.json"
        if summary is not None:
            src.write_text(summary if isinstance(summary, str) else json.dumps(summary, ensure_ascii=False),
                           encoding="utf-8")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            page = by.build(src, Path(tmp) / "site" / "yume")
        text = page.read_text(encoding="utf-8")
    lines = (out.getvalue() + err.getvalue()).splitlines()
    return text, [line for line in lines if "::warning::" in line]


def build_page(summary, *, expect_warning: bool = False) -> str:
    """ページを返す。警告の数も確かめる（「読み込めません」なら1回、それ以外は0回）。"""
    page, warnings = build_page_with_warnings(summary)
    if expect_warning:
        if len(warnings) != 1 or not warnings[0].startswith(WARNING_PREFIX):
            raise AssertionError(f"「読み込めません」の警告がちょうど1回出ていない: {warnings!r}")
    elif warnings:
        raise AssertionError(f"正常な入力で警告が出た: {warnings!r}")
    return page


def visible_text(page: str) -> str:
    """front matter と <style> を除いた本文の文字（タグを外したもの）。"""
    body = page.split("---", 2)[2]
    body = re.sub(r"<style>.*?</style>", "", body, flags=re.S)
    return re.sub(r"<[^>]+>", " ", body)


class BuildYumeTest(unittest.TestCase):
    def test_page_shows_summary_items(self) -> None:
        page = build_page(SUMMARY)
        self.assertIn("画面への反映は次の公開時", page)
        self.assertIn("permalink: /yume/", page)
        for text in ("YD-20261214-01", "YD-20261218-02", "285A", "7011", "100株", "200株", "買い", "売り",
                     "指値", "約定", "未約定（有効期間中）", "2026-12-15", "2026-12-19", "2026-12-18",
                     "2026-12-13", "2026-12-14", "YD-20261213-01", "全体:", "配当・税 未計上（合成）",
                     "確定（OK）"):
            self.assertIn(text, page, text)
        self.assertIn(by.DECISIONS_ISSUE_URL, page)
        self.assertNotIn(by.TEXT["not_final_title"], page)

    def test_orders_newest_first(self) -> None:
        page = build_page(SUMMARY)
        self.assertLess(page.index("YD-20261218-02"), page.index("YD-20261214-01"))

    def test_not_ok_status_is_shown_first(self) -> None:
        for status in ("PARTIAL", "UNKNOWN", "SOMETHING_NEW"):
            summary = copy.deepcopy(SUMMARY)
            summary["status"] = status
            summary["status_reasons"] = ["PRICE_MISSING"]
            page = build_page(summary)
            body = page.split("</style>", 1)[1]
            alert = body.index(by.TEXT["not_final_title"])
            self.assertLess(alert, body.index(by.TEXT["virtual"]), status)
            self.assertLess(alert, body.index("YD-20261214-01"), status)
            self.assertIn("<code>PRICE_MISSING</code>", page)

    def test_no_performance_numbers_even_if_injected(self) -> None:
        """要約に出さない項目が混ざっていたら中身を一切出さない（値も、注文も）。"""
        injected = {
            ("orders", 0, "price"): 1234.5,
            ("total_jpy",): 4012345,
            ("cum_return_pct",): 12.34,
            ("start", "start_price"): 987.6,
            ("order_counts", "cash_jpy"): 3876543,
        }
        for path, value in injected.items():
            summary = copy.deepcopy(SUMMARY)
            node = summary
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
            page = build_page(summary, expect_warning=True)
            self.assertIn(by.TEXT["unavailable_title"], page, path)
            self.assertNotIn(str(value), page, path)
            self.assertNotIn("285A", page, path)

    def test_unknown_keys_are_not_rendered(self) -> None:
        """許可した項目だけを名指しで出す（知らないキーの値は画面に出ない）。"""
        summary = copy.deepcopy(SUMMARY)
        summary["orders"][0]["memo_value"] = "SECRET-VALUE-778899"
        summary["extra_metric"] = 55667788
        page = build_page(summary)
        self.assertNotIn("SECRET-VALUE-778899", page)
        self.assertNotIn("55667788", page)
        self.assertIn("285A", page)

    def test_no_money_or_rate_in_rendered_text(self) -> None:
        """注記以外に金額（円）・率（%）を出さない（要約に無いものを計算しない）。"""
        summary = copy.deepcopy(SUMMARY)
        summary["notes"] = ["注記"]
        # 「出しません」の説明文（virtual_body）を除いた残りに、成績・金額の言葉も出さない。
        text = visible_text(build_page(summary)).replace(by.esc(by.TEXT["virtual_body"]), "")
        for word in ("円", "%", "％", "評価額", "損益", "約定値", "取得単価", "TOPIX", "現金"):
            self.assertNotIn(word, text, word)

    def test_reads_only_the_summary_file(self) -> None:
        """build は渡した要約だけを読む（台帳・日足など、ほかのファイルを開かない）。"""
        opened: list[str] = []
        real_read_text = Path.read_text

        def spy(self, *args, **kwargs):
            opened.append(str(self))
            return real_read_text(self, *args, **kwargs)

        err = io.StringIO()
        with mock.patch.object(Path, "read_text", spy), tempfile.TemporaryDirectory() as tmp, \
                contextlib.redirect_stderr(err):
            src = Path(tmp) / "summary.json"
            src.write_text(json.dumps(SUMMARY), encoding="utf-8")
            page = by.build(src, Path(tmp) / "site")
        self.assertEqual(sorted(set(opened)), sorted({str(src), str(page)}))
        self.assertNotIn("::warning::", err.getvalue())

    def test_warning_only_when_unavailable(self) -> None:
        """#1886: 正常な入力では警告を出さず、「読み込めません」のときだけ1回出す（本番の注釈が消える退行を検出）。"""
        page, warnings = build_page_with_warnings(SUMMARY)
        self.assertNotIn(by.TEXT["unavailable_title"], page)
        self.assertEqual([], warnings)
        page, warnings = build_page_with_warnings("{not json")
        self.assertIn(by.TEXT["unavailable_title"], page)
        self.assertEqual(1, len(warnings), warnings)
        self.assertTrue(warnings[0].startswith(WARNING_PREFIX + " は「読み込めません」で公開します: "), warnings)

    def test_missing_or_broken_summary_is_unavailable(self) -> None:
        for raw in (None, "{not json", json.dumps({"schema": "other"}), json.dumps([])):
            page = build_page(raw, expect_warning=True)
            self.assertIn(by.TEXT["unavailable_title"], page, raw)
            self.assertIn("注文が無いという意味ではありません", page)
            self.assertIn("permalink: /yume/", page)

    def test_malformed_fields_are_unavailable(self) -> None:
        cases = [
            ("orders", 0, "decision_id", "YD-1"),
            ("orders", 0, "code", "<script>"),
            ("orders", 0, "quantity", 0),
            ("orders", 0, "quantity", True),
            ("orders", 0, "fill_date", "12/15"),
            ("as_of", "yesterday"),
            ("start", "start_date", None),
        ]
        for case in cases:
            summary = copy.deepcopy(SUMMARY)
            node = summary
            for key in case[:-2]:
                node = node[key]
            node[case[-2]] = case[-1]
            page = build_page(summary, expect_warning=True)
            self.assertIn(by.TEXT["unavailable_title"], page, case)

    def test_count_mismatch_is_flagged(self) -> None:
        summary = copy.deepcopy(SUMMARY)
        summary["order_counts"] = {"total": 3, "by_status": {"FILLED": 1, "PENDING": 1}}
        page = build_page(summary)
        self.assertIn("件数が合いません", page)

    def test_unknown_status_values_are_not_hidden(self) -> None:
        summary = copy.deepcopy(SUMMARY)
        summary["orders"][0]["status"] = "NEW_STATE"
        summary["order_counts"]["by_status"] = {"NEW_STATE": 1, "PENDING": 1}
        page = build_page(summary)
        self.assertIn("不明（NEW_STATE）", page)

    def test_empty_orders(self) -> None:
        summary = copy.deepcopy(SUMMARY)
        summary["orders"] = []
        summary["order_counts"] = {"total": 0, "by_status": {}}
        summary["start"] = None
        summary["market_data_as_of"] = None
        page = build_page(summary)
        self.assertIn(by.TEXT["orders_empty"], page)
        self.assertNotIn("件数が合いません", page)

    def test_text_is_escaped_for_html_and_liquid(self) -> None:
        summary = copy.deepcopy(SUMMARY)
        summary["notes"] = ["<b>x</b> {{ site.secret }} {% include x %}"]
        page = build_page(summary)
        self.assertNotIn("<b>x</b>", page)
        body = page.split("---", 2)[2].replace("{{ '/' | relative_url }}", "")
        self.assertNotIn("{{", body)
        self.assertNotIn("{%", body)

    def test_fill_quantity_shown_only_when_different(self) -> None:
        self.assertNotIn("約定数量", build_page(SUMMARY))
        summary = copy.deepcopy(SUMMARY)
        summary["orders"][0]["fill_quantity"] = 50
        self.assertIn("約定数量", build_page(summary))

    def test_forbidden_keys_match_summary_generator(self) -> None:
        gen_spec = importlib.util.spec_from_file_location("yume_summary", ROOT / "scripts" / "yume" / "summary.py")
        gen = importlib.util.module_from_spec(gen_spec)
        gen_spec.loader.exec_module(gen)
        self.assertEqual(by.FORBIDDEN_KEYS, gen.FORBIDDEN_KEYS)

    def test_status_tables_cover_the_contract(self) -> None:
        schema = json.loads((ROOT / "data" / "contracts" / "yume-summary-v1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(set(by.ORDER_STATUSES), set(schema["$defs"]["order_status"]["enum"]))
        self.assertEqual(set(by.LEDGER_STATUSES), set(schema["properties"]["status"]["enum"]))
        order = schema["properties"]["orders"]["items"]["properties"]
        self.assertEqual(set(by.SIDES), set(order["side"]["enum"]))
        self.assertEqual(set(by.ORDER_TYPES), set(order["order_type"]["enum"]))

    def test_real_summary_renders(self) -> None:
        real = ROOT / "data" / "yume" / "summary.json"
        if not real.is_file():
            self.skipTest("data/yume/summary.json がない")
        summary = json.loads(real.read_text(encoding="utf-8"))
        page = build_page(summary)
        self.assertNotIn(by.TEXT["unavailable_title"], page)
        for order in summary["orders"]:
            self.assertIn(order["decision_id"], page)


class NavigationRouteTest(unittest.TestCase):
    """#1733（⭐️ミナ D-P3-3）: /yume/ を経路の分類表に載せ、共通ヘッダーを「現在地: 振り返る」にする。"""

    def test_navigation_route(self) -> None:
        nav = json.loads((HERE / "navigation-v1.json").read_text(encoding="utf-8"))
        rows = [row for row in nav["routes"] if row.get("route") == "/yume/"]
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual("/yume/", row["canonical_destination"])
        self.assertEqual("review", row["primary_journey_stage"])
        self.assertEqual(["record"], row["secondary_journey_stages"])
        self.assertEqual(by.TEXT["title"], row["user_facing_label_ja"])
        self.assertEqual("/", row["parent_route"])
        self.assertEqual([], row["legacy_aliases"])
        self.assertIsNone(row["concept_route"])
        self.assertEqual("AVAILABLE", row["availability"])
        # 分類表として正しい（重複 route・重複 canonical なし）。「振り返る」のまとまりに解決される。
        nav_spec = importlib.util.spec_from_file_location("navigation", HERE / "navigation.py")
        navigation = importlib.util.module_from_spec(nav_spec)
        nav_spec.loader.exec_module(navigation)
        navigation.validate_navigation(nav)
        self.assertEqual("review", navigation.resolve_route(nav, "/yume/")["primary_journey_stage"])
        groups = {group["id"]: group["label_ja"] for group in nav["navigation_groups"]}
        self.assertEqual("振り返る", groups["review"])


class StatusReasonsTest(unittest.TestCase):
    """#1661（⭐️ミナ D-P3-2）: 理由のコードに日本語の説明を併記する。コードは隠さない。"""

    def page_with(self, reasons) -> str:
        summary = copy.deepcopy(SUMMARY)
        summary["status"] = "PARTIAL"
        summary["status_reasons"] = reasons
        return build_page(summary)

    def test_known_codes_show_japanese_and_code(self) -> None:
        page = self.page_with(["PRICE_MISSING", "ORDER_UNKNOWN"])
        self.assertIn("日足が欠けて約定・失効を決められない注文がある（<code>PRICE_MISSING</code>）", page)
        self.assertIn("結果を決められない注文がある（<code>ORDER_UNKNOWN</code>）", page)
        self.assertIn('<p class="yume-reasons-label">理由:</p><ul class="yume-reasons">', page)
        self.assertEqual(page.count("<li>日足が欠けて"), 1)

    def test_every_known_code_renders_with_description(self) -> None:
        for code, text in by.STATUS_REASONS.items():
            page = self.page_with([code])
            self.assertIn(f"{by.esc(text)}（<code>{code}</code>）", page, code)

    def test_unknown_code_is_code_only(self) -> None:
        page = self.page_with(["SOMETHING_NEW:3"])
        body = page.split("</style>", 1)[1]
        self.assertIn("<li><code>SOMETHING_NEW:3</code></li>", body)
        self.assertNotIn("（<code>SOMETHING_NEW:3</code>）", body)

    def test_description_is_escaped(self) -> None:
        with mock.patch.dict(by.STATUS_REASONS, {"X_CODE": "<b>説明</b> {{ site.x }}"}):
            page = self.page_with(["X_CODE"])
        self.assertIn("&lt;b&gt;説明&lt;/b&gt; &#123;&#123; site.x &#125;&#125;（<code>X_CODE</code>）", page)
        self.assertNotIn("<b>説明</b>", page)

    def test_table_covers_every_code_the_ledger_emits(self) -> None:
        """scripts/yume/ledger.py が status_reasons に入れるコードを漏れなく表に載せる。

        #1697: ソースを正規表現で探すと ledger.py の書き方の変更で壊れる（#1694）。
        ledger.py 自身が持つ全理由コードのタプル ``STATUS_REASON_CODES`` と直接比べる
        （定数との一致は tests/test_yume_ledger.py が固定している）。
        """
        ledger = load_ledger()
        codes = ledger.STATUS_REASON_CODES
        self.assertEqual(len(codes), len(set(codes)), "STATUS_REASON_CODES に重複がある")
        self.assertGreaterEqual(len(codes), 10)
        self.assertEqual(set(codes), set(by.STATUS_REASONS))


if __name__ == "__main__":
    unittest.main()
