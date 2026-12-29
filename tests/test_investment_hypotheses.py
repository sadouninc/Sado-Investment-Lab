"""#130 H-A / H-B1: hypothesis files, observation ledger and status read model (repo sample and synthetic fixtures).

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
    STATUS_KEYS,
    STATUS_ROW_KEYS,
    HypothesisValidationError,
    add_observation,
    build_hypothesis_status,
    check_ledger,
    incomplete_fields,
    load_hypotheses,
    main,
    summarize_by_security,
    validate_hypothesis,
)
import scripts.investment_hypotheses as investment_hypotheses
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


def ledger_counts(ledger: dict) -> dict:
    """Counted from the file itself, so a registered observation does not break the repo-file tests (#1429)."""
    observations = [e for e in ledger["edges"] if e["relation"] in ("SUPPORTS", "CHALLENGES", "INVALIDATES")]
    return {**{key: len(ledger[key]) for key in ("sources", "facts", "edges")}, "observations": len(observations)}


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
    assert check_ledger(ledger, load_hypotheses()) == ledger_counts(ledger)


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
    ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    assert out["ledger"] == out["summary"]["ledger"] == ledger_counts(ledger)


@pytest.mark.parametrize("relation, supporting, contradicting, state", [
    (None, 0, 0, "UNDETERMINED"), ("SUPPORTS", 1, 0, "SUPPORTING_ONLY"),
])
def test_cli_accepts_ledger_with_and_without_an_observation(tmp_path, capsys, relation, supporting, contradicting,
                                                            state):
    # #1429: registering the first real observation must be a data change only
    ledger = empty_ledger()
    if relation:
        src = news_source("https://example.com/synthetic/6622")
        ledger = add_observation(ledger, load_hypotheses(), source=src, edge=observation(src, SAMPLE_ID, relation))
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(ledger), encoding="utf-8")
    assert main(["--ledger", str(path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ledger"] == ledger_counts(ledger)
    assert out["ledger"]["observations"] == supporting + contradicting
    row = {r["hypothesis_id"]: r for r in out["summary"]["securities"]["6622"]}[SAMPLE_ID]
    assert (row["supporting"], row["contradicting"], row["evidence_state"]) == (supporting, contradicting, state)


@pytest.mark.parametrize("ref, to, message", [
    ("https://example.com/synthetic/6622", "hyp-missing", "unknown hypothesis_id"),
    ("issue:130#comment", SAMPLE_ID, "URL"),
])
def test_cli_rejects_bad_observation_against_repo_hypotheses(tmp_path, capsys, ref, to, message):
    src = news_source(ref)
    ledger = {**empty_ledger(), "sources": [src], "edges": [observation(src, to)]}
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(ledger), encoding="utf-8")
    assert main(["--ledger", str(path)]) == 1
    assert message in capsys.readouterr().err


def test_cli_fails_closed_on_bad_ledger(tmp_path, capsys):
    bad = fixture_ledger()
    bad["edges"].append({"from": bad["sources"][0]["source_id"], "to": "hyp-missing", "relation": "SUPPORTS",
                         "created_at": "2026-12-03T11:00:00+00:00", "actor": "RESEARCH", "note": None})
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    assert main(["--hypotheses-dir", str(FIXTURES / "hypotheses"), "--ledger", str(path)]) == 1
    assert "unknown hypothesis_id" in capsys.readouterr().err


def test_cli_exits_non_zero_when_summary_status_is_not_ok(monkeypatch, capsys):
    # H-A review P3 3: a delta-side failure (status UNKNOWN) must not look like success
    monkeypatch.setattr(investment_hypotheses, "build_thesis_evidence_delta",
                        lambda *a, **k: {"status": "UNKNOWN", "reason": "synthetic failure"})
    assert main([]) == 1
    assert "UNKNOWN" in capsys.readouterr().err
    assert main(["--status-json", "--as-of", "2026-12-09T09:00:00+09:00"]) == 1


# --- H-B1 contract decisions (H-A review P3 1) ------------------------------

def test_hypothesis_without_invalidation_condition_is_rejected():
    hyp = sample()
    hyp["invalidation_conditions"] = []
    with pytest.raises(HypothesisValidationError, match="invalidation_conditions"):
        validate_hypothesis(hyp)
    with pytest.raises(jsonschema.ValidationError):
        schema_validator().validate(hyp)


def test_empty_leading_indicators_and_must_happen_are_allowed_but_reported_as_incomplete():
    hyp = sample()
    hyp["leading_indicators"] = []
    hyp["must_happen"] = []
    validate_hypothesis(hyp)
    schema_validator().validate(hyp)
    assert incomplete_fields(hyp)[:2] == ["leading_indicators", "must_happen"]
    status = build_hypothesis_status(empty_ledger(), {SAMPLE_ID: hyp}, as_of="2026-12-09T09:00:00+09:00")
    fields = status["securities"]["6622"][0]["incomplete_fields"]
    assert "leading_indicators" in fields and "must_happen" in fields


# --- H-B1 status read model -------------------------------------------------

AS_OF = "2026-12-09T09:00:00+09:00"


def test_status_output_keys_are_fixed_and_json_serializable():
    status = build_hypothesis_status(fixture_ledger(), fixture_hypotheses(), as_of=AS_OF)
    assert tuple(status) == STATUS_KEYS
    assert STATUS_KEYS == ("schema", "status", "reason", "as_of", "securities", "unlinked", "disclaimer")
    assert STATUS_ROW_KEYS == ("hypothesis_id", "version", "status", "evidence_state", "supporting",
                               "contradicting", "latest_observation_date", "evidence_age_days",
                               "next_check_date", "incomplete_fields")
    rows = [*status["unlinked"], *(r for rows in status["securities"].values() for r in rows)]
    assert rows and all(tuple(row) == STATUS_ROW_KEYS for row in rows)
    assert json.loads(json.dumps(status)) == status
    assert status["schema"] == "investment_hypothesis_status_v1"
    assert status["status"] == "OK" and status["reason"] is None
    assert "not an investment recommendation" in status["disclaimer"]


def test_status_rows_are_per_hypothesis_with_freshness_never_netted():
    status = build_hypothesis_status(fixture_ledger(), fixture_hypotheses(), as_of=AS_OF)
    rows = {row["hypothesis_id"]: row for row in status["securities"]["9999"]}
    assert set(rows) == {"hyp-9999-alpha", "hyp-9999-beta"}
    alpha, beta = rows["hyp-9999-alpha"], rows["hyp-9999-beta"]
    assert (alpha["evidence_state"], alpha["supporting"], alpha["contradicting"]) == ("SUPPORTING_ONLY", 1, 0)
    assert (beta["evidence_state"], beta["supporting"], beta["contradicting"]) == ("CONTRADICTING_ONLY", 0, 1)
    # published 2026-12-02T09:00Z = 2026-12-02 18:00 JST; as_of is 2026-12-09 JST
    assert alpha["latest_observation_date"] == beta["latest_observation_date"] == "2026-12-02"
    assert alpha["evidence_age_days"] == beta["evidence_age_days"] == 7
    gamma = status["unlinked"][0]
    assert gamma["hypothesis_id"] == "hyp-theme-gamma"
    assert gamma["latest_observation_date"] is None and gamma["evidence_age_days"] is None
    assert gamma["incomplete_fields"] == ["time_horizon", "discovery.origin_ref", "discovery.why_now"]


def test_status_is_point_in_time():
    # before the fixture evidence was published, nothing is counted and freshness is UNKNOWN
    status = build_hypothesis_status(fixture_ledger(), fixture_hypotheses(), as_of="2026-12-01T00:00:00+00:00")
    for row in status["securities"]["9999"]:
        assert row["evidence_state"] == "UNDETERMINED"
        assert row["latest_observation_date"] is None and row["evidence_age_days"] is None


def test_latest_observation_date_uses_newest_evidence():
    hypotheses = fixture_hypotheses()
    src = news_source("https://example.com/synthetic/alpha-newer")  # published 2026-12-03T09:00Z
    ledger = add_observation(fixture_ledger(), hypotheses, source=src, edge=observation(src, "hyp-9999-alpha"))
    status = build_hypothesis_status(ledger, hypotheses, as_of=AS_OF)
    alpha = next(r for r in status["securities"]["9999"] if r["hypothesis_id"] == "hyp-9999-alpha")
    assert (alpha["supporting"], alpha["latest_observation_date"], alpha["evidence_age_days"]) == (2, "2026-12-03", 6)


def test_next_check_date_only_from_written_dates_never_guessed():
    hyp = sample()
    assert build_hypothesis_status(empty_ledger(), {SAMPLE_ID: hyp}, as_of=AS_OF)["securities"]["6622"][0][
        "next_check_date"] is None  # "FY2027 Q2 earnings" is text, not a date
    hyp["checkpoints"] = ["FY2027 Q2 earnings", "2026-12-01", "2027-02-10", "2026-12-20"]
    row = build_hypothesis_status(empty_ledger(), {SAMPLE_ID: hyp}, as_of=AS_OF)["securities"]["6622"][0]
    assert row["next_check_date"] == "2026-12-20"  # past date 2026-12-01 is skipped
    hyp["checkpoints"] = ["2026-12-09"]
    row = build_hypothesis_status(empty_ledger(), {SAMPLE_ID: hyp}, as_of=AS_OF)["securities"]["6622"][0]
    assert row["next_check_date"] == "2026-12-09"


def test_next_check_date_requires_exact_yyyy_mm_dd():
    hyp = sample()
    # "2026-12-1x" 風の書き方・区切りなし・時刻付き・存在しない日付は日付として扱わない（❤️レイ P3-1）
    hyp["checkpoints"] = ["2026-12-15T00:00:00", "2026-12-1", "20261212", " 2026-12-11", "2026-02-30"]
    row = build_hypothesis_status(empty_ledger(), {SAMPLE_ID: hyp}, as_of=AS_OF)["securities"]["6622"][0]
    assert row["next_check_date"] is None
    hyp["checkpoints"].append("2026-12-31")
    row = build_hypothesis_status(empty_ledger(), {SAMPLE_ID: hyp}, as_of=AS_OF)["securities"]["6622"][0]
    assert row["next_check_date"] == "2026-12-31"


@pytest.mark.parametrize("bad", [None, "2026-12-09", "2026-12-09T09:00:00", "yesterday", 20261209])
def test_status_requires_timezone_aware_as_of(bad):
    with pytest.raises(HypothesisValidationError, match="as_of"):
        build_hypothesis_status(empty_ledger(), load_hypotheses(), as_of=bad)


def test_status_fails_closed_on_bad_ledger():
    ledger = fixture_ledger()
    ledger["edges"][0]["to"] = "hyp-missing"
    with pytest.raises(HypothesisValidationError):
        build_hypothesis_status(ledger, fixture_hypotheses(), as_of=AS_OF)


def test_repo_sample_status_has_no_observations_yet():
    # the sample as it is before any observation; the real ledger may already hold some (#1429)
    status = build_hypothesis_status(empty_ledger(), load_hypotheses(), as_of=AS_OF)
    row = next(r for r in status["securities"]["6622"] if r["hypothesis_id"] == SAMPLE_ID)
    assert row["evidence_state"] == "UNDETERMINED"
    assert (row["supporting"], row["contradicting"]) == (0, 0)
    assert row["latest_observation_date"] is None and row["evidence_age_days"] is None
    assert row["next_check_date"] is None
    assert row["incomplete_fields"] == ["discovery.why_now"]
    for word in ("BUY", "SELL", "HOLD"):
        assert word not in json.dumps(status)


def test_cli_status_json(capsys):
    assert main(["--status-json", "--as-of", AS_OF]) == 0
    out = json.loads(capsys.readouterr().out)
    assert tuple(out) == STATUS_KEYS
    assert out["securities"]["6622"][0]["hypothesis_id"] == SAMPLE_ID
    assert main(["--status-json", "--as-of", "2026-12-09"]) == 1
    assert "as_of" in capsys.readouterr().err


# --- #1875 (#1867 D13): owner_summary (optional, short summary for Owner) --------

OWNER_SUMMARY = {"conclusion": "受注の伸びが続けば利益は上振れしやすい", "caution": "大口1社の発注に偏っている",
                 "next_check": "2月の決算で受注残を見る"}


def test_owner_summary_schema_and_loader_accept_the_same_fields():
    """AC3: the schema JSON and validate_hypothesis() accept the same top-level and owner_summary fields."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert tuple(schema["required"]) == investment_hypotheses.REQUIRED
    assert set(schema["properties"]) == set(investment_hypotheses.REQUIRED) | set(investment_hypotheses.OPTIONAL)
    block = schema["properties"]["owner_summary"]
    assert block["additionalProperties"] is False
    assert tuple(block["required"]) == investment_hypotheses.OWNER_SUMMARY_REQUIRED
    assert set(block["properties"]) == (set(investment_hypotheses.OWNER_SUMMARY_REQUIRED)
                                        | set(investment_hypotheses.OWNER_SUMMARY_OPTIONAL))
    assert "owner_summary" not in schema["required"]


def test_repo_hypotheses_without_owner_summary_still_pass():
    """AC1: existing files (with or without owner_summary) stay valid."""
    hypotheses = load_hypotheses()
    assert hypotheses
    for hypothesis in hypotheses.values():
        validate_hypothesis(hypothesis)
        schema_validator().validate(hypothesis)


@pytest.mark.parametrize("summary", [
    dict(OWNER_SUMMARY),
    {**OWNER_SUMMARY, "tailwind": "防衛予算の増額"},
    {**OWNER_SUMMARY, "conclusion": "あ" * 60},
    {**OWNER_SUMMARY, "conclusion": "  " + "あ" * 60 + " "},  # surrounding spaces are not counted
    {**OWNER_SUMMARY, "caution": "😀" * 60},  # code points, not UTF-16 units or bytes
    {**OWNER_SUMMARY, "next_check": "x"},
])
def test_owner_summary_valid_shapes_are_accepted_by_schema_and_loader(summary):
    hyp = sample()
    hyp["owner_summary"] = summary
    assert validate_hypothesis(hyp) is hyp
    schema_validator().validate(hyp)


@pytest.mark.parametrize("summary,message", [
    ("結論だけ", "must be an object"),
    ({k: v for k, v in OWNER_SUMMARY.items() if k != "conclusion"}, "missing required fields: conclusion"),
    ({k: v for k, v in OWNER_SUMMARY.items() if k != "caution"}, "missing required fields: caution"),
    ({k: v for k, v in OWNER_SUMMARY.items() if k != "next_check"}, "missing required fields: next_check"),
    ({**OWNER_SUMMARY, "conclusion": "あ" * 61}, "1-60 characters"),
    ({**OWNER_SUMMARY, "tailwind": "あ" * 61}, "owner_summary.tailwind"),
    ({**OWNER_SUMMARY, "caution": "一行目\n二行目"}, "single line"),
    ({**OWNER_SUMMARY, "caution": "一行目\r\n二行目"}, "single line"),
    ({**OWNER_SUMMARY, "caution": "末尾に改行\n"}, "single line"),
    ({**OWNER_SUMMARY, "caution": "一行目\u2028二行目"}, "single line"),
    ({**OWNER_SUMMARY, "recommendation": "BUY"}, "unsupported fields: recommendation"),
    ({**OWNER_SUMMARY, "next_check": 20270210}, "must be a string"),
    ({**OWNER_SUMMARY, "next_check": None}, "must be a string"),
    ({**OWNER_SUMMARY, "tailwind": ["防衛"]}, "must be a string"),
    ({**OWNER_SUMMARY, "conclusion": ""}, "1-60 characters"),
    ({**OWNER_SUMMARY, "conclusion": "   "}, "1-60 characters"),
    ({**OWNER_SUMMARY, "tailwind": "\u3000"}, "1-60 characters"),
])
def test_owner_summary_invalid_shapes_are_rejected_by_schema_and_loader(summary, message):
    """AC2: every rejected shape raises HypothesisValidationError with a readable reason; the schema agrees."""
    hyp = sample()
    hyp["owner_summary"] = summary
    with pytest.raises(HypothesisValidationError, match=message):
        validate_hypothesis(hyp)
    with pytest.raises(jsonschema.ValidationError):
        schema_validator().validate(hyp)


def test_owner_summary_does_not_change_status_row_keys():
    hyp = sample()
    hyp["owner_summary"] = dict(OWNER_SUMMARY)
    status = build_hypothesis_status(empty_ledger(), {SAMPLE_ID: hyp}, as_of=AS_OF)
    assert tuple(status["securities"]["6622"][0]) == STATUS_ROW_KEYS
