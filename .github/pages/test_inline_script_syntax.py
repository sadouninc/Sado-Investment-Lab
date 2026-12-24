"""#1740: 画面のスクリプトの構文エラーを CI で止める（#1738 の再発防止）。

担当: 🪐ソラ（SORA_SCHEDULED）

unittest は publish-site.yml で生成より前に走るため、生成物（site-src/）ではなく
生成元を調べる。調べる対象は次の4つ。

1. ``.github/pages/*.js`` の全ファイル（build_site.py が assets/ へ写す）
2. ``.github/pages/site.html`` のインライン ``<script>``
3. build_site.py がそのまま公開ページに写す Markdown のインライン ``<script>``
4. build_site.py・build_architecture.py・build_risk_check.py が出すインライン ``<script>``

3 と 4 の build_site.py 分は、build_site.py の ``main()`` が呼ぶページ生成関数を
一時ディレクトリへ向けて実際に実行し、その出力から取り出す（写し元のパスを
テスト側に二重に書かない）。build_risk_preflight.py は対象外（PR #1739 の
test_build_risk_preflight_script_syntax.py が受け持つ）。

Liquid の ``{{ … | jsonify }}`` は JSON の ``null`` に置き換えてから調べる。それ以外の
Liquid を含むスクリプト・JavaScript かどうか分からない ``type`` のスクリプトは
対象外とし、``EXPECTED_EXCLUDED`` に名前つきで並べる（黙って飛ばさない。一覧と
実際が食い違えばテストが失敗する）。

node が無ければ skip する（test_build_risk_check.py と同じ ``shutil.which("node")``）。

#1742: 対象の集め方の取りこぼしを、黙って通さずに失敗させる。

- ``build_site.main()`` の中の ``build_*`` 呼び出しを ``ast.walk`` で全部数え、上から
  順に読めた呼び出しと食い違ったら失敗する（``x = build_foo(...)`` や ``if`` の中など）。
- ``build_site.main()`` が ``shutil.copy2`` / ``copyfile`` で ``PAGES`` からそのまま写す
  ``.md`` / ``.html``（今は ``home.md``。``site.html`` は 2 で調べる）のインライン
  ``<script>`` も調べる。写し元は ``main()`` の ast から読み、読めない形の写しがあれば失敗する。
- 対象外にしたビルダー（``UNCHECKED_BUILDER_FILES``）の本文に ``<script`` が現れたら失敗する。
"""

from __future__ import annotations

import ast
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")

