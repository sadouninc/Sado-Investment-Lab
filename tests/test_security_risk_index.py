"""#1395 S1: security risk evidence read model (synthetic fixture only).

担当: 🪐ソラ（SORA_SCHEDULED）

Fixture codes (all synthetic):
  1001 direct only / 1002 indirect only (customer 1001) / 1003 both
  (direct + THEME_X signal via relation) / 1004 & 1009 neither /
  1005 stale direct evidence / 1006 relation to 1002, which has only
  indirect evidence -> must stay empty (no second hop) / 1007 item without
  URL -> dropped / 1008 relation rows without URL or with a bad enum ->
  excluded.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import jsonschema
import pytest

from scripts.evidence_provenance import deterministic_fact_id, deterministic_source_id
from scripts.risk_check import build_security_risk_index as risk

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "security_risk_index"
SCHEMA = REPO / "data" / "research" / "security-relations.schema.json"
RELATIONS = REPO / "data" / "research" / "security-relations.json"
AS_OF = date(2026, 12, 9)


@pytest.fixture(scope="module")
def index() -> dict:
    return risk.build_index(FIXTURE, AS_OF)


def _summaries(rows: list[dict]) -> list[str]:
    return [row["summary"] for row in rows]


def test_direct_only(index: dict) -> None:
    row = index["securities"]["1001"]
    assert row["name"] == "合成A"
    assert sorted(item["kind"] for item in row["direct"]) == ["EARNINGS_CHANGE", "THEME_EVIDENCE"]
    assert row["indirect"] == []
    assert _summaries(row["upcoming"]) == ["合成A 第3四半期決算発表"]
    assert row["upcoming"][0]["event_date"] == "2026-12-15"
    assert "via" not in row["upcoming"][0]


def test_indirect_only_through_one_relation(index: dict) -> None:
    row = index["securities"]["1002"]
    assert row["direct"] == []
    assert sorted(item["kind"] for item in row["indirect"]) == ["EARNINGS_CHANGE", "THEME_EVIDENCE"]
    for item in row["indirect"]:
        assert item["origin"] == {"type": "SECURITY", "id": "1001"}
        assert item["via"]["relation"] == "CUSTOMER"
        assert item["via"]["path_note"].startswith("主要顧客")
        assert item["via"]["source_url"] == "https://example.com/b-customer"
        assert item["via"]["confidence"] == "CONFIRMED"
    # The origin's dated event is reachable too, and says which relation it came through.
    assert len(row["upcoming"]) == 1
    assert row["upcoming"][0]["via"]["from"] == "1002"


def test_both_direct_and_indirect(index: dict) -> None:
    row = index["securities"]["1003"]
    assert sorted(item["kind"] for item in row["direct"]) == ["RESEARCH_NOTE", "THEME_EVIDENCE"]
    note = next(item for item in row["direct"] if item["kind"] == "RESEARCH_NOTE")
    assert note["source_ref"] == ["03_Companies/Themes/synthetic_theme_comparison.md"]
    assert note["source_url"] is None
    assert len(row["indirect"]) == 1
    signal = row["indirect"][0]
    assert signal["kind"] == "DEVELOPING_SIGNAL"
    assert signal["origin"] == {"type": "THEME", "id": "THEME_X"}
    assert signal["source_ref"] == ["github:issue:9999#comment-1"]
    # The relation itself is old (2026-05-01): its own freshness is shown.
    assert signal["via"]["freshness"] == "STALE"
    assert signal["via"]["age_days"] == 222


@pytest.mark.parametrize("code", ["1004", "1009"])
def test_neither_still_has_coverage(index: dict, code: str) -> None:
    row = index["securities"][code]
    assert row["direct"] == [] and row["indirect"] == [] and row["upcoming"] == []
    assert set(row["coverage"]) == set(index["source_coverage"])
    assert row["coverage"]["news_theme"]["status"] == "OK"


def test_no_second_hop(index: dict) -> None:
    # 1006 -> 1002 is valid, but 1002 only has indirect evidence (via 1001).
    row = index["securities"]["1006"]
    assert row["indirect"] == []
    assert row["direct"] == []
    assert index["freshness_rules"]["max_relation_hops"] == 1


def test_relation_rows_without_url_or_invalid_are_excluded(index: dict) -> None:
    assert index["relations"] == {
        "loaded": 4,
        "excluded": {"missing_source_url": 1, "invalid": 1},
    }
    assert "1008" not in index["securities"]


def test_items_without_evidence_are_dropped(index: dict) -> None:
    assert "1007" not in index["securities"]
    assert index["dropped_without_evidence"] == {"developing_signals": 1, "news_theme": 1}
    for row in index["securities"].values():
        for bucket in ("direct", "indirect", "upcoming"):
            for item in row[bucket]:
                assert item["source_urls"] or item["source_ref"]
                assert item["summary"]


def test_stale_evidence_is_marked(index: dict) -> None:
    item = index["securities"]["1005"]["direct"][0]
    assert item["freshness"] == "STALE"
    assert item["age_days"] == 191
    assert item["occurred_at"] == "2026-06-01"
    fresh = index["securities"]["1001"]["direct"]
    assert {row["freshness"] for row in fresh} == {"FRESH"}


def test_past_events_and_market_wide_events_are_not_attached(index: dict) -> None:
    titles = [
        item["summary"]
        for row in index["securities"].values()
        for item in row["upcoming"]
    ]
    assert not any("過去" in title for title in titles)
    assert not any("中央銀行" in title for title in titles)
    assert index["source_coverage"]["events:policy"]["status"] == "NOT_APPLICABLE"
    assert index["source_coverage"]["events:earnings"]["status"] == "OK"
    assert index["source_coverage"]["events:earnings"]["coverage_confirmed"] is False


def test_unknown_values_are_not_filled(index: dict) -> None:
    for row in index["securities"].values():
        for item in row["direct"] + row["indirect"]:
            assert item["confidence"] == "UNKNOWN"
    signal = index["securities"]["1003"]["indirect"][0]
    assert signal["fetched_at"] is None


def test_no_scores_labels_or_private_holdings(index: dict) -> None:
    text = json.dumps(index, ensure_ascii=False)
    assert "PRIVATE-HOLDING-MARKER" not in text
    for word in ("保有", "建玉", "1,234,567", "300株"):
        assert word not in text
    for key in ("signals", "signal_reasons", "investment_relevance", "score", "verdict", "recommendation"):
        assert f'"{key}"' not in text
    for word in ("買い", "売り", "BUY", "SELL", "HOLD"):
        assert word not in text


def test_read_model_never_reads_portfolio_inputs() -> None:
    source = Path(risk.__file__).read_text(encoding="utf-8").lower()
    for word in ("portfolio", "margin-positions", "holdings", "trades"):
        assert word not in source


def test_missing_source_is_missing_not_safe(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    (root / "data" / "candidates" / "earnings-change.json").unlink()
    (root / "data" / "signals" / "developing-signals.jsonl").write_text("{broken\n", encoding="utf-8")
    result = risk.build_index(root, AS_OF)
    assert result["source_coverage"]["earnings_change"]["status"] == "MISSING"
    assert result["securities"]["1001"]["coverage"]["earnings_change"]["status"] == "MISSING"
    # Other sources still produce evidence.
    assert [item["kind"] for item in result["securities"]["1001"]["direct"]] == ["THEME_EVIDENCE"]
    # A source with no usable line has no date, so freshness is not confirmed.
    assert result["source_coverage"]["developing_signals"]["status"] == "STALE"
    assert result["dropped_without_evidence"]["developing_signals"] == 1


_ABSENT = object()


@pytest.mark.parametrize("source", ["earnings_change", "news_theme"])
@pytest.mark.parametrize(
    ("value", "carried"),
    [(False, True), (True, True), (_ABSENT, False), ("false", False), (0, False), (1, False), (None, False)],
    ids=["false", "true", "absent", "text", "zero", "one", "null"],
)
def test_candidate_coverage_flag_is_carried_only_when_boolean(
    tmp_path: Path, index: dict, source: str, value: object, carried: bool
) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.SOURCE_PATHS[source]
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("coverage_confirmed", None)
    if value is not _ABSENT:
        data["coverage_confirmed"] = value
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    result = risk.build_index(root, AS_OF)

    # Taking the flag back out must give exactly the output without the flag:
    # status, evidence and every other source stay the same.
    rows = [result["source_coverage"][source]]
    rows += [security["coverage"][source] for security in result["securities"].values()]
    assert len(rows) > 1
    for row in rows:
        if carried:
            assert row.pop("coverage_confirmed") is value
        else:
            assert "coverage_confirmed" not in row
    assert result == index


@pytest.mark.parametrize("source", ["earnings_change", "news_theme"])
@pytest.mark.parametrize(
    "content", [None, "{broken", '{"coverage_confirmed": false}', '[{"coverage_confirmed": false}]'],
    ids=["no_file", "broken", "no_candidates", "list"],
)
def test_unreadable_candidate_source_has_no_coverage_flag(tmp_path: Path, source: str, content: str | None) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.SOURCE_PATHS[source]
    path.unlink()
    if content is not None:
        path.write_text(content, encoding="utf-8")
    result = risk.build_index(root, AS_OF)
    for row in [result["source_coverage"][source]] + [s["coverage"][source] for s in result["securities"].values()]:
        assert row["status"] == "MISSING"
        assert "coverage_confirmed" not in row


# #1636: a source's optional ``confirmed_security_codes`` -> per-security
# ``coverage[source]["security_confirmed"]``. Expected: None = no key (unknown).
_CONFIRMED_CASES = [
    (["1001", "1003"], {"1001": True, "1003": True}),
    (["1001", "1001"], {"1001": True}),
    ([], {}),
    (_ABSENT, None),
    ("1001", None),
    ([1001], None),
    (["1001", "abc"], None),
    (["1001", ""], None),
    (["1001", None], None),
    ({"1001": True}, None),
]
_CONFIRMED_IDS = ["list", "duplicate", "empty", "absent", "text", "number", "bad_code", "blank", "null", "object"]


def _assert_security_confirmed(result: dict, index: dict, source: str, expected: dict | None) -> None:
    # The source row itself never says anything about one security.
    assert "security_confirmed" not in result["source_coverage"][source]
    assert len(result["securities"]) > 1
    for code, security in result["securities"].items():
        row = security["coverage"][source]
        if expected is None:
            assert "security_confirmed" not in row, code
        else:
            assert row.pop("security_confirmed") is expected.get(code, False), code
    # Taking the key back out gives exactly the output without the list.
    assert result == index


@pytest.mark.parametrize("source", ["earnings_change", "news_theme"])
@pytest.mark.parametrize(("value", "expected"), _CONFIRMED_CASES, ids=_CONFIRMED_IDS)
def test_candidate_confirmed_codes_reach_security_coverage(
    tmp_path: Path, index: dict, source: str, value: object, expected: dict | None
) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.SOURCE_PATHS[source]
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "confirmed_security_codes" not in data
    if value is not _ABSENT:
        data["confirmed_security_codes"] = value
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    _assert_security_confirmed(risk.build_index(root, AS_OF), index, source, expected)


@pytest.mark.parametrize("stem", ["earnings", "policy"])
@pytest.mark.parametrize(("value", "expected"), _CONFIRMED_CASES, ids=_CONFIRMED_IDS)
def test_event_confirmed_codes_reach_security_coverage(
    tmp_path: Path, index: dict, stem: str, value: object, expected: dict | None
) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.EVENTS_DIR / f"{stem}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "confirmed_security_codes" not in data
    if value is not _ABSENT:
        data["confirmed_security_codes"] = value
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    _assert_security_confirmed(risk.build_index(root, AS_OF), index, risk.EVENT_PREFIX + stem, expected)


@pytest.mark.parametrize("source", ["earnings_change", "news_theme", "events:earnings"])
@pytest.mark.parametrize(
    "content", [None, "{broken", '{"confirmed_security_codes": ["1001"]}', '[{"confirmed_security_codes": ["1001"]}]'],
    ids=["no_file", "broken", "no_rows", "list"],
)
def test_missing_source_has_no_security_confirmed(tmp_path: Path, source: str, content: str | None) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    if source.startswith(risk.EVENT_PREFIX):
        path = root / risk.EVENTS_DIR / f"{source[len(risk.EVENT_PREFIX):]}.json"
    else:
        path = root / risk.SOURCE_PATHS[source]
    path.unlink()
    if content is not None:
        path.write_text(content, encoding="utf-8")
    result = risk.build_index(root, AS_OF)
    if source not in result["source_coverage"]:
        # A removed event file is not listed at all (only the files present are sources).
        assert source.startswith(risk.EVENT_PREFIX) and content is None
        assert all(source not in security["coverage"] for security in result["securities"].values())
        return
    assert result["source_coverage"][source]["status"] == "MISSING"
    assert "security_confirmed" not in result["source_coverage"][source]
    for code, security in result["securities"].items():
        assert security["coverage"][source]["status"] == "MISSING", code
        assert "security_confirmed" not in security["coverage"][source], code


def test_stale_source_is_stale(tmp_path: Path) -> None:
    result = risk.build_index(FIXTURE, date(2026, 12, 20))
    assert result["source_coverage"]["news_theme"]["status"] == "STALE"
    assert result["source_coverage"]["news_theme"]["last_updated"] == "2026-12-08"


def test_shipped_relations_file_is_valid() -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    data = json.loads(RELATIONS.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(data)
    assert data["schema_version"] == 1
    # Every shipped row must survive the loader (none is excluded on read).
    for row in data["relations"]:
        assert risk._validate_relation(row) is None, row


def test_schema_and_loader_agree_on_fixture_rows() -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    row_validator = jsonschema.Draft202012Validator(
        {**schema["$defs"]["relation"], "$defs": schema["$defs"]},
        format_checker=jsonschema.FormatChecker(),
    )
    data = json.loads((FIXTURE / "data" / "research" / "security-relations.json").read_text(encoding="utf-8"))
    for row in data["relations"]:
        assert row_validator.is_valid(row) == (risk._validate_relation(row) is None), row


def test_cli_writes_one_file(tmp_path: Path) -> None:
    output = tmp_path / "out" / "security-risk-index.json"
    subprocess.run(
        [
            sys.executable, "-m", "scripts.risk_check.build_security_risk_index",
            "--output", str(output), "--as-of", "2026-12-09", "--root", str(FIXTURE),
        ],
        cwd=REPO, check=True, capture_output=True, text=True,
    )
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written == risk.build_index(FIXTURE, AS_OF)
    assert written["as_of"] == "2026-12-09"


def test_real_repository_inputs_build() -> None:
    result = risk.build_index(REPO, AS_OF)
    assert result["schema_version"] == 1
    assert set(result["source_coverage"]) >= {
        "news_theme", "earnings_change", "developing_signals", "research_notes", "relations",
    }
    # Every row of the shipped relations ledger is loaded and none is excluded.
    # The number of indirect rows depends on real data, so it is not pinned.
    shipped = json.loads(RELATIONS.read_text(encoding="utf-8"))
    assert result["relations"]["loaded"] == len(shipped["relations"])
    assert all(count == 0 for count in result["relations"]["excluded"].values())


@pytest.mark.parametrize("fetched_at", ["", "   "])
def test_blank_fetched_at_is_invalid_in_loader_and_schema(fetched_at: str) -> None:
    data = json.loads((FIXTURE / "data" / "research" / "security-relations.json").read_text(encoding="utf-8"))
    row = {**data["relations"][0], "fetched_at": fetched_at}
    assert risk._validate_relation(row) == "invalid"
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    row_validator = jsonschema.Draft202012Validator({**schema["$defs"]["relation"], "$defs": schema["$defs"]})
    assert not row_validator.is_valid(row)


def _probe_root(tmp_path: Path, relations: list[dict], signals: list[dict] | None = None) -> Path:
    root = tmp_path / "probe"
    shutil.copytree(FIXTURE, root)
    path = root / "data" / "research" / "security-relations.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["relations"] = relations
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if signals is not None:
        lines = "\n".join(json.dumps(row, ensure_ascii=False) for row in signals) + "\n"
        (root / "data" / "signals" / "developing-signals.jsonl").write_text(lines, encoding="utf-8")
    return root


def _relation(**overrides) -> dict:
    base = json.loads((FIXTURE / "data" / "research" / "security-relations.json").read_text(encoding="utf-8"))
    return {**base["relations"][1], **overrides}  # 1003 -> THEME THEME_X


def test_relation_type_must_match_signal_entity_type(tmp_path: Path) -> None:
    # ❤️レイ P3-1: a PERSON relation must not pick up a THEME signal with the same id.
    wrong = _relation(to={"type": "PERSON", "id": "THEME_X", "name": "型違い"})
    result = risk.build_index(_probe_root(tmp_path, [wrong]), AS_OF)
    assert result["relations"]["loaded"] == 1
    assert result["securities"]["1003"]["indirect"] == []


def test_company_and_macro_targets_reach_signals_of_same_type(tmp_path: Path) -> None:
    # ❤️レイ P3-2: overseas companies (no TSE code) and macro factors can be targets.
    signals = [
        {"signal_id": "s:company", "title": "海外企業の輸出管理", "summary": "合成。",
         "related_entities": [{"id": "NVIDIA", "type": "COMPANY"}],
         "source_refs": ["https://example.com/nvda"], "last_observed_at": "2026-12-07T00:00:00+00:00"},
        {"signal_id": "s:macro", "title": "海峡の通航", "summary": "合成。",
         "related_entities": [{"id": "HORMUZ", "type": "MACRO"}],
         "source_refs": ["github:issue:9999#comment-2"], "last_observed_at": "2026-12-07T00:00:00+00:00"},
    ]
    rows = [
        _relation(**{"from": "1001", "relation": "PARTNER",
                     "to": {"type": "COMPANY", "id": "NVIDIA", "name": "NVIDIA"}}),
        _relation(**{"from": "1001", "relation": "SAME_THEME",
                     "to": {"type": "MACRO", "id": "HORMUZ", "name": "ホルムズ海峡"}}),
        # A TSE code written as COMPANY is a typing error.
        _relation(**{"from": "1001", "to": {"type": "COMPANY", "id": "1002", "name": "型違い"}}),
    ]
    result = risk.build_index(_probe_root(tmp_path, rows, signals), AS_OF)
    assert result["relations"] == {"loaded": 2, "excluded": {"missing_source_url": 0, "invalid": 1}}
    origins = sorted((row["origin"]["type"], row["origin"]["id"]) for row in result["securities"]["1001"]["indirect"])
    assert origins == [("COMPANY", "NVIDIA"), ("MACRO", "HORMUZ")]
    assert "NVIDIA" not in result["securities"]


def test_from_affects_to_requires_security_target(tmp_path: Path) -> None:
    # ❤️レイ P3-3: a row that makes no edge is not counted as loaded.
    row = _relation(direction="FROM_AFFECTS_TO")
    assert risk._validate_relation(row) == "invalid"
    result = risk.build_index(_probe_root(tmp_path, [row]), AS_OF)
    assert result["relations"] == {"loaded": 0, "excluded": {"missing_source_url": 0, "invalid": 1}}


def test_signal_url_refs_are_not_duplicated(tmp_path: Path) -> None:
    # ❤️レイ nit: a URL in source_refs goes to source_urls only.
    signals = [{"signal_id": "s:mixed", "title": "参照の混在", "summary": "合成。",
                "related_entities": [{"id": "1001", "type": "COMPANY"}],
                "source_refs": ["https://example.com/x", "github:issue:9999#comment-3"],
                "last_observed_at": "2026-12-07T00:00:00+00:00"}]
    result = risk.build_index(_probe_root(tmp_path, [], signals), AS_OF)
    item = next(row for row in result["securities"]["1001"]["direct"] if row["kind"] == "DEVELOPING_SIGNAL")
    assert item["source_urls"] == ["https://example.com/x"]
    assert item["source_ref"] == ["github:issue:9999#comment-3"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"direction": "FROM_AFFECTS_TO"},
        {"to": {"type": "COMPANY", "id": "1002", "name": "型違い"}},
        {"to": {"type": "COMPANY", "id": "NVIDIA", "name": "NVIDIA"}},
        {"to": {"type": "MACRO", "id": "HORMUZ", "name": "ホルムズ海峡"}},
        {"to": {"type": "SECURITY", "id": "1002", "name": "合成B"}, "direction": "FROM_AFFECTS_TO"},
    ],
)
def test_schema_and_loader_agree_on_new_rules(overrides: dict) -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    row_validator = jsonschema.Draft202012Validator(
        {**schema["$defs"]["relation"], "$defs": schema["$defs"]},
        format_checker=jsonschema.FormatChecker(),
    )
    row = _relation(**overrides)
    assert row_validator.is_valid(row) == (risk._validate_relation(row) is None)


# ---------------------------------------------------------------- #1487 from_name

def test_from_name_names_a_security_known_only_from_relations(tmp_path: Path) -> None:
    # 1006 has no candidate company_name; only the relation row can name it.
    row = _relation(**{"from": "1006", "from_name": "合成F"})
    result = risk.build_index(_probe_root(tmp_path, [row]), AS_OF)
    assert result["relations"]["loaded"] == 1
    assert result["securities"]["1006"]["name"] == "合成F"


def test_candidate_company_name_wins_over_from_name(tmp_path: Path) -> None:
    # 1003 is named 合成C by the news-theme candidate, which is read first.
    row = _relation(from_name="別名C")
    result = risk.build_index(_probe_root(tmp_path, [row]), AS_OF)
    assert result["securities"]["1003"]["name"] == "合成C"


@pytest.mark.parametrize("value", ["", "   ", 123, None, ["合成F"]])
def test_unusable_from_name_keeps_the_row_without_a_name(tmp_path: Path, value) -> None:
    row = _relation(**{"from": "1006", "from_name": value})
    assert risk._validate_relation(row) is None
    result = risk.build_index(_probe_root(tmp_path, [row]), AS_OF)
    assert result["relations"]["loaded"] == 1
    assert all(count == 0 for count in result["relations"]["excluded"].values())
    assert result["securities"]["1006"]["name"] is None
    assert len(result["securities"]["1006"]["relations"]) == 1


def test_from_name_is_not_copied_into_the_relation_rows(tmp_path: Path) -> None:
    row = _relation(**{"from": "1006", "from_name": "合成F"})
    result = risk.build_index(_probe_root(tmp_path, [row]), AS_OF)
    assert "from_name" not in result["securities"]["1006"]["relations"][0]


@pytest.mark.parametrize(("value", "valid"), [("合成F", True), ("", False), ("   ", False), (123, False)])
def test_schema_accepts_only_a_non_blank_from_name(value, valid: bool) -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    row_validator = jsonschema.Draft202012Validator(
        {**schema["$defs"]["relation"], "$defs": schema["$defs"]},
        format_checker=jsonschema.FormatChecker(),
    )
    assert row_validator.is_valid(_relation(from_name=value)) is valid
    # from_name stays optional.
    assert row_validator.is_valid(_relation())


def test_real_relations_name_285a() -> None:
    result = risk.build_index(REPO, AS_OF)
    assert result["securities"]["285A"]["name"] == "キオクシアホールディングス"
    universe = json.loads((REPO / "data" / "market" / "universes" / "ai-semiconductor-40.json").read_text(encoding="utf-8"))
    names = {row["code"]: row["name"] for row in universe["symbols"]}
    assert result["securities"]["285A"]["name"] == names["285A"]


# ---------------------------------------------------------------- #1495 signal COMPANY name

def _named_signal(code: str, name, entity_type: str = "COMPANY") -> dict:
    entity = {"id": code, "type": entity_type}
    if name is not _NO_NAME:
        entity["name"] = name
    return {"signal_id": f"s:named-{code}", "title": "名前つきの会社", "summary": "合成。",
            "related_entities": [entity],
            "source_refs": ["github:issue:9999#comment-4"], "last_observed_at": "2026-12-07T00:00:00+00:00"}


_NO_NAME = object()


def test_signal_company_name_names_the_security(tmp_path: Path) -> None:
    # 1006 has no candidate company_name and no from_name here.
    result = risk.build_index(_probe_root(tmp_path, [], [_named_signal("1006", "合成F")]), AS_OF)
    assert result["securities"]["1006"]["name"] == "合成F"
    assert [row["kind"] for row in result["securities"]["1006"]["direct"]] == ["DEVELOPING_SIGNAL"]


@pytest.mark.parametrize("value", [_NO_NAME, "", "   ", 123, None, ["合成F"]])
def test_unusable_signal_company_name_leaves_the_name_unknown(tmp_path: Path, value) -> None:
    result = risk.build_index(_probe_root(tmp_path, [], [_named_signal("1006", value)]), AS_OF)
    assert result["securities"]["1006"]["name"] is None
    # The evidence itself is kept either way.
    assert len(result["securities"]["1006"]["direct"]) == 1


def test_signal_company_name_does_not_overwrite_an_earlier_name(tmp_path: Path) -> None:
    # 1003 is named 合成C by the news-theme candidate, which is read first.
    result = risk.build_index(_probe_root(tmp_path, [], [_named_signal("1003", "別名C")]), AS_OF)
    assert result["securities"]["1003"]["name"] == "合成C"


def test_signal_company_name_is_read_before_from_name(tmp_path: Path) -> None:
    # Signals are read before relations, so the signal's name wins (first wins).
    row = _relation(**{"from": "1006", "from_name": "関係の名前"})
    result = risk.build_index(_probe_root(tmp_path, [row], [_named_signal("1006", "合成F")]), AS_OF)
    assert result["securities"]["1006"]["name"] == "合成F"


def test_name_on_a_non_code_entity_is_ignored(tmp_path: Path) -> None:
    signals = [_named_signal("NVIDIA", "エヌビディア"), _named_signal("1006", "型違い", entity_type="THEME")]
    result = risk.build_index(_probe_root(tmp_path, [], signals), AS_OF)
    assert "NVIDIA" not in result["securities"]
    assert result["securities"].get("1006", {}).get("name") is None


def test_signal_company_name_is_not_copied_into_the_items(tmp_path: Path) -> None:
    result = risk.build_index(_probe_root(tmp_path, [], [_named_signal("1006", "合成F")]), AS_OF)
    item = result["securities"]["1006"]["direct"][0]
    assert "name" not in item and "合成F" not in json.dumps(item, ensure_ascii=False)


def test_real_signals_name_3291() -> None:
    result = risk.build_index(REPO, AS_OF)
    assert result["securities"]["3291"]["name"] == "飯田グループホールディングス"


# ---------------------------------------------------------------- #1411 research_scope

def test_research_scope_curated_counts_rows_naming_the_security(index: dict) -> None:
    # 1001 appears as the SECURITY target of one valid row (1002 -> 1001).
    # The excluded rows (1008 -> 1001) are not counted.
    scope = index["securities"]["1001"]["research_scope"]
    assert scope["relations"] == {"status": "CURATED", "count": 1, "source_status": "OK"}
    # 1004 <-> 1009 (BOTH) counts once for each side.
    assert index["securities"]["1004"]["research_scope"]["relations"]["count"] == 1
    assert index["securities"]["1009"]["research_scope"]["relations"]["count"] == 1


def test_research_scope_not_curated_is_separate_from_source_status(index: dict) -> None:
    row = index["securities"]["1005"]
    # The relations source itself is fine; this security is just not in it.
    assert row["coverage"]["relations"]["status"] == "OK"
    assert row["research_scope"]["relations"] == {"status": "NOT_CURATED", "count": 0, "source_status": "OK"}


def test_research_scope_unknown_when_relations_file_is_missing(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    (root / "data" / "research" / "security-relations.json").unlink()
    result = risk.build_index(root, AS_OF)
    for row in result["securities"].values():
        relations = row["research_scope"]["relations"]
        assert relations["status"] == "UNKNOWN"
        assert relations["count"] is None  # never 0: the rows could not be read
        assert relations["source_status"] == "MISSING"
        assert relations["reason"] == "ファイルがない"


def test_direct_by_source_keeps_zero_and_the_source_status(tmp_path: Path, index: dict) -> None:
    scope = index["securities"]["1001"]["research_scope"]["direct_by_source"]
    assert "relations" not in scope
    assert set(scope) == set(index["source_coverage"]) - {"relations"}
    assert scope["news_theme"] == {"count": 1, "source_status": "OK"}
    assert scope["earnings_change"] == {"count": 1, "source_status": "OK"}
    assert scope["research_notes"] == {"count": 0, "source_status": "OK"}
    # Event sources count the security's own dated events (not ones reached via a relation).
    assert scope["events:earnings"] == {"count": 1, "source_status": "OK"}
    assert scope["events:policy"] == {"count": 0, "source_status": "NOT_APPLICABLE"}
    assert index["securities"]["1002"]["research_scope"]["direct_by_source"]["events:earnings"]["count"] == 0

    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    (root / "data" / "candidates" / "earnings-change.json").unlink()
    missing = risk.build_index(root, AS_OF)["securities"]["1001"]["research_scope"]["direct_by_source"]
    assert missing["earnings_change"] == {"count": 0, "source_status": "MISSING"}
    stale = risk.build_index(FIXTURE, date(2026, 12, 20))["securities"]["1005"]["research_scope"]["direct_by_source"]
    assert stale["news_theme"]["source_status"] == "STALE"
    assert stale["earnings_change"] == {"count": 0, "source_status": "STALE"}


def test_research_scope_has_no_score_or_verdict(index: dict) -> None:
    text = json.dumps([row["research_scope"] for row in index["securities"].values()], ensure_ascii=False)
    for key in ("score", "verdict", "recommendation", "safe", "risk_level"):
        assert f'"{key}"' not in text


@pytest.mark.parametrize("entry", [{}, {"path": "x"}, {"status": None}, {"status": "WEIRD"}, {"status": "NOT_APPLICABLE"}])
def test_research_scope_unexpected_relation_status_stays_unknown(index: dict, entry: dict) -> None:
    # Amazon Q 4857040102: a present but unreadable / unexpected status is never NOT_CURATED.
    coverage = {**index["source_coverage"], "relations": entry}
    scope = risk._research_scope("1005", coverage, {}, [], [])
    assert scope["relations"]["status"] == "UNKNOWN"
    assert scope["relations"]["count"] is None
    assert scope["relations"]["source_status"] != "OK"


# ---------------------------------------------------------------- #1441 relations per security

def test_relations_list_matches_the_scope_count_and_the_via_fields(index: dict) -> None:
    for code, row in index["securities"].items():
        assert len(row["relations"]) == row["research_scope"]["relations"]["count"], code
    # 1002 is also the target of 1006's row, which brings nothing to 1002.
    relation, other = sorted(index["securities"]["1002"]["relations"], key=lambda r: r["from"])
    assert (other["from"], other["linked_items"]) == ("1006", 0)
    # 2 indirect + 1 upcoming item came through this row.
    assert relation == {**index["securities"]["1002"]["indirect"][0]["via"], "linked_items": 3}
    assert "linked_items" not in index["securities"]["1002"]["indirect"][0]["via"]
    # Nothing beyond the relation: still listed, with 0.
    assert [r["linked_items"] for r in index["securities"]["1006"]["relations"]] == [0]
    assert index["securities"]["1005"]["relations"] == []


@pytest.mark.parametrize(("direction", "from_side", "to_side"), [
    ("TO_AFFECTS_FROM", 1, 0), ("FROM_AFFECTS_TO", 0, 2), ("BOTH", 1, 2)])
def test_linked_items_are_counted_for_the_security_itself(
        tmp_path: Path, direction: str, from_side: int, to_side: int) -> None:
    def signal(code: str, n: int) -> dict:
        return {"signal_id": f"s:{code}:{n}", "title": f"合成 {code} {n}", "summary": "合成。",
                "related_entities": [{"id": code, "type": "COMPANY"}],
                "source_refs": [f"https://example.com/{code}/{n}"], "last_observed_at": "2026-12-07T00:00:00+00:00"}
    # 2001 has two items, 2002 one; neither has any other evidence.
    rows = [_relation(**{"from": "2001"}, to={"type": "SECURITY", "id": "2002", "name": "合成Z"}, direction=direction)]
    root = _probe_root(tmp_path, rows, [signal("2001", 1), signal("2001", 2), signal("2002", 1)])
    securities = risk.build_index(root, AS_OF)["securities"]
    for code, expected in (("2001", from_side), ("2002", to_side)):
        (relation,) = securities[code]["relations"]
        assert (relation["from"], relation["linked_items"]) == ("2001", expected)
        assert len(securities[code]["indirect"]) == expected


def test_rows_to_the_same_target_stay_apart_newest_first(tmp_path: Path) -> None:
    rows = [
        _relation(observed_at="2026-11-01", path_note="古い"),
        # Same calendar day in JST: the order must not depend on the file.
        _relation(observed_at="2026-12-02", path_note="同日B"),
        _relation(observed_at="2026-12-01T23:00:00+00:00", path_note="同日A"),
        _relation(observed_at="2026-12-05", path_note="新しい", to={"type": "THEME", "id": "NOWHERE", "name": "根拠なし"}),
    ]
    seen = []
    for n, order in enumerate((rows, rows[::-1])):
        got = risk.build_index(_probe_root(tmp_path / str(n), order), AS_OF)["securities"]["1003"]
        seen.append([(r["path_note"], r["linked_items"]) for r in got["relations"]])
        assert got["research_scope"]["relations"]["count"] == 4
        assert len(got["indirect"]) == 3
    assert seen[0] == seen[1]
    assert [seen[0][0], seen[0][-1]] == [("新しい", 0), ("古い", 1)]
    assert set(seen[0][1:3]) == {("同日A", 1), ("同日B", 1)}


def test_relations_are_empty_when_the_file_cannot_be_read(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    (root / "data" / "research" / "security-relations.json").write_text("{broken", encoding="utf-8")
    for row in risk.build_index(root, AS_OF)["securities"].values():
        assert row["relations"] == []
        assert row["research_scope"]["relations"]["status"] == "UNKNOWN"


# ---------------------------------------------------------------- #1419 hypotheses

HYPOTHESIS_FIXTURE = REPO / "tests" / "fixtures" / "investment_hypotheses"
HYPOTHESIS_KEYS = {
    "hypothesis_id", "version", "status", "statement", "must_happen", "invalidation_conditions",
    "time_horizon", "source_refs", "revised_at", "evidence", "owner_summary",
    "leading_indicators", "checkpoints",
}
# #1952: the keys as they were before leading_indicators / checkpoints, in order.
KEYS_BEFORE_1952 = [
    "hypothesis_id", "version", "status", "statement", "must_happen", "invalidation_conditions",
    "time_horizon", "source_refs", "revised_at", "evidence", "owner_summary",
]


def _hypothesis(hid: str, codes: list[str], **overrides) -> dict:
    base = json.loads(
        (HYPOTHESIS_FIXTURE / "hypotheses" / "hyp-9999-alpha.json").read_text(encoding="utf-8")
    )
    return {
        **base, "hypothesis_id": hid, "security_codes": codes,
        "statement": f"合成: {hid}", "invalidation_conditions": [f"{hid} が崩れる条件"],
        "discovery": {"by": "DISCOVERER-MARKER", "at": "2026-12-01", "origin_ref": "ORIGIN-MARKER", "why_now": None},
        "derived_from": "DERIVED-MARKER",
        **overrides,
    }


EMPTY_LEDGER = json.dumps({"schema_version": 1, "sources": [], "facts": [], "edges": []})


def _hypothesis_root(tmp_path: Path, *hypotheses: dict, ledger: str | None = EMPTY_LEDGER) -> Path:
    root = tmp_path / "hyp"
    shutil.copytree(FIXTURE, root)
    directory = root / risk.HYPOTHESES_DIR
    directory.mkdir(parents=True)
    for hyp in hypotheses:
        (directory / f"{hyp['hypothesis_id']}.json").write_text(json.dumps(hyp, ensure_ascii=False), encoding="utf-8")
    if ledger is not None:
        path = root / risk.HYPOTHESIS_LEDGER_PATH
        path.parent.mkdir(parents=True)
        path.write_text(ledger, encoding="utf-8")
    return root


def _without_hypotheses(result: dict) -> dict:
    stripped = {key: value for key, value in result.items() if key != "hypotheses_source"}
    stripped["securities"] = {
        code: {key: value for key, value in row.items() if key != "hypotheses"}
        for code, row in result["securities"].items()
    }
    return stripped


def test_two_hypotheses_of_one_security_stay_separate(tmp_path: Path) -> None:
    mixed = json.loads((HYPOTHESIS_FIXTURE / "ledger-mixed.json").read_text(encoding="utf-8"))
    root = _hypothesis_root(
        tmp_path,
        _hypothesis("hyp-9999-alpha", ["1001"], source_refs=["https://example.com/ir.pdf"], revision_log=[
            {"version": 2, "at": "2026-12-08", "by": "X", "note": "n"},
            {"version": 1, "at": "2026-12-7", "by": "X", "note": "n"},
        ]),
        _hypothesis("hyp-9999-beta", ["1001"]),
        ledger=json.dumps(mixed),
    )
    result = risk.build_index(root, AS_OF)
    alpha, beta = result["securities"]["1001"]["hypotheses"]
    assert result["hypotheses_source"] == {"status": "OK"}
    assert set(alpha) == set(beta) == HYPOTHESIS_KEYS
    assert (alpha["hypothesis_id"], beta["hypothesis_id"]) == ("hyp-9999-alpha", "hyp-9999-beta")
    assert alpha["invalidation_conditions"] == ["hyp-9999-alpha が崩れる条件"]
    assert beta["invalidation_conditions"] == ["hyp-9999-beta が崩れる条件"]
    # One supporting, one contradicting observation: neither hides the other.
    assert set(alpha["evidence"]) == set(risk.HYPOTHESIS_EVIDENCE_KEYS) | {"observations"}
    assert (alpha["evidence"]["supporting"], alpha["evidence"]["contradicting"]) == (1, 0)
    assert (beta["evidence"]["supporting"], beta["evidence"]["contradicting"]) == (0, 1)
    assert alpha["evidence"]["latest_observation_date"] == "2026-12-02"
    assert alpha["evidence"]["evidence_age_days"] == 7
    # Dates are compared as dates: "2026-12-7" is older than "2026-12-08".
    assert (alpha["revised_at"], beta["revised_at"]) == ("2026-12-08", None)
    assert (alpha["source_refs"], beta["source_refs"]) == (["https://example.com/ir.pdf"], [])
    # Securities without a hypothesis say so with an empty list.
    assert result["securities"]["1002"]["hypotheses"] == []


def test_hypothesis_counts_evidence_until_the_end_of_the_day_in_jst(tmp_path: Path) -> None:
    # Observed 2026-12-02T10:00Z and classified 11:00Z = 20:00 JST on 12/2.
    mixed = json.loads((HYPOTHESIS_FIXTURE / "ledger-mixed.json").read_text(encoding="utf-8"))
    root = _hypothesis_root(
        tmp_path, _hypothesis("hyp-9999-alpha", ["1001"]), _hypothesis("hyp-9999-beta", ["1001"]),
        ledger=json.dumps(mixed),
    )
    counted = [
        risk.build_index(root, day)["securities"]["1001"]["hypotheses"][0]["evidence"]["supporting"]
        for day in (date(2026, 12, 1), date(2026, 12, 2))
    ]
    assert counted == [0, 1]


def test_hypothesis_evidence_is_cut_at_the_jst_day_not_the_utc_day(tmp_path: Path) -> None:
    # 2026-12-02T15:30Z is 00:30 on 12/3 in JST: still 12/2 in UTC, but not counted for 12/2.
    text = (HYPOTHESIS_FIXTURE / "ledger-mixed.json").read_text(encoding="utf-8")
    mixed = json.loads(text)
    for edge in mixed["edges"]:
        edge["created_at"] = "2026-12-02T15:30:00+00:00"
        edge.pop("edge_id")
    root = _hypothesis_root(
        tmp_path, _hypothesis("hyp-9999-alpha", ["1001"]), _hypothesis("hyp-9999-beta", ["1001"]),
        ledger=json.dumps(mixed),
    )
    rows = [
        risk.build_index(root, day)["securities"]["1001"]["hypotheses"][0]
        for day in (date(2026, 12, 2), date(2026, 12, 3))
    ]
    assert all(row["evidence"] for row in rows), rows
    assert [row["evidence"]["supporting"] for row in rows] == [0, 1]


@pytest.mark.parametrize(
    "overrides",
    [{"statement": "x\ud800y"}, {"invalidation_conditions": ["\udfff"]}, {"extra-\ud800": 1}],
)
def test_unwritable_text_in_a_hypothesis_does_not_stop_the_index(tmp_path: Path, index: dict, overrides: dict) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-good", ["1001"]))
    bad = {**_hypothesis("hyp-bad", ["1002"]), **overrides}
    (root / risk.HYPOTHESES_DIR / "hyp-bad.json").write_text(json.dumps(bad), encoding="utf-8")
    out = tmp_path / "out.json"
    assert risk.main(["--root", str(root), "--output", str(out), "--as-of", AS_OF.isoformat()]) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["hypotheses_source"]["status"] == "UNKNOWN"
    assert "hyp-bad" in result["hypotheses_source"]["reason"]
    assert all(row["hypotheses"] == [] for row in result["securities"].values())
    assert _without_hypotheses(result) == _without_hypotheses(json.loads(json.dumps(index)))


def test_hypothesis_with_two_securities_appears_in_both(tmp_path: Path) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-pair", ["1001", "1002"]))
    securities = risk.build_index(root, AS_OF)["securities"]
    assert securities["1001"]["hypotheses"] == securities["1002"]["hypotheses"]
    assert [row["hypothesis_id"] for row in securities["1001"]["hypotheses"]] == ["hyp-pair"]


def test_security_with_only_a_hypothesis_appears_with_zero_evidence(tmp_path: Path, index: dict) -> None:
    assert "1777" not in index["securities"]
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-only", ["1777"]), _hypothesis("hyp-theme", []))
    result = risk.build_index(root, AS_OF)
    row = result["securities"]["1777"]
    assert [item["hypothesis_id"] for item in row["hypotheses"]] == ["hyp-only"]
    assert row["direct"] == row["indirect"] == row["upcoming"] == []
    assert row["coverage"] == index["source_coverage"]
    assert row["research_scope"]["relations"] == {"status": "NOT_CURATED", "count": 0, "source_status": "OK"}
    assert all(source["count"] == 0 for source in row["research_scope"]["direct_by_source"].values())
    # A hypothesis without a security belongs to no security.
    assert "hyp-theme" not in json.dumps(result)


def test_hypotheses_only_add_to_the_existing_output(tmp_path: Path, index: dict) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-a", ["1001"]))
    result = risk.build_index(root, AS_OF)
    # Compared as text: values and key order, so coverage / research_scope gain no key.
    assert json.dumps(_without_hypotheses(result)) == json.dumps(_without_hypotheses(index))


@pytest.mark.parametrize(
    "content, plain, expected",
    [
        (json.dumps({"schema": "investment-hypothesis-v1"}), "仮説ファイルの形式に問題があります", "missing required fields"),
        ("{broken", "仮説ファイルの形式に問題があります", "invalid JSON"),
        (b"\xff\xfe", "仮説ファイルを読み込めませんでした", "UnicodeDecodeError"),
    ],
)
def test_unreadable_hypothesis_file_is_unknown_not_none(tmp_path: Path, index: dict, content, plain: str, expected: str) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-good", ["1001"]))
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    (root / risk.HYPOTHESES_DIR / "hyp-bad.json").write_bytes(data)
    result = risk.build_index(root, AS_OF)
    assert result["hypotheses_source"]["status"] == "UNKNOWN"
    # #1424: Japanese for the reader first, the cause behind it.
    reason, detail = result["hypotheses_source"]["reason"].split("。詳細: ")
    assert reason == plain
    assert expected in detail
    assert str(tmp_path) not in json.dumps(result)
    assert all(row["hypotheses"] == [] for row in result["securities"].values())
    # Every other source is untouched.
    assert _without_hypotheses(result) == _without_hypotheses(index)


def test_missing_hypothesis_directory_is_unknown_and_empty_one_is_ok(tmp_path: Path, index: dict) -> None:
    # The shared fixture has no hypothesis directory.
    assert index["hypotheses_source"] == {"status": "UNKNOWN", "reason": "仮説のディレクトリがない"}
    assert risk.build_index(_hypothesis_root(tmp_path), AS_OF)["hypotheses_source"] == {"status": "OK"}


@pytest.mark.parametrize("ledger", [None, "{broken", "[]", json.dumps({"schema_version": 2})])
def test_broken_ledger_keeps_the_conditions(tmp_path: Path, ledger: str | None) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-a", ["1001"]), ledger=ledger)
    result = risk.build_index(root, AS_OF)
    assert result["hypotheses_source"] == {"status": "OK"}
    (row,) = result["securities"]["1001"]["hypotheses"]
    assert set(row) == HYPOTHESIS_KEYS | {"evidence_reason"}
    assert row["evidence"] is None
    assert row["evidence_reason"].startswith("仮説の台帳を読み込めない（詳細: ")
    assert row["invalidation_conditions"] == ["hyp-a が崩れる条件"]
    assert str(tmp_path) not in json.dumps(result)


def test_ledger_status_other_than_ok_is_not_zero_evidence(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        risk, "build_hypothesis_status", lambda *_, **__: {"status": "UNKNOWN", "reason": "r", "securities": {}}
    )
    (row,) = risk.build_index(
        _hypothesis_root(tmp_path, _hypothesis("hyp-a", ["1001"])), AS_OF
    )["securities"]["1001"]["hypotheses"]
    assert row["evidence"] is None
    assert "UNKNOWN" in row["evidence_reason"]


def test_who_proposed_a_hypothesis_is_not_emitted(tmp_path: Path) -> None:
    def keys(value):
        if isinstance(value, dict):
            for key, child in value.items():
                yield key
                yield from keys(child)
        elif isinstance(value, list):
            for child in value:
                yield from keys(child)

    result = risk.build_index(_hypothesis_root(tmp_path, _hypothesis("hyp-a", ["1001"])), AS_OF)
    assert result["securities"]["1001"]["hypotheses"]
    text = json.dumps(result)
    for marker in ("DISCOVERER-MARKER", "ORIGIN-MARKER", "DERIVED-MARKER"):
        assert marker not in text
    assert not {"discovery", "origin_ref", "derived_from", "revision_log", "score", "verdict"} & set(keys(result))


# ---------------------------------------------------------------- #1888 owner_summary

SUMMARY = {"conclusion": "合成の結論。", "caution": "合成の注意。", "next_check": "合成の次の確認。"}


def test_owner_summary_is_copied_unchanged_and_null_when_absent(tmp_path: Path) -> None:
    with_tailwind = {**SUMMARY, "tailwind": "合成の追い風。"}
    root = _hypothesis_root(
        tmp_path,
        _hypothesis("hyp-a", ["1001"], owner_summary=with_tailwind),
        _hypothesis("hyp-b", ["1001", "1002"], owner_summary=SUMMARY),
        _hypothesis("hyp-c", ["1002"]),
    )
    result = risk.build_index(root, AS_OF)
    assert result["hypotheses_source"] == {"status": "OK"}
    rows = {
        (code, row["hypothesis_id"]): row
        for code, security in result["securities"].items() for row in security["hypotheses"]
    }
    assert all(set(row) == HYPOTHESIS_KEYS for row in rows.values())
    # Same keys, same values, same order; nothing trimmed or added.
    assert json.dumps(rows[("1001", "hyp-a")]["owner_summary"]) == json.dumps(with_tailwind)
    assert rows[("1001", "hyp-b")]["owner_summary"] == rows[("1002", "hyp-b")]["owner_summary"] == SUMMARY
    # No tailwind in the file: no tailwind key in the index.
    assert "tailwind" not in rows[("1001", "hyp-b")]["owner_summary"]
    # No summary in the file: the key is there, with null ("none", not "could not read").
    assert rows[("1002", "hyp-c")]["owner_summary"] is None


def test_owner_summary_rows_are_not_shared_objects(tmp_path: Path) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-pair", ["1001", "1002"], owner_summary=SUMMARY))
    securities = risk.build_index(root, AS_OF)["securities"]
    first, second = securities["1001"]["hypotheses"][0], securities["1002"]["hypotheses"][0]
    assert first["owner_summary"] == second["owner_summary"]
    assert first["owner_summary"] is not second["owner_summary"]


def test_unwritable_text_in_an_owner_summary_does_not_stop_the_index(tmp_path: Path, index: dict) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-good", ["1001"], owner_summary=SUMMARY))
    bad = _hypothesis("hyp-bad", ["1002"], owner_summary={**SUMMARY, "caution": "x\ud800y"})
    (root / risk.HYPOTHESES_DIR / "hyp-bad.json").write_text(json.dumps(bad), encoding="utf-8")
    out = tmp_path / "out.json"
    assert risk.main(["--root", str(root), "--output", str(out), "--as-of", AS_OF.isoformat()]) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["hypotheses_source"]["status"] == "UNKNOWN"
    assert "hyp-bad" in result["hypotheses_source"]["reason"]
    assert all(row["hypotheses"] == [] for row in result["securities"].values())
    assert _without_hypotheses(result) == _without_hypotheses(json.loads(json.dumps(index)))


def test_owner_summary_only_adds_to_the_existing_output(tmp_path: Path, index: dict) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-a", ["1001"], owner_summary=SUMMARY))
    result = risk.build_index(root, AS_OF)
    assert json.dumps(_without_hypotheses(result)) == json.dumps(_without_hypotheses(index))
    (row,) = result["securities"]["1001"]["hypotheses"]
    # Every key up to owner_summary keeps its place; #1952 only appends after it.
    assert list(row)[: len(KEYS_BEFORE_1952)] == KEYS_BEFORE_1952


def test_real_hypotheses_reach_their_securities() -> None:
    result = risk.build_index(REPO, AS_OF)
    assert result["hypotheses_source"] == {"status": "OK"}
    shipped = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((REPO / risk.HYPOTHESES_DIR).glob("*.json"))
    ]
    assert shipped
    for hyp in shipped:
        for code in hyp["security_codes"]:
            (row,) = [
                item for item in result["securities"][code]["hypotheses"]
                if item["hypothesis_id"] == hyp["hypothesis_id"]
            ]
            for key in ("statement", "must_happen", "invalidation_conditions"):
                assert row[key] == hyp[key]
            assert row["owner_summary"] == hyp.get("owner_summary")
            assert row["leading_indicators"] == hyp["leading_indicators"]
            assert row["checkpoints"] == hyp.get("checkpoints")
            assert row["evidence"] is not None


# ---------------------------------------------------------------- #1952 leading_indicators / checkpoints

INDICATORS = ["合成の先行指標その2。", "合成の先行指標その1。", "合成の先行指標その1。"]
CHECKPOINTS = ["2027-02 合成の確認点。", "合成の確認点（日付なし）。"]


def test_indicators_and_checkpoints_are_copied_unchanged(tmp_path: Path) -> None:
    root = _hypothesis_root(
        tmp_path,
        _hypothesis("hyp-a", ["1001", "1002"], leading_indicators=INDICATORS, checkpoints=CHECKPOINTS),
        _hypothesis("hyp-b", ["1001"], leading_indicators=[]),
        _hypothesis("hyp-c", ["1002"], checkpoints=[]),
    )
    result = risk.build_index(root, AS_OF)
    assert result["hypotheses_source"] == {"status": "OK"}
    rows = {
        (code, row["hypothesis_id"]): row
        for code, security in result["securities"].items() for row in security["hypotheses"]
    }
    assert len(rows) == 4
    assert all(set(row) == HYPOTHESIS_KEYS for row in rows.values())
    # Same values, same order, duplicates kept: nothing trimmed, sorted or merged.
    for code in ("1001", "1002"):
        assert json.dumps(rows[(code, "hyp-a")]["leading_indicators"]) == json.dumps(INDICATORS)
        assert json.dumps(rows[(code, "hyp-a")]["checkpoints"]) == json.dumps(CHECKPOINTS)
    # Two rows of one hypothesis do not share list objects.
    assert rows[("1001", "hyp-a")]["checkpoints"] is not rows[("1002", "hyp-a")]["checkpoints"]
    # An empty leading_indicators stays an empty list ("not set yet"), never filled in.
    assert rows[("1001", "hyp-b")]["leading_indicators"] == []
    # No checkpoints in the file: the key is there with null; an empty list stays empty.
    assert rows[("1001", "hyp-b")]["checkpoints"] is None
    assert rows[("1002", "hyp-c")]["checkpoints"] == []
    assert rows[("1002", "hyp-c")]["leading_indicators"] == ["synthetic indicator"]


@pytest.mark.parametrize("field", ["leading_indicators", "checkpoints"])
def test_unwritable_text_in_indicators_or_checkpoints_does_not_stop_the_index(
    tmp_path: Path, index: dict, field: str
) -> None:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-good", ["1001"], checkpoints=CHECKPOINTS))
    bad = _hypothesis("hyp-bad", ["1002"], **{field: ["ok", "x\ud800y"]})
    (root / risk.HYPOTHESES_DIR / "hyp-bad.json").write_text(json.dumps(bad), encoding="utf-8")
    out = tmp_path / "out.json"
    assert risk.main(["--root", str(root), "--output", str(out), "--as-of", AS_OF.isoformat()]) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["hypotheses_source"]["status"] == "UNKNOWN"
    assert "hyp-bad" in result["hypotheses_source"]["reason"]
    assert all(row["hypotheses"] == [] for row in result["securities"].values())
    assert _without_hypotheses(result) == _without_hypotheses(json.loads(json.dumps(index)))


def test_indicators_and_checkpoints_only_add_to_the_existing_output(tmp_path: Path, index: dict) -> None:
    root = _hypothesis_root(
        tmp_path,
        _hypothesis("hyp-a", ["1001"], checkpoints=CHECKPOINTS),
        _hypothesis("hyp-b", ["1001", "1002"]),
    )
    result = risk.build_index(root, AS_OF)
    assert json.dumps(_without_hypotheses(result)) == json.dumps(_without_hypotheses(index))
    for security in result["securities"].values():
        for row in security["hypotheses"]:
            assert list(row) == KEYS_BEFORE_1952 + ["leading_indicators", "checkpoints"]


# ---------------------------------------------------------------- #1431 observations

def _source(name: str, published: str, publisher: str = "合成通信", **overrides) -> dict:
    ref = overrides.pop("ref", f"https://example.com/{name}")
    return {
        "source_id": deterministic_source_id(
            source_type="NEWS", publisher=publisher, published_at=published, canonical_ref=ref,
            content_hash=overrides.get("content_hash")),
        "source_type": "NEWS", "publisher": publisher, "published_at": published, "observed_at": published,
        "canonical_ref": ref, "content_hash": None, "authority": "SECONDARY", "status": "CURRENT", **overrides,
    }


def _edge(origin: str, relation: str = "SUPPORTS", note: str | None = None, *, to: str = "hyp-a",
          created: str = "2026-12-08T00:00:00+00:00") -> dict:
    return {"from": origin, "to": to, "relation": relation, "created_at": created, "actor": "RESEARCH", "note": note}


def _ledger(sources: list[dict], edges: list[dict], facts: list[dict] = ()) -> str:
    return json.dumps({"schema_version": 1, "sources": sources, "facts": list(facts), "edges": edges})


def _evidence(tmp_path: Path, ledger: str, as_of: date = AS_OF) -> dict:
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-a", ["1001"]), ledger=ledger)
    (row,) = risk.build_index(root, as_of)["securities"]["1001"]["hypotheses"]
    assert row["evidence"] is not None, row
    for stance in ("supporting", "contradicting"):
        listed = [item for item in row["evidence"]["observations"] if item["stance"] == stance]
        assert len(listed) == row["evidence"][stance]
    return row["evidence"]


def test_no_observation_is_an_empty_list(tmp_path: Path) -> None:
    assert _evidence(tmp_path, EMPTY_LEDGER)["observations"] == []


def test_observations_carry_what_when_and_source(tmp_path: Path) -> None:
    src = _source("ir", "2026-11-05T14:59:59+00:00", publisher="合成工業")
    (item,) = _evidence(tmp_path, _ledger([src], [_edge(src["source_id"], note="受注 +30%")]))["observations"]
    assert item == {
        "stance": "supporting", "relations": ["SUPPORTS"], "publisher": "合成工業",
        "published_date": "2026-11-05", "url": "https://example.com/ir", "note": "受注 +30%",
    }


def test_observation_date_is_the_jst_day_like_the_latest_date(tmp_path: Path) -> None:
    src = _source("late", "2026-12-01T15:30:00+00:00")  # 00:30 on 12/2 in JST
    evidence = _evidence(tmp_path, _ledger([src], [_edge(src["source_id"])]))
    assert evidence["observations"][0]["published_date"] == "2026-12-02" == evidence["latest_observation_date"]
    assert evidence["observations"][0]["note"] is None


@pytest.mark.parametrize("relations", [["CHALLENGES"], ["INVALIDATES"], ["CHALLENGES", "INVALIDATES"]])
def test_only_contradicting_observations(tmp_path: Path, relations: list[str]) -> None:
    src = _source("bad", "2026-12-01T00:00:00+00:00")
    edges = [_edge(src["source_id"], relation, f"n-{relation}") for relation in relations]
    (item,) = _evidence(tmp_path, _ledger([src], edges))["observations"]
    assert (item["stance"], item["relations"]) == ("contradicting", relations)
    assert item["note"].split("\n") == [f"n-{relation}" for relation in relations]


def test_observations_are_newest_first_whatever_the_stance(tmp_path: Path) -> None:
    # Offsets on purpose: compared as instants, not as text.
    stamps = ["2026-12-01T00:00:00+00:00", "2026-12-05T08:00:00+09:00", "2026-12-04T23:30:00+00:00",
              "2026-11-01T00:00:00+00:00", "2026-12-07T00:00:00+00:00"]
    sources = [_source(f"s{i}", stamp) for i, stamp in enumerate(stamps)]
    relations = ["SUPPORTS", "SUPPORTS", "CHALLENGES", "INVALIDATES", "SUPPORTS"]
    edges = [_edge(src["source_id"], rel) for src, rel in zip(sources, relations)]
    items = _evidence(tmp_path, _ledger(sources, edges))["observations"]
    assert [item["url"][-2:] for item in items] == ["s4", "s2", "s1", "s0", "s3"]
    assert [item["stance"][0] for item in items] == ["s", "c", "s", "s", "c"]


def test_contradicting_comes_first_on_the_same_instant(tmp_path: Path) -> None:
    # #1436: publisher, URL and ledger order would all put the supporting one first.
    same = "2026-12-01T00:00:00+00:00"
    good, bad = _source("a", same, publisher="A"), _source("z", "2026-12-01T09:00:00+09:00", publisher="Z")
    both = _source("m", same, publisher="M")
    edges = [_edge(good["source_id"]), _edge(both["source_id"]), _edge(bad["source_id"], "CHALLENGES"),
             _edge(both["source_id"], "INVALIDATES")]
    items = _evidence(tmp_path, _ledger([good, both, bad], edges))["observations"]
    assert [(item["stance"][0], item["publisher"]) for item in items] == [("c", "M"), ("c", "Z"), ("s", "A"), ("s", "M")]


def test_same_article_in_both_stances_keeps_each_note_apart(tmp_path: Path) -> None:
    src = _source("both", "2026-12-01T00:00:00+00:00")
    evidence = _evidence(tmp_path, _ledger([src], [
        _edge(src["source_id"], "SUPPORTS", "良い面"), _edge(src["source_id"], "CHALLENGES", "悪い面"),
    ]))
    assert evidence["evidence_state"] == "CONFLICT"
    assert {item["stance"]: item["note"] for item in evidence["observations"]} == {
        "supporting": "良い面", "contradicting": "悪い面"}


def test_every_note_on_one_article_is_kept_and_facts_count_as_their_source(tmp_path: Path) -> None:
    first = _source("same", "2026-12-01T00:00:00+00:00")
    second = _source("same", "2026-12-02T00:00:00+00:00")  # the same article served again
    fact = {"source_id": first["source_id"], "entity_type": "COMPANY", "entity_id": "1001", "field": "orders",
            "value": 1, "unit": None, "period": "FY2027", "as_of": "2026-12-01", "locator": None,
            "confidence": "HIGH"}
    identity = ("source_id", "entity_type", "entity_id", "field", "period")
    fact["fact_id"] = deterministic_fact_id(**{key: fact[key] for key in identity})
    edges = [
        _edge(second["source_id"], note="三", created="2026-12-07T00:00:00+00:00"),
        _edge(first["source_id"], note="一", created="2026-12-05T00:00:00+00:00"),
        _edge(fact["fact_id"], note="二", created="2026-12-06T00:00:00+00:00"),
    ]
    (item,) = _evidence(tmp_path, _ledger([first, second], edges, [fact]))["observations"]
    assert item["note"] == "一\n二\n三"
    assert item["published_date"] == "2026-12-01"
    repeated = [{**edge, "note": "同じ"} for edge in edges]
    (item,) = _evidence(tmp_path / "again", _ledger([first, second], repeated, [fact]))["observations"]
    assert item["note"] == "同じ"


def test_only_counted_observations_are_listed(tmp_path: Path) -> None:
    good = _source("good", "2026-12-01T00:00:00+00:00")
    future = _source("future", "2026-12-20T00:00:00+00:00")
    retracted = _source("gone", "2026-12-02T00:00:00+00:00", status="SUPERSEDED")
    edges = [
        _edge(good["source_id"], note="数える"),
        # Classified after as_of on an article that is listed: neither listed nor leaked as a note.
        _edge(good["source_id"], "CHALLENGES", "まだ分類前", created="2026-12-20T00:00:00+00:00"),
        _edge(good["source_id"], "INVALIDATES", "ほかの仮説", to="hyp-b"),
        _edge(good["source_id"], "DERIVED_FROM", "分類なし"),
        _edge(future["source_id"], note="未来"), _edge(retracted["source_id"], note="取り下げ"),
    ]
    root = _hypothesis_root(
        tmp_path, _hypothesis("hyp-a", ["1001"]), _hypothesis("hyp-b", ["1002"]),
        ledger=_ledger([good, future, retracted], edges),
    )
    securities = risk.build_index(root, AS_OF)["securities"]
    (a,), (b,) = securities["1001"]["hypotheses"], securities["1002"]["hypotheses"]
    assert [(i["stance"], i["note"]) for i in a["evidence"]["observations"]] == [("supporting", "数える")]
    assert [(i["stance"], i["note"]) for i in b["evidence"]["observations"]] == [("contradicting", "ほかの仮説")]


def test_a_later_note_is_not_shown_before_it_was_written(tmp_path: Path) -> None:
    # The same source, first challenging and then invalidating: one observation, two notes.
    src = _source("same", "2026-12-01T00:00:00+00:00")
    ledger = _ledger([src], [
        _edge(src["source_id"], "CHALLENGES", "先"),
        _edge(src["source_id"], "INVALIDATES", "後", created="2026-12-20T00:00:00+00:00"),
    ])
    assert _evidence(tmp_path / "a", ledger)["observations"][0]["note"] == "先"
    assert _evidence(tmp_path / "b", ledger, date(2026, 12, 20))["observations"][0]["note"] == "先\n後"


def test_unwritable_note_costs_the_ledger_only(tmp_path: Path) -> None:
    src = _source("x", "2026-12-01T00:00:00+00:00")
    root = _hypothesis_root(tmp_path, _hypothesis("hyp-a", ["1001"]),
                            ledger=_ledger([src], [_edge(src["source_id"], note="x\ud800")]))
    result = risk.build_index(root, AS_OF)
    assert result["hypotheses_source"] == {"status": "OK"}
    (row,) = result["securities"]["1001"]["hypotheses"]
    assert row["evidence"] is None and "UnicodeEncodeError" in row["evidence_reason"]
    assert row["invalidation_conditions"]


def test_list_that_disagrees_with_the_counts_is_not_emitted(tmp_path: Path, monkeypatch) -> None:
    src = _source("x", "2026-12-01T00:00:00+00:00")
    monkeypatch.setattr(risk, "_hypothesis_observations", lambda *_: {"hyp-a": []})
    (row,) = risk.build_index(
        _hypothesis_root(tmp_path, _hypothesis("hyp-a", ["1001"]), ledger=_ledger([src], [_edge(src["source_id"])])), AS_OF
    )["securities"]["1001"]["hypotheses"]
    assert row["evidence"] is None and row["evidence_reason"]


# ---------------------------------------------------------------- #1395 S-DR discovery registry

DISCOVERY_SCHEMA = REPO / "data" / "contracts" / "discovery-registry-v1.schema.json"
DISCOVERY_REGISTRY = REPO / "data" / "research" / "discovery-registry.json"


def _discovery(code: str, **overrides) -> dict:
    row = {
        "code": code,
        "name": f"発掘{code}",
        "discovered_at": "2026-12-17",
        "discovered_by": "DISCOVERER-MARKER",
        "origin_ref": f"https://example.com/issues/{code}",
        "research_state": "RESEARCH_ONLY",
        "note": "合成の補足",
    }
    row.update(overrides)
    return row


def _discovery_root(tmp_path: Path, rows: list | None = None, raw: str | None = None) -> Path:
    root = tmp_path / "discovery"
    shutil.copytree(FIXTURE, root)
    path = root / risk.DISCOVERY_REGISTRY_PATH
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    elif rows is not None:
        payload = {"schema": "discovery-registry-v1", "schema_version": 1, "updated_at": "2026-12-20", "discoveries": rows}
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return root


def _without_discovery(index: dict) -> dict:
    """The index with everything the registry adds taken out."""
    copy = json.loads(json.dumps(index))
    copy.pop("discovery_registry")
    for row in copy["securities"].values():
        row.pop("discovery_records")
        row["research_scope"].pop("discovery_status")
    return copy


def test_registry_only_security_gets_a_row_marked_discovered_only(tmp_path: Path) -> None:
    result = risk.build_index(_discovery_root(tmp_path, [_discovery("7001")]), AS_OF)
    row = result["securities"]["7001"]
    assert row["name"] == "発掘7001"
    # Population only: no evidence is made up from the registry.
    assert (row["direct"], row["indirect"], row["upcoming"], row["relations"], row["hypotheses"]) == ([], [], [], [], [])
    assert row["research_scope"]["discovery_status"] == {"status": "DISCOVERED_ONLY", "count": 1}
    # The usual scope still says why nothing is shown (never "no risk").
    assert row["research_scope"]["relations"]["status"] == "NOT_CURATED"
    assert row["discovery_records"] == [{
        "name": "発掘7001", "research_state": "RESEARCH_ONLY", "discovered_at": "2026-12-17",
        "origin_url": "https://example.com/issues/7001", "note": "合成の補足",
    }]
    assert result["discovery_registry"] == {
        "status": "OK", "path": risk.DISCOVERY_REGISTRY_PATH, "updated_at": "2026-12-20",
        "loaded": 1, "excluded": {"missing_origin_ref": 0, "invalid": 0},
    }


def test_who_discovered_a_security_is_not_emitted(tmp_path: Path) -> None:
    result = risk.build_index(_discovery_root(tmp_path, [_discovery("7001"), _discovery("1001")]), AS_OF)
    assert "DISCOVERER-MARKER" not in json.dumps(result, ensure_ascii=False)


def test_registry_does_not_change_securities_that_already_have_rows(tmp_path: Path, index: dict) -> None:
    root = _discovery_root(tmp_path, [_discovery("1001", name="台帳の名前"), _discovery("1004")])
    result = risk.build_index(root, AS_OF)
    # Securities already in the index stay exactly as they were. The only
    # addition is a name for a security no other record names (1004).
    before = _without_discovery(index)
    after = _without_discovery(result)
    assert before["securities"]["1004"]["name"] is None
    assert after["securities"]["1004"]["name"] == "発掘1004"
    after["securities"]["1004"]["name"] = None
    assert after == before
    # A name from an evidence record is never replaced by the registry's.
    assert result["securities"]["1001"]["name"] == "合成A"
    for code in ("1001", "1004"):
        assert result["securities"][code]["research_scope"]["discovery_status"] == {"status": "LISTED", "count": 1}
        assert len(result["securities"][code]["discovery_records"]) == 1
    assert result["securities"]["1002"]["research_scope"]["discovery_status"] == {"status": "NOT_LISTED", "count": 0}
    assert result["securities"]["1002"]["discovery_records"] == []


@pytest.mark.parametrize("raw", [None, "{not json", json.dumps({"discoveries": []}), json.dumps(
    {"schema": "discovery-registry-v1", "schema_version": 1, "discoveries": {}}), json.dumps(
    {"schema": "discovery-registry-v1", "schema_version": 2, "discoveries": []}), json.dumps(
    {"schema": "discovery-registry-v1", "discoveries": []}), json.dumps(
    {"schema": "discovery-registry-v1", "schema_version": True, "discoveries": []})])
def test_unreadable_registry_is_unknown_and_changes_nothing_else(tmp_path: Path, index: dict, raw: str | None) -> None:
    root = _discovery_root(tmp_path, raw=raw)
    result = risk.build_index(root, AS_OF)
    source = result["discovery_registry"]
    assert source["status"] == "UNKNOWN"
    assert source["reason"]
    assert source["loaded"] == 0
    for row in result["securities"].values():
        assert row["research_scope"]["discovery_status"]["status"] == "UNKNOWN"
        assert row["research_scope"]["discovery_status"]["count"] is None
        assert row["discovery_records"] == []
    assert _without_discovery(result) == _without_discovery(index)


def test_registry_rows_without_origin_or_with_bad_values_are_excluded_and_counted(tmp_path: Path) -> None:
    rows = [
        _discovery("7001"),
        _discovery("7002", origin_ref=None),
        _discovery("7003", origin_ref="#1618"),
        _discovery("7004", origin_ref="javascript:alert(1)"),
        _discovery("7005", research_state="BUY"),
        _discovery("70056"),
        _discovery("7007", discovered_at="2026-02-30"),
        _discovery("7008", discovered_at="2026-12-17T00:00:00Z"),
        _discovery("7009", name=" "),
        _discovery("7010", discovered_by=""),
        _discovery("7011", note=3),
        "not a row",
    ]
    result = risk.build_index(_discovery_root(tmp_path, rows), AS_OF)
    assert result["discovery_registry"]["loaded"] == 1
    assert result["discovery_registry"]["excluded"] == {"missing_origin_ref": 3, "invalid": 8}
    codes = set(result["securities"])
    assert "7001" in codes
    assert not {"7002", "7003", "7004", "7005", "7007", "7008", "7009", "7010", "7011"} & codes


def test_several_rows_for_one_security_are_kept_newest_first(tmp_path: Path) -> None:
    rows = [
        _discovery("7001", discovered_at="2026-11-01", research_state="WATCH", note=None),
        _discovery("7001", discovered_at="2026-12-01", research_state="HYPOTHESIS", note="  "),
    ]
    row = risk.build_index(_discovery_root(tmp_path, rows), AS_OF)["securities"]["7001"]
    assert [r["discovered_at"] for r in row["discovery_records"]] == ["2026-12-01", "2026-11-01"]
    assert [r["note"] for r in row["discovery_records"]] == [None, None]
    assert row["research_scope"]["discovery_status"] == {"status": "DISCOVERED_ONLY", "count": 2}


def test_fixture_without_registry_says_unknown(index: dict) -> None:
    assert index["discovery_registry"]["status"] == "UNKNOWN"
    assert index["discovery_registry"]["reason"] == "発掘台帳: ファイルがない"
    assert {row["research_scope"]["discovery_status"]["status"] for row in index["securities"].values()} == {"UNKNOWN"}


def test_shipped_registry_matches_its_contract_and_loads_every_row() -> None:
    schema = json.loads(DISCOVERY_SCHEMA.read_text(encoding="utf-8"))
    data = json.loads(DISCOVERY_REGISTRY.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(data, schema, format_checker=jsonschema.FormatChecker())
    by_code, source = risk._load_discoveries(REPO)
    assert source["status"] == "OK"
    assert source["loaded"] == len(data["discoveries"])
    assert source["excluded"] == {"missing_origin_ref": 0, "invalid": 0}
    # Every row the contract accepts is also accepted by the read model, and vice versa.
    assert sum(len(rows) for rows in by_code.values()) == len(data["discoveries"])


def test_shipped_registry_with_keys_outside_the_contract_is_rejected() -> None:
    # #1690 (❤️レイ P3-2): the shipped registry passes its schema, and the same registry with one key the
    # contract does not name (top level or in a row) does not.
    schema = json.loads(DISCOVERY_SCHEMA.read_text(encoding="utf-8"))
    data = json.loads(DISCOVERY_REGISTRY.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    assert validator.is_valid(data)
    assert data["discoveries"], "the shipped registry has rows"
    assert not validator.is_valid({**data, "owner_note": "x"})
    rows = [dict(row) for row in data["discoveries"]]
    rows[0]["verdict"] = "BUY"
    assert not validator.is_valid({**data, "discoveries": rows})


def test_contract_rejects_rows_the_read_model_excludes() -> None:
    schema = json.loads(DISCOVERY_SCHEMA.read_text(encoding="utf-8"))
    base = {"schema": "discovery-registry-v1", "schema_version": 1, "discoveries": []}
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    good = _discovery("7001")
    assert validator.is_valid({**base, "discoveries": [good]})
    for bad in (
        _discovery("7001", origin_ref="#1618"),
        _discovery("7001", research_state="BUY"),
        _discovery("70011"),
        _discovery("7001", discovered_at="2026-12-17T00:00:00Z"),
        {k: v for k, v in good.items() if k != "origin_ref"},
        {**good, "score": 1},
    ):
        assert not validator.is_valid({**base, "discoveries": [bad]}), bad


# ---------------------------------------------------------------- #1860 research feed (synthetic only)

def _flash(rid: str, tickers: list[str], published: str, **overrides) -> dict:
    """One read-model item (docs/platform/research-feed-v1.md §5), synthetic."""
    item = {
        "research_id": rid, "revision": 1, "tickers": tickers, "theme": "合成テーマ", "author": "合成担当",
        "source_url": f"https://example.com/feed/{rid}", "event_as_of": "2026-12-01T09:00:00+09:00",
        "recorded_at": "2026-12-02T09:00:00+09:00", "feed_published_at": published, "status": "flash",
        "importance": "normal", "summary": f"{rid} の要約", "hypothesis_impact": None, "open_questions": [],
        "formal_links": [], "age_days": 7, "history": [], "supersedes": None, "warnings": [],
    }
    item.update(overrides)
    return item


def _read_model(items: list[dict], **overrides) -> dict:
    model = {"schema": "research-feed-read-model-v1", "entry_schema": "research-feed-v1", "doc": "x",
             "generated_at": "2026-12-09T10:00:00+09:00",
             "counts": {"input": len(items), "items": len(items), "rejected": 0, "duplicates": 0},
             "items": items, "rejected": []}
    model.update(overrides)
    return model


def _write_model(tmp_path: Path, data, name: str = "read-model.json") -> Path:
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


FEED_ITEMS = [  # already newest first, as the read model is
    _flash("rf-7", ["1001"], "2026-12-08T12:00:00Z", status="retracted", revision=3),
    _flash("rf-6", ["1001", "1003"], "2026-12-08T11:00:00Z", status="corrected", revision=2,
           hypothesis_impact="影響の合成", open_questions=["未確認の合成"]),
    _flash("rf-5", ["1001"], "2026-12-08T10:00:00Z"),
    _flash("rf-4", ["1001", "1001"], "2026-12-08T09:00:00Z"),
    _flash("rf-3", ["1001"], "2026-12-08T08:00:00Z", importance="high"),
    _flash("rf-2", ["1001"], "2026-12-08T07:00:00Z"),  # 6th for 1001 -> cut
    _flash("rf-1", ["9998"], "2026-12-08T06:00:00Z"),  # names no indexed security
    _flash("rf-0", [], "2026-12-08T05:00:00Z"),
]


def test_research_feed_copies_matching_items_newest_first_up_to_five(tmp_path: Path) -> None:
    result = risk.build_index(FIXTURE, AS_OF, _write_model(tmp_path, _read_model(FEED_ITEMS)))
    assert result["research_feed_source"] == {
        "status": "OK", "generated_at": "2026-12-09T10:00:00+09:00", "reason": None, "skipped_tickers": 0}
    rows = result["securities"]["1001"]["research_feed"]
    # Read model order kept, the duplicated ticker counted once, at most 5.
    assert [r["research_id"] for r in rows] == ["rf-7", "rf-6", "rf-5", "rf-4", "rf-3"]
    assert len(rows) == risk.RESEARCH_FEED_MAX_PER_SECURITY == 5
    # Exactly the contract's keys, values copied as they are.
    source = FEED_ITEMS[1]
    assert set(rows[1]) == set(risk.RESEARCH_FEED_EMITTED_KEYS)
    assert rows[1] == {key: source[key] for key in risk.RESEARCH_FEED_EMITTED_KEYS}
    assert (rows[0]["status"], rows[0]["revision"], rows[1]["status"]) == ("retracted", 3, "corrected")
    assert rows[4]["importance"] == "high"
    # Several securities: the same item is listed under each.
    assert [r["research_id"] for r in result["securities"]["1003"]["research_feed"]] == ["rf-6"]
    # A security without a flash: an empty list (the read model was read).
    assert result["securities"]["1002"]["research_feed"] == []
    # #1877 (changed from #1860): a security named only by a flash is added so that it can be
    # looked up, marked feed_only; it is still not evidence (see the feed_only tests below).
    assert result["securities"]["9998"]["research_scope"]["feed_only"] is True
    assert [r["research_id"] for r in result["securities"]["9998"]["research_feed"]] == ["rf-1"]


def test_research_feed_rows_are_copies(tmp_path: Path) -> None:
    result = risk.build_index(FIXTURE, AS_OF, _write_model(tmp_path, _read_model(FEED_ITEMS)))
    a = result["securities"]["1001"]["research_feed"][1]
    b = result["securities"]["1003"]["research_feed"][0]
    a["open_questions"].append("x")
    assert b["open_questions"] == ["未確認の合成"]


def test_research_feed_not_provided(index: dict) -> None:
    assert index["research_feed_source"] == {"status": "NOT_PROVIDED", "generated_at": None, "reason": None}
    assert all(row["research_feed"] is None for row in index["securities"].values())


@pytest.mark.parametrize("data, reason", [
    (None, "研究速報の read model: ファイルがない"),
    ("{not json", "研究速報の read model: 読み込めない（JSONDecodeError）"),
    (_read_model([], schema="research-feed-v1"), "研究速報の read model の形式が契約と違う"),
    ([], "研究速報の read model の形式が契約と違う"),
    ({**_read_model([]), "items": {"a": 1}}, "研究速報の read model の形式が契約と違う"),
    (_read_model([], generated_at=123), "研究速報の read model の形式が契約と違う"),
    (_read_model([_flash("rf-a", "1001", "2026-12-08T00:00:00Z")]), "研究速報の read model の項目の形式が契約と違う"),
    (_read_model([_flash("rf-a", ["1001"], None)]), "研究速報の read model の項目の形式が契約と違う"),
    (_read_model([_flash("rf-a", ["1001"], "2026-12-08T00:00:00Z"), "x"]), "研究速報の read model の項目の形式が契約と違う"),
])
def test_research_feed_unavailable_never_reads_as_zero(tmp_path: Path, data, reason: str) -> None:
    path = tmp_path / "missing.json" if data is None else _write_model(tmp_path, data)
    result = risk.build_index(FIXTURE, AS_OF, path)
    assert result["research_feed_source"] == {"status": "UNAVAILABLE", "generated_at": None, "reason": reason}
    assert str(tmp_path) not in json.dumps(result, ensure_ascii=False)
    # null, not [] (never "0 flashes" for "could not read").
    assert all(row["research_feed"] is None for row in result["securities"].values())


def _without_research_feed(index: dict) -> dict:
    copy = json.loads(json.dumps(index))
    copy.pop("research_feed_source")
    for row in copy["securities"].values():
        row.pop("research_feed")
    return copy


def _without_feed_only(index: dict) -> dict:
    copy = json.loads(json.dumps(index))
    copy["securities"] = {code: row for code, row in copy["securities"].items()
                          if not row["research_scope"]["feed_only"]}
    return copy


def test_research_feed_changes_nothing_else(tmp_path: Path, index: dict) -> None:
    # Flashes are not evidence: direct / indirect / upcoming / coverage / research_scope / hypotheses
    # and every count stay the same with and without the read model. #1877: the only other change
    # is the feed-only securities that are added (and nothing else is).
    with_feed = risk.build_index(FIXTURE, AS_OF, _write_model(tmp_path, _read_model(FEED_ITEMS)))
    assert with_feed["securities"]["1001"]["research_feed"]
    assert set(with_feed["securities"]) - set(index["securities"]) == {"9998"}
    assert _without_research_feed(_without_feed_only(with_feed)) == _without_research_feed(index)


def test_cli_research_feed_option(tmp_path: Path) -> None:
    out = tmp_path / "index.json"
    model = _write_model(tmp_path, _read_model(FEED_ITEMS))
    assert risk.main(["--output", str(out), "--as-of", AS_OF.isoformat(), "--root", str(FIXTURE),
                      "--research-feed", str(model)]) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["research_feed_source"]["status"] == "OK"
    assert len(result["securities"]["1001"]["research_feed"]) == 5
    # A missing file does not fail the build.
    assert risk.main(["--output", str(out), "--as-of", AS_OF.isoformat(), "--root", str(FIXTURE),
                      "--research-feed", str(tmp_path / "none.json")]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["research_feed_source"]["status"] == "UNAVAILABLE"


# ---------------------------------------------------------------- #1877 feed-only securities (synthetic only)

FEED_ONLY_ITEMS = [  # newest first
    _flash("rf-c", ["7777", "NVDA", "1001"], "2026-12-08T12:00:00Z"),
    _flash("rf-b", ["7777", "NVDA", "4063.T"], "2026-12-08T11:00:00Z"),
    _flash("rf-a", ["8888", "8888", "285a"], "2026-12-08T10:00:00Z"),
]


def _feed_only_index(tmp_path: Path, items=FEED_ONLY_ITEMS) -> dict:
    return risk.build_index(FIXTURE, AS_OF, _write_model(tmp_path, _read_model(items)))


def test_feed_only_security_is_added_and_marked(tmp_path: Path, index: dict) -> None:
    result = _feed_only_index(tmp_path)
    assert set(result["securities"]) - set(index["securities"]) == {"7777", "8888"}
    for code, ids in (("7777", ["rf-c", "rf-b"]), ("8888", ["rf-a"])):
        row = result["securities"][code]
        assert row["research_scope"]["feed_only"] is True
        assert [r["research_id"] for r in row["research_feed"]] == ids
        # Nothing else is filled in: no name is guessed, no evidence is made from a flash.
        assert row["name"] is None
        for key in ("direct", "indirect", "upcoming", "relations", "hypotheses", "discovery_records"):
            assert row[key] == [], key
        # coverage keeps the state of every source, as for any other security.
        assert set(row["coverage"]) == set(result["source_coverage"])


def test_feed_only_is_false_for_a_security_named_by_another_source(tmp_path: Path, index: dict) -> None:
    result = _feed_only_index(tmp_path)
    assert result["securities"]["1001"]["research_feed"]  # 1001 has a flash and other records
    assert result["securities"]["1001"]["research_scope"]["feed_only"] is False
    assert all(row["research_scope"]["feed_only"] is False
               for code, row in result["securities"].items() if code not in {"7777", "8888"})
    # Without a read model too, every security says false (none was added by a flash).
    assert all(row["research_scope"]["feed_only"] is False for row in index["securities"].values())


def test_feed_only_ticker_that_is_not_a_security_code_is_skipped_and_counted(tmp_path: Path) -> None:
    result = _feed_only_index(tmp_path)
    for ticker in ("NVDA", "4063.T", "285a"):
        assert ticker not in result["securities"]
    # Distinct: NVDA is named twice and counted once.
    assert result["research_feed_source"]["skipped_tickers"] == 3
    assert risk.build_index(FIXTURE, AS_OF, _write_model(tmp_path, _read_model([])))[
        "research_feed_source"]["skipped_tickers"] == 0


def test_feed_only_adds_nothing_when_not_provided_or_unavailable(tmp_path: Path, index: dict) -> None:
    for result in (index, risk.build_index(FIXTURE, AS_OF, tmp_path / "none.json"),
                   risk.build_index(FIXTURE, AS_OF, _write_model(tmp_path, "{not json"))):
        assert "7777" not in result["securities"]
        assert set(result["securities"]) == set(index["securities"])
        assert "skipped_tickers" not in result["research_feed_source"]


def test_feed_only_keeps_every_existing_security_exactly_the_same(tmp_path: Path, index: dict) -> None:
    # AC2: with and without the read model, the securities that were already there are identical
    # (apart from the research_feed copy itself), and so are the counts and the freshness.
    result = _feed_only_index(tmp_path)
    assert _without_research_feed(_without_feed_only(result)) == _without_research_feed(index)
    assert len(_without_feed_only(result)["securities"]) == len(index["securities"])


# ---------------------------------------------------------------- #1967 security_checks

def _check(code: str, result: str, checked_at: str = "2026-12-08T10:00:00+09:00", **extra) -> dict:
    return {"code": code, "result": result, "checked_at": checked_at,
            "source_url": f"https://example.com/{code}-ir-calendar", **extra}


def _checks_index(tmp_path: Path, checks: object, as_of: date = AS_OF) -> dict:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.EVENTS_DIR / "earnings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "security_checks" not in data
    data["security_checks"] = checks
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return risk.build_index(root, as_of)


_CHECK_KEYS = ("security_checks_valid", "security_checks_invalid", "security_checks_error")


def _without_checks(result: dict) -> dict:
    """The index with every #1967 key taken back out (nothing else touched)."""
    result = json.loads(json.dumps(result))
    for row in result["source_coverage"].values():
        for key in _CHECK_KEYS:
            row.pop(key, None)
    for security in result["securities"].values():
        for row in security["coverage"].values():
            row.pop("security_check", None)
            for key in _CHECK_KEYS:
                row.pop(key, None)
    return result


