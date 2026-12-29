"""#1895: Pages 生成のテストが GitHub Actions の workflow command を出していないことを確かめる。

`.github/pages` の unittest discover は `pr-preflight.yml` と `publish-site.yml` で実行され、
その出力に行頭の ``::warning`` / ``::error`` があると、GitHub Actions が本番 Publish の注釈として拾う。
テストが出した偽の警告は本物の警告（研究速報の除外など）を埋もれさせる（#1886、PR #1893）。

このテストは workflow と同じ引数で discover を子プロセスで実行し、出力（stdout・stderr）に
workflow command の行が 0 行であることを確かめる。

判断（#1895 受入条件 2）: 子プロセスの discover 自体が失敗（rc≠0）しても、このテストでは失敗にしない。
discover の失敗は workflow の既存ステップ「Test Trade Journal mapping」が報告するので、二重に数えない。
ただし discover が1件もテストを実行していない（起動できていない）ときは、0 行の確認が空振りになるので失敗にする。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# workflow と同じ引数（pr-preflight.yml / publish-site.yml の「Test Trade Journal mapping」）
DISCOVER_ARGS = ["-m", "unittest", "discover", "-s", ".github/pages", "-p", "test_*.py"]

# 行頭の判定: 先頭の空白に加えて、unittest の進捗の文字（``.`` ``F`` ``E`` ``s`` ``x`` ``u``）も許す。
# unittest は進捗を改行なしで stderr に書くので、テストが stderr に出した警告は ``..::warning::…`` のように
# 進捗の後ろに続くことが多い（Actions では stdout と stderr の書き込みの順で行頭に来ることもある）。
# ``::warning::msg`` と ``::warning file=a,line=1::msg`` の両方の形を拾う。
WORKFLOW_COMMAND = re.compile(r"^\s*[.FEsxu]*::(warning|error)(?=[\s:])")
RAN_TESTS = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
SHOW_LINES = 5
SHOW_CHARS = 200
TIMEOUT_SECONDS = 600


def workflow_command_lines(output: str) -> list[str]:
    """出力のうち、行頭の ``::warning`` / ``::error`` で始まる行を返す。"""
    return [line for line in output.splitlines() if WORKFLOW_COMMAND.match(line)]


def command_part(line: str) -> str:
    """行のうち workflow command の ``::`` から後ろ（前の空白・進捗の文字は見せない）。一致しない行はそのまま。"""
    m = WORKFLOW_COMMAND.match(line)
    return line[m.start(1) - 2:] if m else line


def describe(lines: list[str]) -> str:
    """失敗時に見せる該当行。repr にして、この出力自体が workflow command として拾われないようにする。"""
    shown = "\n".join(f"  {command_part(line)[:SHOW_CHARS]!r}" for line in lines[:SHOW_LINES])
    rest = len(lines) - SHOW_LINES
    return shown + (f"\n  …ほか {rest} 行" if rest > 0 else "")


class WorkflowCommandDetectionTest(unittest.TestCase):
    """検出の規則そのものの確認（子プロセスなし）。"""

    def test_detects_commands_at_line_start(self) -> None:
        output = "\n".join([
            "::warning::/yume/ を読み込めません",
            "::error file=a.py,line=3::壊れています",
            "  ::warning::先頭に空白",
            "..F.::warning::unittest の進捗の後ろ",
            "::warning title=x::タイトル付き",
        ])
        self.assertEqual(len(workflow_command_lines(output)), 5)

    def test_ignores_non_commands(self) -> None:
        output = "\n".join([
            "E   AssertionError: '::warning::x'",
            "warning::先頭のコロンなし",
            "::warnings:: 別の語",
            "::notice::対象外（受入条件は warning / error だけ）",
            "ok ::warning::文の途中",
            "ok",
        ])
        self.assertEqual(workflow_command_lines(output), [])

    def test_describe_does_not_start_with_command(self) -> None:
        lines = [f"::warning::{i}" for i in range(SHOW_LINES + 2)]
        text = describe(lines)
        self.assertEqual(workflow_command_lines(text), [])
        self.assertIn("ほか 2 行", text)
        self.assertNotIn("..", describe(["....F::warning::進捗は見せない"]))
        # 進捗の文字と同じ文字で始まる本文（例: src/…）は削らない
        self.assertEqual(command_part("..::warning::src/foo.py"), "::warning::src/foo.py")
        self.assertEqual(command_part("  ::error file=s.py::x"), "::error file=s.py::x")


class PagesTestsEmitNoWorkflowCommandsTest(unittest.TestCase):
    def test_pages_discover_output_has_no_workflow_commands(self) -> None:
        try:
            proc = subprocess.run(
                [sys.executable, *DISCOVER_ARGS],
                cwd=ROOT,
                env=os.environ.copy(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            # subprocess.run は時間切れのとき子プロセスを kill してから例外を上げる。読める失敗にする。
            self.fail(f".github/pages の discover が {TIMEOUT_SECONDS} 秒以内に終わらなかった。")
        output = proc.stdout + "\n" + proc.stderr

        ran = [int(n) for n in RAN_TESTS.findall(output)]
        self.assertTrue(
            ran and ran[-1] > 0,
            f".github/pages の discover がテストを1件も実行していない（rc={proc.returncode}）。"
            "workflow command 0 行の確認が空振りになる。",
        )

        found = workflow_command_lines(output)
        if found:
            self.fail(
                f".github/pages のテストが workflow command を {len(found)} 行出している"
                "（本番 Publish の注釈に混ざる。#1886）。テスト側で stdout・stderr を捕まえること:\n"
                + describe(found)
            )


if __name__ == "__main__":
    unittest.main()
