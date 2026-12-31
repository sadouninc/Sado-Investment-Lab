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


def test_hypotheses_source_unknown_is_not_zero(tmp_path: Path):
    """❤️レイ P2-1: the index empties every hypotheses list when it cannot read them."""
    registry, meta = audit_mod.load_registry(_registry(tmp_path, [_reg_row("1111", "甲"), _reg_row("2222", "乙")]))
    index = _index({"1111": _sec("1111", direct=[("FRESH", "2026-12-20")]), "2222": _sec("2222")})
    index["hypotheses_source"] = {"status": "UNKNOWN", "reason": "仮説のディレクトリがない"}
    audit = audit_mod.build_audit(index, registry, meta)
    row = _row(audit, "1111")
    assert row["hypotheses"] is None
    assert row["hypotheses_with_observations"] is None and row["evidence_states"] is None
    assert "hypotheses" not in row["missing"] and "observations" not in row["missing"]
    assert {"hypotheses", "hypotheses_with_observations", "evidence_states"} <= set(row["unknown"])
    assert row["reason"] == "hypotheses_source_unknown"
    summary = audit["summary"]
    assert summary["hypotheses"] == {"numerator": 0, "denominator": 2, "unknown": 2}
    assert summary["observations"]["unknown"] == 2
    assert summary["observations"]["denominator_with_hypotheses"] == 0
    assert summary["hypotheses_and_direct_fresh"]["unknown"] == 2
    assert summary["direct_fresh"] == {"numerator": 1, "denominator": 2, "unknown": 0}
    assert "UNKNOWN: evidence_states、hypotheses、hypotheses_with_observations" in audit_mod.render_markdown(audit)


def test_registry_format_and_unwritable_rows_follow_the_index(tmp_path: Path):
    """❤️レイ P3-1 / P3-2: same format check and the same exclusion of unwritable rows."""
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema": "other", "schema_version": 1, "discoveries": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        audit_mod.load_registry(bad)
    lone = tmp_path / "lone.json"  # a lone surrogate written as an ASCII escape, as JSON allows
    lone.write_text(json.dumps({"schema": "discovery-registry-v1", "schema_version": 1, "updated_at": "2026-12-27",
                                "discoveries": [_reg_row("1111", "甲"), _reg_row("2222", "乙\ud800")]}),
                    encoding="utf-8")
    registry, meta = audit_mod.load_registry(lone)
    assert sorted(registry) == ["1111"]
    assert meta["excluded"]["invalid"] == 1
    index = _index({"1111": _sec("1111")})
    index["discovery_registry"] = {"status": "OK", "loaded": 1, "excluded": {"invalid": 1, "missing_origin_ref": 0}}
    audit = audit_mod.build_audit(index, registry, meta)
    assert audit["index_discovery_registry"] == {
        "status": "OK", "loaded": 1, "excluded": {"invalid": 1, "missing_origin_ref": 0}}
    assert "索引側の発掘台帳の読み込み: 状態 OK、読めた行 1" in audit_mod.render_markdown(audit)


def _registry_under_root(tmp_path: Path, rows: list[dict]) -> tuple[Path, Path]:
    """A registry at the index's own path, lone surrogates written as ASCII escapes (as JSON allows)."""
    from scripts.risk_check import build_security_risk_index as index_mod

    root = tmp_path / "root"
    path = root / index_mod.DISCOVERY_REGISTRY_PATH
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"schema": "discovery-registry-v1", "schema_version": 1, "updated_at": "2026-12-27",
                                "discoveries": rows}), encoding="utf-8")
    return root, path


@pytest.mark.parametrize(
    ("key", "kept"),
    [("discovered_by", True), ("name", False), ("note", False), ("origin_ref", False)],
)
def test_unwritable_row_is_judged_on_the_emitted_keys_like_the_index(tmp_path: Path, key: str, kept: bool):
    """#1846 (❤️レイ P3-3): a lone surrogate only in a key the index does not emit stays in the denominator."""
    bad = _reg_row("2222", "乙")
    bad[key] = (bad.get(key) or "x") + "\ud800"
    root, path = _registry_under_root(tmp_path, [_reg_row("1111", "甲"), bad])
    from scripts.risk_check import build_security_risk_index as index_mod

    registry, meta = audit_mod.load_registry(path)
    index_meta = index_mod._load_discoveries(root)[1]
    assert meta["usable_rows"] == index_meta["loaded"]
    assert meta["excluded"] == dict(sorted(index_meta["excluded"].items()))
    if kept:
        assert sorted(registry) == ["1111", "2222"]
        assert meta["excluded"]["invalid"] == 0
    else:
        assert sorted(registry) == ["1111"]
        assert meta["excluded"]["invalid"] == 1


# ---------------------------------------------------------------- #1950 (#1247 D7 / D8)