def test_each_check_result_reaches_the_security_row(tmp_path: Path) -> None:
    checks = [
        _check("1001", "DATE_POSTED"),
        _check("1002", "DATE_NOT_POSTED", note="IR カレンダーに Q3 の日付なし"),
        _check("1003", "UNREACHABLE", checked_at="2026-12-08T01:00:00Z"),
    ]
    result = _checks_index(tmp_path, checks)
    source = "events:earnings"
    for code, expected in (("1001", "DATE_POSTED"), ("1002", "DATE_NOT_POSTED"), ("1003", "UNREACHABLE")):
        check = result["securities"][code]["coverage"][source]["security_check"]
        assert check["result"] == expected
        assert check["source_url"] == f"https://example.com/{code}-ir-calendar"
    assert result["securities"]["1002"]["coverage"][source]["security_check"] == {
        "result": "DATE_NOT_POSTED", "checked_at": "2026-12-08T10:00:00+09:00",
        "source_url": "https://example.com/1002-ir-calendar", "note": "IR カレンダーに Q3 の日付なし",
    }
    # note is null when not given; checked_at is copied as written.
    assert result["securities"]["1001"]["coverage"][source]["security_check"]["note"] is None
    assert result["securities"]["1003"]["coverage"][source]["security_check"]["checked_at"] == "2026-12-08T01:00:00Z"
    # The source row counts and never carries a per-security check.
    assert result["source_coverage"][source]["security_checks_valid"] == 3
    assert result["source_coverage"][source]["security_checks_invalid"] == 0
    assert "security_check" not in result["source_coverage"][source]
    # Only the source that lists checks gets them.
    assert all("security_check" not in row["coverage"]["events:policy"] for row in result["securities"].values())


