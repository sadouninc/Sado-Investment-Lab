from __future__ import annotations

import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("build_primary_evidence.py")
SPEC = importlib.util.spec_from_file_location("build_primary_evidence", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PrimaryEvidencePagesTests(unittest.TestCase):
    def test_url_only_row_is_visible_without_claiming_archive(self) -> None:
        rows = MODULE.source_rows(
            [],
            {
                "6622": {
                    "security_code": "6622",
                    "company_name": "株式会社ダイヘン",
                    "research_as_of": "2026-08-09",
                    "source_refs": ["https://example.test/results.pdf"],
                }
            },
        )
        self.assertEqual("URL_ONLY", rows[0]["access_status"])
        self.assertIsNone(rows[0]["archive_ref"])
        page = MODULE.render_library(rows)
        self.assertIn("| 公式URLのみ |", page)
        self.assertNotIn("[開く]", page)

    def test_archived_row_exposes_archive_and_digest(self) -> None:
        rows = MODULE.source_rows(
            [{
                "source_id": "source:111111111111111111111111",
                "access_status": "ARCHIVED",
                "archive_ref": "https://github.com/sadouninc/Sado-Investment-Lab/releases/download/evidence/test.pdf",
                "original_url": "https://example.test/results.pdf",
                "sha256": "a" * 64,
                "original_filename": "results.pdf",
            }],
            {
                "6622": {
                    "security_code": "6622",
                    "company_name": "株式会社ダイヘン",
                    "research_as_of": "2026-08-09",
                    "source_refs": ["https://example.test/results.pdf"],
                }
            },
        )
        page = MODULE.render_library(rows)
        self.assertEqual("ARCHIVED", rows[0]["access_status"])
        self.assertIn("| 保存済み |", page)
        self.assertIn("[開く](https://github.com/", page)
        self.assertIn("aaaaaaaaaaaa…", page)

    def test_library_headings_and_labels_are_japanese(self) -> None:
        rows = MODULE.source_rows(
            [{
                "source_id": "source:222222222222222222222222",
                "access_status": "ARCHIVED",
                "archive_ref": "https://github.com/sadouninc/Sado-Investment-Lab/releases/download/evidence/a.pdf",
                "original_url": "https://example.test/a.pdf",
                "sha256": "b" * 64,
            }],
            {
                "6622": {
                    "security_code": "6622",
                    "company_name": "株式会社ダイヘン",
                    "research_as_of": "2026-08-09",
                    "source_refs": ["https://example.test/a.pdf", "https://example.test/b.pdf"],
                }
            },
        )
        self.assertEqual(["ARCHIVED", "URL_ONLY"], [row["access_status"] for row in rows])
        page = MODULE.render_library(rows)
        self.assertIn("title: 一次資料ライブラリ", page)
        self.assertIn("# 一次資料ライブラリ", page)
        self.assertIn(">企業研究</a> / 一次資料", page)
        self.assertIn("| 企業 | 研究の基準日 | 保存状態 | 公式資料 | 保存した写し | 改ざん確認（SHA-256） |", page)
        self.assertIn("| 保存済み |", page)
        self.assertIn("| 公式URLのみ |", page)
        self.assertIn("[公式サイト](https://example.test/a.pdf)", page)
        self.assertEqual(1, page.count("[開く]("))
        for english in ("Primary Evidence Library", "Company", "Archived copy", "[official]", "[open]",
                        "Research as of", "Integrity", "`ARCHIVED`", "`URL_ONLY`", "Sources"):
            self.assertNotIn(english, page)

    def test_unknown_access_status_is_shown_as_is(self) -> None:
        page = MODULE.render_library([{
            "security_code": "6622",
            "company_name": "株式会社ダイヘン",
            "research_as_of": "2026-08-09",
            "source_ref": "https://example.test/c.pdf",
            "access_status": "RESTRICTED",
            "archive_ref": None,
            "sha256": None,
        }])
        self.assertIn("| RESTRICTED |", page)
        self.assertNotIn("[開く]", page)

    def test_empty_library_message_is_japanese(self) -> None:
        page = MODULE.render_library([])
        self.assertIn("まだ企業研究に紐づく一次資料はありません。", page)
        self.assertNotIn("Company Research", page)
        # 一次資料がない時は表も専用の入れ物も出さない（従来どおり）。
        self.assertNotIn("source-library", page)

    def test_table_is_wrapped_in_page_specific_container(self) -> None:
        rows = MODULE.source_rows(
            [],
            {
                "6622": {
                    "security_code": "6622",
                    "company_name": "株式会社ダイヘン",
                    "research_as_of": "2026-08-09",
                    "source_refs": ["https://example.test/results.pdf"],
                }
            },
        )
        page = MODULE.render_library(rows)
        opener = '<div class="source-library" markdown="1">\n\n'
        header = "| 企業 | 研究の基準日 | 保存状態 | 公式資料 | 保存した写し | 改ざん確認（SHA-256） |"
        self.assertEqual(1, page.count(opener))
        start = page.index(opener)
        table = page.index(header)
        end = page.index("\n</div>")
        self.assertLess(start, table)
        self.assertLess(page.index("| 6622 株式会社ダイヘン |"), end)
        # kramdown が表として読むよう、入れ物の開始・終了と表の間に空行を置く。
        self.assertTrue(page.endswith("|\n\n</div>\n"))
        self.assertEqual(page[start + len(opener):table], "")

    def test_css_keeps_date_status_links_and_headings_on_one_line(self) -> None:
        css = MODULE_PATH.with_name("book.css").read_text(encoding="utf-8")
        rule = re.search(
            r"^(\.source-library th,\n(?:\.source-library td:nth-child\(\d\),?\n?)+\s*)\{([^}]*)\}",
            css,
            re.MULTILINE,
        )
        assert rule
        selectors = rule.group(1)
        for column in (2, 3, 4, 5):
            self.assertIn(f".source-library td:nth-child({column})", selectors)
        # 企業名（1列目）と SHA-256（6列目）は折り返しを許したまま。
        self.assertNotIn("td:nth-child(1)", selectors)
        self.assertNotIn("td:nth-child(6)", selectors)
        self.assertIn("white-space: nowrap", rule.group(2))
        # 共通の table 規則は変えない（他ページの表に影響させない）。
        self.assertIn("table { width: 100%; border-collapse: collapse; margin: 2rem 0; font-size: .92rem; }", css)
        self.assertIn("  table { display: block; max-width: 100%; overflow-x: auto; }", css)

    def test_css_gives_company_column_min_width_without_nowrap(self) -> None:
        css = MODULE_PATH.with_name("book.css").read_text(encoding="utf-8")
        rule = re.search(r"^\.source-library td:first-child\s*\{([^}]*)\}", css, re.MULTILINE)
        assert rule
        # 企業名（1列目）はスマートフォン幅で細く折れないよう最小幅を持つ（#1370）。
        self.assertRegex(rule.group(1), r"min-width:\s*\d+(?:\.\d+)?em\s*;")
        # 長い社名は折れてよいので nowrap にはしない。
        self.assertNotIn("nowrap", rule.group(1))
        # #1369 の 2〜5列目・th の nowrap 規則と共通 table 規則は残る。
        self.assertIn(".source-library td:nth-child(5) { white-space: nowrap; }", css)
        self.assertIn(".source-library th,\n", css)
        self.assertIn("table { width: 100%; border-collapse: collapse; margin: 2rem 0; font-size: .92rem; }", css)
        self.assertIn("  table { display: block; max-width: 100%; overflow-x: auto; }", css)

    def test_css_scrolls_library_container_on_all_widths(self) -> None:
        css = MODULE_PATH.with_name("book.css").read_text(encoding="utf-8")
        # 共通 table の枠内スクロールは 640px 以下だけなので、641px 以上でも表がページからはみ出さないよう
        # 入れ物の div を枠内スクロールにする（#1370、ミナ B1）。メディアクエリの外に置く。
        rule = re.search(r"^\.source-library\s*\{([^}]*)\}", css, re.MULTILINE)
        assert rule
        self.assertRegex(rule.group(1), r"overflow-x:\s*auto\s*;")

    def test_company_index_gets_sources_navigation(self) -> None:
        original_site = MODULE.SITE
        try:
            with tempfile.TemporaryDirectory() as tmp:
                MODULE.SITE = Path(tmp)
                company = MODULE.SITE / "companies" / "index.md"
                company.parent.mkdir(parents=True)
                company.write_text("# Companies\n", encoding="utf-8")
                MODULE.append_company_source_link()
                content = company.read_text(encoding="utf-8")
                self.assertIn("## 一次資料", content)
                self.assertNotIn("## Primary Evidence", content)
                self.assertIn("/sources/", content)
                self.assertIn("保存した写しを確認", content)
                self.assertNotIn("Archived copy", content)
                MODULE.append_company_source_link()
                again = company.read_text(encoding="utf-8")
                self.assertEqual(content, again)
                self.assertEqual(again.count("## 一次資料"), 1)
        finally:
            MODULE.SITE = original_site


if __name__ == "__main__":
    unittest.main()
