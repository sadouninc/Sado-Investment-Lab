"""#1717: 研究データ（data/research/**）の変更で Publish と PR の画面生成を動かす。

購入前リスクチェック（`/risk-check/`）は `scripts/risk_check/build_security_risk_index.py`
が `data/research/` 配下（仮説・証拠台帳・発掘台帳・銘柄の関係）を読んで作る。
`publish-site.yml` の `push.paths` と `pull_request.paths` の両方に `data/research/**`
があり、build が読むその入力パスがすべてこの glob に含まれることを固定する。
入力パスはコードの定数から読み、文字列で二重に書かない。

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

    def test_glob_matcher_semantics(self) -> None:
        matcher = _glob_to_regex(RESEARCH_GLOB)
        self.assertRegex("data/research/hypotheses/a/b.json", matcher)
        self.assertNotRegex("data/researchx/a.json", matcher)
        self.assertNotRegex("data/candidates/news-theme.json", matcher)
        self.assertNotRegex("data/research/x.json", _glob_to_regex("data/*/y/*"))


if __name__ == "__main__":
    unittest.main()