def test_security_not_listed_has_no_check_key(tmp_path: Path) -> None:
    result = _checks_index(tmp_path, [_check("1001", "DATE_NOT_POSTED")])
    for code, security in result["securities"].items():
        if code != "1001":
            assert "security_check" not in security["coverage"]["events:earnings"], code
    # An empty list is valid: counts are 0 and no security gets a check.
    empty = _checks_index(tmp_path / "empty", [])
    assert empty["source_coverage"]["events:earnings"]["security_checks_valid"] == 0
    assert all("security_check" not in s["coverage"]["events:earnings"] for s in empty["securities"].values())


# ---------------------------------------------------------------- #1995 check-only securities

def _without_check_only(index: dict) -> dict:
    """The index without the check-only securities and without the ``check_only`` key."""
    copy = json.loads(json.dumps(index))
    copy["securities"] = {code: row for code, row in copy["securities"].items()
                          if not row["research_scope"]["check_only"]}
    for row in copy["securities"].values():
        row["research_scope"].pop("check_only")
    return copy


def test_check_only_security_is_added_and_marked(tmp_path: Path, index: dict) -> None:
    # #1995 (replaces the #1967 "a check does not add a security"): a code named only by a valid
    # security_checks row is added so that it can be looked up; nothing else is filled in.
    assert "7777" not in index["securities"]
    result = _checks_index(tmp_path, [_check("7777", "DATE_NOT_POSTED", note="2月予定・日は未掲載")])
    assert set(result["securities"]) - set(index["securities"]) == {"7777"}
    row = result["securities"]["7777"]
    assert row["research_scope"]["check_only"] is True
    assert row["research_scope"]["feed_only"] is False
    assert row["name"] is None
    for key in ("direct", "indirect", "upcoming", "relations", "hypotheses", "discovery_records"):
        assert row[key] == [], key
    assert set(row["coverage"]) == set(result["source_coverage"])
    assert row["coverage"]["events:earnings"]["security_check"] == {
        "result": "DATE_NOT_POSTED", "checked_at": "2026-12-08T10:00:00+09:00",
        "source_url": "https://example.com/7777-ir-calendar", "note": "2月予定・日は未掲載",
    }
    assert result["source_coverage"]["events:earnings"]["security_checks_valid"] == 1


