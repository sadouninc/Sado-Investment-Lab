from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("build_site.py")
SPEC = importlib.util.spec_from_file_location("watch_build_site", MODULE_PATH)
assert SPEC and SPEC.loader
build_site = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = build_site
SPEC.loader.exec_module(build_site)

REPO_ROOT = MODULE_PATH.resolve().parents[2]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "ai_key_person_watch"
def restore_module_paths(test: unittest.TestCase) -> None:
    """build_site のモジュール変数を書き換えるテストで、終了時に元の値へ戻す。"""
    test.addCleanup(setattr, build_site, "KEY_PERSON_SOURCE_DIRS", build_site.KEY_PERSON_SOURCE_DIRS)
    test.addCleanup(setattr, build_site, "SITE", build_site.SITE)


REAL_SOURCE_DIRS = (
    REPO_ROOT / "06_Research" / "News" / "AI_Key_Person_Watch",
    REPO_ROOT / "06_Research" / "News" / "AI_Key_Person",
)


class KeyPersonWatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.source = root / "news"
        self.site = root / "site"
        restore_module_paths(self)
        build_site.KEY_PERSON_SOURCE_DIRS = (self.source,)
        build_site.SITE = self.site

    def write_month(self, content: str) -> None:
        path = self.source / "2026" / "2026-08.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_structured_news_builds_latest_person_and_archive_pages(self) -> None:
        self.write_month(
            "# AI Key Person Watch — 2026-08\n\n"
            "## 2026-08-08 17:00 JST\n\n"
            "### ジェンスン・フアン / Physical AI\n\n"
            "- 関連企業・テーマ: FANUC / ロボティクス\n"
            "- 何が変わったか: 新しい方針を公表。\n"
            "- 投資上の意味: 日本企業への波及を確認する。\n"
            "- Source: Example — https://example.com/news\n"
        )

        build_site.build_key_person_watch()

        index = (self.site / "research" / "ai-key-person-watch" / "index.md").read_text(encoding="utf-8")
        archive = (self.site / "research" / "ai-key-person-watch" / "2026" / "2026-08" / "index.md").read_text(encoding="utf-8")
        for expected in ("最新ニュース", "人物別", "主なテーマ", "ジェンスン・フアン", "FANUC", "2026-08"):
            self.assertIn(expected, index)
        self.assertIn('markdown="1"', index)
        self.assertIn("https://example.com/news", archive)

    def test_no_update_record_is_not_published(self) -> None:
        self.write_month("## 2026-08-08 18:00 JST\n\n### リサ・スー / AI半導体\n\n追加情報なし\n\n")

        self.assertEqual([], build_site.discover_key_person_news())
        build_site.build_key_person_watch(today=date(2026, 12, 2))
        index = (self.site / "research" / "ai-key-person-watch" / "index.md").read_text(encoding="utf-8")
        self.assertIn("重要な追加情報はまだ記録されていません", index)
        self.assertNotIn("追加情報なし", index)
        # #1189 I3: 0件は共通部品の「不明」パターン（旧: 「最新記録: 不明」）。
        self.assertIn('<p class="codex-data-date">', index)
        self.assertIn('<span class="codex-status-chip" data-state="unknown">日付不明</span>', index)
        self.assertIn("最新記録の日付: </span>不明（新しいとは限りません）", index)
        self.assertIn("生成日 2026-12-02 時点", index)
        self.assertNotIn("watch-freshness", index)

    def test_incomplete_record_is_shown_as_excerpt_instead_of_dropped(self) -> None:
        # #1199: 必須3項目が揃わない記録も捨てない（修正前は0件になっていた）。
        self.write_month(
            "## 2026-08-08 17:00 JST\n\n### 孫正義 / AI\n\n"
            "- 何が変わったか: Sourceなし。\n- 一次資料: https://example.com/primary\n"
        )

        entries = build_site.discover_key_person_news()
        self.assertEqual(1, len(entries))
        self.assertFalse(entries[0].structured)
        self.assertEqual("孫正義 / AI", entries[0].title)
        self.assertEqual("https://example.com/primary", entries[0].source_url)
        self.assertIn("Sourceなし。", entries[0].excerpt)
        html = build_site.render_key_person_entries(entries)
        self.assertIn('data-record-format="excerpt"', html)
        # #1199 slice C: 抜粋の注記はカードごとに出さない（ページ冒頭で1回）。
        self.assertNotIn("本文冒頭の抜粋", html)
        self.assertNotIn("項目別の要約なし", html)
        self.assertNotIn("<dt>投資上の意味</dt>", html)

    def test_excerpt_escapes_html_and_liquid(self) -> None:
        self.write_month(
            "## 2026-08-09 — <script>alert(1)</script> {{ site.title }}\n\n"
            "- 本文 {% raw %} <b>太字</b>\n"
        )

        html = build_site.render_key_person_entries(build_site.discover_key_person_news())
        self.assertNotIn("<script>", html)
        self.assertNotIn("<b>", html)
        self.assertNotIn("{{", html)
        self.assertNotIn("{%", html)
        self.assertIn("&lt;script&gt;", html)


