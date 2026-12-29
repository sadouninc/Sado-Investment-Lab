"""#1662（#1647 研究速報フィード S2）: /research-feed/ の生成テスト。

担当: 🪐ソラ（SORA_SCHEDULED）

入力は合成の記録だけ（実コメント・実データは使わない）。read model は本物の
``scripts/research_feed.py`` の ``build_feed`` で作り、画面がその出力をそのまま読めることを確かめる。
"""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


brf = _load("build_research_feed", HERE / "build_research_feed.py")
rf = _load("research_feed_for_page_test", ROOT / "scripts" / "research_feed.py")

NOW = datetime.fromisoformat("2026-12-19T12:00:00+09:00")
PR = "https://github.com/sadouninc/Sado-Investment-Lab/pull/1657"


def entry(**over):
    base = {
        "research_id": "R-TEST-1",
        "revision": 1,
        "tickers": ["7011"],
        "theme": "合成テーマ",
        "author": "🪐ソラ（合成）",
        "source_url": "https://github.com/sadouninc/Sado-Investment-Lab/issues/1#issuecomment-1",
        "event_as_of": "2026-12-16T09:00:00+09:00",
        "recorded_at": "2026-12-18T09:00:00+09:00",
        "feed_published_at": "2026-12-18T09:05:00+09:00",
        "status": "flash",
        "importance": "normal",
        "summary": "合成の要約",
        "hypothesis_impact": None,
        "open_questions": [],
        "formal_links": [],
    }
    base.update(over)
    return base


def six_status_entries():
    rows = []
    statuses = ["flash", "investigating", "review_waiting", "verified", "corrected", "retracted"]
    for i, status in enumerate(statuses):
        rows.append(entry(
            research_id=f"R-S{i}", status=status,
            formal_links=[PR] if status == "verified" else [],
            feed_published_at=f"2026-12-18T1{i}:00:00+09:00", recorded_at="2026-12-18T09:00:00+09:00",
            summary=f"要約 {status}",
        ))
    return rows


def feed_of(entries):
    return rf.build_feed(entries, NOW)


WARNING_PREFIX = "::warning::/research-feed/"


def build_page_with_warnings(feed) -> tuple[str, list[str]]:
    """build を呼び、ページと、stdout・stderr に出た ``::warning::`` の行を返す。

    #1886: テスト中の ``::warning::`` は GitHub Actions が本番 Publish の注釈として拾うので、
    出力を捕まえてテストの外へ出さない（捕まえた行は呼び出し側で数を確かめる）。
    """
    out, err = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "feed.json"
        if feed is not None:
            src.write_text(feed if isinstance(feed, str) else json.dumps(feed, ensure_ascii=False), encoding="utf-8")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            page = brf.build(src, Path(tmp) / "site" / "research-feed")
        text = page.read_text(encoding="utf-8")
    lines = (out.getvalue() + err.getvalue()).splitlines()
    return text, [line for line in lines if "::warning::" in line]


def build_page(feed, *, expect_warning: bool = False) -> str:
    """feed: dict（JSON にして書く）/ str（そのまま書く）/ None（ファイルを作らない）。

    警告の数も確かめる（「読み込めません」なら1回、それ以外は0回）。
    """
    page, warnings = build_page_with_warnings(feed)
    if expect_warning:
        if len(warnings) != 1 or not warnings[0].startswith(WARNING_PREFIX):
            raise AssertionError(f"「読み込めません」の警告がちょうど1回出ていない: {warnings!r}")
    elif warnings:
        raise AssertionError(f"正常な入力で警告が出た: {warnings!r}")
    return page


def body_of(page: str) -> str:
    """front matter とページ見出し・style を除いた本文（caution 以降）。"""
    return page.split('<div id="research-feed">', 1)[1]