def test_check_only_is_false_for_a_security_named_by_another_source(tmp_path: Path, index: dict) -> None:
    result = _checks_index(tmp_path, [_check("1001", "DATE_NOT_POSTED"), _check("7777", "UNREACHABLE")])
    assert result["securities"]["1001"]["research_scope"]["check_only"] is False
    assert all(row["research_scope"]["check_only"] is (code == "7777")
               for code, row in result["securities"].items())
    # Without checks every security has the key, false.
    assert all(row["research_scope"]["check_only"] is False for row in index["securities"].values())


def test_check_only_is_false_for_a_feed_only_security(tmp_path: Path) -> None:
    # 7777 is already named by a research flash (feed_only); 6524 only by a check.
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.EVENTS_DIR / "earnings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["security_checks"] = [_check("7777", "DATE_NOT_POSTED"), _check("6524", "DATE_NOT_POSTED")]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    result = risk.build_index(root, AS_OF, _write_model(tmp_path, _read_model(FEED_ONLY_ITEMS)))
    scope = result["securities"]["7777"]["research_scope"]
    assert (scope["feed_only"], scope["check_only"]) == (True, False)
    scope = result["securities"]["6524"]["research_scope"]
    assert (scope["feed_only"], scope["check_only"]) == (False, True)
    assert result["securities"]["6524"]["research_feed"] == []


