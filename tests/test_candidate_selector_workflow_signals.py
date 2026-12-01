"""#1125 slice A: the morning workflow must build candidates with the signal-aware CLI.

担当: 🪐ソラ（SORA_SCHEDULED）

The workflow file is read as text (no YAML dependency) and the
"Generate Candidate Selector snapshot" step is checked to call
``scripts.candidate_selector_signal_sources`` with the same output paths as
before. The CLI itself is also run on synthetic inputs to confirm that missing
or empty signal files keep scores null (never 0) and do not stop generation.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ai-morning-analyst.yml"
STEP_NAME = "Generate Candidate Selector snapshot"
SIGNAL_CLI = "scripts.candidate_selector_signal_sources"
LEGACY_CLI = "scripts.candidate_selector_sources"


def _step_block(text: str, name: str) -> str:
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if re.match(rf"^\s*- name:\s*{re.escape(name)}\s*$", line)]
    assert len(starts) == 1, f"expected exactly one step named {name!r}"
    start = starts[0]
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = len(lines)
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if not line.strip():
            continue
        current = len(line) - len(line.lstrip())
        if current < indent or (current == indent and line.lstrip().startswith("- ")):
            end = j
            break
    return "\n".join(lines[start:end])


def _command(block: str) -> list[str]:
    run = block.split("run: |", 1)
    assert len(run) == 2, "step must use a literal run block"
    joined = run[1].replace("\\\n", " ")
    commands = [line.strip() for line in joined.splitlines() if line.strip()]
    assert len(commands) == 1, "candidate step must stay a single command"
    return commands[0].split()


def test_candidate_step_calls_signal_cli_with_unchanged_arguments():
    block = _step_block(WORKFLOW.read_text(encoding="utf-8"), STEP_NAME)
    assert "if: steps.recovery.outputs.should_generate == 'true'" in block
    argv = _command(block)
    assert argv[:3] == ["python3", "-m", SIGNAL_CLI]
    assert argv[3:] == [
        "--as-of",
        '"$AS_OF_JST"',
        "--output",
        "data/generated/public/candidate-selector.json",
        "--shortlist",
        "data/generated/public/candidate-selector-shortlist.md",
    ]


def test_workflow_no_longer_calls_legacy_candidate_cli():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(rf"-m\s+{re.escape(LEGACY_CLI)}(\s|$)", text) is None
    assert text.count(f"-m {SIGNAL_CLI}") == 1


def _run_cli(tmp_path: Path, **signal_files: Path) -> dict:
    out = tmp_path / "candidate-selector.json"
    shortlist = tmp_path / "shortlist.md"
    owner = tmp_path / "owner-picks.json"
    owner.write_text(
        json.dumps({"schema_version": 1, "owner_picks": [
            {"security_code": "9999", "company_name": "合成企業", "reason": "synthetic", "note": "synthetic"}
        ]}),
        encoding="utf-8",
    )
    research = tmp_path / "research"
    research.mkdir()
    args = [
        sys.executable, "-m", SIGNAL_CLI,
        "--as-of", "2026-12-01",
        "--current-status", str(tmp_path / "missing-status.md"),
        "--research-root", str(research),
        "--owner-picks", str(owner),
        "--output", str(out),
        "--shortlist", str(shortlist),
    ]
    for flag, path in signal_files.items():
        args += [f"--{flag.replace('_', '-')}", str(path)]
    completed = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr
    assert shortlist.is_file()
    return json.loads(out.read_text(encoding="utf-8"))


def _signal_values(result: dict) -> list:
    values = []
    for candidate in result["candidates"]:
        values.extend((candidate.get("signals") or {}).values())
    return values


def test_missing_signal_files_do_not_stop_generation_and_stay_null(tmp_path):
    result = _run_cli(
        tmp_path,
        news_theme=tmp_path / "absent-news.json",
        earnings_change=tmp_path / "absent-earnings.json",
        quant_valuation=tmp_path / "absent-quant.json",
    )
    assert "source_status" in result
    assert result["candidates"], "owner pick must still produce a candidate"
    values = _signal_values(result)
    assert None in values
    assert not any(v == 0 for v in values if v is not None)


def test_empty_signal_files_stay_null_not_zero(tmp_path):
    empty = {"schema_version": 1, "candidates": []}
    paths = {}
    for name in ("news_theme", "earnings_change", "quant_valuation"):
        p = tmp_path / f"{name}.json"
        p.write_text(json.dumps(empty), encoding="utf-8")
        paths[name] = p
    result = _run_cli(tmp_path, **paths)
    assert result["candidates"]
    values = _signal_values(result)
    assert None in values
    assert not any(v == 0 for v in values if v is not None)
