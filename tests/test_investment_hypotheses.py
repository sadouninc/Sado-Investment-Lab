"""#130 H-A: hypothesis files + observation ledger (repo sample and synthetic fixtures).

担当: 🪐ソラ
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

from scripts.evidence_provenance import deterministic_source_id
from scripts.investment_hypotheses import (
    HYPOTHESES_DIR,
    LEDGER_PATH,
    HypothesisValidationError,
    add_observation,
    check_ledger,
    load_hypotheses,
    main,
    summarize_by_security,
    validate_hypothesis,
)
from scripts.thesis_evidence_delta import build_thesis_evidence_delta

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "data" / "contracts" / "investment-hypothesis-v1.schema.json"
PROVENANCE_SCHEMA_PATH = ROOT / "data" / "contracts" / "evidence-provenance-v1.schema.json"
FIXTURES = ROOT / "tests" / "fixtures" / "investment_hypotheses"
SAMPLE_ID = "hyp-6622-multi-driver-profit"


def schema_validator(path: Path = SCHEMA_PATH) -> jsonschema.Draft202012Validator:
    schema = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())


def sample() -> dict:
    return json.loads((HYPOTHESES_DIR / f"{SAMPLE_ID}.json").read_text(encoding="utf-8"))


def fixture_hypotheses() -> dict:
    return load_hypotheses(FIXTURES / "hypotheses")


def fixture_ledger() -> dict:
    return json.loads((FIXTURES / "ledger-mixed.json").read_text(encoding="utf-8"))


def empty_ledger() -> dict:
    return {"schema_version": 1, "sources": [], "facts": [], "edges": []}


def news_source(ref: str, publisher: str = "Synthetic Wire") -> dict:
    raw = {"source_type": "NEWS", "publisher": publisher, "published_at": "2026-12-03T09:00:00+00:00",
           "observed_at": "2026-12-03T10:00:00+00:00", "canonical_ref": ref, "content_hash": None,
           "authority": "SECONDARY", "status": "CURRENT"}
    raw["source_id"] = deterministic_source_id(source_type="NEWS", publisher=publisher,
                                               published_at=raw["published_at"], canonical_ref=ref)
    return raw


def observation(src: dict, to: str, relation: str = "SUPPORTS") -> dict:
    return {"from": src["source_id"], "to": to, "relation": relation,
            "created_at": "2026-12-03T11:00:00+00:00", "actor": "RESEARCH", "note": None}


# --- contract -------------------------------------------------------------

def test_repo_sample_is_valid_against_schema_and_loader():
    hypotheses = load_hypotheses()
    assert SAMPLE_ID in hypotheses
    for hypothesis in hypotheses.values():
        schema_validator().validate(hypothesis)


def test_repo_sample_is_migrated_from_existing_6622_research_without_guessing():
    research = json.loads((ROOT / "data/research/company/6622/company-research-v1.json").read_text(encoding="utf-8"))
    original = research["hypothesis"]
    hyp = sample()
    assert hyp["security_codes"] == ["6622"]
    assert hyp["statement"] == original["what_market_may_be_underestimating"]
    assert hyp["must_happen"] == original["must_happen"]
    assert hyp["invalidation_conditions"] == original["invalidation_conditions"]
    assert hyp["leading_indicators"] == original["key_kpis"]
    assert hyp["time_horizon"] == original["expected_time_horizon"]
    assert hyp["discovery"]["origin_ref"] == research["selection_context"]["research_gate"]["authority_ref"]
    # the original material has no "why now"; it stays UNKNOWN instead of being invented
    assert hyp["discovery"]["why_now"] is None


@pytest.mark.parametrize("field", ["schema", "hypothesis_id", "version", "discovery", "statement", "leading_indicators",
                                   "must_happen", "invalidation_conditions", "time_horizon", "status",
                                   "security_codes"])
def test_every_required_field_is_enforced_by_schema_and_loader(field):
    broken = sample()
    del broken[field]
    with pytest.raises(HypothesisValidationError):
        validate_hypothesis(broken)
    with pytest.raises(jsonschema.ValidationError):
        schema_validator().validate(broken)


def test_unknown_values_are_explicit_null_not_omitted():
    hyp = sample()
    hyp["discovery"] = {"by": None, "at": None, "origin_ref": None, "why_now": None}
    hyp["time_horizon"] = None
    validate_hypothesis(hyp)
    schema_validator().validate(hyp)
    del hyp["discovery"]["why_now"]
    with pytest.raises(HypothesisValidationError):
        validate_hypothesis(hyp)
    with pytest.raises(jsonschema.ValidationError):
        schema_validator().validate(hyp)


@pytest.mark.parametrize("extra", ["position", "quantity", "trade", "recommendation", "action"])
def test_holdings_trades_and_decisions_have_no_place_in_the_contract(extra):
    hyp = sample()
    hyp[extra] = "BUY"
    with pytest.raises(HypothesisValidationError):
        validate_hypothesis(hyp)
    with pytest.raises(jsonschema.ValidationError):
        schema_validator().validate(hyp)


@pytest.mark.parametrize("mutate", [
    lambda h: h.update(hypothesis_id="HYP:6622:x"),
    lambda h: h.update(version=0),
    lambda h: h.update(version=True),
    lambda h: h.update(status="BUY"),
    lambda h: h.update(security_codes=["66222"]),
    lambda h: h.update(security_codes=["6622", "6622"]),
    lambda h: h.update(statement=""),
    lambda h: h["discovery"].update(at="2026/08/09"),
    lambda h: h.update(must_happen="not a list"),
])
def test_malformed_values_are_rejected_by_schema_and_loader(mutate):
    hyp = sample()
    mutate(hyp)
    with pytest.raises(HypothesisValidationError):
        validate_hypothesis(hyp)
    with pytest.raises(jsonschema.ValidationError):
        schema_validator().validate(hyp)


def test_sample_contains_no_trade_instruction_words():
    text = (HYPOTHESES_DIR / f"{SAMPLE_ID}.json").read_text(encoding="utf-8")
    for word in ("BUY", "SELL", "HOLD", "買い推奨", "売り推奨"):
        assert word not in text


def test_file_name_must_match_hypothesis_id(tmp_path):
    hyp = sample()
    (tmp_path / "other-name.json").write_text(json.dumps(hyp), encoding="utf-8")
    with pytest.raises(HypothesisValidationError, match="file name"):
        load_hypotheses(tmp_path)


def test_hypothesis_without_security_is_allowed():
    hypotheses = fixture_hypotheses()
    assert hypotheses["hyp-theme-gamma"]["security_codes"] == []


# --- ledger ---------------------------------------------------------------

def test_repo_ledger_file_matches_provenance_contract_and_checks_clean():
    ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    schema_validator(PROVENANCE_SCHEMA_PATH).validate(ledger)
    assert check_ledger(ledger, load_hypotheses())["observations"] == 0


def test_fixture_ledger_matches_provenance_contract():
    schema_validator(PROVENANCE_SCHEMA_PATH).validate(fixture_ledger())


def test_observation_without_url_is_rejected_and_not_added():
    hypotheses = fixture_hypotheses()
    ledger = empty_ledger()
    src = news_source("issue:130#comment")  # not a URL
    with pytest.raises(HypothesisValidationError, match="URL"):
        add_observation(ledger, hypotheses, source=src, edge=observation(src, "hyp-9999-alpha"))
    assert ledger == empty_ledger()


def test_ledger_with_url_less_observation_is_detected():
    hypotheses = fixture_hypotheses()
    ledger = fixture_ledger()
    src = news_source("no-url-here")
    ledger["sources"].append(src)
    ledger["edges"].append(observation(src, "hyp-9999-alpha"))
    with pytest.raises(HypothesisValidationError, match="URL"):
        check_ledger(ledger, hypotheses)


def test_observation_for_unknown_hypothesis_stops():
    hypotheses = fixture_hypotheses()
    src = news_source("https://example.com/synthetic/x")
    with pytest.raises(HypothesisValidationError, match="unknown hypothesis_id"):
        add_observation(empty_ledger(), hypotheses, source=src, edge=observation(src, "hyp-does-not-exist"))
    ledger = fixture_ledger()
    ledger["sources"].append(src)
    ledger["edges"].append(observation(src, "hyp-does-not-exist", "CHALLENGES"))
    with pytest.raises(HypothesisValidationError, match="unknown hypothesis_id"):
        check_ledger(ledger, hypotheses)


def test_add_observation_returns_new_valid_ledger_without_mutating_input():
    hypotheses = fixture_hypotheses()
    original = fixture_ledger()
    before = copy.deepcopy(original)
    src = news_source("https://example.com/synthetic/gamma")
    updated = add_observation(original, hypotheses, source=src, edge=observation(src, "hyp-theme-gamma"))
    assert original == before
    assert check_ledger(updated, hypotheses)["observations"] == 3
    schema_validator(PROVENANCE_SCHEMA_PATH).validate(updated)


# --- per-security summary -------------------------------------------------

def test_hypotheses_on_one_security_are_listed_separately_never_netted():
    summary = summarize_by_security(fixture_ledger(), fixture_hypotheses())
    rows = {row["hypothesis_id"]: row for row in summary["securities"]["9999"]}
    assert set(rows) == {"hyp-9999-alpha", "hyp-9999-beta"}
    assert rows["hyp-9999-alpha"]["evidence_state"] == "SUPPORTING_ONLY"
    assert rows["hyp-9999-beta"]["evidence_state"] == "CONTRADICTING_ONLY"
    assert rows["hyp-9999-beta"]["contradicting"] == 1
    # no combined/total value per security
    assert isinstance(summary["securities"]["9999"], list)
    assert [row["hypothesis_id"] for row in summary["unlinked"]] == ["hyp-theme-gamma"]
    assert summary["unlinked"][0]["evidence_state"] == "UNDETERMINED"


def test_multi_security_hypothesis_appears_under_each_security(tmp_path):
    hyp = json.loads((FIXTURES / "hypotheses" / "hyp-9999-alpha.json").read_text(encoding="utf-8"))
    hyp["security_codes"] = ["9999", "285A"]
    (tmp_path / "hyp-9999-alpha.json").write_text(json.dumps(hyp), encoding="utf-8")
    hypotheses = load_hypotheses(tmp_path)
    ledger = fixture_ledger()
    ledger["edges"] = [e for e in ledger["edges"] if e["to"] == "hyp-9999-alpha"]
    ledger["sources"] = [s for s in ledger["sources"]
                         if s["source_id"] in {e["from"] for e in ledger["edges"]}]
    summary = summarize_by_security(ledger, hypotheses)
    assert summary["securities"]["9999"][0]["hypothesis_id"] == "hyp-9999-alpha"
    assert summary["securities"]["285A"][0]["hypothesis_id"] == "hyp-9999-alpha"


# --- compatibility with thesis_evidence_delta (#1048) ---------------------

def test_ledger_file_is_passed_unchanged_to_thesis_evidence_delta():
    ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    result = build_thesis_evidence_delta(ledger, hypothesis_ids=sorted(load_hypotheses()))
    assert result["status"] == "OK"
    assert {row["hypothesis_id"] for row in result["hypotheses"]} >= {SAMPLE_ID}

    mixed = build_thesis_evidence_delta(fixture_ledger(), hypothesis_ids=sorted(fixture_hypotheses()))
    assert mixed["status"] == "OK"
    states = {row["hypothesis_id"]: row["state"] for row in mixed["hypotheses"]}
    assert states == {"hyp-9999-alpha": "SUPPORTING_ONLY", "hyp-9999-beta": "CONTRADICTING_ONLY",
                      "hyp-theme-gamma": "UNDETERMINED"}


def test_cli_checks_repo_files(capsys):
    assert main([]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hypotheses"] >= 1
    assert "6622" in out["summary"]["securities"]
    assert out["ledger"] == out["summary"]["ledger"] == {"sources": 0, "facts": 0, "edges": 0, "observations": 0}


def test_cli_fails_closed_on_bad_ledger(tmp_path, capsys):
    bad = fixture_ledger()
    bad["edges"].append({"from": bad["sources"][0]["source_id"], "to": "hyp-missing", "relation": "SUPPORTS",
                         "created_at": "2026-12-03T11:00:00+00:00", "actor": "RESEARCH", "note": None})
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    assert main(["--hypotheses-dir", str(FIXTURES / "hypotheses"), "--ledger", str(path)]) == 1
    assert "unknown hypothesis_id" in capsys.readouterr().err
