import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.market_phase_publication_diagnostics import (
    EXPECTED_ROUTE,
    PLACEHOLDER_MARKER,
    check_artifact,
    diagnose,
    main,
)

ROOT = Path(__file__).resolve().parents[1]


def artifact(**over):
    data = {
        "schema_version": 1,
        "universe": {"id": "synthetic", "name": "Synthetic", "requested": 2},
        "generated_at": "2099-01-10T00:00:00+00:00",
        "symbols": [{"code": "AAA", "group": "G1"}, {"code": "BBB", "group": "G2"}],
        "clusters": {"AAA": 0, "BBB": 1},
        "data_quality": {
            "included": 2,
            "excluded": [{"code": "CCC", "reason": "price_file_missing"}],
            "symbols": {"AAA": {"end": "2099-01-09"}, "BBB": {"end": "2099-01-09"}},
        },
    }
    data.update(over)
    return data


def full_page(route=EXPECTED_ROUTE, drop=()):
    body = [
        "# Sado Market Phase Analyzer",
        "## 正規化比較チャート",
        "## 相関ヒートマップ",
        "## 先行・遅行候補",
        '<script type="application/json" id="phase-data">{}</script>',
    ]
    body = [line for line in body if not any(d in line for d in drop)]
    return f"---\nlayout: site\npermalink: {route}\n---\n\n" + "\n".join(body) + "\n"


def placeholder_page():
    return (
        f"---\nlayout: site\npermalink: {EXPECTED_ROUTE}\n---\n\n# Sado Market Phase Analyzer\n\n"
        f'<div class="notice-card"><strong>{PLACEHOLDER_MARKER}。</strong></div>\n'
    )


def codes(r):
    return [f["code"] for f in r["findings"]]


def test_ok():
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(),
                 price_manifest={"AAA": "2099-01-09", "BBB": "2099-01-08", "CCC": "2099-01-09"})
    assert r["primary"] == "OK"
    assert r["structurally_ready"] is True
    assert r["freshness"] == "verified"
    assert r["publication_verified"] is False
    assert r["findings"] == []
    assert r["cause_asserted"] is False
    assert r["artifact_state"] == "valid" and r["page_state"] == "full"


def test_missing_manifest_is_structural_only_not_verified_freshness(tmp_path):
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page())
    assert r["primary"] == "OK"
    assert r["structurally_ready"] is True
    assert r["freshness"] == "not_checked"
    assert r["publication_verified"] is False
    assert "publishable" not in r
    art, page = tmp_path / "a.json", tmp_path / "p.md"
    art.write_text(json.dumps(artifact()), encoding="utf-8")
    page.write_text(full_page(), encoding="utf-8")
    assert main(["--artifact", str(art), "--page", str(page)]) == 1  # fail-closed without manifest


def test_not_generated_with_expected_placeholder():
    r = diagnose(artifact_text=None, page_text=placeholder_page())
    assert r["primary"] == "ARTIFACT_NOT_GENERATED"
    assert r["page_state"] == "placeholder"
    assert "PAGE_PLACEHOLDER_WITH_ARTIFACT" not in codes(r)


def test_page_not_built_takes_precedence():
    r = diagnose(artifact_text=None, page_text=None)
    assert r["primary"] == "PAGE_NOT_BUILT"
    assert set(codes(r)) == {"PAGE_NOT_BUILT", "ARTIFACT_NOT_GENERATED"}


def test_build_order_placeholder_despite_artifact():
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=placeholder_page())
    assert r["primary"] == "PAGE_PLACEHOLDER_WITH_ARTIFACT"


@pytest.mark.parametrize("text", ["", "{", "[]", "null", '"x"'])
def test_artifact_not_json_object(text):
    r = diagnose(artifact_text=text, page_text=full_page())
    assert r["primary"] == "ARTIFACT_MALFORMED"
    assert r["artifact_state"] == "invalid"