class KeyPersonWatchFixtureTest(unittest.TestCase):
    """合成 fixture（tests/fixtures/ai_key_person_watch/）で、実際の記録の書式ゆれを固定する（#1199）。"""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.site = Path(self.temp_dir.name) / "site"
        restore_module_paths(self)
        build_site.KEY_PERSON_SOURCE_DIRS = (
            FIXTURE / "AI_Key_Person_Watch",
            FIXTURE / "AI_Key_Person",
        )
        build_site.SITE = self.site
        self.entries = build_site.discover_key_person_news()
        self.by_title = {entry.title or entry.person: entry for entry in self.entries}

    def test_reads_files_without_year_folder(self) -> None:
        self.assertIn("合成：磁気テープ投資の二手先", self.by_title)
        self.assertEqual(
            FIXTURE / "AI_Key_Person_Watch" / "2026-11.md",
            self.by_title["合成：磁気テープ投資の二手先"].source,
        )

    def test_readme_is_not_read_as_record(self) -> None:
        self.assertNotIn("README の見出しは記録として読まない", self.by_title)
        self.assertTrue(all(entry.source.name != "README.md" for entry in self.entries))

    def test_heading_with_trailing_text_keeps_time_and_takes_title_after_dash(self) -> None:
        entry = self.by_title["合成：磁気テープ投資の二手先"]
        self.assertEqual("2026-11-02 09:26 JST", entry.timestamp)
        self.assertIn("磁気テープに100億円", entry.excerpt)
        self.assertNotIn("**", entry.excerpt)
        self.assertEqual("https://example.com/tape-release", entry.source_url)

    def test_heading_without_time_is_not_given_a_time(self) -> None:
        entry = self.by_title["合成：時刻なしの決算確認"]
        self.assertEqual("2026-11-18", entry.timestamp)
        self.assertEqual("https://example.com/earnings-q3", entry.source_url)
        html = build_site.render_key_person_entries([entry])
        self.assertIn('<time datetime="2026-11-18">2026-11-18</time>', html)

    def test_no_update_heading_is_skipped(self) -> None:
        self.assertTrue(all("追加情報なし" not in (entry.title + entry.excerpt) for entry in self.entries))
        self.assertTrue(all(not entry.timestamp.startswith("2026-11-20") for entry in self.entries))

    def test_individual_record_and_its_dated_update_are_read(self) -> None:
        record = self.by_title["合成：信用リスク指標の上昇"]
        self.assertEqual("2026-09-16", record.timestamp)
        self.assertEqual("https://example.com/individual-record", record.source_url)
        self.assertIn("信用指標が上昇", record.excerpt)
        self.assertNotIn("MATERIAL_DELTA", record.excerpt)
        update = self.by_title["合成：個別記録への追記"]
        self.assertEqual("2026-09-20", update.timestamp)
        self.assertEqual("https://example.com/individual-update", update.source_url)

    def test_duplicate_record_is_kept_once_in_fixed_order(self) -> None:
        duplicates = [entry for entry in self.entries if entry.title == "合成：重複する記録"]
        self.assertEqual(1, len(duplicates))
        # KEY_PERSON_SOURCE_DIRS の並びで先に読む AI_Key_Person_Watch 側を残す。
        self.assertEqual("https://example.com/duplicate-watch-dir", duplicates[0].source_url)

    def test_structured_record_keeps_previous_display(self) -> None:
        structured = [entry for entry in self.entries if entry.structured]
        self.assertEqual(1, len(structured))
        html = build_site.render_key_person_entries(structured)
        self.assertIn("<h3>合成人物A</h3>", html)
        self.assertIn("<dt>何が変わったか</dt><dd>合成の方針変更を公表。</dd>", html)
        self.assertIn('<a href="https://example.com/structured" rel="noopener noreferrer">Example News, 2026-08-07</a>', html)

    def test_entries_are_sorted_newest_first(self) -> None:
        self.assertEqual(
            [
                "2026-11-25",
                "2026-11-18",
                "2026-11-02 09:26 JST",
                "2026-09-20",
                "2026-09-16",
                "2026-08-08 12:34 JST",
            ],
            [entry.timestamp for entry in self.entries],
        )

    def test_latest_month_appears_in_latest_news_and_archive(self) -> None:
        build_site.build_key_person_watch(today=date(2026, 12, 2))
        index = (self.site / "research" / "ai-key-person-watch" / "index.md").read_text(encoding="utf-8")
        latest_news = index.split("## 最新ニュース", 1)[1].split("## 人物別", 1)[0]
        self.assertIn("合成：重複する記録", latest_news)
        archive_section = index.split("## 月別アーカイブ", 1)[1]
        for month in ("2026-11", "2026-09", "2026-08"):
            self.assertIn(f"<strong>{month}</strong>", archive_section)
        self.assertLess(archive_section.index("2026-11"), archive_section.index("2026-08"))
        november = (self.site / "research" / "ai-key-person-watch" / "2026" / "2026-11" / "index.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("合成：時刻なしの決算確認", november)
        self.assertNotIn("duplicate-year-dir", november)
        # 人物別は項目別の要約がある記録だけ（抜粋の記録を人物名なしで並べない）。
        people = index.split("## 人物別", 1)[1].split("## 主なテーマ", 1)[0]
        self.assertIn("合成人物A", people)
        self.assertNotIn("合成：", people)

    def test_latest_record_date_and_age_are_shown(self) -> None:
        build_site.build_key_person_watch(today=date(2026, 12, 2))
        index = (self.site / "research" / "ai-key-person-watch" / "index.md").read_text(encoding="utf-8")
        # #1189 I3: 共通部品「データの日付と経過日数」に置き換え。最新記録は発見順に依存しない最大日付。
        # 旧: <p class="watch-freshness" data-latest-date=… data-age-days="7">最新記録: …（生成日 … 時点で7日前）</p>
        self.assertIn(
            '<p class="codex-data-date"><span class="codex-data-date__fact">'
            '<span class="codex-data-date__label">最新記録の日付: </span>'
            '<time datetime="2026-11-25">2026-11-25</time>'
            '（<span class="codex-data-date__age">7日前</span>）</span>'
            '<span class="codex-data-date__basis">生成日 2026-12-02 時点</span></p>',
            index,
        )
        self.assertNotIn("watch-freshness", index)
        self.assertNotIn("（ページ生成時点（", index)
        # 位置: 説明文の直後、「最新ニュース」より前。
        description = index.index("重要な差分だけを記録します。")
        self.assertLess(description, index.index('<p class="codex-data-date">'))
        self.assertEqual(1, index.count('<p class="codex-data-date">'))
        self.assertLess(index.index('<p class="codex-data-date">'), index.index("## 最新ニュース"))


STRUCTURED_FIXTURE_CARD = (
    '<article class="watch-card"><time datetime="2026-08-08T12:34">2026-08-08 12:34 JST</time>'
    '<h3>合成人物A</h3><p class="watch-topic">合成テーマ</p><dl>'
    "<dt>関連企業・テーマ</dt><dd>合成企業 / 合成テーマ</dd>"
    "<dt>何が変わったか</dt><dd>合成の方針変更を公表。</dd>"
    "<dt>投資上の意味</dt><dd>合成の波及を確認する。</dd>"
    '<dt>Source</dt><dd><a href="https://example.com/structured" rel="noopener noreferrer">'
    "Example News, 2026-08-07</a></dd></dl></article>"
)


class KeyPersonWatchMonthNavigationTest(unittest.TestCase):
    """#1199 slice C: 月別ページの見出しの一覧・カード id・注記・最新記録の文言。"""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.source = root / "news"
        self.site = root / "site"
        restore_module_paths(self)
        build_site.KEY_PERSON_SOURCE_DIRS = (self.source,)
        build_site.SITE = self.site

    def write(self, name: str, content: str) -> None:
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def month_page(self, month: str) -> str:
        return (self.site / "research" / "ai-key-person-watch" / month[:4] / month / "index.md").read_text(
            encoding="utf-8"
        )

    def write_october(self) -> None:
        self.write(
            "2026-10.md",
            "## 2026-10-05 14:30 JST — 合成：同時刻の一件目\n\n- 本文A https://example.com/a\n\n"
            "## 2026-10-05 14:30 JST — 合成：同時刻の二件目\n\n- 本文B https://example.com/b\n\n"
            "## 2026-10-05 — 合成：時刻なし <b>{{ x }}</b>\n\n- 本文C https://example.com/c\n\n"
            "## 2026-10-03 09:05 JST\n\n### 合成人物B / 合成テーマ\n\n"
            "- 関連企業・テーマ: 合成企業\n- 何が変わったか: 変化。\n- 投資上の意味: 意味。\n"
            "- Source: Example — https://example.com/s\n",
        )

    def test_card_ids_are_unique_deterministic_and_from_date_and_time(self) -> None:
        self.write_october()
        entries = build_site.discover_key_person_news()
        ids = build_site.key_person_card_ids(entries)
        self.assertEqual(
            ["kp-2026-10-05-1430", "kp-2026-10-05-1430-n2", "kp-2026-10-05", "kp-2026-10-03-0905"],
            ids,
        )
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids, build_site.key_person_card_ids(build_site.discover_key_person_news()))
        for card_id in ids:
            self.assertRegex(card_id, r"^kp-[0-9A-Za-z-]+$")

    def test_month_page_toc_links_every_card_in_record_order(self) -> None:
        self.write_october()
        build_site.build_key_person_watch(today=date(2026, 12, 2))
        page = self.month_page("2026-10")
        self.assertIn("## 見出しの一覧（4件）", page)
        toc = page.split('<nav class="watch-toc"', 1)[1].split("</nav>", 1)[0]
        cards = page.split("## 記録", 1)[1]
        links = re.findall(r'href="#([^"]+)"', toc)
        card_ids = re.findall(r'<article id="([^"]+)"', cards)
        self.assertEqual(links, card_ids)
        self.assertEqual(4, len(card_ids))
        self.assertLess(page.index("## 見出しの一覧"), page.index("## 記録"))
        # 日付ごとにまとめ、時刻と見出しをそのまま出す（選別・要約しない）。
        self.assertEqual(2, toc.count("<time datetime="))
        # 日付ごとに折りたたむ（既定は閉じる）。件数は summary に出す。
        self.assertEqual(2, toc.count("<details>"))
        self.assertNotIn("<details open", toc)
        self.assertIn('<summary><time datetime="2026-10-05">2026-10-05</time>（3件）</summary>', toc)
        self.assertIn('<summary><time datetime="2026-10-03">2026-10-03</time>（1件）</summary>', toc)
        self.assertIn('<a href="#kp-2026-10-05-1430">14:30 合成：同時刻の一件目</a>', toc)
        self.assertIn('<a href="#kp-2026-10-03-0905">09:05 合成人物B / 合成テーマ</a>', toc)
        # 見出しのエスケープ（HTML と Liquid）。
        self.assertNotIn("<b>", page)
        self.assertNotIn("{{ x", page)
        self.assertIn("&lt;b&gt;&#123;&#123; x &#125;&#125;&lt;/b&gt;", toc)

    def test_excerpt_note_appears_once_per_page_with_excerpt_cards(self) -> None:
        self.write_october()
        build_site.build_key_person_watch(today=date(2026, 12, 2))
        page = self.month_page("2026-10")
        self.assertEqual(1, page.count('data-note="excerpt"'))
        self.assertLess(page.index('data-note="excerpt"'), page.index("## 見出しの一覧"))
        self.assertNotIn("本文冒頭の抜粋（項目別の要約なし）", page)
        index = (self.site / "research" / "ai-key-person-watch" / "index.md").read_text(encoding="utf-8")
        self.assertEqual(1, index.count('data-note="excerpt"'))
        self.assertLess(index.index('data-note="excerpt"'), index.index("## 最新ニュース"))

    def test_page_without_excerpt_cards_has_no_note(self) -> None:
        self.write(
            "2026-08.md",
            "## 2026-08-08 17:00 JST\n\n### 合成人物C / 合成\n\n- 関連企業・テーマ: 合成\n"
            "- 何が変わったか: 変化。\n- 投資上の意味: 意味。\n- Source: Example — https://example.com/n\n",
        )
        build_site.build_key_person_watch(today=date(2026, 12, 2))
        self.assertNotIn('data-note="excerpt"', self.month_page("2026-08"))
        index = (self.site / "research" / "ai-key-person-watch" / "index.md").read_text(encoding="utf-8")
        self.assertNotIn('data-note="excerpt"', index)

    def test_index_page_cards_have_no_ids(self) -> None:
        # 一覧ページでは同じカードが「最新ニュース」と「人物別」に出るため、id を付けない（重複 id 防止）。
        self.write_october()
        build_site.build_key_person_watch(today=date(2026, 12, 2))
        index = (self.site / "research" / "ai-key-person-watch" / "index.md").read_text(encoding="utf-8")
        self.assertNotIn("<article id=", index)
        self.assertNotIn("watch-toc", index)

    def test_structured_card_html_is_unchanged_except_for_id(self) -> None:
        build_site.KEY_PERSON_SOURCE_DIRS = (
            FIXTURE / "AI_Key_Person_Watch",
            FIXTURE / "AI_Key_Person",
        )
        structured = [entry for entry in build_site.discover_key_person_news() if entry.structured]
        self.assertEqual(
            '<div class="watch-grid">\n' + STRUCTURED_FIXTURE_CARD + "\n</div>\n",
            build_site.render_key_person_entries(structured),
        )
        with_id = build_site.render_key_person_entries(structured, ["kp-2026-08-08-1234"])
        self.assertEqual(
            '<div class="watch-grid">\n'
            + STRUCTURED_FIXTURE_CARD.replace("<article ", '<article id="kp-2026-08-08-1234" ', 1)
            + "\n</div>\n",
            with_id,
        )

    def test_future_latest_date_keeps_its_handling(self) -> None:
        self.write("2026-12.md", "## 2026-12-09 — 合成：未来日付\n\n- 本文 https://example.com/f\n")
        html = build_site.render_key_person_freshness(build_site.discover_key_person_news(), date(2026, 12, 2))
        # #1189 I3: 未来日付は共通部品の「生成日より N日後（要確認）」（旧: 「（生成日 … より後の日付）」）。
        self.assertIn('<time datetime="2026-12-09">2026-12-09</time>', html)
        self.assertIn("生成日より7日後（要確認）", html)
        self.assertIn("生成日 2026-12-02 時点", html)


    def test_unreadable_dates_only_is_unknown_and_max_date_ignores_order(self) -> None:
        # #1189 I3: 読めない日付だけなら「不明」。最大日付は並び順に依存しない。
        from types import SimpleNamespace

        unreadable = [SimpleNamespace(day="2026-13-40"), SimpleNamespace(day="")]
        html = build_site.render_key_person_freshness(unreadable, date(2026, 12, 2))
        self.assertIn("最新記録の日付: </span>不明（新しいとは限りません）", html)
        self.assertNotIn("<time", html)
        mixed = [SimpleNamespace(day="2026-11-01"), SimpleNamespace(day="bad"), SimpleNamespace(day="2026-11-30")]
        for entries in (mixed, list(reversed(mixed))):
            html = build_site.render_key_person_freshness(entries, date(2026, 12, 2))
            self.assertIn('<time datetime="2026-11-30">2026-11-30</time>', html)
            self.assertIn('<span class="codex-data-date__age">2日前</span>', html)

    def test_main_passes_the_single_generated_on(self) -> None:
        # #1189 I3: 生成日は main() で1回だけ決めたものを渡す（ページ側で別に今日を取らない）。
        import inspect

        self.assertIn("build_key_person_watch(today=generated_on)", inspect.getsource(build_site.main))


