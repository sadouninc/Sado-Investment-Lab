from __future__ import annotations

import importlib.util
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