class StatesTest(unittest.TestCase):
    def test_missing_file_is_empty_state_not_unavailable(self):
        page = build_page(None)
        self.assertIn("permalink: /research-feed/", page)
        self.assertIn("掲載元がまだ決まっていないため、速報はありません", page)
        self.assertNotIn("読み込めません", page)
        self.assertIn("投資判断・売買推奨ではありません", page)

    def test_broken_json_is_unavailable_and_shows_nothing(self):
        page = build_page('{"schema": "research-feed-read-model-v1", "items": [', expect_warning=True)
        self.assertIn("速報を読み込めませんでした（JSON として読めない", page)
        self.assertIn("速報が無いという意味ではありません", page)
        self.assertNotIn("掲載元がまだ決まっていない", page)
        self.assertNotIn('class="codex-evidence rf-item', page)

    def test_wrong_schema_is_unavailable_and_hides_items(self):
        feed = feed_of([entry(summary="秘密にすべきでない合成の要約X")])
        feed["schema"] = "research-feed-read-model-v0"
        page = build_page(feed, expect_warning=True)
        self.assertIn("schema が research-feed-read-model-v1 ではない", page)
        self.assertNotIn("合成の要約X", page)
        self.assertNotIn('class="codex-evidence rf-item', page)

    def test_broken_item_hides_every_item(self):
        feed = feed_of([entry(research_id="R-OK", summary="見えてはいけない要約"), entry(research_id="R-BAD")])
        feed["items"][1]["tickers"] = "7011"
        page = build_page(feed, expect_warning=True)
        self.assertIn("読み込めません", page)
        self.assertNotIn("見えてはいけない要約", page)

    def test_non_object_and_missing_keys_are_unavailable(self):
        for broken in ([], {"schema": "research-feed-read-model-v1"}, "null"):
            page = build_page(broken if isinstance(broken, str) else broken, expect_warning=True)
            self.assertIn("読み込めません", page, broken)

    def test_warning_only_when_unavailable(self):
        """#1886: 正常な入力・ファイルなしでは警告を出さず、「読み込めません」のときだけ1回出す。"""
        for feed in (feed_of([entry()]), None):
            page, warnings = build_page_with_warnings(feed)
            self.assertNotIn("読み込めません", page)
            self.assertEqual([], warnings, feed)
        page, warnings = build_page_with_warnings("{broken")
        self.assertIn("読み込めません", page)
        self.assertEqual(1, len(warnings), warnings)
        self.assertTrue(warnings[0].startswith(WARNING_PREFIX + " は「読み込めません」で生成します: "), warnings)

    def test_zero_items_is_distinct_from_missing(self):
        page = build_page(feed_of([]))
        self.assertIn("表示できる速報はありません", page)
        self.assertNotIn("掲載元がまだ決まっていない", page)
        self.assertIn("入力 0件・表示 0件・除外 0件・重複 0件", page)

    def test_caution_is_first(self):
        body = body_of(build_page(feed_of([entry()])))
        caution = body.index("速報は担当の第一報で、レビュー前の内容を含みます")
        self.assertLess(caution, body.index('class="codex-evidence rf-item'))
        self.assertIn("正式な成果は『正式証跡』のリンク先です", body)