@pytest.mark.parametrize(
    "bad",
    [
        _check("7777", "DATE_NOT_POSTED", "2027-06-01T10:00:00+09:00"),  # future checked_at (#1969)
        {**_check("7777", "DATE_NOT_POSTED"), "source_url": "http://example.com/7777"},
        {**_check("7777", "DATE_NOT_POSTED"), "code": "777a"},
        {**_check("7777", "DATE_NOT_POSTED"), "code": "77777"},
        {**_check("7777", "NO_EVENT")},
    ],
    ids=["future", "http", "letter_code", "five_digits", "unknown_result"],
)
def test_invalid_check_rows_add_no_security(tmp_path: Path, index: dict, bad: dict) -> None:
    result = _checks_index(tmp_path, [bad])
    assert set(result["securities"]) == set(index["securities"])
    assert result["source_coverage"]["events:earnings"]["security_checks_invalid"] == 1


def test_checks_on_an_unreadable_source_add_no_security(tmp_path: Path, index: dict) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    (root / risk.EVENTS_DIR / "earnings.json").write_text(
        json.dumps({"security_checks": [_check("7777", "DATE_NOT_POSTED")]}), encoding="utf-8")
    result = risk.build_index(root, AS_OF)
    assert result["source_coverage"]["events:earnings"]["status"] == "MISSING"
    assert "7777" not in result["securities"]
    # Checks that are not a list add nothing either.
    assert "7777" not in _checks_index(tmp_path / "dict", {"7777": "DATE_NOT_POSTED"})["securities"]


