"""#1717・#1720: リスクチェックの入力の変更で Publish と PR の画面生成を動かす。

購入前リスクチェック（`/risk-check/`）は `scripts/risk_check/build_security_risk_index.py`
が `SOURCE_PATHS`・`EVENTS_DIR`・`HYPOTHESES_DIR`・`HYPOTHESIS_LEDGER_PATH`・
`DISCOVERY_REGISTRY_PATH` を読んで作る（入力の閉じた一覧）。`publish-site.yml` の
`push.paths` と `pull_request.paths` の両方で、そのすべての入力が起動対象になることを
固定する。入力パスはコードの定数から列挙し、文字列で二重に書かない
（`SOURCE_PATHS` に入力が増えて paths に無ければ、このテストが落ちる）。

#1726: 入力が「ファイル」か「ディレクトリ」かは、下の明示した一覧
（`FILE_INPUTS`・`DIRECTORY_INPUTS`）だけで決める。ファイルシステムの状態には頼らない。
新しい入力を足すときは、どちらかの一覧に種類を書く（書かなければテストが落ちる）。

担当: 🪐ソラ
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

from scripts.risk_check import build_security_risk_index as risk_index

ROOT = Path(__file__).resolve().parents[1]
PUBLISH = ROOT / ".github" / "workflows" / "publish-site.yml"
RESEARCH_GLOB = "data/research/**"


def _triggers(workflow: dict) -> dict:
    # PyYAML (YAML 1.1) reads the bare key `on` as boolean True.
    return workflow.get("on", workflow.get(True))


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """GitHub Actions paths glob: `**` matches across `/`, `*` does not."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def _declared_inputs() -> dict[str, str]:
    """Every input path the risk index declares, enumerated from its constants."""
    inputs = {f"SOURCE_PATHS[{key}]": path for key, path in risk_index.SOURCE_PATHS.items()}
    for name in ("EVENTS_DIR", "HYPOTHESES_DIR", "HYPOTHESIS_LEDGER_PATH", "DISCOVERY_REGISTRY_PATH"):
        inputs[name] = getattr(risk_index, name)
    return inputs


# #1726: the kind of each declared input, written out explicitly. Keys are the
# names `_declared_inputs()` returns. Every declared input must be in exactly one set.
FILE_INPUTS = frozenset({
    "SOURCE_PATHS[news_theme]",
    "SOURCE_PATHS[earnings_change]",
    "SOURCE_PATHS[developing_signals]",
    "SOURCE_PATHS[relations]",
    "HYPOTHESIS_LEDGER_PATH",
    "DISCOVERY_REGISTRY_PATH",
})
DIRECTORY_INPUTS = frozenset({
    "SOURCE_PATHS[research_notes]",
    "EVENTS_DIR",
    "HYPOTHESES_DIR",
})


def _is_directory_input(name: str) -> bool:
    """Decided by the explicit lists only, never by what exists on disk."""
    if name in DIRECTORY_INPUTS:
        return True
    if name in FILE_INPUTS:
        return False
    raise KeyError(f"input kind not declared in FILE_INPUTS / DIRECTORY_INPUTS: {name}")


def _representative_files(name: str, path: str) -> list[str]:
    """Files whose change must start a build: the file itself, or files under the directory.

    For a directory both a direct child and a nested file are checked, so the paths
    entry has to cover the whole directory, not only the loader's current pattern.
    """
    if _is_directory_input(name):
        return [f"{path}/example.json", f"{path}/example/example.md"]
    return [path]


def _research_inputs() -> dict[str, str]:
    """Representative file paths the risk index reads under data/research/."""
    return {
        "HYPOTHESES_DIR": f"{risk_index.HYPOTHESES_DIR}/example.json",
        "HYPOTHESIS_LEDGER_PATH": risk_index.HYPOTHESIS_LEDGER_PATH,
        "DISCOVERY_REGISTRY_PATH": risk_index.DISCOVERY_REGISTRY_PATH,
        "RELATIONS": risk_index.SOURCE_PATHS[risk_index.RELATIONS],
    }


class PublishSiteResearchTriggerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.triggers = _triggers(yaml.safe_load(PUBLISH.read_text(encoding="utf-8")))

    def test_push_and_pull_request_paths_include_research(self) -> None:
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                self.assertIn(RESEARCH_GLOB, self.triggers[event]["paths"])

    def test_research_inputs_are_covered_by_the_glob(self) -> None:
        matcher = _glob_to_regex(RESEARCH_GLOB)
        for name, path in _research_inputs().items():
            with self.subTest(constant=name, path=path):
                self.assertRegex(path, matcher)

    def test_research_inputs_trigger_both_events(self) -> None:
        # Whatever glob covers them, each input must start a push and a PR build.
        for event in ("push", "pull_request"):
            matchers = [_glob_to_regex(p) for p in self.triggers[event]["paths"]]
            for name, path in _research_inputs().items():
                with self.subTest(event=event, constant=name):
                    self.assertTrue(any(m.match(path) for m in matchers), path)

    def test_every_declared_input_triggers_both_events(self) -> None:
        # #1720: supply data (candidates, signals, event sources) must also start
        # the push Publish and the PR build, not only data/research/**.
        inputs = _declared_inputs()
        self.assertIn("SOURCE_PATHS[news_theme]", inputs)
        self.assertIn("EVENTS_DIR", inputs)
        for event in ("push", "pull_request"):
            matchers = [_glob_to_regex(p) for p in self.triggers[event]["paths"]]
            for name, path in inputs.items():
                for sample in _representative_files(name, path):
                    with self.subTest(event=event, constant=name, path=sample):
                        self.assertTrue(any(m.match(sample) for m in matchers), sample)

    def test_every_declared_input_has_exactly_one_kind(self) -> None:
        # #1726: an input added to the risk index without a declared kind fails here.
        self.assertFalse(FILE_INPUTS & DIRECTORY_INPUTS, "an input is listed as both kinds")
        declared = set(_declared_inputs())
        for name in sorted(declared):
            with self.subTest(constant=name):
                kinds = (name in FILE_INPUTS) + (name in DIRECTORY_INPUTS)
                self.assertEqual(kinds, 1, f"{name} must be in exactly one of FILE_INPUTS / DIRECTORY_INPUTS")
        # A stale entry (no longer declared) would hide a renamed input.
        self.assertEqual(set(), (FILE_INPUTS | DIRECTORY_INPUTS) - declared)

    def test_declared_kind_matches_existing_paths(self) -> None:
        # #1726: where the input exists in the repository, its declared kind must agree.
        # A missing input is classified only by the lists and does not fail this test.
        for name, path in _declared_inputs().items():
            location = ROOT / path
            if not location.exists():
                continue
            with self.subTest(constant=name, path=path):
                if _is_directory_input(name):
                    self.assertTrue(location.is_dir(), f"{path} is declared a directory but is a file")
                else:
                    self.assertTrue(location.is_file(), f"{path} is declared a file but is a directory")

    def test_glob_matcher_semantics(self) -> None:
        matcher = _glob_to_regex(RESEARCH_GLOB)
        self.assertRegex("data/research/hypotheses/a/b.json", matcher)
        self.assertNotRegex("data/researchx/a.json", matcher)
        self.assertNotRegex("data/candidates/news-theme.json", matcher)
        self.assertNotRegex("data/research/x.json", _glob_to_regex("data/*/y/*"))


if __name__ == "__main__":
    unittest.main()