class CardTest(unittest.TestCase):
    def test_all_six_statuses_in_japanese_with_existing_tokens(self):
        page = build_page(feed_of(six_status_entries()))
        for label in ("速報", "調査中", "レビュー待ち", "検証済み", "訂正", "棄却"):
            self.assertIn(f">{label}</span>", page)
        css = (HERE / "design-system.css").read_text(encoding="utf-8")
        existing = set(re.findall(r'data-state="([a-z-]+)"', css))
        used = set(re.findall(r'data-state="([a-z-]+)"', page))
        self.assertTrue(used)
        self.assertLessEqual(used, existing)

    def test_order_is_kept_as_in_read_model(self):
        feed = feed_of(six_status_entries())
        expected = [i["research_id"] for i in feed["items"]]
        # read model の順をわざと逆にしても、画面はその順のまま（並べ替えない）。
        feed["items"].reverse()
        page = build_page(feed)
        shown = re.findall(r"<code>(R-S\d)</code>", page)
        self.assertEqual(shown, list(reversed(expected)))

    def test_card_fields(self):
        page = build_page(feed_of([entry(
            tickers=["7011", "278A"], hypothesis_impact="影響の合成文", open_questions=["未確認の合成1"],
            importance="high", revision=1,
        )]))
        for text in ("7011", "278A", "合成テーマ", "🪐ソラ（合成）", "影響の合成文", "未確認の合成1",
                     "R-TEST-1", "版 1", "2026-12-16 09:00 JST", "2026-12-18 09:05 JST", "3日前",
                     "重要度: 高", 'rf-item" data-importance="high"', "元の記録を開く"):
            self.assertIn(text, page)

    def test_normal_importance_is_not_highlighted(self):
        page = build_page(feed_of([entry(importance="low")]))
        self.assertIn("重要度: 低", page)
        self.assertNotIn('data-importance="high"', body_of(page))

    def test_age_days_null_is_unknown(self):
        feed = feed_of([entry(event_as_of="2026-12-25T09:00:00+09:00")])
        self.assertIsNone(feed["items"][0]["age_days"])
        page = build_page(feed)
        self.assertIn("（不明）", page)
        self.assertIn("event_as_of が現在時刻より未来", page)

    def test_warnings_supersedes_history(self):
        feed = feed_of([
            entry(revision=1, status="flash", summary="最初の版"),
            entry(revision=2, status="corrected", summary="訂正の版", feed_published_at="2026-12-18T10:00:00+09:00"),
            entry(revision=3, status="retracted", summary="棄却の版", feed_published_at="2026-12-18T11:00:00+09:00"),
            {"research_id": "R-TEST-1", "revision": 4, "bad": True},
        ])
        item = feed["items"][0]
        self.assertTrue(item["warnings"])
        page = build_page(feed)
        self.assertIn("revision 4 が除外されている", page)
        self.assertIn('class="codex-alert" data-state="challenging"', page)
        self.assertIn("版 2（訂正）を置き換えた版です", page)
        self.assertIn("前の版（2件）", page)
        self.assertIn("<details", page)
        self.assertIn("最初の版", page)
        self.assertIn("訂正の版", page)
        # 除外した記録の中身は出さない（件数だけ）。
        self.assertNotIn("bad", body_of(page))
        self.assertIn("除外 1件", page)

    def test_formal_links(self):
        page = build_page(feed_of([entry(status="verified", formal_links=[PR, "data/research/hypotheses/h-001.json"])]))
        self.assertIn(f'href="{PR}"', page)
        self.assertIn(">PR #1657</a>", page)
        self.assertIn('href="https://github.com/sadouninc/Sado-Investment-Lab/blob/main/data/research/hypotheses/h-001.json"', page)

    def test_counts_shown(self):
        e = entry()
        page = build_page(feed_of([e, copy.deepcopy(e), {"x": 1}]))
        self.assertIn("入力 3件・表示 1件・除外 1件・重複 1件", page)


