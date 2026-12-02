"""#1229 slice B: the production Market Compass builder must not read test fixtures.

担当: 🪐ソラ（SORA_SCHEDULED）
種別: Test
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILDER_PATH = ROOT / ".github" / "pages" / "build_market_compass.py"

_spec = importlib.util.spec_from_file_location("build_market_compass_no_fixture", BUILDER_PATH)
bmc = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(bmc)


def test_builder_source_does_not_reference_fixtures_directory():
    source = BUILDER_PATH.read_text(encoding="utf-8")
    assert "fixtures" not in source
    assert "intraday-subsector-flow-v1" not in source


def test_default_subsector_evidence_is_empty():
    assert bmc.get_default_subsector_evidence() == {}


def test_builder_does_not_open_fixture_files(monkeypatch):
    opened: list[Path] = []
    original = bmc.load_json_file

    def tracking_load(path: Path):
        opened.append(Path(path))
        return original(path)

    monkeypatch.setattr(bmc, "load_json_file", tracking_load)
    bmc.generate_market_compass_projection()

    assert opened, "builder should still read its production inputs"
    assert all("fixtures" not in p.parts for p in opened)


def test_default_projection_marks_every_security_missing_subsector_evidence():
    evaluated = bmc.generate_market_compass_projection()
    rows = (
        list(evaluated.get("current_holdings") or [])
        + list(evaluated.get("reentry_watch") or [])
        + list(evaluated.get("membership_unknown") or [])
    )
    assert rows
    for row in rows:
        intraday = row.get("intraday_evidence") or {}
        assert intraday.get("status") == "UNKNOWN", row.get("security_code")
        assert intraday.get("reason") == "MISSING_SUBSECTOR_EVIDENCE", row.get("security_code")


def test_explicit_subsector_evidence_is_still_used(monkeypatch):
    seen: dict[str, object] = {}
    original = bmc.project_market_compass_universe

    def spy(portfolio, reentry, evidence, **kwargs):
        seen["evidence"] = evidence
        return original(portfolio, reentry, evidence, **kwargs)

    monkeypatch.setattr(bmc, "project_market_compass_universe", spy)
    explicit = {"6702": {"subsector": "x"}}
    bmc.generate_market_compass_projection(subsector_evidence=explicit)
    assert seen["evidence"] is explicit