@pytest.mark.parametrize(
    "over",
    [
        {"generated_at": None},
        {"generated_at": "soon"},
        {"universe": {"requested": "2"}},
        {"data_quality": {"included": True, "excluded": []}},
        {"data_quality": {"included": 2, "excluded": {}}},
        {"data_quality": {"included": 2, "excluded": [], "symbols": []}},
        {"clusters": []},
        {"symbols": [{"code": "AAA"}]},
        {"symbols": "AAA"},
        {"generated_at": "2099-01-10garbage"},
        {"data_quality": {"included": 2, "excluded": [{"code": ["CCC"]}]}},
        {"data_quality": {"included": 2, "excluded": [{"code": {"x": 1}}]}},
        {"data_quality": {"included": 2, "excluded": ["CCC"]}},
        {"data_quality": {"included": 2, "excluded": [], "symbols": {"AAA": "2099-01-09"}}},
        {"data_quality": {"included": 2, "excluded": [], "symbols": {"AAA": None}}},
    ],
)
def test_artifact_contract_fields(over):
    report, problems = check_artifact(json.dumps(artifact(**over)))
    assert report is None and problems
    assert diagnose(artifact_text=json.dumps(artifact(**over)), page_text=full_page())["primary"] == "ARTIFACT_MALFORMED"


@pytest.mark.parametrize("version", [2, True, 1.0, "1", None])
def test_schema_version_mismatch(version):
    r = diagnose(artifact_text=json.dumps(artifact(schema_version=version)), page_text=full_page())
    assert r["primary"] == "ARTIFACT_SCHEMA_MISMATCH"
    assert r["structurally_ready"] is False


def test_nested_shape_errors_do_not_crash_with_manifest():
    """Unhashable excluded codes / non-object symbol entries are malformed, not a crash."""
    for quality in (
        {"included": 2, "excluded": [{"code": ["CCC"]}], "symbols": {}},
        {"included": 2, "excluded": [], "symbols": {"AAA": ["2099-01-09"]}},
    ):
        r = diagnose(artifact_text=json.dumps(artifact(data_quality=quality)), page_text=full_page(),
                     price_manifest={"AAA": "2099-01-09", "CCC": "2099-01-09"})
        assert r["primary"] == "ARTIFACT_MALFORMED"
        assert r["freshness"] == "not_checked"


def test_stale_artifact_newer_price_and_missing_symbol():
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(),
                 price_manifest={"AAA": "2099-01-12", "BBB": "2099-01-09", "DDD": "2099-01-09"})
    assert r["primary"] == "ARTIFACT_STALE"
    details = [f["detail"] for f in r["findings"]]
    assert any(d.startswith("AAA:") for d in details)
    assert any(d.startswith("DDD:") for d in details)
    assert not any(d.startswith("BBB:") for d in details)


@pytest.mark.parametrize("bad", ["not-a-date", "2099-01-09garbage", "2099-01-09T00:00:00", "2099-13-01", 20990109, None])
def test_excluded_symbol_not_stale_and_bad_manifest_date_is_unknown(bad):
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(),
                 price_manifest={"CCC": "2099-02-01", "AAA": bad})
    assert codes(r) == ["FRESHNESS_UNKNOWN"]
    assert "ARTIFACT_STALE" not in codes(r)
    assert r["freshness"] == "unknown"
    assert r["structurally_ready"] is True  # structure is fine; freshness is not verified


@pytest.mark.parametrize("bad_end", ["2099-01-09junk", "soon", None, 5])
def test_unparseable_artifact_end_is_unknown_not_stale(bad_end):
    quality = {"included": 2, "excluded": [], "symbols": {"AAA": {"end": bad_end}, "BBB": {"end": "2099-01-09"}}}
    r = diagnose(artifact_text=json.dumps(artifact(data_quality=quality)), page_text=full_page(),
                 price_manifest={"AAA": "2099-01-09", "BBB": "2099-01-09"})
    assert codes(r) == ["FRESHNESS_UNKNOWN"]
    assert "not a strict ISO date" in r["findings"][0]["detail"]


def test_stale_outranks_unknown():
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(),
                 price_manifest={"AAA": "2099-01-12", "BBB": "bad"})
    assert r["primary"] == "ARTIFACT_STALE"
    assert r["freshness"] == "stale"
    assert set(codes(r)) == {"ARTIFACT_STALE", "FRESHNESS_UNKNOWN"}


def test_manifest_not_mapping():
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(), price_manifest=["AAA"])
    assert r["primary"] == "FRESHNESS_UNKNOWN"
    assert r["freshness"] == "unknown"


def test_route_mismatch_and_missing_front_matter():
    assert diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(route="/research/old/"))["primary"] == "ROUTE_MISMATCH"
    assert diagnose(artifact_text=json.dumps(artifact()), page_text="# Sado Market Phase Analyzer")["primary"] == "ROUTE_MISMATCH"