def test_check_only_keeps_every_existing_security_exactly_the_same(tmp_path: Path, index: dict) -> None:
    # AC2: with and without security_checks, every security that was already there is the same
    # (the #1967 keys and the check-only securities taken back out; as text: key order too).
    result = _checks_index(tmp_path, [_check("7777", "DATE_NOT_POSTED"), _check("6524", "UNREACHABLE"),
                                      _check("1001", "DATE_POSTED")])
    assert set(result["securities"]) - set(index["securities"]) == {"6524", "7777"}
    assert (json.dumps(_without_check_only(_without_checks(result)), ensure_ascii=False)
            == json.dumps(_without_check_only(index), ensure_ascii=False))
    # Counts, freshness and the source rows other than the #1967 counters do not move.
    assert _without_checks(result)["source_coverage"] == index["source_coverage"]
    assert result["dropped_without_evidence"] == index["dropped_without_evidence"]


def test_newest_check_of_the_same_code_wins(tmp_path: Path) -> None:
    checks = [
        _check("1001", "UNREACHABLE", "2026-12-08T09:00:00+09:00"),
        # 2026-12-08T01:30Z = 10:30 JST: newest, although written as UTC.
        _check("1001", "DATE_NOT_POSTED", "2026-12-08T01:30:00Z"),
        _check("1001", "DATE_POSTED", "2026-12-08T10:00:00+09:00"),
        # Same instant, later row wins.
        _check("1002", "UNREACHABLE", "2026-12-08T10:00:00+09:00"),
        _check("1002", "DATE_NOT_POSTED", "2026-12-08T01:00:00Z"),
    ]
    result = _checks_index(tmp_path, checks)
    assert result["securities"]["1001"]["coverage"]["events:earnings"]["security_check"]["result"] == "DATE_NOT_POSTED"
    assert result["securities"]["1002"]["coverage"]["events:earnings"]["security_check"]["result"] == "DATE_NOT_POSTED"
    assert result["source_coverage"]["events:earnings"]["security_checks_valid"] == 5