class KeyPersonWatchCssTest(unittest.TestCase):
    def test_watch_grid_and_card_do_not_overflow_narrow_screens(self) -> None:
        css = MODULE_PATH.with_name("book.css").read_text(encoding="utf-8")
        grid = re.search(r"^\.watch-grid \{([^}]*)\}", css, re.MULTILINE)
        card = re.search(r"^\.watch-card \{([^}]*)\}", css, re.MULTILINE)
        assert grid and card
        self.assertIn("grid-template-columns: minmax(0, 1fr)", grid.group(1))
        self.assertIn("overflow-wrap: anywhere", card.group(1))
        self.assertIn("min-width: 0", card.group(1))
        # ページ内リンクで飛んだとき、固定ヘッダーの下に日付が隠れない（.watch-person と同じ値）。
        self.assertIn("scroll-margin-top: 6rem", card.group(1))

    def test_toc_summary_tap_target_is_44px_and_keeps_marker(self) -> None:
        css = MODULE_PATH.with_name("book.css").read_text(encoding="utf-8")
        rule = re.search(r"^\.watch-toc summary \{([^}]*)\}", css, re.MULTILINE)
        assert rule
        self.assertIn("min-height: 44px", rule.group(1))
        # flex にすると開閉の矢印（::marker）が消えるので list-item のまま上下の余白で中央に置く。
        self.assertIn("display: list-item", rule.group(1))
        self.assertIn("padding-block: .5rem", rule.group(1))

    def test_dark_card_link_color_is_scoped_and_accent_token_unchanged(self) -> None:
        css = MODULE_PATH.with_name("book.css").read_text(encoding="utf-8")
        rule = re.search(r'^:root\[data-theme="dark"\] \.watch-card a \{([^}]*)\}', css, re.MULTILINE)
        assert rule
        self.assertIn("color: #e29684", rule.group(1))
        dark = re.search(r'^:root\[data-theme="dark"\] \{([^}]*)\}', css, re.MULTILINE)
        assert dark
        self.assertIn("--accent: #d98673", dark.group(1))


