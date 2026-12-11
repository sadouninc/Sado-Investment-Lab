from __future__ import annotations

import json
from copy import deepcopy

import pytest

from scripts.developing_signal_registry import append_observation, deterministic_signal_id, transition_signal
from scripts.developing_signal_store import CANONICAL_SIGNAL_STORE, read_store, write_signal


def make_signal(key="ai-capex", observed_at="2026-08-13T09:00:00+09:00"):
    entities = [{"type": "THEME", "id": "AI_DATA_CENTER"}]
    return {
        "signal_key": key,
        "signal_id": deterministic_signal_id(key, observed_at, entities),
        "title": "AI/DC設備投資の変化",
        "signal_type": "THEME",
        "status": "WATCHING",
        "direction": "UNKNOWN",
        "first_observed_at": observed_at,
        "last_observed_at": observed_at,
        "created_by": "ASAHI",
        "summary": "設備投資の継続観測",
        "why_it_may_matter": "企業受注へ先行する可能性を確認するため",
        "source_refs": ["source:first"],
        "related_entities": entities,
        "observations": [{
            "observed_at": observed_at,
            "source_ref": "source:first",
            "observation": "最初の観測",
            "interpretation": None,
            "effect": "NEUTRAL",
            "actor": "ASAHI",
        }],
        "next_checkpoint": "2026-08-20T09:00:00+09:00",
        "expires_at": None,
        "duplicate_state": "UNIQUE",
    }


def test_missing_and_empty_are_distinct(tmp_path):
    path = tmp_path / "signals.jsonl"
    assert read_store(path).status == "MISSING"
    path.write_text("", encoding="utf-8")
    result = read_store(path)
    assert result.status == "OK"
    assert result.signals == ()


def test_round_trip_append_terminal_and_idempotency(tmp_path):
    path = tmp_path / "signals.jsonl"
    signal = make_signal()
    assert write_signal(signal, path) is True
    assert write_signal(signal, path) is False

    updated = append_observation(read_store(path).signals[0], {
        "observed_at": "2026-08-14T09:00:00+09:00",
        "source_ref": "source:second",
        "observation": "追加観測",
        "interpretation": None,
        "effect": "STRENGTHENS",
        "actor": "REI",
    })
    updated["source_refs"].append("source:second")
    assert write_signal(updated, path) is True

    promoted = transition_signal(read_store(path).signals[0], "PROMOTED", at="2026-08-15T09:00:00+09:00", promotion_ref="research:ai-dc")
    assert write_signal(promoted, path) is True
    final = read_store(path).signals[0]
    assert final["status"] == "PROMOTED"
    assert final["first_observed_at"] == signal["first_observed_at"]
    assert final["source_refs"][0] == "source:first"
    assert len(final["observations"]) == 2


def test_history_and_source_lineage_are_append_only(tmp_path):
    path = tmp_path / "signals.jsonl"
    signal = make_signal()
    write_signal(signal, path)

    changed = deepcopy(signal)
    changed["observations"] = []
    with pytest.raises(ValueError, match="append-only"):
        write_signal(changed, path)

    changed = deepcopy(signal)
    changed["source_refs"] = []
    with pytest.raises(ValueError, match="source lineage"):
        write_signal(changed, path)


def test_malformed_record_is_partial_and_blocks_write(tmp_path):
    path = tmp_path / "signals.jsonl"
    path.write_text(json.dumps(make_signal(), ensure_ascii=False) + "\nnot-json\n", encoding="utf-8")
    result = read_store(path)
    assert result.status == "PARTIAL"
    assert len(result.signals) == 1
    assert result.diagnostics
    with pytest.raises(ValueError, match="PARTIAL"):
        write_signal(make_signal(), path)


def test_reader_orders_active_before_terminal_and_signal_id_breaks_ties(tmp_path):
    path = tmp_path / "signals.jsonl"
    older = make_signal("older", "2026-08-10T09:00:00+09:00")
    same_a = make_signal("same-a", "2026-08-12T09:00:00+09:00")
    same_b = make_signal("same-b", "2026-08-12T09:00:00+09:00")
    terminal = transition_signal(make_signal("terminal", "2026-08-13T09:00:00+09:00"), "DISMISSED", at="2026-08-13T10:00:00+09:00", reason="反証優勢")
    write_signal(older, path)
    write_signal(terminal, path)
    write_signal(same_b, path)
    write_signal(same_a, path)

    result = read_store(path).signals
    active = result[:3]
    assert result[3]["signal_key"] == "terminal"
    assert active[2]["signal_key"] == "older"
    assert [item["signal_id"] for item in active[:2]] == sorted(item["signal_id"] for item in active[:2])


def test_canonical_store_contains_representative_existing_signals():
    result = read_store(CANONICAL_SIGNAL_STORE)
    assert result.status == "OK"
    by_key = {item["signal_key"]: item for item in result.signals}
    assert "defense-drone-domestic-mass-production" in by_key
    assert "hormuz-supply-chain-cost-transmission" in by_key
    assert by_key["defense-drone-domestic-mass-production"]["source_refs"][0] == "github:issue:170#comment-5229521986"
    assert by_key["hormuz-supply-chain-cost-transmission"]["source_refs"][0] == "github:issue:447"


def test_company_entity_name_is_kept_and_does_not_change_the_signal_id(tmp_path):
    # #1495: an optional ``name`` on a related entity is stored as written and
    # is not part of the deterministic identity (type:id only).
    observed_at = "2026-08-13T09:00:00+09:00"
    plain = [{"type": "COMPANY", "id": "1001"}]
    named = [{"type": "COMPANY", "id": "1001", "name": "合成A"}]
    assert deterministic_signal_id("named", observed_at, named) == deterministic_signal_id("named", observed_at, plain)

    path = tmp_path / "signals.jsonl"
    signal = make_signal("named", observed_at)
    signal["related_entities"] = named
    signal["signal_id"] = deterministic_signal_id("named", observed_at, plain)
    assert write_signal(signal, path) is True
    stored = read_store(path)
    assert stored.status == "OK"
    assert stored.signals[0]["related_entities"] == named