def _route_case(tmp_path: Path, feed_status: str | None):
    """Five registry codes: one per security_confirmed shape, one per route, one not in the index."""
    registry, meta = audit_mod.load_registry(_registry(tmp_path, [
        _reg_row(code, name) for code, name in
        (("1111", "甲"), ("2222", "乙"), ("3333", "丙"), ("4444", "丁"), ("5555", "戊"))
    ]))
    feed_ok = feed_status == "OK"

    def sec(code, *, direct=(), indirect=0, feed=0, confirmed=None):
        out = _sec(code, direct=direct)
        out["indirect"] = [{"freshness": "FRESH"}] * indirect
        out["research_feed"] = [{"item_id": f"f{n}"} for n in range(feed)] if feed_ok else None
        out["coverage"] = {
            "earnings_change": {"status": "OK"},
            "events:earnings": {"status": "OK"},
            "news_theme": {"status": "OK"},
        }
        for key, value in (confirmed or {}).items():
            out["coverage"][key]["security_confirmed"] = value
        return out

    index = _index({
        # both true; a direct item
        "1111": sec("1111", direct=[("FRESH", "2026-12-20")],
                    confirmed={"earnings_change": True, "events:earnings": True}),
        # one false, one key missing -> known false for "both"; only a research flash
        "2222": sec("2222", feed=2, confirmed={"earnings_change": False}),
        # no key at all -> unknown; only an indirect item
        "3333": sec("3333", indirect=1),
        # one true, one key missing -> unknown for "both"; nothing on any route
        "4444": sec("4444", confirmed={"events:earnings": True}),
    })
    if feed_status is not None:
        index["research_feed_source"] = {"status": feed_status, "reason": None if feed_ok else "x"}
    return audit_mod.build_audit(index, registry, meta)


def test_routes_and_confirmed_rows_when_the_feed_was_read(tmp_path: Path):
    audit = _route_case(tmp_path, "OK")
    assert audit["research_feed_source"] == {"status": "OK"}
    one, two, three, four, five = (_row(audit, code) for code in ("1111", "2222", "3333", "4444", "5555"))
    assert (one["direct"], one["indirect"], one["research_feed"], one["routes_empty"]) == (1, 0, 0, False)
    assert (two["indirect"], two["research_feed"], two["routes_empty"]) == (0, 2, False)
    assert (three["indirect"], three["research_feed"], three["routes_empty"]) == (1, 0, False)
    assert (four["indirect"], four["research_feed"], four["routes_empty"]) == (0, 0, True)
    assert "research_feed" not in four["unknown"]
    # security_confirmed: true / false / no key are kept apart (no key is never false).
    assert one["security_confirmed"] == {"earnings_change": True, "events:earnings": True}
    assert two["security_confirmed"] == {"earnings_change": False}
    assert three["security_confirmed"] == {}
    assert "news_theme" not in four["security_confirmed"]
    # not_in_index: the new items are null too, and the earlier unknown list is unchanged.
    assert five["reason"] == "not_in_index"
    for key in audit_mod.ROUTE_FIELDS:
        assert five[key] is None, key
    assert five["unknown"] == sorted(audit_mod.INDEX_FIELDS)

    summary = audit["summary"]
    assert summary["any_route"] == {"numerator": 3, "denominator": 5, "unknown": 1}
    assert summary["security_confirmed:earnings_change"] == {"numerator": 1, "denominator": 5, "unknown": 3}
    assert summary["security_confirmed:events:earnings"] == {"numerator": 2, "denominator": 5, "unknown": 3}
    assert "security_confirmed:news_theme" not in summary
    # both: 1111 true, 2222 false (one false decides), 3333 / 4444 / 5555 unknown.
    assert summary["earnings_change_and_schedule_confirmed"] == {"numerator": 1, "denominator": 5, "unknown": 3}
    for item in summary.values():
        assert set(item) <= {"numerator", "denominator", "unknown", "denominator_with_hypotheses"}


@pytest.mark.parametrize("feed_status", ["UNAVAILABLE", "NOT_PROVIDED", None])
def test_feed_not_read_is_null_never_zero(tmp_path: Path, feed_status):
    audit = _route_case(tmp_path, feed_status)
    assert audit["research_feed_source"] == {"status": feed_status}
    for code in ("1111", "2222", "3333", "4444"):
        row = _row(audit, code)
        assert row["research_feed"] is None and row["routes_empty"] is None
        assert "research_feed" in row["unknown"]
        assert "research_feed" not in row["missing"]
    assert _row(audit, "3333")["indirect"] == 1  # indirect does not depend on the read model
    assert audit["summary"]["any_route"] == {"numerator": 0, "denominator": 5, "unknown": 5}
    # security_confirmed does not depend on the read model either.
    assert audit["summary"]["security_confirmed:events:earnings"]["numerator"] == 2


def test_feed_ok_but_security_without_a_list_is_unknown(tmp_path: Path):
    registry, meta = audit_mod.load_registry(_registry(tmp_path, [_reg_row("1111", "甲")]))
    index = _index({"1111": _sec("1111")})  # no research_feed key on the security
    index["research_feed_source"] = {"status": "OK"}
    row = _row(audit_mod.build_audit(index, registry, meta), "1111")
    assert row["research_feed"] is None and row["routes_empty"] is None


def test_markdown_shows_routes_and_confirmed(tmp_path: Path):
    text = audit_mod.render_markdown(_route_case(tmp_path, "OK"))
    assert "| 3経路（直接・間接・研究速報）のどれかあり | 3/5 | 1 |" in text
    assert "| 銘柄の確認済み（events:earnings） | 2/5 | 3 |" in text
    assert "| 業績変更 と 決算予定 の両方で銘柄の確認済み | 1/5 | 3 |" in text
    assert "| research_feed（研究速報の read model） | OK | — |" in text
    assert "| 間接 | 研究速報 | 3経路とも空 | 銘柄の確認済み | 不足 |" in text
    assert "earnings_change=済、events:earnings=済" in text
    assert "| 0 | 0 | 空 | events:earnings=済 |" in text
    assert "| 1 | 0 | あり | 不明（キーなし） |" in text
    header = next(line for line in text.splitlines() if line.startswith("| code |"))
    for line in text.splitlines():
        if line.startswith("| ") and line[2:6].isdigit():
            assert line.count(" | ") == header.count(" | "), line
