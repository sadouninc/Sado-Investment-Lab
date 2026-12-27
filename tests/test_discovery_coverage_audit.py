"""#1844: discovery registry research coverage on one denominator (synthetic data)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import discovery_coverage_audit as audit_mod


def _reg_row(code: str, name: str, *, origin: str | None = "https://example.com/x", state: str = "RESEARCH_ONLY",
             discovered_at: str = "2026-12-01") -> dict:
    row = {
        "code": code, "name": name, "discovered_at": discovered_at, "discovered_by": "🌙ルナ",
        "research_state": state, "note": None,
    }
    if origin is not None:
        row["origin_ref"] = origin
    return row


def _registry(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({
        "schema": "discovery-registry-v1", "schema_version": 1, "updated_at": "2026-12-27", "discoveries": rows,
    }, ensure_ascii=False), encoding="utf-8")
    return path


def _hyp(hid: str, state: str, observations: int) -> dict:
    return {"hypothesis_id": hid, "evidence": {
        "evidence_state": state, "observations": [{"stance": "supporting"}] * observations,
    }}


def _sec(code: str, *, hypotheses=(), direct=(), upcoming=0, relations="NOT_CURATED") -> dict:
    return {
        "security_code": code,
        "hypotheses": list(hypotheses),
        "direct": [{"freshness": fresh, "occurred_at": day} for fresh, day in direct],
        "upcoming": [{"event_date": "2027-01-10"}] * upcoming,
        "research_scope": {"relations": {"status": relations}},
    }


def _index(securities: dict) -> dict:
    return {
        "as_of": "2026-12-28",
        "source_coverage": {
            "news_theme": {"status": "OK", "last_updated": "2026-12-27", "path": "x"},
            "research_notes": {"status": "STALE", "last_updated": "2026-08-13", "path": "y"},
        },
        "hypotheses_source": {"status": "OK"},
        "securities": securities,
    }


@pytest.fixture()
def case(tmp_path: Path):
    rows = [
        _reg_row("1111", "甲", state="HYPOTHESIS"),
        _reg_row("2222", "乙"),
        _reg_row("2222", "乙（新）", discovered_at="2026-12-20", state="WATCH"),  # duplicate code
        _reg_row("3333", "丙"),  # not in index
        _reg_row("4444", "丁", origin=None),  # excluded: no origin_ref
        _reg_row("5555", "戊", origin="not-a-url"),  # excluded: not http(s)
        {"code": "6666", "origin_ref": "https://example.com/y"},  # excluded: invalid
    ]
    registry, meta = audit_mod.load_registry(_registry(tmp_path, rows))
    index = _index({
        "1111": _sec("1111", hypotheses=[_hyp("h1", "SUPPORTED", 2), _hyp("h2", "UNDETERMINED", 0)],
                     direct=[("FRESH", "2026-12-20"), ("STALE", "2026-08-01"), ("UNKNOWN", None)],
                     upcoming=1, relations="CURATED"),
        "2222": _sec("2222", direct=[("STALE", "2026-07-01T10:00:00+00:00")]),
        "4444": _sec("4444", direct=[("FRESH", "2026-12-27")]),  # excluded from the denominator
        "9999": _sec("9999", hypotheses=[_hyp("h9", "SUPPORTED", 1)]),  # not in the registry
    })
    return audit_mod.build_audit(index, registry, meta)


def _row(audit: dict, code: str) -> dict:
    return next(row for row in audit["securities"] if row["code"] == code)


def test_denominator_and_exclusions(case):
    den = case["denominator"]
    assert den["registry_rows"] == 7
    assert den["excluded_rows"] == {"invalid": 1, "missing_origin_ref": 2}
    assert den["unique_codes"] == 3
    assert den["usable_rows"] == 4
    assert den["not_in_index"] == 1
    assert [row["code"] for row in case["securities"]] == ["1111", "2222", "3333"]


def test_not_in_index_is_null_with_reason_never_zero(case):
    row = _row(case, "3333")
    assert row["reason"] == "not_in_index"
    for key in audit_mod.INDEX_FIELDS:
        assert row[key] is None, key
    assert row["missing"] is None
    summary = case["summary"]
    assert summary["hypotheses"] == {"numerator": 1, "denominator": 3, "unknown": 1}


def test_fresh_and_stale_and_observations(case):
    row = _row(case, "1111")
    assert row["hypotheses"] == 2
    assert row["hypotheses_with_observations"] == 1
    assert row["evidence_states"] == ["SUPPORTED", "UNDETERMINED"]
    assert row["direct"] == 3
    assert row["direct_fresh"] == 1
    assert row["latest_direct_date"] == "2026-12-20"
    assert row["upcoming"] == 1
    assert row["relations_status"] == "CURATED"
    assert row["missing"] == []
    stale = _row(case, "2222")
    assert (stale["direct"], stale["direct_fresh"]) == (1, 0)
    assert stale["latest_direct_date"] == "2026-07-01"
    assert stale["missing"] == ["hypotheses", "direct_fresh", "upcoming", "relations"]
    # The newest registry row decides name and research_state.
    assert (stale["name"], stale["research_state"]) == ("乙（新）", "WATCH")


def test_summary_is_ratios_without_a_combined_score(case):
    summary = case["summary"]
    assert list(summary) == [key for key, _ in audit_mod.SUMMARY_ITEMS]
    for item in summary.values():
        assert set(item) <= {"numerator", "denominator", "unknown", "denominator_with_hypotheses"}
        assert item["denominator"] == 3
    assert summary["observations"] == {"numerator": 1, "denominator": 3, "unknown": 1, "denominator_with_hypotheses": 1}
    assert summary["direct"]["numerator"] == 2
    assert summary["direct_fresh"]["numerator"] == 1
    assert summary["hypotheses_and_direct_fresh"]["numerator"] == 1
    assert summary["relations"]["numerator"] == 1
    for forbidden in ("score", "total_score", "rank"):
        assert forbidden not in json.dumps(case)
    assert case["source_coverage"]["research_notes"] == {"status": "STALE", "last_updated": "2026-08-13"}


def test_unknown_hypothesis_evidence_and_relations_are_not_zero(tmp_path: Path):
    registry, meta = audit_mod.load_registry(_registry(tmp_path, [_reg_row("1111", "甲")]))
    sec = _sec("1111", hypotheses=[{"hypothesis_id": "h1", "evidence": None}], relations="UNKNOWN")
    audit = audit_mod.build_audit(_index({"1111": sec}), registry, meta)
    row = _row(audit, "1111")
    assert row["hypotheses_with_observations"] is None
    assert row["evidence_states"] is None
    assert row["relations_status"] == "UNKNOWN"
    assert "relations" not in row["missing"] and "observations" not in row["missing"]
    assert audit["summary"]["observations"]["unknown"] == 1
    assert audit["summary"]["relations"] == {"numerator": 0, "denominator": 1, "unknown": 1}


def test_output_is_deterministic(tmp_path: Path, case):
    rows = [_reg_row("2222", "乙"), _reg_row("1111", "甲")]
    reg = _registry(tmp_path, rows)
    index_path = tmp_path / "index.json"
    index_path.write_text(json.dumps(_index({"1111": _sec("1111"), "2222": _sec("2222")}), ensure_ascii=False),
                          encoding="utf-8")
    outs = []
    for n in range(2):
        out, md = tmp_path / f"a{n}.json", tmp_path / f"a{n}.md"
        assert audit_mod.main(["--index", str(index_path), "--registry", str(reg),
                               "--output", str(out), "--markdown", str(md)]) == 0
        outs.append((out.read_bytes(), md.read_bytes()))
    assert outs[0] == outs[1]
    # Reversed registry order gives the same output.
    reg.write_text(json.dumps({"schema": "discovery-registry-v1", "schema_version": 1, "updated_at": "2026-12-27",
                               "discoveries": list(reversed(rows))}, ensure_ascii=False), encoding="utf-8")
    out, md = tmp_path / "b.json", tmp_path / "b.md"
    audit_mod.main(["--index", str(index_path), "--registry", str(reg), "--output", str(out), "--markdown", str(md)])
    assert (out.read_bytes(), md.read_bytes()) == outs[0]


def test_markdown_states_scope_and_unknown(case):
    text = audit_mod.render_markdown(case)
    assert "研究記述の6項目充足（従来 20/45）は本スクリプトの対象外で未計測" in text
    assert "投資判断・売買推奨ではない" in text
    assert "| 3333 | 丙 |" in text and "UNKNOWN（not_in_index）" in text
    # Unknown rows first, then the most missing.
    order = [line.split("|")[1].strip() for line in text.splitlines() if line.startswith("| ") and line[2:6].isdigit()]
    assert order == ["3333", "2222", "1111"]