SCRIPT_RE = re.compile(r"<script\b(?P<attrs>[^>]*)>(?P<body>.*?)</script\s*>", re.DOTALL | re.IGNORECASE)
TYPE_RE = re.compile(r"""\btype\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE)
SRC_RE = re.compile(r"\bsrc\s*=", re.IGNORECASE)
JSONIFY_RE = re.compile(r"\{\{[^{}]*\|\s*jsonify\s*\}\}")
LIQUID_RE = re.compile(r"\{\{|\{%")

CLASSIC_TYPES = {"", "text/javascript", "application/javascript"}
MODULE_TYPES = {"module"}
DATA_TYPES = {"application/json", "application/ld+json", "importmap"}

# build_site.main() が呼ぶページ生成関数のうち、本テストで実行しないもの（理由つき）。
SKIPPED_SITE_BUILDERS = {
    # 別モジュール build_market_compass.py に委ね、出力先がそのモジュールの定数
    # （リポジトリの site-src/）に固定されている。一時ディレクトリへ向けられないため。
    "build_market_compass_page": "build_market_compass.py に委ねる（出力先が固定）",
}

# 対象外にしたスクリプト（"<出どころ>#<番号>" → 理由）。今は1本もない。
EXPECTED_EXCLUDED: dict[str, str] = {}

# #1740 Scope 4 で検査の対象外にしたビルダー（ファイル名 → 理由）。今はどれも <script> を
# 出さない。出し始めたら黙って検査の外に残らないよう、本文に "<script" が現れたら失敗させる。
UNCHECKED_BUILDER_FILES: dict[str, str] = {
    "concept.py": "#1740 Scope 4 の対象外",
    "build_daihen_cockpit.py": "#1740 Scope 4 の対象外",
    "build_morning_dataset.py": "#1740 Scope 4 の対象外",
    "build_yume.py": "#1740 Scope 4 の対象外",
    "build_investor_dna.py": "#1740 Scope 4 の対象外",
    "build_ai_morning_reports.py": "#1740 Scope 4 の対象外",
    # SKIPPED_SITE_BUILDERS の build_market_compass_page の実体
    "build_market_compass.py": "build_site.main() の build_market_compass_page の実体（実行しない）",
}

# build_site.main() がそのまま写すファイルのうち、本テストの別の箇所で調べるもの。
COPIED_CHECKED_ELSEWHERE = {"site.html": "2 で調べる"}
COPIED_PAGE_SUFFIXES = {".md", ".html"}
COPY_FUNCTIONS = {"copy2", "copyfile"}


@dataclass(frozen=True)
class Script:
    label: str  # 例: "site.html#2"（どのファイル・何本目か）
    body: str
    module: bool = False


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclass の解決に sys.modules の登録が要る。既存テストの build_site と衝突しない名前にする。
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def extract_scripts(origin: str, text: str) -> tuple[list[Script], dict[str, str]]:
    """インライン ``<script>`` を取り出す。戻り値は（調べるもの, 対象外 {label: 理由}）。"""
    scripts: list[Script] = []
    excluded: dict[str, str] = {}
    for number, match in enumerate(SCRIPT_RE.finditer(text), start=1):
        attrs = match.group("attrs")
        label = f"{origin}#{number}"
        if SRC_RE.search(attrs):
            continue  # 外部ファイルの読み込み（中身は 1 で調べる）
        type_match = TYPE_RE.search(attrs)
        script_type = next((g for g in type_match.groups() if g is not None), "") if type_match else ""
        script_type = script_type.strip().lower()
        if script_type in DATA_TYPES:
            continue  # JavaScript ではない（JSON）
        if script_type not in CLASSIC_TYPES | MODULE_TYPES:
            excluded[label] = f"JavaScript か分からない type={script_type!r}"
            continue
        body = JSONIFY_RE.sub("null", match.group("body"))
        if LIQUID_RE.search(body):
            excluded[label] = "jsonify 以外の Liquid を含む"
            continue
        scripts.append(Script(label, body, module=script_type in MODULE_TYPES))
    return scripts, excluded


def node_check(script: Script, workdir: Path) -> str | None:
    """``node --check`` の結果。問題なければ None、構文エラーならそのメッセージ。"""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", script.label)
    # ラベルの置き換えで名前が重なっても上書きしないよう、呼ぶたびに別のファイルにする。
    number = len(list(workdir.iterdir()))
    path = workdir / f"{number:04d}_{safe}{'.mjs' if script.module else '.js'}"
    path.write_text(script.body, encoding="utf-8")
    result = subprocess.run(
        [NODE, "--check", str(path)], capture_output=True, text=True, timeout=60, check=False
    )
    if result.returncode == 0:
        return None
    return (result.stderr or result.stdout).strip()


def _main_function(source: str) -> ast.FunctionDef:
    tree = ast.parse(source)
    main = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"), None)
    if main is None:
        raise AssertionError("ソースに def main() が見つからない")
    return main


def builder_calls_from_source(source: str) -> list[tuple[str, list[str], dict[str, str]]]:
    """``main()`` の本文から ``build_*(...)`` の呼び出しを順に読む。"""
    main = _main_function(source)
    calls = []
    # main() の文を上から順に読む（ast.walk は順序を保証しないため使わない）。
    for statement in main.body:
        node = statement.value if isinstance(statement, ast.Expr) else None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.startswith("build_"):
            args = [a.id for a in node.args if isinstance(a, ast.Name)]
            if len(args) != len(node.args):
                raise AssertionError(f"build_site.main() の {node.func.id} の引数が名前でない")
            kwargs = {}
            for kw in node.keywords:
                if not isinstance(kw.value, ast.Name):
                    raise AssertionError(f"build_site.main() の {node.func.id} の引数 {kw.arg} が名前でない")
                kwargs[kw.arg] = kw.value.id
            calls.append((node.func.id, args, kwargs))
    return calls


def site_builder_calls(build_site) -> list[tuple[str, list[str], dict[str, str]]]:
    """build_site.main() の本文から ``build_*(...)`` の呼び出しを順に読む。"""
    return builder_calls_from_source(Path(build_site.__file__).read_text(encoding="utf-8"))


def unread_builder_calls(source: str) -> list[str]:
    """``main()`` の中の ``build_*`` 呼び出しのうち、上から順に読めなかったものの名前。

    ``ast.walk`` は数の照合だけに使う（順序は ``builder_calls_from_source`` が文の順に読む）。
    ``obj.build_x()`` の形も数える（順に読む側は名前の呼び出ししか読まないので、取りこぼしになる）。
    """
    found: Counter[str] = Counter()
    for node in ast.walk(_main_function(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if name and name.startswith("build_"):
            found[name] += 1
    read = Counter(name for name, _, _ in builder_calls_from_source(source))
    return sorted((found - read).elements())


def copied_page_sources(source: str) -> list[str]:
    """``main()`` が ``shutil.copy2`` / ``copyfile`` で ``PAGES`` から写す ``.md`` / ``.html`` の名前。

    写し元が ``PAGES / "<名前>"`` の形で読めない写しがあれば、取りこぼさないよう失敗させる。
    """
    names: list[str] = []
    for node in ast.walk(_main_function(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
        if name not in COPY_FUNCTIONS:
            continue
        src = node.args[0] if node.args else None
        if not (
            isinstance(src, ast.BinOp)
            and isinstance(src.op, ast.Div)
            and isinstance(src.left, ast.Name)
            and isinstance(src.right, ast.Constant)
            and isinstance(src.right.value, str)
        ):
            raise AssertionError(f"build_site.main() の写し {ast.unparse(node)} の写し元が読めない")
        if src.left.id != "PAGES":
            raise AssertionError(f"build_site.main() の写し {ast.unparse(node)} が PAGES 以外から写す")
        if Path(src.right.value).suffix in COPIED_PAGE_SUFFIXES:
            names.append(src.right.value)
    return sorted(names)


def collect_sources(tmp: Path) -> dict[str, tuple[list[Script], dict[str, str]]]:
    """1〜4 の別に、調べるスクリプトと対象外を集める。"""
    groups: dict[str, tuple[list[Script], dict[str, str]]] = {}

    # 1. .github/pages/*.js
    js = [Script(f"{p.name}", p.read_text(encoding="utf-8")) for p in sorted(HERE.glob("*.js"))]
    groups["1_assets_js"] = (js, {})

    # 2. site.html のインライン script
    groups["2_site_html"] = extract_scripts("site.html", (HERE / "site.html").read_text(encoding="utf-8"))

    # 3 / 4（build_site.py）: main() が呼ぶページ生成関数を一時ディレクトリで実行する。
    build_site = _load("build_site_for_inline_script_syntax", "build_site.py")
    build_site_source = Path(build_site.__file__).read_text(encoding="utf-8")
    unread = unread_builder_calls(build_site_source)
    if unread:
        raise AssertionError(
            f"build_site.main() の build_* 呼び出しのうち、検査で読めないものがある: {unread}"
            "（main() の最上位に build_x(...) の文として書くか、本テストの読み方を直す）"
        )
    original_site = build_site.SITE
    generated_on = date(2026, 12, 25)
    site = tmp / "site-src"
    try:
        build_site.SITE = site
        for name, args, kwargs in site_builder_calls(build_site):
            if name in SKIPPED_SITE_BUILDERS:
                continue
            values = {"generated_on": generated_on}
            unknown = [a for a in [*args, *kwargs.values()] if a not in values]
            if unknown:
                raise AssertionError(f"build_site.main() の {name} に未知の引数 {unknown}")
            getattr(build_site, name)(*[values[a] for a in args], **{k: values[v] for k, v in kwargs.items()})
        # Trade Analysis は v2 のデータがあると旧版（月の切替スクリプトを持つ）を出さない。
        # 旧版も CI の代替経路で公開されうるので、別の一時ディレクトリで出して調べる。
        build_site.SITE = tmp / "site-src-trade-analysis-landing"
        build_site.build_trade_analysis_landing()
    finally:
        build_site.SITE = original_site

    markdown_scripts: list[Script] = []
    generated_scripts: list[Script] = []
    generated_excluded: dict[str, str] = {}
    for root in (site, tmp / "site-src-trade-analysis-landing"):
        for path in sorted(root.rglob("*")):
            if path.suffix not in {".md", ".html"}:
                continue
            origin = f"build_site:{root.name}/{path.relative_to(root).as_posix()}"
            scripts, excluded = extract_scripts(origin, path.read_text(encoding="utf-8"))
            # 3（Markdown を写したページ）と 4（build_site.py が書き足したもの）を分ける:
            # 本文の先頭がリポジトリの .md にそのまま含まれていれば 3 とみなす。
            # 対象外（本文を調べないもの）は出どころを区別せず 4 側に名前つきで集める。
            for script in scripts:
                (markdown_scripts if _in_tracked_markdown(script.body) else generated_scripts).append(script)
            generated_excluded.update(excluded)
    groups["3_markdown"] = (markdown_scripts, {})

    # 4. build_architecture.py（共通ヘッダー）と build_risk_check.py（購入前リスクチェック）
    build_architecture = _load("build_architecture_for_inline_script_syntax", "build_architecture.py")
    arch_scripts, arch_excluded = extract_scripts(
        "build_architecture:GLOBAL_NAVIGATION_SHELL", build_architecture.GLOBAL_NAVIGATION_SHELL
    )
    build_risk_check = _load("build_risk_check_for_inline_script_syntax", "build_risk_check.py")
    risk_scripts, risk_excluded = extract_scripts(
        "build_risk_check:page_content", build_risk_check.page_content("2026-12-25")
    )
    groups["4_builders"] = (
        generated_scripts + arch_scripts + risk_scripts,
        {**generated_excluded, **arch_excluded, **risk_excluded},
    )

    # 5（#1742）. build_site.main() がそのまま写す .md / .html（2 で調べる site.html を除く）
    copied_scripts: list[Script] = []
    copied_excluded: dict[str, str] = {}
    for name in copied_page_sources(build_site_source):
        if name in COPIED_CHECKED_ELSEWHERE:
            continue
        scripts, excluded = extract_scripts(f"copied:{name}", (HERE / name).read_text(encoding="utf-8"))
        copied_scripts.extend(scripts)
        copied_excluded.update(excluded)
    groups["5_copied_pages"] = (copied_scripts, copied_excluded)
    return groups


_TRACKED_MARKDOWN: list[str] | None = None


def _in_tracked_markdown(body: str) -> bool:
    global _TRACKED_MARKDOWN
    if _TRACKED_MARKDOWN is None:
        root = HERE.parents[1]
        try:
            listed = subprocess.run(
                ["git", "-C", str(root), "ls-files", "*.md"],
                capture_output=True, text=True, timeout=60, check=True,
            ).stdout.split()
        except (OSError, subprocess.SubprocessError):
            listed = [str(p.relative_to(root)) for p in root.rglob("*.md")]
        _TRACKED_MARKDOWN = []
        for name in listed:
            try:
                text = (root / name).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if "<script" in text:
                _TRACKED_MARKDOWN.append(text)
    # 生成時に置き換えられる値（例 Money Flow の __PAGES_GENERATED_ON__）があるので、
    # 本文全体ではなく先頭 120 文字で照合する。
    head = body.strip()[:120]
    return bool(head) and any(head in text for text in _TRACKED_MARKDOWN)


@unittest.skipUnless(NODE, "node is not installed")
class InlineScriptSyntaxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.groups = collect_sources(cls.tmp / "build")
        cls.check_dir = cls.tmp / "check"
        cls.check_dir.mkdir()
        counts = " ".join(f"{name}={len(scripts)}" for name, (scripts, _) in cls.groups.items())
        excluded = sorted(label for _, (_, ex) in cls.groups.items() for label in ex)
        print(f"\n[#1740 inline-script-syntax] checked {counts} excluded={excluded}", file=sys.stderr)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _assert_group(self, name: str, minimum: int) -> None:
        scripts, _ = self.groups[name]
        self.assertGreaterEqual(
            len(scripts), minimum, f"{name}: 調べるスクリプトが {len(scripts)} 本しかない（集め方が壊れている）"
        )
        errors = []
        for script in scripts:
            error = node_check(script, self.check_dir)
            if error:
                errors.append(f"--- {script.label}\n{error}")
        self.assertEqual(errors, [], f"{name}: 構文エラーのスクリプトがある\n" + "\n".join(errors))

    def test_1_pages_js_files_parse(self) -> None:
        self._assert_group("1_assets_js", 1)

    def test_2_site_layout_inline_scripts_parse(self) -> None:
        self._assert_group("2_site_html", 1)

    def test_3_copied_markdown_inline_scripts_parse(self) -> None:
        self._assert_group("3_markdown", 1)

    def test_4_builder_inline_scripts_parse(self) -> None:
        self._assert_group("4_builders", 3)
        labels = [s.label for s in self.groups["4_builders"][0]]
        for origin in ("build_site:", "build_architecture:", "build_risk_check:"):
            self.assertTrue(
                any(label.startswith(origin) for label in labels),
                f"4: {origin} のスクリプトが1本も集まらない: {labels}",
            )

    def test_5_copied_pages_inline_scripts_parse(self) -> None:
        # 今の home.md は <script> を持たないので 0 本でよい。集め方が壊れていないことは
        # 写し元の一覧に home.md が入っていることで確かめる。
        self._assert_group("5_copied_pages", 0)
        build_site_source = (HERE / "build_site.py").read_text(encoding="utf-8")
        self.assertIn("home.md", copied_page_sources(build_site_source))

    def test_excluded_scripts_are_listed_by_name(self) -> None:
        actual = {label: reason for _, (_, ex) in self.groups.items() for label, reason in ex.items()}
        self.assertEqual(
            sorted(actual),
            sorted(EXPECTED_EXCLUDED),
            "対象外にしたスクリプトが EXPECTED_EXCLUDED と違う（新しい対象外は名前と理由を書き足す）: "
            f"{actual}",
        )

    def test_jsonify_liquid_is_replaced_before_checking(self) -> None:
        scripts, excluded = extract_scripts(
            "sample", "<script>const nav = {{ site.data.navigation | jsonify }};</script>"
            "<script>{% if x %}const y = 1;{% endif %}</script>"
            '<script type="application/json">{"a": 1}</script>'
            '<script src="x.js"></script>'
        )
        self.assertEqual([s.body for s in scripts], ["const nav = null;"])
        self.assertEqual(list(excluded), ["sample#2"])

    def test_checker_fails_on_a_deliberate_syntax_error(self) -> None:
        # #1738 と同じ種類の誤り（文字列の途中で改行が入る）を、検査が見逃さないこと。
        broken, _ = extract_scripts("deliberate", "<script>const text = ['a', 'b'].join('\n');</script>")
        self.assertEqual(len(broken), 1)
        error = node_check(broken[0], self.check_dir)
        self.assertIsNotNone(error, "わざと壊したスクリプトで node --check が失敗しない")
        self.assertIn("SyntaxError", error)
        fine, _ = extract_scripts("deliberate-ok", "<script>const text = ['a', 'b'].join('\\n');</script>")
        self.assertIsNone(node_check(fine[0], self.check_dir))


class CoverageGuardTest(unittest.TestCase):
    """#1742: 検査対象の取りこぼしを失敗にする仕組みそのもの（node は要らない）。"""

    def test_every_build_call_in_build_site_main_is_read(self) -> None:
        source = (HERE / "build_site.py").read_text(encoding="utf-8")
        self.assertEqual(
            unread_builder_calls(source), [], "build_site.main() に検査で読めない build_* 呼び出しがある"
        )
        names = [name for name, _, _ in builder_calls_from_source(source)]
        for skipped in SKIPPED_SITE_BUILDERS:
            self.assertIn(skipped, names, f"SKIPPED_SITE_BUILDERS の {skipped} が main() にない")

    def test_unread_build_call_is_detected(self) -> None:
        # 空振りしないこと: 最上位の文でない build_* 呼び出しは、読めなかった名前として出る。
        source = (
            "def main():\n"
            "    build_a(SITE)\n"
            "    if True:\n"
            "        build_foo(SITE)\n"
            "    x = build_bar(SITE)\n"
            "    helpers.build_baz(SITE)\n"
        )
        self.assertEqual([n for n, _, _ in builder_calls_from_source(source)], ["build_a"])
        self.assertEqual(unread_builder_calls(source), ["build_bar", "build_baz", "build_foo"])
        self.assertEqual(unread_builder_calls("def main():\n    build_a(SITE)\n"), [])
        with self.assertRaisesRegex(AssertionError, "def main"):
            unread_builder_calls("def other():\n    build_a(SITE)\n")

    def test_copied_page_sources_are_read_from_main(self) -> None:
        source = (
            "def main():\n"
            "    shutil.copy2(PAGES / 'site.html', SITE / '_layouts' / 'site.html')\n"
            "    shutil.copy2(PAGES / 'book.css', SITE / 'assets' / 'book.css')\n"
            "    if True:\n"
            "        shutil.copyfile(PAGES / 'extra.md', SITE / 'extra.md')\n"
            "    shutil.copy2(PAGES / 'home.md', SITE / 'index.md')\n"
        )
        self.assertEqual(copied_page_sources(source), ["extra.md", "home.md", "site.html"])
        with self.assertRaises(AssertionError):
            copied_page_sources("def main():\n    shutil.copy2(src, SITE / 'x.md')\n")
        with self.assertRaises(AssertionError):
            copied_page_sources("def main():\n    shutil.copy2(ROOT / 'x.md', SITE / 'x.md')\n")

    def test_unchecked_builders_do_not_emit_scripts(self) -> None:
        for name, reason in UNCHECKED_BUILDER_FILES.items():
            path = HERE / name
            self.assertTrue(path.is_file(), f"対象外ビルダー {name} が見つからない（名前が変わったら一覧を直す）")
            # 本文全体を失敗メッセージに出さない（assertNotIn は長いファイルを丸ごと出す）。
            self.assertFalse(
                "<script" in path.read_text(encoding="utf-8").lower(),
                f"{name}（{reason}）が script を出し始めた。検査対象に加えること",
            )


if __name__ == "__main__":
    unittest.main()