class SanitizeTest(unittest.TestCase):
    def test_plain_text_is_escaped(self):
        nasty = '<script>alert(1)</script>{{ site.x }}{% raw %}"'
        page = build_page(feed_of([entry(
            summary=nasty, theme="<b>テーマ</b>", hypothesis_impact="<img src=x onerror=y>",
            open_questions=["<a href='javascript:x'>q</a>"], author="<i>a</i>",
        )]))
        body = body_of(page)
        self.assertNotIn("<script>", body)
        self.assertNotIn("<b>テーマ", body)
        self.assertNotIn("<img", body)
        self.assertNotIn("<i>a", body)
        self.assertNotIn("<a href='javascript", body)
        self.assertNotIn("{{ site", body)
        self.assertNotIn("{% raw", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn("&#123;&#123; site.x &#125;&#125;", body)

    def test_only_https_becomes_href(self):
        feed = feed_of([entry()])
        item = feed["items"][0]
        cases = {
            "javascript:alert(1)": False,
            "http://example.com/x": False,
            "JAVASCRIPT:alert(1)": False,
            "data:text/html,x": False,
            'https://example.com/"onmouseover="x': False,
            "https://example.com/ok": True,
        }
        for url, ok in cases.items():
            item["source_url"] = url
            page = build_page(feed)
            hrefs = re.findall(r'href="([^"]*)"', body_of(page))
            if ok:
                self.assertIn(url, hrefs, url)
            else:
                self.assertFalse(any(h.lower().startswith(("javascript", "http:", "data:")) for h in hrefs), url)
                self.assertFalse(any("onmouseover" in h for h in hrefs), url)
                self.assertNotIn(" onmouseover=", body_of(page))
                self.assertIn('class="rf-plain-link"', page)

    def test_bad_formal_links_are_text(self):
        feed = feed_of([entry()])
        feed["items"][0]["formal_links"] = ["javascript:alert(1)", "../secret", "/etc/x", "http://github.com/a"]
        page = build_page(feed)
        hrefs = re.findall(r'href="([^"]*)"', body_of(page))
        self.assertFalse(any("javascript" in h or "secret" in h or "/etc/" in h or h.startswith("http:") for h in hrefs))
        self.assertIn("javascript:alert(1)", page)


    def test_trailing_newline_never_reaches_href(self):
        # ❤️レイ P3-1: re.match と $ は末尾の改行の直前でも一致する。fullmatch で止める。
        self.assertIsNone(brf.safe_href("https://example.com/a\n"))
        self.assertIsNone(brf._repo_path_href("data/a.json\n"))
        feed = feed_of([entry()])
        feed["items"][0]["formal_links"] = [PR + "\n", "data/a.json\n"]
        feed["items"][0]["source_url"] = "https://example.com/a\n"
        page = build_page(feed)
        hrefs = re.findall(r'href="([^"]*)"', body_of(page))
        self.assertFalse(any("\n" in h for h in hrefs), hrefs)
        self.assertEqual(body_of(page).count('class="rf-plain-link"'), 3)


class PermalinkTest(unittest.TestCase):
    def test_permalink_missing_stops(self):
        original = brf.PERMALINK
        try:
            brf.PERMALINK = "/x/"
            with tempfile.TemporaryDirectory() as tmp:
                orig_content = brf.page_content
                brf.page_content = lambda body, g: "---\nlayout: site\n---\n"
                try:
                    with self.assertRaises(SystemExit):
                        brf.build(Path(tmp) / "none.json", Path(tmp) / "site")
                finally:
                    brf.page_content = orig_content
        finally:
            brf.PERMALINK = original

    def test_cli_defaults_and_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "feed.json"
            src.write_text(json.dumps(feed_of([entry()]), ensure_ascii=False), encoding="utf-8")
            out = Path(tmp) / "out"
            self.assertEqual(brf.main(["--feed", str(src), "--site-dir", str(out)]), 0)
            self.assertIn("R-TEST-1", (out / "index.md").read_text(encoding="utf-8"))
        self.assertEqual(brf.FEED_FILE, ROOT / "data" / "research" / "feed" / "read-model.json")


class DesignGateFollowupTest(unittest.TestCase):
    """#1691（PR #1664 ⭐️ミナ D-P3-1・D-P3-2）: 版の表記と、棄却の色。"""

    def _three_versions(self, **over):
        return feed_of([
            entry(revision=1, status="flash", summary="最初の版", **over),
            entry(revision=2, status="corrected", summary="訂正の版", feed_published_at="2026-12-18T10:00:00+09:00", **over),
            entry(revision=3, status="retracted", summary="棄却の版", feed_published_at="2026-12-18T11:00:00+09:00", **over),
        ])

    def test_version_is_written_as_han_in_all_three_places(self):
        feed = self._three_versions()
        self.assertEqual([], feed["items"][0]["warnings"])
        body = body_of(build_page(feed))
        # 英語の revision は見出し・supersedes・history のどこにも残らない。
        self.assertNotIn("revision", body)
        # 見出し行: research_id の隣に「版 N」。
        self.assertIn('<code>R-TEST-1</code></span> <span class="rf-nowrap">版 3</span>', body)
        # supersedes。
        self.assertIn("版 2（訂正）を置き換えた版です", body)
        # history: 前の版の各行も「版 N」。
        history = body.split("<details", 1)[1]
        self.assertIn('<span class="rf-nowrap">版 1</span>', history)
        self.assertIn('<span class="rf-nowrap">版 2</span>', history)

    def test_retracted_is_grey_and_says_retracted(self):
        body = body_of(build_page(self._three_versions()))
        card_head = body.split('<p class="rf-summary">', 1)[0]
        self.assertIn('<span class="codex-status-chip" data-state="unavailable">棄却</span>', card_head)
        self.assertNotIn('data-state="critical">棄却', body)
        self.assertEqual({"label": "棄却", "state": "unavailable"}, brf.STATUSES["retracted"])
        # 訂正とほかの状態は変えない。
        self.assertEqual("challenging", brf.STATUSES["corrected"]["state"])
        self.assertEqual({"flash": "unknown", "investigating": "unknown", "review_waiting": "unknown", "verified": "normal"},
                         {k: brf.STATUSES[k]["state"] for k in ("flash", "investigating", "review_waiting", "verified")})

    def test_critical_is_left_only_for_high_importance(self):
        normal = body_of(build_page(feed_of(six_status_entries())))
        self.assertNotIn('data-state="critical"', normal)
        rows = six_status_entries()
        rows[5]["importance"] = "high"  # 棄却の記録を重要度・高にしても、状態の札は灰のまま。
        high = body_of(build_page(feed_of(rows)))
        self.assertEqual(['<span class="codex-status-chip" data-state="critical">重要度: 高</span>'],
                         re.findall(r'<span class="codex-status-chip" data-state="critical">[^<]*</span>', high))
        self.assertIn('data-state="unavailable">棄却</span>', high)
        self.assertIn('rf-item" data-importance="high"', high)
        # 重要度・高の左罫線（critical）はそのまま。
        self.assertIn('.rf-item[data-importance="high"] { border-left: .3rem solid var(--codex-state-critical); }', brf.STYLE)

    def test_docs_section_7_matches_the_page(self):
        doc = (ROOT / "docs" / "platform" / "research-feed-v1.md").read_text(encoding="utf-8")
        section = doc.split("## 7.", 1)[1]
        self.assertIn("棄却＝`unavailable`", section)
        self.assertNotIn("この版は版", section)
        self.assertNotIn("棄却＝`critical`", section)
        self.assertIn("「版 N（状態）を置き換えた版です」", section)


class PublishFollowupTest(unittest.TestCase):
    """#1816（#1647 S3）: 公開に合わせた画面の変更（仕様 6、⭐️ミナ D1・P2-1・P3）。"""

    def test_card_shows_three_times_separately(self):
        body = body_of(build_page(feed_of([entry(
            event_as_of="2026-12-16T09:00:00+09:00",
            recorded_at="2026-12-17T10:30:00+09:00",
            feed_published_at="2026-12-18T09:05:00+09:00",
        )])))
        self.assertIn('<span class="rf-fact-label">原発表</span> <span class="rf-nowrap">2026-12-16 09:00 JST</span>', body)
        self.assertIn('<span class="rf-fact-label">発見・記録</span> <span class="rf-nowrap">2026-12-17 10:30 JST</span>', body)
        self.assertIn('<span class="rf-fact-label">速報に登録</span> <span class="rf-nowrap">2026-12-18 09:05 JST</span>', body)
        self.assertLess(body.index(">原発表<"), body.index(">発見・記録<"))
        self.assertLess(body.index(">発見・記録<"), body.index(">速報に登録<"))
        for old_label in (">内容の時点<", ">掲載<"):
            self.assertNotIn(old_label, body)

    def test_repost_keeps_original_recorded_at_visible(self):
        # 再掲: 元の記録は 12/26、速報への登録は 12/28。登録の時刻だけが見えて新着に見えないこと。
        body = body_of(build_page(feed_of([entry(
            recorded_at="2026-12-26T21:00:00+09:00",
            feed_published_at="2026-12-28T08:00:00+09:00",
        )])))
        self.assertIn("2026-12-26 21:00 JST", body)
        self.assertIn("2026-12-28 08:00 JST", body)

    def test_summary_is_not_bold(self):
        rule = next(line for line in brf.STYLE.splitlines() if line.startswith(".rf-summary"))
        self.assertNotIn("font-weight", rule)

    def test_unavailable_has_no_review_caution(self):
        body = body_of(build_page('{"schema": "research-feed-read-model-v1", "items": [', expect_warning=True))
        self.assertIn("速報を読み込めませんでした", body)
        self.assertNotIn(brf.TEXT["caution_title"], body)

    def test_missing_and_items_still_show_caution(self):
        self.assertIn(brf.TEXT["caution_title"], body_of(build_page(None)))
        self.assertIn(brf.TEXT["caution_title"], body_of(build_page(feed_of([entry()]))))

    def test_docs_section_7_names_the_three_times(self):
        doc = (ROOT / "docs" / "platform" / "research-feed-v1.md").read_text(encoding="utf-8")
        section = doc.split("## 7.", 1)[1]
        for label in ("原発表（`event_as_of`", "発見・記録（`recorded_at`", "速報に登録（`feed_published_at`"):
            self.assertIn(label, section)


if __name__ == "__main__":
    unittest.main()