def test_canonical_hormuz_signal_names_3291_without_changing_its_id():
    result = read_store(CANONICAL_SIGNAL_STORE)
    signal = next(item for item in result.signals if item["signal_key"] == "hormuz-supply-chain-cost-transmission")
    assert signal["signal_id"] == "signal:hormuz-supply-chain-cost-transmission:2026-08-12:1727cb0d6c1c"
    company = next(entity for entity in signal["related_entities"] if entity["id"] == "3291")
    assert company == {"id": "3291", "name": "飯田グループホールディングス", "type": "COMPANY"}


def _named_company_signal(path):
    observed_at = "2026-08-13T09:00:00+09:00"
    signal = make_signal("named-update", observed_at)
    signal["related_entities"] = [
        {"type": "COMPANY", "id": "1001", "name": "合成A"},
        {"type": "THEME", "id": "AI_DATA_CENTER"},
    ]
    signal["signal_id"] = deterministic_signal_id("named-update", observed_at, signal["related_entities"])
    assert write_signal(signal, path) is True
    return read_store(path).signals[0]


def _with_second_observation(signal):
    updated = append_observation(signal, {
        "observed_at": "2026-08-14T09:00:00+09:00",
        "source_ref": "source:second",
        "observation": "追加観測",
        "interpretation": None,
        "effect": "STRENGTHENS",
        "actor": "REI",
    })
    updated["source_refs"].append("source:second")
    return updated


def test_update_without_entity_name_keeps_the_stored_name(tmp_path):
    # #1497 (a): an update whose entities carry only type/id must not drop the name.
    path = tmp_path / "signals.jsonl"
    stored = _named_company_signal(path)
    updated = _with_second_observation(stored)
    updated["related_entities"] = [{"type": "COMPANY", "id": "1001"}, {"type": "THEME", "id": "AI_DATA_CENTER"}]
    assert write_signal(updated, path) is True

    final = read_store(path).signals[0]
    assert len(final["observations"]) == 2
    company = next(entity for entity in final["related_entities"] if entity["id"] == "1001")
    assert company["name"] == "合成A"
    assert final["signal_id"] == stored["signal_id"]


def test_update_with_blank_entity_name_keeps_the_stored_name(tmp_path):
    path = tmp_path / "signals.jsonl"
    stored = _named_company_signal(path)
    updated = _with_second_observation(stored)
    updated["related_entities"] = [{"type": "company", "id": "1001", "name": "  "}, {"type": "THEME", "id": "AI_DATA_CENTER"}]
    assert write_signal(updated, path) is True
    company = next(entity for entity in read_store(path).signals[0]["related_entities"] if entity["id"] == "1001")
    assert company["name"] == "合成A"


def test_update_with_a_different_entity_name_uses_the_incoming_name(tmp_path):
    # #1497 (b): an explicit, non-empty incoming name is a correction and wins.
    path = tmp_path / "signals.jsonl"
    stored = _named_company_signal(path)
    updated = _with_second_observation(stored)
    updated["related_entities"] = [{"type": "COMPANY", "id": "1001", "name": "合成B"}, {"type": "THEME", "id": "AI_DATA_CENTER"}]
    assert write_signal(updated, path) is True
    company = next(entity for entity in read_store(path).signals[0]["related_entities"] if entity["id"] == "1001")
    assert company["name"] == "合成B"


def test_name_only_omission_is_not_a_change(tmp_path):
    # Dropping only the name is treated as "no change", not as a write.
    path = tmp_path / "signals.jsonl"
    stored = _named_company_signal(path)
    before = path.read_text(encoding="utf-8")
    same = deepcopy(stored)
    same["related_entities"] = [{"type": "COMPANY", "id": "1001"}, {"type": "THEME", "id": "AI_DATA_CENTER"}]
    assert write_signal(same, path) is False
    assert path.read_text(encoding="utf-8") == before


def test_name_inheritance_keeps_append_only_identity_and_terminal_rules(tmp_path):
    # #1497 (c): existing safety rules still apply to updates without a name.
    path = tmp_path / "signals.jsonl"
    stored = _named_company_signal(path)
    plain_entities = [{"type": "COMPANY", "id": "1001"}, {"type": "THEME", "id": "AI_DATA_CENTER"}]

    rewritten = deepcopy(stored)
    rewritten["related_entities"] = plain_entities
    rewritten["observations"] = []
    with pytest.raises(ValueError, match="append-only"):
        write_signal(rewritten, path)

    other_entity = deepcopy(stored)
    other_entity["related_entities"] = [{"type": "COMPANY", "id": "1002"}, {"type": "THEME", "id": "AI_DATA_CENTER"}]
    with pytest.raises(ValueError):
        write_signal(other_entity, path)

    terminal = transition_signal(stored, "DISMISSED", at="2026-08-15T09:00:00+09:00", reason="反証優勢")
    assert write_signal(terminal, path) is True
    after_terminal = read_store(path).signals[0]
    changed = deepcopy(after_terminal)
    changed["related_entities"] = plain_entities
    changed["summary"] = "終了後の書き換え"
    with pytest.raises(ValueError, match="terminal"):
        write_signal(changed, path)
    company = next(entity for entity in read_store(path).signals[0]["related_entities"] if entity["id"] == "1001")
    assert company["name"] == "合成A"