@pytest.mark.parametrize(
    "bad",
    [
        "1001",
        ["1001", "DATE_NOT_POSTED"],
        {**_check("1001", "DATE_NOT_POSTED"), "code": "285a"},
        {**_check("1001", "DATE_NOT_POSTED"), "code": 1001},
        {**_check("1001", "NO_EVENT")},
        {**_check("1001", "date_not_posted")},
        {**_check("1001", "DATE_NOT_POSTED"), "checked_at": "2026-12-08T10:00:00"},
        {**_check("1001", "DATE_NOT_POSTED"), "checked_at": "2026-12-08"},
        {**_check("1001", "DATE_NOT_POSTED"), "checked_at": "昨日"},
        {**_check("1001", "DATE_NOT_POSTED"), "source_url": "http://example.com/ir"},
        {**_check("1001", "DATE_NOT_POSTED"), "source_url": ""},
        {key: value for key, value in _check("1001", "DATE_NOT_POSTED").items() if key != "source_url"},
        {key: value for key, value in _check("1001", "DATE_NOT_POSTED").items() if key != "checked_at"},
    ],
    ids=["str", "list", "lower_code", "int_code", "unknown_result", "lower_result", "no_tz", "date_only",
         "unparsable", "http", "blank_url", "no_url", "no_checked_at"],
)
def test_invalid_check_rows_are_dropped_and_counted(tmp_path: Path, bad: object) -> None:
    result = _checks_index(tmp_path, [bad, _check("1002", "DATE_NOT_POSTED")])
    coverage = result["source_coverage"]["events:earnings"]
    assert coverage["security_checks_valid"] == 1
    assert coverage["security_checks_invalid"] == 1
    assert "security_check" not in result["securities"]["1001"]["coverage"]["events:earnings"]
    assert result["securities"]["1002"]["coverage"]["events:earnings"]["security_check"]["result"] == "DATE_NOT_POSTED"


def test_invalid_newer_row_does_not_replace_a_valid_one(tmp_path: Path) -> None:
    checks = [_check("1001", "DATE_NOT_POSTED", "2026-12-08T09:00:00+09:00"),
              {**_check("1001", "DATE_POSTED", "2026-12-08T11:00:00+09:00"), "source_url": "http://x"}]
    result = _checks_index(tmp_path, checks)
    assert result["securities"]["1001"]["coverage"]["events:earnings"]["security_check"]["result"] == "DATE_NOT_POSTED"


@pytest.mark.parametrize("value", [None, {"1001": "DATE_NOT_POSTED"}, "DATE_NOT_POSTED", 3],
                         ids=["null", "dict", "str", "int"])
def test_checks_that_are_not_a_list_give_an_error_and_no_check(tmp_path: Path, value: object) -> None:
    result = _checks_index(tmp_path, value)
    coverage = result["source_coverage"]["events:earnings"]
    assert coverage["security_checks_error"]
    assert "security_checks_valid" not in coverage and "security_checks_invalid" not in coverage
    assert all("security_check" not in s["coverage"]["events:earnings"] for s in result["securities"].values())


def test_date_not_posted_changes_nothing_else(tmp_path: Path, index: dict) -> None:
    # 1001 has an upcoming event and is confirmed; 1002 is not confirmed. Neither may move.
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.EVENTS_DIR / "earnings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["confirmed_security_codes"] = ["1001"]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    confirmed = risk.build_index(root, AS_OF)
    data["security_checks"] = [_check(code, "DATE_NOT_POSTED") for code in ("1001", "1002", "1004")]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    result = risk.build_index(root, AS_OF)
    for code in ("1001", "1002", "1004"):
        before, after = confirmed["securities"][code], result["securities"][code]
        assert after["upcoming"] == before["upcoming"], code
        assert after["coverage"]["events:earnings"]["status"] == before["coverage"]["events:earnings"]["status"]
        assert (after["coverage"]["events:earnings"]["security_confirmed"]
                is before["coverage"]["events:earnings"]["security_confirmed"]), code
        assert after["research_scope"] == before["research_scope"], code
    assert result["securities"]["1001"]["upcoming"]  # still there
    assert result["source_coverage"]["events:earnings"]["status"] == confirmed["source_coverage"]["events:earnings"]["status"]
    # Taking the #1967 keys back out gives exactly the output without checks (as text: key order too).
    assert json.dumps(_without_checks(result), ensure_ascii=False) == json.dumps(confirmed, ensure_ascii=False)