class KeyPersonWatchModuleStateTest(unittest.TestCase):
    def test_other_tests_restore_module_paths(self) -> None:
        # 各テストの setUp が書き換えたモジュール変数は addCleanup で元に戻る。
        self.assertEqual(REAL_SOURCE_DIRS, build_site.KEY_PERSON_SOURCE_DIRS)
        self.assertEqual(REPO_ROOT / "site-src", build_site.SITE)


class KeyPersonWatchRealRecordsTest(unittest.TestCase):
    """main の実記録で、既存 2026-08 の7件の表示が変わらないことを固定する（#1199 AC2）。"""

    def setUp(self) -> None:
        restore_module_paths(self)
        build_site.KEY_PERSON_SOURCE_DIRS = REAL_SOURCE_DIRS

    def test_existing_august_structured_records_are_unchanged(self) -> None:
        structured = [
            entry for entry in build_site.discover_key_person_news()
            if entry.structured and entry.month == "2026-08"
        ]
        self.assertEqual(
            [
                ("2026-08-15 23:33 JST", "ジェンスン・フアン"),
                ("2026-08-13 17:00 JST", "Sony"),
                ("2026-08-12 08:30 JST", "Sony"),
                ("2026-08-11 03:33 JST", "ジェンスン・フアン"),
                ("2026-08-09 01:31 JST", "デミス・ハサビス"),
                ("2026-08-09 00:32 JST", "イーロン・マスク"),
                ("2026-08-08 12:34 JST", "孫正義"),
            ],
            [(entry.timestamp, entry.person) for entry in structured],
        )

    def test_records_after_august_are_discovered(self) -> None:
        months = {entry.month for entry in build_site.discover_key_person_news()}
        self.assertTrue({"2026-09", "2026-10", "2026-11"} <= months)


if __name__ == "__main__":
    unittest.main()
