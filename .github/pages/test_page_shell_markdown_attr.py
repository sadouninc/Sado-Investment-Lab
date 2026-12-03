"""#1300: codex-page-shell の中の Markdown が変換されずに出ることを防ぐ静的テスト。

GitHub Pages の kramdown（parse_block_html: false）では、HTML ブロック要素の中身は
`markdown="1"` が無い限り生の HTML として扱われ、中の Markdown（見出し・リスト・
コードフェンス・**太字** 等）が変換されないまま表示される。変換されない長い語は
320px で横はみ出しの原因になる（#1289 / #1300）。

このテストは `<section class="codex-page-shell">` を持つ .md を走査し、
section の中にある Markdown のブロック構文について、それを囲む全ての HTML
ブロック要素に `markdown="1"` が付いていることを確認する。
"""

from __future__ import annotations

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
SHELL_MARKER = 'class="codex-page-shell"'
SKIP_DIRS = {".git", "node_modules", "_site", "vendor"}

BLOCK_TAGS = (
    "section",
    "header",
    "footer",
    "div",
    "details",
    "article",
    "aside",
    "nav",
    "main",
)
OPEN_RE = re.compile(r"^\s*<(" + "|".join(BLOCK_TAGS) + r")\b([^>]*)>", re.I)
CLOSE_RE = re.compile(r"^\s*</(" + "|".join(BLOCK_TAGS) + r")\s*>", re.I)
FENCE_RE = re.compile(r"^\s*(```|~~~)")
MD_BLOCK_RE = re.compile(
    r"^(?:#{1,6}\s+\S"  # 見出し
    r"|[-*+]\s+\S"  # 箇条書き
    r"|\d+\.\s+\S"  # 番号付きリスト
    r")"
)
MD_INLINE_RE = re.compile(r"\*\*[^*]+\*\*")  # 段落中の太字
MARKDOWN_ATTR_RE = re.compile(r"""\bmarkdown\s*=\s*["']?(1|block)["']?""", re.I)


def shell_markdown_files() -> list[Path]:
    files = []
    for path in sorted(ROOT.rglob("*.md")):
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if SHELL_MARKER in text:
            files.append(path)
    return files


def find_unconverted_markdown(text: str) -> list[tuple[int, str, str]]:
    """codex-page-shell 内で、markdown="1" の無い HTML ブロックに囲まれた Markdown 行を返す。

    戻り値は (行番号, 囲んでいる要素の開始タグ, 行の内容) のリスト。
    """
    problems: list[tuple[int, str, str]] = []
    stack: list[tuple[str, str, bool]] = []  # (tag, open line, has markdown attr)
    in_fence = False
    shell_depth: int | None = None

    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        inside_shell = shell_depth is not None

        if FENCE_RE.match(line):
            if inside_shell and not in_fence:
                blocker = next((s for s in stack if not s[2]), None)
                if blocker:
                    problems.append((lineno, blocker[1], stripped))
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        close = CLOSE_RE.match(line)
        if close:
            tag = close.group(1).lower()
            # 対応する開始タグまで閉じる（崩れた入れ子にも耐える）
            for i in range(len(stack) - 1, -1, -1):
                if stack[i][0] == tag:
                    del stack[i:]
                    break
            if shell_depth is not None and len(stack) < shell_depth:
                shell_depth = None
            continue

        opened = OPEN_RE.match(line)
        if opened:
            tag = opened.group(1).lower()
            # 同じ行で閉じる要素（<article>…</article> 等）は入れ子を作らない
            if re.search(r"</" + tag + r"\s*>\s*$", stripped, re.I):
                continue
            attrs = opened.group(2)
            stack.append((tag, stripped.split(">", 1)[0] + ">", bool(MARKDOWN_ATTR_RE.search(attrs))))
            if shell_depth is None and tag == "section" and SHELL_MARKER in attrs:
                shell_depth = len(stack)
            continue

        if not inside_shell or not stripped or stripped.startswith("<"):
            continue

        if MD_BLOCK_RE.match(stripped) or MD_INLINE_RE.search(stripped):
            blocker = next((s for s in stack if not s[2]), None)
            if blocker:
                problems.append((lineno, blocker[1], stripped))

    return problems


class PageShellMarkdownAttrTests(unittest.TestCase):
    def test_shell_pages_exist(self):
        rels = [p.relative_to(ROOT).as_posix() for p in shell_markdown_files()]
        self.assertIn("06_Research/Architecture/SADO_INVESTMENT_OS_RUNTIME_VIEW.md", rels)

    def test_markdown_inside_page_shell_is_converted(self):
        failures = []
        for path in shell_markdown_files():
            text = path.read_text(encoding="utf-8")
            for lineno, blocker, content in find_unconverted_markdown(text):
                failures.append(
                    f"{path.relative_to(ROOT).as_posix()}:{lineno}: "
                    f'{blocker} に markdown="1" がないため変換されない: {content[:60]}'
                )
        self.assertEqual(failures, [], "\n" + "\n".join(failures))

    def test_detector_flags_missing_attribute(self):
        sample = "\n".join(
            [
                '<section class="codex-page-shell">',
                '<header class="codex-page-header">',
                "本文の **太字**",
                "</header>",
                "",
                "## 見出し",
                "",
                "- 項目",
                "</section>",
            ]
        )
        lines = [lineno for lineno, _, _ in find_unconverted_markdown(sample)]
        self.assertEqual(lines, [3, 6, 8])

    def test_detector_accepts_markdown_attribute_and_raw_html(self):
        sample = "\n".join(
            [
                '<section class="codex-page-shell" markdown="1">',
                '<header class="codex-page-header" markdown="1">',
                "本文の **太字**",
                "</header>",
                "",
                '<div class="codex-summary-grid">',
                '<article class="codex-summary-card"><strong>A</strong><p>B</p></article>',
                "</div>",
                "",
                "## 見出し",
                "",
                "- 項目",
                "",
                "```text",
                "- フェンス内は対象外",
                "```",
                "</section>",
                "",
                "- section の外は対象外",
            ]
        )
        self.assertEqual(find_unconverted_markdown(sample), [])

    def test_detector_flags_nested_block_without_attribute(self):
        sample = "\n".join(
            [
                '<section class="codex-page-shell" markdown="1">',
                '<details class="codex-progressive-disclosure">',
                "<summary><strong>見出し</strong></summary>",
                '<div class="codex-progressive-disclosure__content">',
                "- 項目",
                "</div>",
                "</details>",
                "</section>",
            ]
        )
        self.assertEqual([lineno for lineno, _, _ in find_unconverted_markdown(sample)], [5])


if __name__ == "__main__":
    unittest.main()