def test_permalink_only_in_body_is_not_front_matter():
    body_only = full_page().split("---\n\n", 1)[1] + f"permalink: {EXPECTED_ROUTE}\n"
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=body_only)
    assert r["primary"] == "ROUTE_MISMATCH"
    assert "no front matter" in r["findings"][0]["detail"]
    # front matter exists but lacks permalink; body line must not satisfy it
    page = f"---\nlayout: site\n---\n\npermalink: {EXPECTED_ROUTE}\n" + full_page().split("---\n\n", 1)[1]
    assert diagnose(artifact_text=json.dumps(artifact()), page_text=page)["primary"] == "ROUTE_MISMATCH"
    # unclosed front matter is not front matter
    unclosed = f"---\nlayout: site\npermalink: {EXPECTED_ROUTE}\n\n" + full_page().split("---\n\n", 1)[1]
    assert diagnose(artifact_text=json.dumps(artifact()), page_text=unclosed)["primary"] == "ROUTE_MISMATCH"


def test_duplicate_permalink_in_front_matter_is_mismatch():
    page = full_page().replace("layout: site\n", f"layout: site\npermalink: /other/\n")
    assert diagnose(artifact_text=json.dumps(artifact()), page_text=page)["primary"] == "ROUTE_MISMATCH"


def test_page_sections_missing():
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(drop=("相関ヒートマップ",)))
    assert r["primary"] == "PAGE_SECTIONS_MISSING"
    assert "相関ヒートマップ" in r["findings"][0]["detail"]
    assert r["page_state"] == "incomplete"


def test_deterministic():
    kwargs = dict(artifact_text="{", page_text=None, price_manifest=None)
    assert json.dumps(diagnose(**kwargs), sort_keys=True) == json.dumps(diagnose(**kwargs), sort_keys=True)


def _load_build_site(monkeypatch):
    path = ROOT / ".github" / "pages" / "build_site.py"
    # Fail closed (not skip): a missing builder means the contract cannot be checked.
    assert path.is_file(), f"build_site.py not found at {path}; contract test cannot run"
    spec = importlib.util.spec_from_file_location("build_site_for_diag", path)
    assert spec is not None and spec.loader is not None, f"could not load module spec for {path}"
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)  # dataclasses need the module registered
    spec.loader.exec_module(module)
    return module


def test_contract_matches_real_build_site_with_synthetic_artifact(tmp_path, monkeypatch):
    """The markers and placeholder used here must match what build_site really writes."""
    build_site = _load_build_site(monkeypatch)
    monkeypatch.setattr(build_site, "SITE", tmp_path / "site")
    data_path = tmp_path / "ai-semiconductor.json"
    monkeypatch.setattr(build_site, "MARKET_PHASE_DATA", data_path)
    page_path = tmp_path / "site" / "research" / "market-phase" / "ai-semiconductor" / "index.md"

    build_site.build_market_phase()  # artifact absent -> placeholder
    r = diagnose(artifact_text=None, page_text=page_path.read_text(encoding="utf-8"))
    assert r["primary"] == "ARTIFACT_NOT_GENERATED"
    assert r["page_state"] == "placeholder"

    data_path.write_text(json.dumps(artifact()), encoding="utf-8")
    r = diagnose(artifact_text=data_path.read_text(encoding="utf-8"), page_text=page_path.read_text(encoding="utf-8"))
    assert r["primary"] == "PAGE_PLACEHOLDER_WITH_ARTIFACT"

    build_site.build_market_phase()
    r = diagnose(artifact_text=data_path.read_text(encoding="utf-8"), page_text=page_path.read_text(encoding="utf-8"))
    assert r["primary"] == "OK", r["findings"]


