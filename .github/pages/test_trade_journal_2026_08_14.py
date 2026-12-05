from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("build_site.py")
SPEC = importlib.util.spec_from_file_location("build_site_0814", MODULE_PATH)
assert SPEC and SPEC.loader
build_site = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = build_site
SPEC.loader.exec_module(build_site)


def test_2026_08_14_is_discoverable_and_renders_confirmed_trades_only():
    entries = {
        entry.day.isoformat(): entry
        for entry in build_site.discover_journal_entries()
    }
    assert "2026-08-14" in entries

    page = build_site.build_journal_page(entries["2026-08-14"])
    assert page.count('<details class="source-journal" markdown="1">') == 1
    public_page = page.split('<details class="source-journal" markdown="1">', 1)[0]

    assert public_page.count("さくらインターネット（3778）") == 1
    assert public_page.count("日機装（6376）") == 1
    assert "3,800円" in public_page
    assert "3,875円" in public_page

    # Pending orders remain evidence/context and must not appear as confirmed trade rows.
    assert "テラドローン（278A）" not in public_page
    assert "オンコリスバイオ（4588）" not in public_page


def test_2026_08_14_source_journal_is_rendered_as_markdown_inside_details():
    # #1337 (#1336 J3): kramdown only processes Markdown inside an HTML block
    # when the block carries markdown="1"; the <summary> stays plain HTML and
    # the original journal text is embedded verbatim after it.
    entries = {
        entry.day.isoformat(): entry
        for entry in build_site.discover_journal_entries()
    }
    entry = entries["2026-08-14"]
    page = build_site.build_journal_page(entry)

    opening = '<details class="source-journal" markdown="1">\n'
    summary = "<summary>元の投資日誌を表示</summary>\n\n"
    assert page.count('<details class="source-journal"') == 1
    assert page.count(opening) == 1
    assert '<details class="source-journal">' not in page

    start = page.index(opening)
    summary_at = page.index(summary, start)
    content_at = page.index(entry.content, summary_at)
    closing_at = page.index("</details>", content_at)
    assert start < summary_at < content_at < closing_at
    # Nothing but blank lines between the summary and the verbatim original.
    assert page[summary_at + len(summary):content_at] == ""
    assert page[content_at + len(entry.content):closing_at] == "\n\n"
    # The original journal carries Markdown that must reach kramdown untouched.
    assert "###" in entry.content or "**" in entry.content or "\n- " in entry.content
