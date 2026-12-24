"""#1717・#1720: リスクチェックの入力の変更で Publish と PR の画面生成を動かす。

購入前リスクチェック（`/risk-check/`）は `scripts/risk_check/build_security_risk_index.py`
が `SOURCE_PATHS`・`EVENTS_DIR`・`HYPOTHESES_DIR`・`HYPOTHESIS_LEDGER_PATH`・
`DISCOVERY_REGISTRY_PATH` を読んで作る（入力の閉じた一覧）。`publish-site.yml` の
`push.paths` と `pull_request.paths` の両方で、そのすべての入力が起動対象になることを
固定する。入力パスはコードの定数から列挙し、文字列で二重に書かない
（`SOURCE_PATHS` に入力が増えて paths に無ければ、このテストが落ちる）。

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


def _is_directory_input(name: str, path: str) -> bool:
    return name.endswith("_DIR") or (ROOT / path).is_dir()


def _representative_files(name: str, path: str) -> list[str]:
    """Files whose change must start a build: the file itself, or files under the directory.

    For a directory both a direct child and a nested file are checked, so the paths
    entry has to cover the whole directory, not only the loader's current pattern.
    """
    if _is_directory_input(name, path):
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

    def test_glob_matcher_semantics(self) -> None:
        matcher = _glob_to_regex(RESEARCH_GLOB)
        self.assertRegex("data/research/hypotheses/a/b.json", matcher)
        self.assertNotRegex("data/researchx/a.json", matcher)
        self.assertNotRegex("data/candidates/news-theme.json", matcher)
        self.assertNotRegex("data/research/x.json", _glob_to_regex("data/*/y/*"))


if __name__ == "__main__":
    unittest.main()