def test_cli(tmp_path):
    art, page = tmp_path / "a.json", tmp_path / "p.md"
    page.write_text(placeholder_page(), encoding="utf-8")
    assert main(["--artifact", str(art), "--page", str(page)]) == 1
    art.write_text(json.dumps(artifact()), encoding="utf-8")
    page.write_text(full_page(), encoding="utf-8")
    out = tmp_path / "o.json"
    manifest = tmp_path / "ok.json"
    manifest.write_text(json.dumps({"AAA": "2099-01-09", "BBB": "2099-01-09"}), encoding="utf-8")
    assert main(["--artifact", str(art), "--page", str(page), "--price-manifest", str(manifest),
                 "--output", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["primary"] == "OK"
    bad = tmp_path / "m.json"
    bad.write_text("{", encoding="utf-8")
    assert main(["--artifact", str(art), "--page", str(page), "--price-manifest", str(bad)]) == 2


def test_cli_module(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.market_phase_publication_diagnostics",
         "--artifact", str(tmp_path / "none.json"), "--page", str(tmp_path / "none.md")],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 1, proc.stderr
    assert json.loads(proc.stdout)["primary"] == "PAGE_NOT_BUILT"


@pytest.mark.parametrize(
    "manifest, excluded",
    [
        ({}, 0),  # empty manifest: nothing compared
        ({"CCC": "2099-01-09"}, 1),  # every manifest symbol excluded
    ],
)
def test_zero_comparisons_is_unknown_not_verified(tmp_path, manifest, excluded):
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(), price_manifest=manifest)
    assert r["freshness"] == "unknown"
    assert codes(r) == ["FRESHNESS_UNKNOWN"]
    assert "no non-excluded manifest symbol could be compared" in r["findings"][0]["detail"]
    assert r["freshness_coverage"] == {
        "manifest_symbols": len(manifest), "compared": 0, "excluded": excluded, "missing": 0, "unknown": 0,
    }
    art = tmp_path / "a.json"
    page = tmp_path / "index.md"
    man = tmp_path / "m.json"
    art.write_text(json.dumps(artifact()), encoding="utf-8")
    page.write_text(full_page(), encoding="utf-8")
    man.write_text(json.dumps(manifest), encoding="utf-8")
    assert main(["--artifact", str(art), "--page", str(page), "--price-manifest", str(man)]) == 1


@pytest.mark.parametrize("bad", ["not-a-date", "2099-01-09junk", None])
def test_invalid_date_for_absent_symbol_is_unknown_not_stale(bad):
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(),
                 price_manifest={"AAA": "2099-01-09", "ZZZ": bad})
    assert codes(r) == ["FRESHNESS_UNKNOWN"]
    assert r["findings"][0]["detail"].startswith("ZZZ: manifest date")
    assert r["freshness"] == "unknown"
    assert r["freshness_coverage"]["missing"] == 0
    assert r["freshness_coverage"]["unknown"] == 1


def test_coverage_counts_and_not_checked_coverage():
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page(),
                 price_manifest={"AAA": "2099-01-09", "BBB": "2099-01-08", "CCC": "2099-01-09", "DDD": "2099-01-01"})
    assert r["freshness"] == "stale"
    assert r["freshness_coverage"] == {
        "manifest_symbols": 4, "compared": 2, "excluded": 1, "missing": 1, "unknown": 0,
    }
    assert diagnose(artifact_text=json.dumps(artifact()), page_text=full_page())["freshness_coverage"] is None
    assert any("manifest completeness is not checked" in x for x in r["evidence_limits"])


# --- #1113: structural validity is not data availability -------------------


def _zero_artifact():
    return artifact(
        universe={"id": "synthetic", "name": "Synthetic", "requested": 3},
        symbols=[],
        clusters={},
        data_quality={
            "included": 0,
            "excluded": [
                {"code": "AAA", "reason": "price_file_missing"},
                {"code": "BBB", "reason": "price_file_missing"},
                {"code": "CCC", "reason": "insufficient_history"},
            ],
            "symbols": {},
        },
    )


def test_zero_usable_observations_is_explicit_finding_not_ok():
    r = diagnose(artifact_text=json.dumps(_zero_artifact()), page_text=full_page())
    assert r["primary"] == "DATA_ZERO_USABLE_OBSERVATIONS"
    assert codes(r) == ["DATA_ZERO_USABLE_OBSERVATIONS"]
    assert "0 of 3" in r["findings"][0]["detail"]
    # structure keeps its meaning; data availability is reported separately
    assert r["structurally_ready"] is True
    assert r["artifact_state"] == "valid" and r["page_state"] == "full"
    assert r["data_availability"] == "zero"
    assert r["data_available"] is False
    assert r["data_coverage"] == {"requested": 3, "included": 0, "excluded": 3}


