"""#1094: benchmark selection evidence and effective period (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
from datetime import date
import json

import pytest

from scripts.swing_benchmark_evidence import STATUS_OK, STATUS_UNKNOWN, build_swing_benchmark_evidence as build


def ev(role, code, frm, to=None, *, sec="8035", rationale="TSE Prime large-cap semiconductor equipment",
       source="docs/research/8035-benchmark.md", selected_by="Research"):
    return {"security_code": sec, "role": role, "benchmark_code": code, "rationale": rationale,
            "source_ref": source, "selected_by": selected_by, "effective_from": frm, "effective_to": to}


def evidence():
    return [ev("market", "TOPIX", "2026-01-01"), ev("sector", "TOPIX17_ELEC", "2026-06-01", "2026-12-31")]


def run(records="__default__", **kw):
    kw.setdefault("security_code", "8035")
    kw.setdefault("window_start", "2026-11-02")
    kw.setdefault("window_end", "2026-11-30")
    return build(evidence() if records == "__default__" else records, **kw)


def test_each_role_shows_benchmark_rationale_source_and_period():
    r = run()
    assert r["status"] == STATUS_OK
    m, s = r["roles"]["market"], r["roles"]["sector"]
    assert m["applicable"] == {"benchmark_code": "TOPIX", "rationale": "TSE Prime large-cap semiconductor equipment",
                               "source_ref": "docs/research/8035-benchmark.md", "selected_by": "Research",
                               "effective_from": "2026-01-01", "effective_to": None}
    assert s["applicable"]["effective_to"] == "2026-12-31"
    assert r["window"] == {"start": "2026-11-02", "end": "2026-11-30"}


def test_identity_alignment_is_delegated_not_judged():
    r = run()
    assert r["identity_alignment"].startswith("DELEGATED")
    assert "market_identity_alignment" in r["identity_alignment"]


def test_window_boundaries_are_inclusive():
    r = run([ev("market", "TOPIX", "2026-11-02", "2026-11-30"), ev("sector", "S", "2026-11-02", "2026-11-30")])
    assert r["status"] == STATUS_OK


@pytest.mark.parametrize("frm,to,needle", [
    ("2026-11-10", None, "does not cover the whole window"),           # starts after window start
    ("2026-01-01", "2026-11-20", "does not cover the whole window"),   # ends before window end
    ("2026-12-01", None, "no selection evidence is effective"),        # entirely after
    ("2025-01-01", "2025-12-31", "no selection evidence is effective"),  # entirely before
])
def test_partial_or_missing_coverage_is_unknown(frm, to, needle):
    r = run([ev("market", "TOPIX", frm, to), ev("sector", "S", "2026-01-01")])
    m = r["roles"]["market"]
    assert m["status"] == STATUS_UNKNOWN and m["applicable"] is None
    assert any(needle in x for x in m["reasons"])
    assert r["status"] == STATUS_UNKNOWN
    assert r["roles"]["sector"]["status"] == STATUS_OK  # roles are independent


def test_missing_role_is_unknown():
    r = run([ev("market", "TOPIX", "2026-01-01")])
    assert r["roles"]["sector"]["status"] == STATUS_UNKNOWN
    assert r["roles"]["sector"]["records_considered"] == 0


def test_benchmark_change_within_window_is_unknown():
    records = [ev("market", "TOPIX", "2026-01-01", "2026-11-15"), ev("market", "NIKKEI225", "2026-11-16"),
               ev("sector", "S", "2026-01-01")]
    m = run(records)["roles"]["market"]
    assert m["status"] == STATUS_UNKNOWN
    assert any("benchmark changes: NIKKEI225, TOPIX" in x for x in m["reasons"])


def test_overlapping_periods_for_same_benchmark_are_unknown():
    records = [ev("market", "TOPIX", "2026-01-01"), ev("market", "TOPIX", "2026-06-01", rationale="re-confirmed"),
               ev("sector", "S", "2026-01-01")]
    m = run(records)["roles"]["market"]
    assert any("overlapping periods" in x for x in m["reasons"])


def test_change_outside_window_is_fine():
    records = [ev("market", "NIKKEI225", "2025-01-01", "2026-10-31"), ev("market", "TOPIX", "2026-11-01"),
               ev("sector", "S", "2026-01-01")]
    assert run(records)["roles"]["market"]["applicable"]["benchmark_code"] == "TOPIX"


@pytest.mark.parametrize("change,needle", [
    (dict(rationale=""), "rationale missing"), (dict(rationale=None), "rationale missing"),
    (dict(rationale="   "), "rationale missing"), (dict(source_ref=None), "source_ref missing"),
    (dict(benchmark_code=""), "benchmark_code missing"), (dict(benchmark_code=5), "benchmark_code missing"),
    (dict(effective_from="2026/01/01"), "effective_from missing"), (dict(effective_from=None), "effective_from missing"),
    (dict(effective_from="2026-02-30"), "effective_from missing"), (dict(effective_to="soon"), "effective_to is not"),
    (dict(effective_to="2025-12-31"), "before effective_from"),
])
def test_malformed_evidence_is_unknown(change, needle):
    bad = {**ev("market", "TOPIX", "2026-01-01"), **change}
    m = run([bad, ev("sector", "S", "2026-01-01")])["roles"]["market"]
    assert m["status"] == STATUS_UNKNOWN
    assert any(needle in x for x in m["reasons"])


def test_malformed_record_alongside_valid_one_still_fails_closed():
    bad = {**ev("market", "TOPIX", "2026-01-01"), "rationale": ""}
    records = [ev("market", "TOPIX", "2026-01-01"), bad, ev("sector", "S", "2026-01-01")]
    market = run(records)["roles"]["market"]
    assert market["status"] == STATUS_UNKNOWN
    assert any("rationale missing" in x for x in market["reasons"])
    assert not any("different content" in x for x in market["reasons"])


def test_unrelated_extra_field_is_not_a_conflict():
    records = evidence() + [{**ev("market", "TOPIX", "2026-01-01"), "note": "re-exported"}]
    r = run(records)
    assert r["status"] == STATUS_OK
    assert r["roles"]["market"]["reasons"] == []


def test_identical_duplicate_counts_once_and_conflicting_content_is_unknown():
    assert run(evidence() + [ev("market", "TOPIX", "2026-01-01")])["status"] == STATUS_OK
    conflict = ev("market", "TOPIX", "2026-01-01", source="other-doc.md")
    m = run(evidence() + [conflict])["roles"]["market"]
    assert any("different content" in x for x in m["reasons"])


def test_other_securities_and_unknown_roles_are_ignored():
    records = evidence() + [ev("market", "NIKKEI225", "2026-01-01", sec="6857"),
                            {**ev("market", "X", "2026-01-01"), "role": "peer"}]
    r = run(records)
    assert r["status"] == STATUS_OK
    assert r["roles"]["market"]["records_considered"] == 1


def test_custom_roles():
    r = run(evidence() + [{**ev("market", "SOX", "2026-01-01"), "role": "global"}], roles=["global"])
    assert list(r["roles"]) == ["global"]
    assert r["roles"]["global"]["applicable"]["benchmark_code"] == "SOX"


def test_date_objects_accepted():
    records = [ev("market", "TOPIX", date(2026, 1, 1)), ev("sector", "S", date(2026, 1, 1))]
    assert run(records, window_start=date(2026, 11, 2), window_end=date(2026, 11, 30))["status"] == STATUS_OK


@pytest.mark.parametrize("bad", [None, "x", {"evidence": []}])
def test_non_list_evidence_is_unknown_for_every_role(bad):
    r = run(bad)
    assert r["status"] == STATUS_UNKNOWN
    assert all(v["status"] == STATUS_UNKNOWN for v in r["roles"].values())


def test_non_object_entries_are_ignored_safely():
    assert run(evidence() + [None, 5, "x"])["status"] == STATUS_OK


@pytest.mark.parametrize("kw", [
    dict(security_code=""), dict(security_code=None), dict(window_start="2026-12-01"),
    dict(window_start="2026/11/02"), dict(window_end=None), dict(roles=[]), dict(roles="market"),
    dict(roles=["market", "market"]), dict(roles=[""]), dict(roles=5),
])
def test_invalid_arguments_raise(kw):
    with pytest.raises(ValueError):
        run(**kw)


def test_deterministic_no_mutation_and_no_recommendation():
    data = evidence()
    before = copy.deepcopy(data)
    a, b = run(data), run(list(reversed(data)))
    assert data == before
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    text = json.dumps(a)
    for word in ('"BUY"', '"SELL"', '"HOLD"', "return_pct", "rank"):
        assert word not in text
