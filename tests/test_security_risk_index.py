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
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import jsonschema
import pytest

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