def test_zero_usable_observations_cli_is_not_ready_even_with_manifest(tmp_path):
    art, page, man = tmp_path / "a.json", tmp_path / "p.md", tmp_path / "m.json"
    art.write_text(json.dumps(_zero_artifact()), encoding="utf-8")
    page.write_text(full_page(), encoding="utf-8")
    man.write_text(json.dumps({"AAA": "2099-01-09"}), encoding="utf-8")
    out = tmp_path / "o.json"
    assert main(["--artifact", str(art), "--page", str(page), "--price-manifest", str(man),
                 "--output", str(out)]) == 1
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["data_available"] is False
    assert report["freshness"] != "verified"


def test_zero_usable_with_requested_zero_is_zero_not_complete():
    art = artifact(universe={"requested": 0}, symbols=[], clusters={},
                   data_quality={"included": 0, "excluded": [], "symbols": {}})
    r = diagnose(artifact_text=json.dumps(art), page_text=full_page())
    assert r["data_availability"] == "zero"
    assert r["primary"] == "DATA_ZERO_USABLE_OBSERVATIONS"


def test_partial_coverage_is_available_without_threshold():
    art = artifact(universe={"requested": 3})  # included 2 of 3
    r = diagnose(artifact_text=json.dumps(art), page_text=full_page(),
                 price_manifest={"AAA": "2099-01-09", "BBB": "2099-01-09"})
    assert r["primary"] == "OK"
    assert codes(r) == []
    assert r["data_availability"] == "partial"
    assert r["data_available"] is True
    assert r["data_coverage"] == {"requested": 3, "included": 2, "excluded": 1}


def test_complete_coverage(tmp_path):
    r = diagnose(artifact_text=json.dumps(artifact()), page_text=full_page())
    assert r["data_availability"] == "complete"
    assert r["data_available"] is True
    art, page, man = tmp_path / "a.json", tmp_path / "p.md", tmp_path / "m.json"
    art.write_text(json.dumps(artifact()), encoding="utf-8")
    page.write_text(full_page(), encoding="utf-8")
    man.write_text(json.dumps({"AAA": "2099-01-09", "BBB": "2099-01-09"}), encoding="utf-8")
    assert main(["--artifact", str(art), "--page", str(page), "--price-manifest", str(man)]) == 0


@pytest.mark.parametrize(
    "requested, included",
    [(2, -1), (-1, 0), (2, 3)],
)
def test_inconsistent_counts_are_unknown_not_available(requested, included):
    art = artifact(universe={"requested": requested},
                   data_quality={"included": included, "excluded": [], "symbols": {}})
    r = diagnose(artifact_text=json.dumps(art), page_text=full_page())
    assert r["primary"] == "DATA_AVAILABILITY_UNKNOWN"
    assert r["data_availability"] == "unknown"
    assert r["data_available"] is False
    assert r["structurally_ready"] is True


@pytest.mark.parametrize(
    "quality",
    [
        {"included": True, "excluded": []},
        {"included": False, "excluded": []},
        {"included": 0.0, "excluded": []},
        {"included": "0", "excluded": []},
        {"included": None, "excluded": []},
        {"excluded": []},
    ],
)
def test_non_integer_or_missing_included_is_malformed_and_not_checked(quality):
    r = diagnose(artifact_text=json.dumps(artifact(data_quality=quality)), page_text=full_page())
    assert r["primary"] == "ARTIFACT_MALFORMED"
    assert r["data_availability"] == "not_checked"
    assert r["data_available"] is False
    assert r["data_coverage"] is None


def test_absent_artifact_availability_not_checked():
    r = diagnose(artifact_text=None, page_text=placeholder_page())
    assert r["data_availability"] == "not_checked"
    assert r["data_available"] is False
    assert "DATA_ZERO_USABLE_OBSERVATIONS" not in codes(r)


def test_structural_findings_outrank_zero_data():
    r = diagnose(artifact_text=json.dumps(_zero_artifact()), page_text=placeholder_page())
    assert r["primary"] == "PAGE_PLACEHOLDER_WITH_ARTIFACT"
    assert "DATA_ZERO_USABLE_OBSERVATIONS" in codes(r)
    assert r["structurally_ready"] is False


def test_zero_data_outranks_freshness_findings():
    r = diagnose(artifact_text=json.dumps(_zero_artifact()), page_text=full_page(),
                 price_manifest={"DDD": "2099-01-09"})
    assert r["primary"] == "DATA_ZERO_USABLE_OBSERVATIONS"
    assert "ARTIFACT_STALE" in codes(r)