def test_checks_on_an_unreadable_source_are_ignored(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    (root / risk.EVENTS_DIR / "earnings.json").write_text(
        json.dumps({"security_checks": [_check("1001", "DATE_NOT_POSTED")]}), encoding="utf-8")
    result = risk.build_index(root, AS_OF)
    assert result["source_coverage"]["events:earnings"]["status"] == "MISSING"
    assert "security_checks_valid" not in result["source_coverage"]["events:earnings"]
    assert all("security_check" not in s["coverage"]["events:earnings"] for s in result["securities"].values())


def test_without_checks_the_output_has_no_new_key(index: dict) -> None:
    # Synthetic data and the real repository: no #1967 key appears at all without security_checks.
    for result in (index, risk.build_index(REPO, AS_OF)):
        text = json.dumps(result, ensure_ascii=False)
        assert "security_check" not in text
        assert _without_checks(result) == json.loads(text)


def test_real_data_with_checks_only_adds_the_new_keys(tmp_path: Path) -> None:
    # Real repository inputs: adding checks and taking the keys back out is byte-identical to no checks.
    root = tmp_path / "repo"
    for rel in list(risk.SOURCE_PATHS.values()) + [risk.EVENTS_DIR, risk.HYPOTHESES_DIR,
                                                   risk.HYPOTHESIS_LEDGER_PATH, risk.DISCOVERY_REGISTRY_PATH]:
        src = REPO / rel
        if src.is_dir():
            shutil.copytree(src, root / rel)
        elif src.is_file():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, root / rel)
    before = risk.build_index(root, AS_OF)
    path = root / risk.EVENTS_DIR / "earnings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "security_checks" not in data
    code = sorted(before["securities"])[0]
    data["security_checks"] = [_check(code, "DATE_NOT_POSTED")]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    after = risk.build_index(root, AS_OF)
    assert after["securities"][code]["coverage"]["events:earnings"]["security_check"]["result"] == "DATE_NOT_POSTED"
    assert json.dumps(_without_checks(after), ensure_ascii=False) == json.dumps(before, ensure_ascii=False)


def test_real_data_check_only_security_6524(tmp_path: Path) -> None:
    # #1995 AC4 (read only; the copy is not committed): main's earnings.json has no security_checks, so
    # nothing is check_only; a synthetic copy with a 6524 DATE_NOT_POSTED row adds 6524 as check_only
    # when no other source names it, and every other security stays exactly the same.
    root = tmp_path / "repo"
    for rel in list(risk.SOURCE_PATHS.values()) + [risk.EVENTS_DIR, risk.HYPOTHESES_DIR,
                                                   risk.HYPOTHESIS_LEDGER_PATH, risk.DISCOVERY_REGISTRY_PATH]:
        src = REPO / rel
        if src.is_dir():
            shutil.copytree(src, root / rel)
        elif src.is_file():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, root / rel)
    before = risk.build_index(root, AS_OF)
    assert not any(row["research_scope"]["check_only"] for row in before["securities"].values())
    path = root / risk.EVENTS_DIR / "earnings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "security_checks" not in data
    data["security_checks"] = [_check("6524", "DATE_NOT_POSTED", note="2月予定・日は未掲載")]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    after = risk.build_index(root, AS_OF)
    assert after["securities"]["6524"]["research_scope"]["check_only"] is ("6524" not in before["securities"])
    assert after["securities"]["6524"]["coverage"]["events:earnings"]["security_check"]["result"] == "DATE_NOT_POSTED"
    assert (json.dumps(_without_check_only(_without_checks(after)), ensure_ascii=False)
            == json.dumps(_without_check_only(before), ensure_ascii=False))


# ---------------------------------------------------------------- #1969 future checked_at / fullmatch

def test_checked_at_until_the_end_of_the_as_of_day_in_jst_is_valid(tmp_path: Path) -> None:
    # ① as_of 2026-12-09: 23:59 JST that day is valid; 00:00 JST the next day (= 15:00 UTC on the 9th) is not.
    for checked_at, valid in (("2026-12-09T23:59:00+09:00", True), ("2026-12-09T14:59:59Z", True),
                              ("2026-12-10T00:00:00+09:00", False), ("2026-12-09T15:00:00Z", False)):
        result = _checks_index(tmp_path / checked_at.replace(":", ""), [_check("1001", "DATE_NOT_POSTED", checked_at)])
        coverage = result["source_coverage"]["events:earnings"]
        assert coverage["security_checks_valid"] == int(valid), checked_at
        assert coverage["security_checks_invalid"] == int(not valid), checked_at
        assert ("security_check" in result["securities"]["1001"]["coverage"]["events:earnings"]) is valid, checked_at


def test_future_check_does_not_hide_the_past_correct_one(tmp_path: Path) -> None:
    # ② A mistyped year (2027 instead of 2026) is dropped; the past valid row of the same code is used.
    checks = [_check("1001", "DATE_NOT_POSTED", "2026-12-08T10:00:00+09:00"),
              _check("1001", "UNREACHABLE", "2027-06-01T10:00:00+09:00"),
              _check("1001", "DATE_POSTED", "2026-12-09T09:00:00+09:00")]
    result = _checks_index(tmp_path, checks)
    check = result["securities"]["1001"]["coverage"]["events:earnings"]["security_check"]
    assert check["result"] == "DATE_POSTED"
    assert check["checked_at"] == "2026-12-09T09:00:00+09:00"
    coverage = result["source_coverage"]["events:earnings"]
    assert (coverage["security_checks_valid"], coverage["security_checks_invalid"]) == (2, 1)
    assert "security_checks_future" not in coverage  # no new key: counted as invalid


@pytest.mark.parametrize("suffix", ["\n", "\r\n", " ", "\t", "\n\n"], ids=["lf", "crlf", "space", "tab", "two_lf"])
def test_source_url_with_trailing_whitespace_is_invalid(tmp_path: Path, suffix: str) -> None:
    # ③ ``$`` also matched before a final newline; fullmatch does not.
    bad = {**_check("1001", "DATE_NOT_POSTED"), "source_url": "https://example.com/1001-ir-calendar" + suffix}
    result = _checks_index(tmp_path, [bad, _check("1002", "DATE_NOT_POSTED")])
    coverage = result["source_coverage"]["events:earnings"]
    assert (coverage["security_checks_valid"], coverage["security_checks_invalid"]) == (1, 1)
    assert "security_check" not in result["securities"]["1001"]["coverage"]["events:earnings"]
    assert "\n" not in json.dumps(result["securities"]["1002"]["coverage"]["events:earnings"]["security_check"])


class _MatchSemantics:
    """The regexes as main ``ad9f327`` used them: ``.match`` with ``$`` (fullmatch is routed to match)."""

    def __init__(self, pattern: "re.Pattern[str]") -> None:
        self._pattern = pattern

    def match(self, value: str):
        return self._pattern.match(value)

    fullmatch = match


@pytest.mark.parametrize("as_of", [date(2027, 1, 1), AS_OF], ids=["2027-01-01", "2026-12-09"])
@pytest.mark.parametrize("root", [FIXTURE, REPO], ids=["fixture", "repository"])
def test_without_checks_fullmatch_is_byte_identical_to_the_old_match(
    monkeypatch: pytest.MonkeyPatch, root: Path, as_of: date
) -> None:
    # ④ Without security_checks, the index is byte-identical to the one built with the old ``.match``.
    new = json.dumps(risk.build_index(root, as_of), ensure_ascii=False, indent=2, sort_keys=False)
    monkeypatch.setattr(risk, "HTTP_URL_RE", _MatchSemantics(risk.HTTP_URL_RE))
    monkeypatch.setattr(risk, "HTTPS_URL_RE", _MatchSemantics(risk.HTTPS_URL_RE))
    old = json.dumps(risk.build_index(root, as_of), ensure_ascii=False, indent=2, sort_keys=False)
    assert "security_check" not in new
    assert new == old


# ---------------------------------------------------------------- #1971 event_scheduled_at

def _scheduled_index(tmp_path: Path, **fields: object) -> dict:
    """The fixture with 1001's 2026-12-15 earnings row changed by ``fields`` (None removes a key)."""
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.EVENTS_DIR / "earnings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    row = data["events"][0]
    assert row["date"] == "2026-12-15" and "scheduled_at" not in row
    for key, value in fields.items():
        if value is None:
            row.pop(key)
        else:
            row[key] = value
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return risk.build_index(root, AS_OF)


def _own_event(result: dict) -> dict:
    (row,) = result["securities"]["1001"]["upcoming"]
    return row


def test_scheduled_at_with_date_reaches_upcoming(tmp_path: Path) -> None:
    # ① date + scheduled_at (+09:00): the company's stated time is carried, in JST.
    result = _scheduled_index(tmp_path, scheduled_at="2026-12-15T15:30:00+09:00")
    event = _own_event(result)
    assert event["event_scheduled_at"] == "2026-12-15T15:30:00+09:00"
    assert event["event_date"] == "2026-12-15"
    # The fetch time stays its own key and is not replaced.
    assert event["fetched_at"] == "2026-12-08T03:00:00Z"
    assert "scheduled_at_invalid" not in result["source_coverage"]["events:earnings"]


def test_scheduled_at_in_utc_is_converted_to_jst(tmp_path: Path) -> None:
    # ② 06:30Z = 15:30 JST on the same day.
    event = _own_event(_scheduled_index(tmp_path, scheduled_at="2026-12-15T06:30:00Z"))
    assert event["event_scheduled_at"] == "2026-12-15T15:30:00+09:00"
    assert event["event_date"] == "2026-12-15"


def test_scheduled_at_without_date_reaches_upcoming(tmp_path: Path) -> None:
    # ③ Only scheduled_at: the day comes from it (as before) and the time is carried.
    event = _own_event(_scheduled_index(tmp_path, date=None, scheduled_at="2026-12-15T15:30:00+09:00"))
    assert event["event_date"] == "2026-12-15"
    assert event["event_scheduled_at"] == "2026-12-15T15:30:00+09:00"


@pytest.mark.parametrize("value", [
    "2026-12-15T15:30:00",        # no time zone
    "2026-12-15",                 # date only
    "2026-12-16T15:30:00+09:00",  # another day than ``date``
    "2026-12-15T16:00:00Z",       # 01:00 JST on the 16th: another day once in JST
    "15:30",                      # not a datetime
    "2026-12-15T25:00:00+09:00",  # not a valid time
    1765780200,                   # not a string
    None,                         # JSON null
], ids=["no_tz", "date_only", "other_day", "other_day_in_jst", "time_only", "bad_time", "number", "null"])
def test_invalid_scheduled_at_keeps_the_event_without_a_time(tmp_path: Path, value: object) -> None:
    # ④ The event is listed as before; only the time is left out, and the row is counted.
    root = tmp_path / "root"
    shutil.copytree(FIXTURE, root)
    path = root / risk.EVENTS_DIR / "earnings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["events"][0]["scheduled_at"] = value
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    result = risk.build_index(root, AS_OF)
    baseline = risk.build_index(FIXTURE, AS_OF)
    event = _own_event(result)
    assert "event_scheduled_at" not in event
    assert event == _own_event(baseline)
    coverage = result["source_coverage"]["events:earnings"]
    assert coverage["scheduled_at_invalid"] == 1
    assert coverage["status"] == baseline["source_coverage"]["events:earnings"]["status"]


def test_invalid_scheduled_at_without_date_keeps_a_date_only_event(tmp_path: Path) -> None:
    # ④ Only scheduled_at, date only: listed by its day as before, no time, counted.
    result = _scheduled_index(tmp_path, date=None, scheduled_at="2026-12-15")
    event = _own_event(result)
    assert event["event_date"] == "2026-12-15"
    assert "event_scheduled_at" not in event
    assert result["source_coverage"]["events:earnings"]["scheduled_at_invalid"] == 1


def test_date_only_row_has_no_scheduled_key(index: dict) -> None:
    # ⑤ Rows with only ``date`` get neither key.
    text = json.dumps(index, ensure_ascii=False)
    assert "event_scheduled_at" not in text
    assert "scheduled_at_invalid" not in text


def test_scheduled_at_reaches_upcoming_through_a_relation(tmp_path: Path) -> None:
    # ⑥ 1002 sees 1001's event through the CUSTOMER relation; the time comes along.
    result = _scheduled_index(tmp_path, scheduled_at="2026-12-15T15:30:00+09:00")
    (via,) = result["securities"]["1002"]["upcoming"]
    assert via["via"]["from"] == "1002"
    assert via["origin"] == {"type": "SECURITY", "id": "1001"}
    assert via["event_scheduled_at"] == "2026-12-15T15:30:00+09:00"


def test_scheduled_at_changes_nothing_else(tmp_path: Path, index: dict) -> None:
    # Taking the new key back out gives the index without scheduled_at.
    result = _scheduled_index(tmp_path, scheduled_at="2026-12-15T15:30:00+09:00")
    for security in result["securities"].values():
        for row in security["upcoming"]:
            row.pop("event_scheduled_at", None)
    assert json.dumps(result, ensure_ascii=False) == json.dumps(index, ensure_ascii=False)


@pytest.mark.parametrize("as_of", [date(2027, 1, 1), AS_OF], ids=["2027-01-01", "2026-12-09"])
@pytest.mark.parametrize("root", [FIXTURE, REPO], ids=["fixture", "repository"])
def test_without_scheduled_at_rows_output_is_byte_identical_to_main(
    monkeypatch: pytest.MonkeyPatch, root: Path, as_of: date
) -> None:
    # ⑦ With no security-linked ``scheduled_at`` row (economic.json's rows are market-wide), the index is
    # byte-identical to main ``ed296c7``, which never read ``scheduled_at`` beyond the day.
    new = json.dumps(risk.build_index(root, as_of), ensure_ascii=False, indent=2)
    monkeypatch.setattr(risk, "_event_scheduled_at", lambda raw: (None, False))
    old = json.dumps(risk.build_index(root, as_of), ensure_ascii=False, indent=2)
    assert "scheduled_at_invalid" not in new and "event_scheduled_at" not in new
    assert new == old


def test_invalid_scheduled_at_on_a_dropped_row_is_not_counted(tmp_path: Path) -> None:
    # A row without source_url never reaches ``upcoming``, so its scheduled_at is not counted (review 5116230866).
    result = _scheduled_index(tmp_path, source_url=None, scheduled_at="2026-12-15")
    assert result["securities"].get("1001", {}).get("upcoming", []) == []
    assert "scheduled_at_invalid" not in result["source_coverage"]["events:earnings"]
