r"""/risk-preflight/ の生成ページに含まれる <script> が構文エラーなく読めることを確かめる（#1738）。

build_risk_preflight.py は raw ではない f-string でページを組み立てるため、JavaScript に
'\n'（バックスラッシュ＋n）を出したい所で Python 側に '\n' と書くと本物の改行になり、
スクリプト全体が SyntaxError で止まる。Python 側では '\\n' と書く必要がある。
node があれば `node --check` で全 <script> を調べる。
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("build_risk_preflight.py")
SPEC = importlib.util.spec_from_file_location("build_risk_preflight_script_syntax", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

NODE = shutil.which("node")
SCRIPT_RE = re.compile(r"<script(?P<attrs>[^>]*)>(?P<body>.*?)</script>", re.DOTALL | re.IGNORECASE)


def inline_scripts(html: str) -> list[str]:
    scripts = []
    for match in SCRIPT_RE.finditer(html):
        attrs = match.group("attrs").lower()
        if "src=" in attrs:
            continue
        type_match = re.search(r"type\s*=\s*['\"]([^'\"]+)['\"]", attrs)
        if type_match and type_match.group(1) not in ("text/javascript", "module", "application/javascript"):
            continue
        scripts.append(match.group("body"))
    return scripts


class RiskPreflightScriptSyntaxTests(unittest.TestCase):
    def test_page_has_inline_script_to_check(self):
        self.assertTrue(inline_scripts(MODULE.page_content()))

    def test_copy_inputs_joins_with_escaped_newline(self):
        rendered = MODULE.page_content()
        self.assertTrue("].join('\\n');" in rendered, "copy-inputs join must emit a JS '\\n' escape")
        self.assertFalse("].join('\n');" in rendered, "copy-inputs join contains a raw newline")

    @unittest.skipUnless(NODE, "node is required to syntax-check the page scripts")
    def test_every_inline_script_passes_node_check(self):
        scripts = inline_scripts(MODULE.page_content())
        with tempfile.TemporaryDirectory() as tmp:
            for index, body in enumerate(scripts):
                path = Path(tmp) / f"script_{index}.js"
                path.write_text(body, encoding="utf-8")
                result = subprocess.run(
                    [NODE, "--check", str(path)], capture_output=True, text=True, check=False
                )
                self.assertEqual(
                    result.returncode,
                    0,
                    f"<script> #{index} has a syntax error:\n{result.stderr}",
                )


if __name__ == "__main__":
    unittest.main()
