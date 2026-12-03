"""#1300: ``<section class="codex-page-shell">`` の中の Markdown が変換されずに出る不具合の再発防止。

kramdown は HTML ブロックの中身を、その要素に ``markdown="1"`` がない限り Markdown として変換しない。
変換されないと ``## 見出し`` や ``- `長いファイル名.md` `` がそのまま画面に出て、
折れない長い語で 320px のページが横にはみ出す（#1289 で発見）。

リポジトリ内の .md で ``codex-page-shell`` の section を走査し、Markdown の見出し・リスト・
コードフェンス・太字を書いた行について、いちばん内側の HTML ブロック要素に
``markdown="1"`` があるかを確かめる。HTML で書いた行（``<`` で始まる行）は対象外。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", "node_modules", "_site", "vendor", ".venv"}
BLOCK_TAGS = "section|header|footer|div|details|article|aside|figure|nav|main"
TAG_RE = re.compile(r"<(/?)(" + BLOCK_TAGS + r")\b([^>]*?)(/?)>", re.I)
SHELL_OPEN_RE = re.compile(r"<section\b[^>]*\bclass=\"[^\"]*\bcodex-page-shell\b", re.I)
MARKDOWN_LINE_RE = re.compile(
    r"^(#{1,6}\s|[-*+]\s|\d+\.\s|```|~~~)"  # 見出し・リスト・コードフェンス
    r"|\*\*[^*\s][^*]*\*\*"  # 太字
)


def _markdown_files() -> list[Path]:
    files = []
    for path in REPO_ROOT.rglob("*.md"):
        if SKIP_DIRS.intersection(path.relative_to(REPO_ROOT).parts):
            continue
        files.append(path)
    return sorted(files)


def unconverted_markdown_lines(text: str) -> list[tuple[int, str, str]]:
    """Return (line number, enclosing tag, line) for Markdown that kramdown would leave raw."""
    problems: list[tuple[int, str, str]] = []
    stack: list[tuple[str, bool]] = []  # (tag, has markdown="1")
    in_shell = False
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not in_shell:
            if not SHELL_OPEN_RE.search(stripped):
                continue
            in_shell = True
            stack = []
        if in_fence:
            if stripped.startswith(("```", "~~~")):
                in_fence = False
            continue
        if stripped and not stripped.startswith("<") and stack and MARKDOWN_LINE_RE.search(stripped):
            tag, markdown_on = stack[-1]
            if not markdown_on:
                problems.append((number, tag, stripped))
            if stripped.startswith(("```", "~~~")):
                in_fence = True
            continue
        for match in TAG_RE.finditer(line):
            closing, tag, attrs, self_closing = match.groups()
            tag = tag.lower()
            if self_closing:
                continue
            if closing:
                while stack:
                    if stack.pop()[0] == tag:
                        break
                if not stack:
                    in_shell = False
                    break
            else:
                stack.append((tag, re.search(r"\bmarkdown=\"(1|block)\"", attrs) is not None))
    return problems


class UnconvertedMarkdownDetectionTest(unittest.TestCase):
    def test_detects_markdown_in_section_without_attribute(self) -> None:
        text = '<section class="codex-page-shell">\n<div class="x">a</div>\n\n## 詳細を読む\n\n- `A.md`\n</section>\n'
        self.assertEqual([n for n, _, _ in unconverted_markdown_lines(text)], [4, 6])

    def test_detects_bold_in_header_without_attribute(self) -> None:
        text = (
            '<section class="codex-page-shell" markdown="1">\n<header class="codex-page-header">\n'
            '<p class="codex-eyebrow">x</p>\n\n本体は**GitHub**です。\n</header>\n</section>\n'
        )
        self.assertEqual(unconverted_markdown_lines(text), [(5, "header", "本体は**GitHub**です。")])

    def test_accepts_markdown_when_innermost_block_has_attribute(self) -> None:
        text = (
            '<section class="codex-page-shell" markdown="1">\n<header class="codex-page-header" markdown="1">\n'
            "本体は**GitHub**です。\n</header>\n<details>\n<summary><strong>0</strong></summary>\n"
            '<div class="c" markdown="1">\n- **a:** b\n\n```text\n- not a list\n```\n</div>\n</details>\n\n'
            "## 詳細を読む\n\n- `A.md`\n</section>\n"
        )
        self.assertEqual(unconverted_markdown_lines(text), [])

    def test_ignores_html_lines_and_text_outside_shell(self) -> None:
        text = (
            "## outside\n\n- item\n"
            '<section class="codex-page-shell">\n<article class="codex-summary-card"><strong>x</strong><p>y</p></article>\n'
            "</section>\n\n- after\n"
        )
        self.assertEqual(unconverted_markdown_lines(text), [])


class PageShellMarkdownAttributeTest(unittest.TestCase):
    def test_no_unconverted_markdown_in_page_shell_sections(self) -> None:
        found = []
        for path in _markdown_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            if "codex-page-shell" not in text:
                continue
            for number, tag, line in unconverted_markdown_lines(text):
                found.append(f"{path.relative_to(REPO_ROOT)}:{number} <{tag}> に markdown=\"1\" がない: {line[:60]}")
        self.assertEqual(found, [], "\n" + "\n".join(found))


if __name__ == "__main__":
    unittest.main()
