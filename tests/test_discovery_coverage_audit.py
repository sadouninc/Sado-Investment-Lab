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
    # #1956: the hyp_* items follow every earlier item.
    assert list(summary) == [key for key, _ in audit_mod.SUMMARY_ITEMS] + list(HYP_SUMMARY_KEYS)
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
    assert "研究記述の6項目充足（従来 20/45）は、index の仮説の6項目（本スクリプトの「仮説の…あり」）とは別の指標" in text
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


# ---------------------------------------------------------------- #1954 (#1247 D8)

REPO = "https://github.com/sadouninc/Sado-Investment-Lab/issues"
# Captured from main 46dd4a8 (before #1954) for ``_route_case(tmp_path, "OK")``.
MAIN_ROUTE_JSON_SHA256 = "03a5212163b6a778dd724a45a5091a154ef9559e5eaaae81f6fd5e88071cb751"
MAIN_ROUTE_MD_SHA256 = "67c0699035a84cf6fc5727201377f61708d9c84a636566041a31a5d6df2884c9"
NEW_TOP_KEYS = ("routes_empty_by_origin", "routes_empty_unknown", "routes_empty_origin_unparsed")
NEW_NOTE = audit_mod.NOTES[-1]
# #1956 rewrote only the first note; this is its text on main a9546f5 and earlier.
OLD_FIRST_NOTE = "研究記述の6項目充足（従来 20/45）は本スクリプトの対象外で未計測。"


def _origin_case(tmp_path: Path, feed_status: str = "OK") -> dict:
    rows = [
        # two discovery rows, both origins kept; the comment fragment gives the same Issue
        _reg_row("1111", "甲", origin=f"{REPO}/350#issuecomment-1"),
        _reg_row("1111", "甲", origin=f"{REPO}/467", discovered_at="2026-12-20"),
        _reg_row("1111", "甲", origin=f"{REPO}/350#issuecomment-2", discovered_at="2026-12-21"),
        _reg_row("2222", "乙", origin=f"{REPO}/350"),
        # not readable as an Issue of this repository: counted, never given a number
        _reg_row("3333", "丙", origin="https://example.com/research/12"),
        _reg_row("3333", "丙", origin="https://github.com/other/repo/issues/9", discovered_at="2026-12-02"),
        _reg_row("4444", "丁", origin=f"{REPO}/467"),  # has a route -> not empty
        _reg_row("5555", "戊", origin=f"{REPO}/350"),  # not in the index -> routes_empty null
    ]
    registry, meta = audit_mod.load_registry(_registry(tmp_path, rows))
    ok = feed_status == "OK"

    def sec(code, feed=0):
        out = _sec(code)
        out["research_feed"] = [{"item_id": f"f{n}"} for n in range(feed)] if ok else None
        return out

    index = _index({"1111": sec("1111"), "2222": sec("2222"), "3333": sec("3333"), "4444": sec("4444", feed=1)})
    index["research_feed_source"] = {"status": feed_status}
    return audit_mod.build_audit(index, registry, meta)


def test_every_origin_ref_of_a_code_is_kept(tmp_path: Path):
    audit = _origin_case(tmp_path)
    one = _row(audit, "1111")
    assert one["origin_refs"] == sorted([f"{REPO}/350#issuecomment-1", f"{REPO}/350#issuecomment-2", f"{REPO}/467"])
    # the newest row still decides name / research_state; the old keys come first
    keys = list(one)
    assert keys[-4:-1] == list(audit_mod.ORIGIN_FIELDS)
    assert keys[-1] == "hypothesis_items"  # #1956 comes after every earlier key
    assert keys.index("reason") < keys.index("origin_refs")


def test_comment_fragment_reads_as_the_same_issue(tmp_path: Path):
    one = _row(_origin_case(tmp_path), "1111")
    assert one["origin_issues"] == [350, 467]
    assert one["origin_unparsed"] == 0
    assert audit_mod.origin_issue(f"{REPO}/350#issuecomment-123") == 350
    assert audit_mod.origin_issue("https://github.com/sadouninc/sado-investment-lab/issues/350") == 350


def test_unparsed_ref_is_counted_and_no_number_is_made(tmp_path: Path):
    audit = _origin_case(tmp_path)
    three = _row(audit, "3333")
    assert three["origin_issues"] == []
    assert three["origin_unparsed"] == 2
    for ref in ("https://example.com/research/12", "https://github.com/other/repo/issues/9",
                f"{REPO}/0", f"{REPO}/abc", f"{REPO}/350x", None):
        assert audit_mod.origin_issue(ref) is None, ref
    # an empty security with no readable origin is shown apart, not dropped silently
    assert audit["routes_empty_origin_unparsed"] == {"count": 1, "codes": ["3333"]}
    assert all("3333" not in item["codes"] for item in audit["routes_empty_by_origin"].values())
    assert _row(audit, "2222")["origin_unparsed"] == 0  # 0 is written too


def test_routes_empty_by_origin_and_unknown(tmp_path: Path):
    audit = _origin_case(tmp_path)
    assert audit["routes_empty_by_origin"] == {
        "350": {"count": 2, "codes": ["1111", "2222"]},
        "467": {"count": 1, "codes": ["1111"]},
    }
    # 5555 is not in the index: its routes_empty is null, counted only as unknown
    assert _row(audit, "5555")["routes_empty"] is None
    assert _row(audit, "5555")["origin_issues"] == [350]
    assert audit["routes_empty_unknown"] == 1
    assert NEW_NOTE in audit["notes"]
    text = audit_mod.render_markdown(audit)
    assert "| #350 | 2 | 1111、2222 |" in text and "| #467 | 1 | 1111 |" in text
    assert "3経路とも空かどうか UNKNOWN の銘柄: 1" in text
    assert text.index("### 3経路とも空の銘柄（発掘元ごと）") < text.index("### 銘柄ごと")
    # feed not read: nothing is grouped, every security is unknown (never 0 per origin)
    (tmp_path / "unread").mkdir()
    unread = _origin_case(tmp_path / "unread", "UNAVAILABLE")
    assert unread["routes_empty_by_origin"] == {}
    assert unread["routes_empty_unknown"] == 5
    assert "| — | 0 | — |" in audit_mod.render_markdown(unread)


def _strip_1956(audit: dict) -> tuple[dict, str]:
    """The #1956 additions removed: hyp_* summary items / rows, hypothesis_items, the first note.

    The later #1958 additions are removed first (``_strip_1958``, a deep copy).
    """
    old, text = _strip_1958(audit)
    for key in HYP_SUMMARY_KEYS:
        label = audit_mod._label(key)
        item = old["summary"].pop(key)
        line = f"| {label} | {item['numerator']}/{item['denominator']} | {item['unknown']} |\n"
        assert text.count(line) == 1, line
        text = text.replace(line, "")
    for row in old["securities"]:
        row.pop("hypothesis_items")
    new_first = audit_mod.NOTES[0]
    assert old["notes"][0] == new_first
    old["notes"][0] = OLD_FIRST_NOTE
    text = text.replace(f"- {new_first}\n", f"- {OLD_FIRST_NOTE}\n")
    return old, text


def _strip_new(audit: dict) -> tuple[dict, str]:
    import copy

    old, text = _strip_1956(audit)
    old = copy.deepcopy(old)
    for key in NEW_TOP_KEYS:
        old.pop(key)
    old["notes"].remove(NEW_NOTE)
    for row in old["securities"]:
        for key in audit_mod.ORIGIN_FIELDS:
            row.pop(key)
    start = text.index("\n### 3経路とも空の銘柄（発掘元ごと）")
    end = text.index("\n### 銘柄ごと")
    text = text[:start] + text[end:]
    text = text.replace(f"- {NEW_NOTE}\n", "")
    return old, text


def test_earlier_output_is_unchanged_without_the_new_keys(tmp_path: Path):
    import hashlib

    old, text = _strip_new(_route_case(tmp_path, "OK"))
    digest = hashlib.sha256(json.dumps(old, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert digest == MAIN_ROUTE_JSON_SHA256
    assert hashlib.sha256(text.encode()).hexdigest() == MAIN_ROUTE_MD_SHA256


# ---------------------------------------------------------------- #1956 (#1247 D8)

ITEM_KEYS = ("statement", "leading_indicators", "must_happen", "invalidation_conditions", "source_refs",
             "observations", "all_six")
HYP_SUMMARY_KEYS = tuple(f"hyp_{key}" for key in ITEM_KEYS)


def _full_hyp(hid: str, **override) -> dict:
    hyp = {
        "hypothesis_id": hid,
        "statement": "受注が伸びる",
        "leading_indicators": ["受注残"],
        "must_happen": ["受注の増加"],
        "invalidation_conditions": ["受注の減少"],
        "source_refs": ["https://example.com/src"],
        "evidence": {"evidence_state": "SUPPORTED", "observations": [{"stance": "supporting"}]},
    }
    hyp.update(override)
    return hyp


def _items_case(tmp_path: Path, hypotheses_status: str = "OK") -> dict:
    registry, meta = audit_mod.load_registry(_registry(tmp_path, [
        _reg_row(code, name) for code, name in
        (("1111", "甲"), ("2222", "乙"), ("3333", "丙"), ("4444", "丁"), ("5555", "戊"), ("6666", "己"))
    ]))
    index = _index({
        # all six on one hypothesis
        "1111": _sec("1111", hypotheses=[_full_hyp("h1")]),
        # only the leading indicators are an empty list
        "2222": _sec("2222", hypotheses=[_full_hyp("h2", leading_indicators=[])]),
        # two hypotheses share the items between them: never all six
        "3333": _sec("3333", hypotheses=[_full_hyp("h3a", source_refs=[]), _full_hyp("h3b", leading_indicators=[])]),
        # one hypothesis whose ledger could not be read: observations / all_six unknown
        "4444": _sec("4444", hypotheses=[_full_hyp("h4a"), _full_hyp("h4b", evidence=None)]),
        # no hypothesis at all: 0, not unknown
        "5555": _sec("5555"),
        # 6666 is not in the index
    })
    index["hypotheses_source"] = {"status": hypotheses_status}
    return audit_mod.build_audit(index, registry, meta)


def _item_row(audit: dict, code: str) -> dict | None:
    return _row(audit, code)["hypothesis_items"]


def test_all_six_on_one_hypothesis(tmp_path: Path):
    """① all six items on one hypothesis -> all_six 1."""
    assert _item_row(_items_case(tmp_path), "1111") == dict.fromkeys(ITEM_KEYS, 1)


def test_empty_leading_indicators_is_zero_and_not_all_six(tmp_path: Path):
    """② only the leading indicators are an empty list."""
    items = _item_row(_items_case(tmp_path), "2222")
    assert items["leading_indicators"] == 0 and items["all_six"] == 0
    assert all(items[key] == 1 for key in ("statement", "must_happen", "invalidation_conditions", "source_refs",
                                          "observations"))


def test_unreadable_evidence_is_unknown_never_zero(tmp_path: Path):
    """③ evidence null on one hypothesis: observations / all_six null, the other five counted."""
    audit = _items_case(tmp_path)
    items = _item_row(audit, "4444")
    assert items["observations"] is None and items["all_six"] is None
    assert all(items[key] == 2 for key in ("statement", "leading_indicators", "must_happen",
                                          "invalidation_conditions", "source_refs"))
    summary = audit["summary"]
    # 1111 / 2222 / 3333 have observations; 4444 unknown; 5555 none; 6666 not in the index (unknown).
    assert summary["hyp_observations"] == {"numerator": 3, "denominator": 6, "unknown": 2}
    assert summary["hyp_all_six"] == {"numerator": 1, "denominator": 6, "unknown": 2}
    assert summary["hyp_statement"] == {"numerator": 4, "denominator": 6, "unknown": 1}
    # 2222 has none; 3333 has one (h3a); 4444 has two
    assert summary["hyp_leading_indicators"] == {"numerator": 3, "denominator": 6, "unknown": 1}
    assert summary["hyp_source_refs"] == {"numerator": 4, "denominator": 6, "unknown": 1}


def test_unreadable_hypotheses_and_not_in_index_are_null(tmp_path: Path):
    """④ the hypotheses could not be read; a security not in the index is null too."""
    audit = _items_case(tmp_path, "UNKNOWN")
    for code in ("1111", "2222", "3333", "4444", "5555", "6666"):
        assert _item_row(audit, code) is None, code
    for key in HYP_SUMMARY_KEYS:
        assert audit["summary"][key] == {"numerator": 0, "denominator": 6, "unknown": 6}, key
    (tmp_path / "ok").mkdir()
    ok = _items_case(tmp_path / "ok")
    assert _row(ok, "6666")["reason"] == "not_in_index" and _item_row(ok, "6666") is None


def test_items_split_over_two_hypotheses_are_not_all_six(tmp_path: Path):
    """⑤ h3a lacks sources and h3b lacks leading indicators: together all six, but none alone."""
    items = _item_row(_items_case(tmp_path), "3333")
    assert items == {"statement": 2, "leading_indicators": 1, "must_happen": 2, "invalidation_conditions": 2,
                     "source_refs": 1, "observations": 2, "all_six": 0}


def test_no_hypothesis_is_zero_and_boundaries(tmp_path: Path):
    """No hypothesis is 0 (known), not unknown; a blank statement and a non-list item do not count."""
    assert _item_row(_items_case(tmp_path), "5555") == dict.fromkeys(ITEM_KEYS, 0)
    assert audit_mod.hypothesis_items([_full_hyp("a", statement="  ")])["statement"] == 0
    assert audit_mod.hypothesis_items([_full_hyp("a", must_happen="受注")])["must_happen"] == 0
    # a readable ledger without observations is 0, not unknown
    assert audit_mod.hypothesis_items([_full_hyp("a", evidence={"evidence_state": "UNDETERMINED"})])[
        "observations"] == 0
    assert audit_mod.hypothesis_items([_full_hyp("a", evidence={"observations": []})])["all_six"] == 0


def test_markdown_lists_the_hyp_rows_after_the_earlier_rows(tmp_path: Path):
    text = audit_mod.render_markdown(_items_case(tmp_path))
    assert "| 仮説の先行指標あり | 3/6 | 1 |" in text
    assert "| 仮説の6項目すべてあり（1件の仮説で） | 1/6 | 2 |" in text
    assert text.index("| 仮説あり |") < text.index("| 仮説の文あり |") < text.index("| 仮説の観測実績あり |")
    assert text.index("| 仮説の6項目すべてあり（1件の仮説で） |") < text.index("情報源の状態")
    # the per-security table is unchanged (no new column)
    assert "| 間接 | 研究速報 | 3経路とも空 | 銘柄の確認済み | 不足 |\n" in text


# Captured from main a9546f5 (before #1956) for the cases below.
MAIN_A9546F5 = {
    ("items", "OK"): ("24c8bbb242b70f46b5a418397217763f46afa0b271422b04b6e7e44dc4c73be7",
                      "d8824c92ca624f42d9e37e0d0a880f462ed6d4383d537a6bb4fef4822bdb2f70"),
    ("items", "UNKNOWN"): ("ff0f15b96600d506be42ae90327fb502bbb3267a37860b6074ec4c594639567c",
                           "d940ae4971142f0e7b5355c4b2f5e662a17920e3f4f94af03d69e6cfa142fbe7"),
    ("route", "OK"): ("6eb307d4a21529e22120664d715264ec7a6c4538a248dd297d2d3a8e9768ec21",
                      "c237ea10ff59549fa504bfe702f6bfd10ca5364eba698d02afa7e9a6298619ee"),
}


@pytest.mark.parametrize(("case_name", "status"), list(MAIN_A9546F5))
def test_output_before_1956_is_unchanged(tmp_path: Path, case_name: str, status: str):
    """⑥ without the new keys, the new summary rows and the rewritten note, the output equals main a9546f5."""
    import hashlib

    audit = (_items_case if case_name == "items" else _route_case)(tmp_path, status)
    old, text = _strip_1956(audit)
    json_sha, md_sha = MAIN_A9546F5[(case_name, status)]
    assert hashlib.sha256(json.dumps(old, ensure_ascii=False, sort_keys=True).encode()).hexdigest() == json_sha
    assert hashlib.sha256(text.encode()).hexdigest() == md_sha


# ---------------------------------------------------------------- #1958 (#1247 D8)

MATERIALS_KEYS = ("materials_without_hypothesis", "materials_without_hypothesis_unknown")
MATERIALS_HEADING = "\n### 材料はあるが仮説のない銘柄（経路別）"


def _materials_case(tmp_path: Path, feed_status: str = "OK", hypotheses_status: str = "OK") -> dict:
    """Nine registry codes: one per route shape without a hypothesis, the excluded shapes, one not in the index."""
    codes = ("1111", "278A", "2222", "3333", "4444", "5555", "6666", "7777", "8888")
    registry, meta = audit_mod.load_registry(_registry(tmp_path, [_reg_row(code, f"名{code}") for code in codes]))
    feed_ok = feed_status == "OK"

    def sec(code, *, direct=0, indirect=0, feed=0, hypotheses=()):
        out = _sec(code, hypotheses=hypotheses, direct=[("FRESH", "2026-12-20")] * direct)
        out["indirect"] = [{"freshness": "FRESH"}] * indirect
        out["research_feed"] = [{"item_id": f"f{n}"} for n in range(feed)] if feed_ok else None
        return out

    index = _index({
        # deliberately not in code order: the output order must not follow the input
        "278A": sec("278A", direct=1, feed=1),          # direct and research flash
        "1111": sec("1111", direct=2, feed=3),          # direct and research flash
        "2222": sec("2222", direct=1),                  # direct only
        "3333": sec("3333", feed=1),                    # research flash only
        "4444": sec("4444", indirect=1, feed=1),        # indirect and research flash
        "5555": sec("5555", direct=1, indirect=2),      # direct and indirect
        "6666": sec("6666", direct=1, hypotheses=[_hyp("h6", "SUPPORTED", 1)]),  # has a hypothesis
        "7777": sec("7777"),                            # nothing on any route
        # 8888 is not in the index
    })
    index["research_feed_source"] = {"status": feed_status}
    index["hypotheses_source"] = {"status": hypotheses_status}
    return audit_mod.build_audit(index, registry, meta)


def _strip_1958(audit: dict) -> tuple[dict, str]:
    """The #1958 additions removed: the two top keys and the section before the per-security table.

    The later #1960 additions are removed first (``_strip_1960``, a deep copy).
    """
    old, text = _strip_1960(audit)
    for key in MATERIALS_KEYS:
        old.pop(key)
    assert text.count(MATERIALS_HEADING) == 1
    start = text.index(MATERIALS_HEADING)
    end = text.index("\n### 銘柄ごと")
    assert text.index("\n### 3経路とも空の銘柄（発掘元ごと）") < start
    return old, text[:start] + text[end:]


def test_materials_are_split_by_the_set_of_routes(tmp_path: Path):
    """① direct+feed / direct only / feed only / sets with indirect are told apart, in route order."""
    found = _materials_case(tmp_path)["materials_without_hypothesis"]
    assert found["by_routes"] == {
        "direct": {"count": 1, "codes": ["2222"]},
        "direct+indirect": {"count": 1, "codes": ["5555"]},
        "direct+research_feed": {"count": 2, "codes": ["1111", "278A"]},
        "indirect+research_feed": {"count": 1, "codes": ["4444"]},
        "research_feed": {"count": 1, "codes": ["3333"]},
    }
    assert found["count"] == 6
    assert found["securities"] == [
        {"code": "1111", "routes": ["direct", "research_feed"]},
        {"code": "2222", "routes": ["direct"]},
        {"code": "278A", "routes": ["direct", "research_feed"]},
        {"code": "3333", "routes": ["research_feed"]},
        {"code": "4444", "routes": ["indirect", "research_feed"]},
        {"code": "5555", "routes": ["direct", "indirect"]},
    ]
    assert list(found) == ["count", "by_routes", "securities"]


def test_a_hypothesis_or_no_route_or_not_in_index_is_not_a_candidate(tmp_path: Path):
    """② a hypothesis (6666) or three empty routes (7777) and ④ not in the index (8888) are not counted."""
    audit = _materials_case(tmp_path)
    codes = [item["code"] for item in audit["materials_without_hypothesis"]["securities"]]
    assert not {"6666", "7777", "8888"} & set(codes)
    assert _row(audit, "7777")["routes_empty"] is True and _row(audit, "6666")["hypotheses"] == 1
    assert _row(audit, "8888")["reason"] == "not_in_index"
    assert audit["materials_without_hypothesis_unknown"] == 0


@pytest.mark.parametrize(("feed", "hyps", "unknown"), [
    # routes_empty null with hypotheses 0: every in-index code but 6666 (one hypothesis)
    ("UNAVAILABLE", "OK", 7),
    # hypotheses null with routes_empty False: every code with material (7777 is empty, so decided)
    ("OK", "UNKNOWN", 7),
    # both unread (boundary found here): undecidable too, never "not a candidate"; 8888 still not counted
    ("UNAVAILABLE", "UNKNOWN", 8),
])
def test_unread_hypotheses_or_feed_is_unknown_never_a_candidate(tmp_path: Path, feed, hyps, unknown):
    """③ the hypotheses or the research feed could not be read: no candidate, counted as unknown."""
    audit = _materials_case(tmp_path, feed, hyps)
    assert audit["materials_without_hypothesis"] == {"count": 0, "by_routes": {}, "securities": []}
    assert audit["materials_without_hypothesis_unknown"] == unknown
    text = audit_mod.render_markdown(audit)
    section = text[text.index(MATERIALS_HEADING):text.index("\n### 銘柄ごと")]
    assert "\nなし\n" in section and f"決められない銘柄: {unknown}（" in section
    assert "| 経路の組 |" not in section


def test_materials_output_is_deterministic(tmp_path: Path):
    """⑤ the same input gives the same output, whatever the order of the index."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = _materials_case(tmp_path / "a")
    second = _materials_case(tmp_path / "b")
    assert json.dumps(first, ensure_ascii=False) == json.dumps(second, ensure_ascii=False)
    assert audit_mod.render_markdown(first) == audit_mod.render_markdown(second)
    # #1960 appends its three keys after these two
    assert list(first)[-5:-3] == list(MATERIALS_KEYS)


def test_markdown_lists_the_materials_between_the_origin_and_the_security_tables(tmp_path: Path):
    text = audit_mod.render_markdown(_materials_case(tmp_path))
    assert text.index("### 3経路とも空の銘柄（発掘元ごと）") < text.index(MATERIALS_HEADING) < text.index("### 銘柄ごと")
    assert "| 経路の組 | 銘柄数 | code |\n|---|---|---|\n" in text
    assert "| direct+research_feed | 2 | 1111、278A |\n" in text
    assert "| indirect+research_feed | 1 | 4444 |\n" in text
    assert "決められない銘柄: 0（" in text


# Captured from main a1843f1 (before #1958) for the cases below: (JSON sha256, Markdown sha256).
MAIN_A1843F1 = {
    ("materials", "OK", "OK"): ("199d3827a5b4a59bc43ebe011f92f9d04dc1557c312101823908263e86615bd5",
                                "f36b081cf63c4e8602a0e206d34f62be108e33f3b5621e6e352062cb56958e1a"),
    ("materials", "UNAVAILABLE", "OK"): ("a529d44c3521494680c599c5b29a6bb4b660e60e4d4f5b94178af09611979ac9",
                                         "7d2a5ebd74f453753f4d905915861f2a2b95d09cbb525775c72fd9bc5e94510c"),
    ("materials", "OK", "UNKNOWN"): ("5ce0b5c1081919d7bb5c2429a725c773bfb0b58b87c3a28e16b8d216b047802b",
                                     "8cc0983468d9ee214a3f234e19a3503ea3ed0e8d6df8f1c325f8b9fd34e1dcd2"),
    ("materials", "UNAVAILABLE", "UNKNOWN"): ("fc1ae9b20e949cdba1c1dc4472aef47c3925596ef59a181e7d316d1cd05b92fb",
                                              "c901da56a1e3bf2e8dd6d6ae7b2debe9f3fe91d71018b93a5ed12eeb557a5176"),
    ("route", "OK", "OK"): ("01194ece192604b19a37b32af0ad8b6ff8850a071bc480fa5a1aeff58e8b2018",
                            "535d152e610de4fc01b0d317e495dada589594a556accbafc8a5f5f0468bc2c5"),
    ("items", "OK", "OK"): ("473f7b003cbea8fddd8e2aa58b4ec4b1ed5f4fa58e6c079c5de2047ff6626c5b",
                            "c803bb16f1f6f158bd541b512795ddd97fa1e09d7a04ab92fad2c4e752a80c5b"),
}


@pytest.mark.parametrize("key", list(MAIN_A1843F1))
def test_output_before_1958_is_unchanged(tmp_path: Path, key):
    """⑥ without the two new keys and the new section, JSON and Markdown equal main a1843f1."""
    import hashlib

    case_name, feed, hyps = key
    if case_name == "materials":
        audit = _materials_case(tmp_path, feed, hyps)
    elif case_name == "route":
        audit = _route_case(tmp_path, feed)
    else:
        audit = _items_case(tmp_path, hyps)
    old, text = _strip_1958(audit)
    json_sha, md_sha = MAIN_A1843F1[key]
    assert hashlib.sha256(json.dumps(old, ensure_ascii=False, sort_keys=True).encode()).hexdigest() == json_sha
    assert hashlib.sha256(text.encode()).hexdigest() == md_sha


# ---------------------------------------------------------------- #1960 (#1247 D8)

INDEX_ONLY_KEYS = ("index_not_in_registry", "index_not_in_registry_unknown", "index_registry_mismatch")
INDEX_ONLY_HEADING = "\n### 索引にあるが発掘台帳にない銘柄"


def _index_only_case(tmp_path: Path, feed_status: str = "OK", hypotheses_status: str = "OK") -> dict:
    """Registry 1111 / 2222 / 3333 / 9001; the index adds the NOT_LISTED shapes, the undecidable and the mismatches."""
    registry, meta = audit_mod.load_registry(_registry(tmp_path, [
        _reg_row(code, f"名{code}") for code in ("1111", "2222", "3333", "9001")
    ]))
    feed_ok = feed_status == "OK"

    def sec(code, status, *, direct=0, indirect=0, feed=0, relations=0, hypotheses=(), name=None):
        out = _sec(code, hypotheses=hypotheses, direct=[("FRESH", "2026-12-20")] * direct,
                   relations="CURATED" if relations else "NOT_CURATED")
        out["name"] = name if name is not None else f"索{code}"
        out["indirect"] = [{"freshness": "FRESH"}] * indirect
        out["research_feed"] = [{"item_id": f"f{n}"} for n in range(feed)] if feed_ok else None
        if relations is None:
            out["research_scope"]["relations"] = {"status": "UNKNOWN", "count": None}
        else:
            out["research_scope"]["relations"]["count"] = relations
        if status is not None:
            out["research_scope"]["discovery_status"] = {"status": status}
        return out

    index = _index({
        # deliberately not in code order: the output order must not follow the input
        "7806": sec("7806", "NOT_LISTED", direct=1, indirect=1, feed=2, relations=1,
                    hypotheses=[_hyp("h7806", "SUPPORTED", 1)]),
        "285A": sec("285A", "NOT_LISTED", indirect=2, feed=1, relations=4),   # 🌙ルナ's shape: no direct
        "3291": sec("3291", "NOT_LISTED", direct=1),
        "4063": sec("4063", "NOT_LISTED", relations=None),                    # nothing on any route
        "1111": sec("1111", "LISTED", direct=1),                              # in the registry: not a target
        "2222": sec("2222", "DISCOVERED_ONLY"),                               # in the registry: not a target
        "5000": sec("5000", "UNKNOWN", direct=1),                             # registry unread: undecidable
        "5001": sec("5001", None, feed=1),                                    # no discovery_status: undecidable
        "9001": sec("9001", "NOT_LISTED", direct=1),                          # mismatch: the registry has it
        "9002": sec("9002", "LISTED"),                                        # mismatch: the registry lacks it
        # 3333 of the registry is not in the index
    })
    index["research_feed_source"] = {"status": feed_status}
    index["hypotheses_source"] = {"status": hypotheses_status}
    return audit_mod.build_audit(index, registry, meta)


def _strip_1960(audit: dict) -> tuple[dict, str]:
    """The #1960 additions removed: the three last top keys and the section after the #1958 one."""
    import copy

    text = audit_mod.render_markdown(audit)
    old = copy.deepcopy(audit)
    assert list(old)[-3:] == list(INDEX_ONLY_KEYS)
    for key in INDEX_ONLY_KEYS:
        old.pop(key)
    assert text.count(INDEX_ONLY_HEADING) == 1
    start = text.index(INDEX_ONLY_HEADING)
    end = text.index("\n### 銘柄ごと")
    assert text.index(MATERIALS_HEADING) < start < end
    return old, text[:start] + text[end:]


def test_only_not_listed_is_a_target(tmp_path: Path):
    """① only NOT_LISTED; LISTED / DISCOVERED_ONLY (1111, 2222) are not targets, whatever their routes."""
    audit = _index_only_case(tmp_path)
    found = audit["index_not_in_registry"]
    assert [item["code"] for item in found["securities"]] == ["285A", "3291", "4063", "7806", "9001"]
    assert found["count"] == 5
    assert list(found) == ["count", "by_routes", "securities"]
    assert found["securities"][0] == {
        "code": "285A", "name": "索285A", "routes": ["indirect", "research_feed"], "direct": 0, "indirect": 2,
        "research_feed": 1, "relations": 4, "hypotheses": 0,
    }
    # the denominator and the per-security rows stay on the registry
    assert audit["denominator"]["unique_codes"] == 4
    assert [row["code"] for row in audit["securities"]] == ["1111", "2222", "3333", "9001"]


def test_index_only_is_split_by_the_set_of_routes_with_none(tmp_path: Path):
    """② the sets of routes follow #1958; no route at all is ``none``; relations / hypotheses are carried."""
    found = _index_only_case(tmp_path)["index_not_in_registry"]
    assert found["by_routes"] == {
        "direct": {"count": 2, "codes": ["3291", "9001"]},
        "direct+indirect+research_feed": {"count": 1, "codes": ["7806"]},
        "indirect+research_feed": {"count": 1, "codes": ["285A"]},
        "none": {"count": 1, "codes": ["4063"]},
    }
    by_code = {item["code"]: item for item in found["securities"]}
    assert by_code["4063"]["routes"] == [] and by_code["4063"]["relations"] is None
    assert by_code["7806"]["hypotheses"] == 1 and by_code["7806"]["relations"] == 1
    assert not any("research_feed_unknown" in item for item in found["securities"])


def test_unread_feed_is_null_with_a_flag_never_zero(tmp_path: Path):
    """③ the research feed not read: research_feed null, the set made of the read routes, the flag set."""
    found = _index_only_case(tmp_path, "UNAVAILABLE")["index_not_in_registry"]
    assert all(item["research_feed"] is None and item["research_feed_unknown"] is True for item in found["securities"])
    assert found["by_routes"] == {
        "direct": {"count": 2, "codes": ["3291", "9001"]},
        "direct+indirect": {"count": 1, "codes": ["7806"]},
        "indirect": {"count": 1, "codes": ["285A"]},
        "none": {"count": 1, "codes": ["4063"]},
    }
    (tmp_path / "md").mkdir()
    text = audit_mod.render_markdown(_index_only_case(tmp_path / "md", "UNAVAILABLE"))
    assert "| 285A | 索285A | indirect（研究速報 UNKNOWN） | 4 | 0 |\n" in text


def test_unread_hypotheses_are_null(tmp_path: Path):
    """Boundary found here: the index could not read the hypotheses -> null, never 0."""
    found = _index_only_case(tmp_path, hypotheses_status="UNKNOWN")["index_not_in_registry"]
    assert [item["hypotheses"] for item in found["securities"]] == [None] * 5


def test_missing_or_unknown_status_is_counted_never_a_target(tmp_path: Path):
    """④ no discovery_status (5001) / UNKNOWN (5000) are not targets and are counted as unknown."""
    audit = _index_only_case(tmp_path)
    codes = [item["code"] for item in audit["index_not_in_registry"]["securities"]]
    assert not {"5000", "5001"} & set(codes)
    assert audit["index_not_in_registry_unknown"] == 2
    # an unexpected status or a non-dict entry is undecidable too (boundary found here)
    odd = audit_mod.index_not_in_registry(
        {"1": {"research_scope": {"discovery_status": {"status": "MAYBE"}}}, "2": None, "3": {"research_scope": None}},
        {}, True, True)
    assert odd["index_not_in_registry_unknown"] == 3 and odd["index_not_in_registry"]["count"] == 0


def test_mismatch_in_both_directions(tmp_path: Path):
    """⑤ NOT_LISTED but in the registry (9001) and LISTED but not in the registry (9002), ascending."""
    audit = _index_only_case(tmp_path)
    assert audit["index_registry_mismatch"] == ["9001", "9002"]
    text = audit_mod.render_markdown(audit)
    assert "索引と発掘台帳の食い違い: 2（9001、9002）" in text
    assert "決められない銘柄: 2（上の表には数えない）" in text


def test_index_only_output_is_deterministic(tmp_path: Path):
    """⑥ the same input gives the same output, whatever the order of the index."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = _index_only_case(tmp_path / "a")
    second = _index_only_case(tmp_path / "b")
    assert json.dumps(first, ensure_ascii=False) == json.dumps(second, ensure_ascii=False)
    assert audit_mod.render_markdown(first) == audit_mod.render_markdown(second)
    assert list(first)[-3:] == list(INDEX_ONLY_KEYS)


def test_markdown_lists_the_index_only_after_the_materials_section(tmp_path: Path):
    text = audit_mod.render_markdown(_index_only_case(tmp_path))
    assert text.index(MATERIALS_HEADING) < text.index(INDEX_ONLY_HEADING) < text.index("\n### 銘柄ごと")
    assert "| code | 名前 | 経路の組 | 関係 | 仮説 |\n|---|---|---|---|---|\n" in text
    assert "| 285A | 索285A | indirect+research_feed | 4 | 0 |\n" in text
    assert "| 4063 | 索4063 | none | UNKNOWN | 0 |\n" in text
    (tmp_path / "empty").mkdir()
    empty = audit_mod.render_markdown(_materials_case(tmp_path / "empty"))
    section = empty[empty.index(INDEX_ONLY_HEADING):empty.index("\n### 銘柄ごと")]
    assert "\nなし\n" in section and "| code | 名前 |" not in section
    assert "食い違い: 0（—）" in section


# Captured from main 140d013 (before #1960) for the cases below: (JSON sha256, Markdown sha256), full output.
MAIN_140D013 = {
    ('materials', 'OK', 'OK'): ('89a626bd655c723f4f9827fce52932d396d0b9af3c1c484c7eae999877fd0a55',
        'f7b94c2f9550e56a779c6978f0a78ed6821165192dd80456e8a59fb284ce4e6f'),
    ('materials', 'UNAVAILABLE', 'OK'): ('55880afa799b918b56207ce9ea87b3ec9696efa2993078de99c679fb175449ae',
        '3e67815dfeeb62a0635ace634318519d3130f809d1885b3ba046178295b3e4d9'),
    ('materials', 'OK', 'UNKNOWN'): ('17b6e7ca3cc26f397219bfc03be921c5dc9d7a4b404178ae9cbd63a627c79868',
        'a975e337dad7e28eb30878896de0f444af4d2e82f2da173c3bf135a8a48d4c6c'),
    ('materials', 'UNAVAILABLE', 'UNKNOWN'): ('47aac6ec70ae828edbbb97d04a95ccda9edb0fa65e39acaf517ef11cb990370f',
        '12713d3821a86126c604d757185a0fe952d95379406218fdfebc069decf91749'),
    ('route', 'OK', 'OK'): ('4b18a7f32457a0a63b631f24b5a44ed45ae883101769d30a0488c5e68ce5bafc',
        'd43dfc8900568a4c3f0437515d19caba71ced1725f88adc16fbf51b80a21c3b3'),
    ('items', 'OK', 'OK'): ('69321f8c914860ec98c2e7438eb2bde8c657ed4f4b2404adbbac4125f99c11fd',
        '6b439870c2a165bc197845635152fa7cf894f617addbbd7f107c8162794ae883'),
    ('index_only', 'OK', 'OK'): ('8505ea927581af599148f6bdacdb09ccf04d8083a3297a020c08636ebdc3155a',
        '6c01bd3a8499451da65ac31f9d6330c6701b8724b262726a864d4ab97aa7d4b6'),
    ('index_only', 'UNAVAILABLE', 'OK'): ('5f3d3a39db1c36b3ea9b26939e1c18ec8e7ae42fa98fe70d28ac9fb1389b2768',
        '69f27760ef4c2c5841c03b814d23319d434faa527ac107a43ad1e04e996713f8'),
    ('index_only', 'OK', 'UNKNOWN'): ('f78d9a27e2cd9ff0de11e759103e3835cab06a0713e5f30c4337ea60533ed8bb',
        '90d84e8da8e4e80091b8aafc33b6bac0f69519c8c30bd1996e15ea8a4d346d41'),
}


@pytest.mark.parametrize("key", list(MAIN_140D013))
def test_output_before_1960_is_unchanged(tmp_path: Path, key):
    """⑦ without the three new keys and the new section, JSON and Markdown equal main 140d013."""
    import hashlib

    case_name, feed, hyps = key
    if case_name == "materials":
        audit = _materials_case(tmp_path, feed, hyps)
    elif case_name == "route":
        audit = _route_case(tmp_path, feed)
    elif case_name == "items":
        audit = _items_case(tmp_path, hyps)
    else:
        audit = _index_only_case(tmp_path, feed, hyps)
    old, text = _strip_1960(audit)
    json_sha, md_sha = MAIN_140D013[key]
    assert hashlib.sha256(json.dumps(old, ensure_ascii=False, sort_keys=True).encode()).hexdigest() == json_sha
    assert hashlib.sha256(text.encode()).hexdigest() == md_sha


# #1963: a broken direct / indirect of the index is UNKNOWN, never "no material".
def _not_listed(direct, indirect, feed=()):
    return {"name": "壊", "direct": direct, "indirect": indirect, "research_feed": list(feed), "hypotheses": [],
            "research_scope": {"discovery_status": {"status": "NOT_LISTED"}, "relations": {"count": 0}}}


def _one(sec, feed_known=True) -> dict:
    found = audit_mod.index_not_in_registry({"9999": sec}, {}, True, feed_known)["index_not_in_registry"]
    assert found["count"] == 1
    return found


def test_broken_direct_is_null_with_a_flag_and_the_set_is_unknown():
    """① direct not a list -> null, direct_unknown, the set ``unknown`` (never ``none``)."""
    found = _one(_not_listed({"x": 1}, []))
    item = found["securities"][0]
    assert item["direct"] is None and item["direct_unknown"] is True and "indirect_unknown" not in item
    assert item["routes"] == [] and found["by_routes"] == {"unknown": {"count": 1, "codes": ["9999"]}}
    # the new key comes after the existing keys
    assert list(item)[-1] == "direct_unknown"


def test_broken_indirect_is_null_with_a_flag_and_the_set_is_unknown():
    """② the same for indirect."""
    found = _one(_not_listed([], "broken"))
    item = found["securities"][0]
    assert item["indirect"] is None and item["indirect_unknown"] is True and "direct_unknown" not in item
    assert found["by_routes"] == {"unknown": {"count": 1, "codes": ["9999"]}}


def test_broken_direct_with_indirect_items_keeps_the_read_set():
    """③ direct null but indirect has items -> the set is ``indirect`` and direct_unknown is set."""
    found = _one(_not_listed({"x": 1}, [{"freshness": "FRESH"}]))
    item = found["securities"][0]
    assert item["routes"] == ["indirect"] and item["direct_unknown"] is True
    assert found["by_routes"] == {"indirect": {"count": 1, "codes": ["9999"]}}


def test_feed_alone_unread_keeps_the_1960_rule():
    """④ only the research feed null: the set of the read routes, ``none`` when they are 0, no new flag."""
    found = _one(_not_listed([], []), feed_known=False)
    item = found["securities"][0]
    assert item["research_feed_unknown"] is True and not {"direct_unknown", "indirect_unknown"} & set(item)
    assert found["by_routes"] == {"none": {"count": 1, "codes": ["9999"]}}
    found = _one(_not_listed({"x": 1}, []), feed_known=False)
    item = found["securities"][0]
    assert list(item)[-2:] == ["research_feed_unknown", "direct_unknown"]
    assert found["by_routes"] == {"unknown": {"count": 1, "codes": ["9999"]}}


def test_markdown_marks_the_broken_routes():
    audit = {"index_not_in_registry": _one(_not_listed({"x": 1}, "broken"), feed_known=False),
             "index_not_in_registry_unknown": 0, "index_registry_mismatch": []}
    lines = audit_mod._index_only_section(audit)
    assert "| 9999 | 壊 | unknown（直接 UNKNOWN）（間接 UNKNOWN）（研究速報 UNKNOWN） | 0 | 0 |" in lines
    audit["index_not_in_registry"] = _one(_not_listed({"x": 1}, [{"freshness": "FRESH"}]))
    assert "| 9999 | 壊 | indirect（直接 UNKNOWN） | 0 | 0 |" in audit_mod._index_only_section(audit)


# Captured from main ca7248a (before #1963) for the cases below: (JSON sha256, Markdown sha256), full output.
MAIN_CA7248A = {
    ('materials', 'OK', 'OK'): ('e0c33c475af335bae6a9dd4cf67709e7c9aa95ebc4b3632520c6516fba5486cb',
        'ddf0e21838ab13c4c0b05fe305e638ac1b582c0429ef6fc5eee41d2b8cf1a78e'),
    ('materials', 'UNAVAILABLE', 'OK'): ('b15469fab67589f2d74609d08a12cb9e757dd8a13052945288a48e343f0c2606',
        '880974e6ecbebe7433db3b58feac05436347098d1b9c410e52652816478c4015'),
    ('materials', 'OK', 'UNKNOWN'): ('c4d1fd444188329e255b91cb2b8ccd6fab1fa86b94bebdd54e316083cbaea8c4',
        '78a730b8f9b79124dd17d8e0d5fe1f453b8fdc9b784cf320a015b6ae9712c054'),
    ('materials', 'UNAVAILABLE', 'UNKNOWN'): ('27e0b60334e39682b4a2ab89c2a53b8da250f1ae8f1f9829e2c845f55d054e45',
        '54c15a076e3036c2b02ba20ac582311aff444ddad9319f268b77bedde992a274'),
    ('route', 'OK', 'OK'): ('f34832b778cab0217d563d83f6331aa63f957f15376afeebce287e5535546481',
        '980a93a7c9d04534563d1f4cecf4546016f2e126a69a63ecc3be1c21cdfd8a2e'),
    ('items', 'OK', 'OK'): ('c58a007d4d1061e1048cec266cba4e3f20b48842574c25a1292b6ce2469b17c1',
        '8311065e213c017bfc6ba4bd21bfe1b8e67f28ff9d456759423aa9ac95416bab'),
    ('index_only', 'OK', 'OK'): ('359e9f066d499e69c745c3b41fe6d7f9bbaa32b262edd0295aada9d87257d29d',
        '4b5c8b80d304be4d2647a320152b93c9a56735ae0e1f87c1f15d82b26e3c43d4'),
    ('index_only', 'UNAVAILABLE', 'OK'): ('4728804369da88c1e3bffa3b02783e2282d16c2a8db3704aed24b0d670f76e89',
        'e288f35e1ae2ab721162dd7f897f9af88eace99b5d907d6c5cf8fd9de30e5191'),
    ('index_only', 'OK', 'UNKNOWN'): ('909d0223bed8075cbbd4f10e3dac35b4d4c35f81c8d5a8bca6f206c44b199544',
        'e491ae28b7e95583b72748c389e5d4b0b7d79071c421fd75287ee1452a8b4181'),
}


@pytest.mark.parametrize("key", list(MAIN_CA7248A))
def test_output_before_1963_is_unchanged(tmp_path: Path, key):
    """⑤ with only list routes, the full JSON and Markdown equal main ca7248a."""
    import hashlib

    case_name, feed, hyps = key
    if case_name == "materials":
        audit = _materials_case(tmp_path, feed, hyps)
    elif case_name == "route":
        audit = _route_case(tmp_path, feed)
    elif case_name == "items":
        audit = _items_case(tmp_path, hyps)
    else:
        audit = _index_only_case(tmp_path, feed, hyps)
    json_sha, md_sha = MAIN_CA7248A[key]
    assert hashlib.sha256(json.dumps(audit, ensure_ascii=False, sort_keys=True).encode()).hexdigest() == json_sha
    assert hashlib.sha256(audit_mod.render_markdown(audit).encode()).hexdigest() == md_sha


# ---------------------------------------------------------------- #1965
ORIGIN_KEY = "origin_not_in_registry_or_index"
ORIGIN_HEADING = "\n### 発掘元にあるが台帳にも索引にもない銘柄"
R861 = f"{REPO}/861#issuecomment-7080101060"
R459 = f"{REPO}/459"


def _origin_files(tmp_path: Path, feed_status: str = "OK", hypotheses_status: str = "OK") -> tuple[Path, Path]:
    """Registry 1111 / 2222 usable, 3333 excluded (no origin_ref); the index has 2222 (LISTED) and 5555 (NOT_LISTED)."""
    registry = _registry(tmp_path, [
        _reg_row("1111", "名1111"), _reg_row("2222", "名2222"), _reg_row("3333", "名3333", origin=None),
    ])

    def sec(code, status):
        out = _sec(code, direct=[("FRESH", "2026-12-20")])
        out["name"] = f"索{code}"
        out["indirect"] = []
        out["research_feed"] = [] if feed_status == "OK" else None
        out["research_scope"]["discovery_status"] = {"status": status}
        return out

    index = _index({"5555": sec("5555", "NOT_LISTED"), "2222": sec("2222", "LISTED")})
    index["research_feed_source"] = {"status": feed_status}
    index["hypotheses_source"] = {"status": hypotheses_status}
    index_path = tmp_path / "index.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    return index_path, registry


def _run_cli(tmp_path: Path, index_path: Path, registry: Path, *extra: str) -> tuple[int, bytes, bytes]:
    out, md = tmp_path / "out.json", tmp_path / "out.md"
    code = audit_mod.main(["--index", str(index_path), "--registry", str(registry),
                           "--output", str(out), "--markdown", str(md), *extra])
    return code, out.read_bytes(), md.read_bytes()


def _origin_input(tmp_path: Path, codes, schema: str = "discovery_origin_codes_v1") -> Path:
    path = tmp_path / "origin.json"
    path.write_text(json.dumps({"schema": schema, "note": "手で抜き出した例", "codes": codes}, ensure_ascii=False),
                    encoding="utf-8")
    return path


def _origin_audit(tmp_path: Path, codes) -> tuple[dict, str]:
    index_path, registry = _origin_files(tmp_path)
    code, out, md = _run_cli(tmp_path, index_path, registry, "--origin-codes", str(_origin_input(tmp_path, codes)))
    assert code == 0
    return json.loads(out), md.decode("utf-8")


def test_origin_code_in_neither_is_listed(tmp_path: Path):
    """① in neither the registry nor the index -> listed, with its ref; the key comes last."""
    audit, _ = _origin_audit(tmp_path, [{"code": "7013", "origin_ref": R861}])
    found = audit[ORIGIN_KEY]
    assert list(audit)[-1] == ORIGIN_KEY
    assert found["count"] == 1 and found["codes"] == ["7013"]
    assert found["securities"] == [{"code": "7013", "origin_refs": [R861], "in_registry": False, "in_index": False}]
    assert (found["input_codes"], found["input_in_registry"], found["input_index_only"]) == (1, 0, 0)


def test_origin_code_in_registry_or_index_is_not_listed(tmp_path: Path):
    """② registry only (1111), index only (5555), both (2222) -> not listed, counted apart."""
    audit, _ = _origin_audit(tmp_path, [{"code": c, "origin_ref": R861} for c in ("1111", "5555", "2222")])
    found = audit[ORIGIN_KEY]
    assert found["count"] == 0 and found["codes"] == [] and found["securities"] == []
    assert (found["input_codes"], found["input_in_registry"], found["input_index_only"]) == (3, 2, 1)
    assert found["input_in_registry"] + found["input_index_only"] + found["count"] == found["input_codes"]


def test_origin_code_only_on_an_excluded_registry_row_is_in_the_registry(tmp_path: Path):
    """③ 3333 is only on an excluded row (no origin_ref): still "in the registry"; the denominator is unchanged."""
    audit, _ = _origin_audit(tmp_path, [{"code": "3333", "origin_ref": R861}])
    found = audit[ORIGIN_KEY]
    assert found["count"] == 0 and found["input_in_registry"] == 1
    assert audit["denominator"]["unique_codes"] == 2 and audit["denominator"]["excluded_rows"]["missing_origin_ref"] == 1


def test_one_code_with_two_origins_keeps_both_refs(tmp_path: Path):
    """④ one code, two backgrounds -> two refs in the input order, counted once; codes ascending."""
    audit, md = _origin_audit(tmp_path, [
        {"code": "7013", "origin_ref": R861}, {"code": "285A", "origin_ref": R861}, {"code": "7013", "origin_ref": R459},
    ])
    found = audit[ORIGIN_KEY]
    assert found["count"] == 2 and found["codes"] == ["285A", "7013"] and found["input_codes"] == 2
    assert found["securities"][1]["origin_refs"] == [R861, R459]
    assert f"| 7013 | 2 | {R861}、{R459} |" in md


def test_invalid_rows_are_counted_never_listed(tmp_path: Path):
    """⑤ non-string / empty code, missing ref, not an object -> invalid_rows only."""
    audit, _ = _origin_audit(tmp_path, [
        {"code": 7013, "origin_ref": R861}, {"code": "  ", "origin_ref": R861}, {"code": "7013"},
        {"code": "7013", "origin_ref": ""}, "7013", {"code": " 285A ", "origin_ref": R459},
    ])
    found = audit[ORIGIN_KEY]
    assert found["invalid_rows"] == 5 and found["input_codes"] == 1 and found["codes"] == ["285A"]


@pytest.mark.parametrize("content", [
    json.dumps({"schema": "discovery_origin_codes_v2", "codes": []}),
    json.dumps({"codes": [{"code": "7013", "origin_ref": "x"}]}),
    json.dumps({"schema": "discovery_origin_codes_v1", "codes": {"7013": "x"}}),
    json.dumps([{"code": "7013", "origin_ref": "x"}]),
    "{not json",
    None,  # the file does not exist
])
def test_unusable_origin_file_exits_non_zero_and_writes_nothing(tmp_path: Path, content):
    """⑥ a wrong schema or an unreadable file is an error (exit != 0), never "0 codes"."""
    index_path, registry = _origin_files(tmp_path)
    origin = tmp_path / "origin.json"
    if content is not None:
        origin.write_text(content, encoding="utf-8")
    out, md = tmp_path / "out.json", tmp_path / "out.md"
    code = audit_mod.main(["--index", str(index_path), "--registry", str(registry), "--output", str(out),
                           "--markdown", str(md), "--origin-codes", str(origin)])
    assert code != 0 and not out.exists() and not md.exists()


def test_markdown_section_after_the_index_only_section(tmp_path: Path):
    audit, md = _origin_audit(tmp_path, [{"code": "7013", "origin_ref": R861}, {"code": "1111", "origin_ref": R459}])
    assert md.count(ORIGIN_HEADING) == 1
    assert md.index(INDEX_ONLY_HEADING) < md.index(ORIGIN_HEADING) < md.index("\n### 銘柄ごと")
    assert f"| 7013 | 1 | {R861} |" in md
    assert "入力の銘柄コード: 2（台帳にある 1、索引だけにある 0、どちらにもない 1）。形式に合わず数えなかった行: 0。" in md
    empty, md = _origin_audit(tmp_path, [{"code": "1111", "origin_ref": R459}])
    assert md[md.index(ORIGIN_HEADING):].split("\n")[3] == "なし"


def test_origin_output_is_deterministic(tmp_path: Path):
    codes = [{"code": "7013", "origin_ref": R861}, {"code": "285A", "origin_ref": R459}]
    index_path, registry = _origin_files(tmp_path)
    origin = _origin_input(tmp_path, codes)
    first = _run_cli(tmp_path, index_path, registry, "--origin-codes", str(origin))
    assert _run_cli(tmp_path, index_path, registry, "--origin-codes", str(origin)) == first


# Captured from main 26e4128 (before #1965) through the CLI: (JSON file sha256, Markdown file sha256), bytes.
MAIN_26E4128 = {
    ('OK', 'OK'): ('d5c48b6468b80d179255c8960521b027430163dd9856e25da0c76db426f05894',
        'b265897971ffaca31d4d1e65a41b2874684397e69903d5bb12d6c20921e06d15'),
    ('OK', 'UNKNOWN'): ('76ff462154eff8f9137fff79b699a7db5cfbe65b055fc87adb8bdb687c02019a',
        '579932ca8a3b0c5af0be3cea989a1636cf9f19e47a0d3e366f516d4c8ec0e3c9'),
    ('UNAVAILABLE', 'OK'): ('6b8a089884ed80d48e2296bdcc1c2ae2c47191560e9906b59c01fdbe7bffc93f',
        'ac7673aaa245f353cb7bd73dbdb1b899cd0d067f24df3469ec741884dab07d64'),
    ('UNAVAILABLE', 'UNKNOWN'): ('bac7a3f586d5f71702ccddc45e54308f0850524eea317b7cbfb43fc37c6ddf3e',
        'd123ae40f1d07c8445dc51d14761dc912d6172f95c01204cc73dc0124909813a'),
}


@pytest.mark.parametrize("key", list(MAIN_26E4128))
def test_output_without_origin_codes_is_unchanged(tmp_path: Path, key):
    """⑦ without --origin-codes, the JSON and Markdown files are byte-identical to main 26e4128."""
    import hashlib

    index_path, registry = _origin_files(tmp_path, *key)
    code, out, md = _run_cli(tmp_path, index_path, registry)
    assert code == 0 and ORIGIN_KEY.encode() not in out and ORIGIN_HEADING.encode() not in md
    assert (hashlib.sha256(out).hexdigest(), hashlib.sha256(md).hexdigest()) == MAIN_26E4128[key]
