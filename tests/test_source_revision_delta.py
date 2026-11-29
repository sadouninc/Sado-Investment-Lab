from __future__ import annotations

import json

import pytest

from scripts.source_revision_delta import (
    CONFLICT,
    CONTENT_INVALID,
    RECORD_INVALID,
    RECORDS_INVALID,
    REVISED,
    REVISION_ORDER_UNKNOWN,
    SINGLE,
    build_revision_delta,
)


def _rec(content, *, source="tdnet", rid="8035-q2", as_of="2026-11-27", revision=None, observed_at=None):
    record = {"source": source, "id": rid, "as_of": as_of, "content": content}
    if revision is not None:
        record["revision"] = revision
    if observed_at is not None:
        record["observed_at"] = observed_at
    return record


def _entry(result, as_of="2026-11-27"):
    return next(e for e in result["entries"] if e["as_of"] == as_of)


def test_single_version_with_repeated_identical_observations():
    result = build_revision_delta(
        [
            _rec({"eps": 10}, observed_at="2026-11-27T09:00:00+09:00"),
            _rec({"eps": 10}, observed_at="2026-11-27T10:00:00+09:00"),
        ]
    )
    entry = _entry(result)
    assert entry["status"] == SINGLE
    assert entry["version_count"] == 1
    assert entry["versions"][0]["record_indexes"] == [0, 1]
    assert entry["correction_of_older_as_of"] is False


def test_comparable_revisions_establish_source_order_and_keep_all_versions():
    result = build_revision_delta(
        [
            _rec({"eps": 12}, revision=2, observed_at="2026-11-27T09:00:00+09:00"),
            _rec({"eps": 10}, revision=1, observed_at="2026-11-27T11:00:00+09:00"),
        ]
    )
    entry = _entry(result)
    assert entry["status"] == REVISED
    assert [v["content"] for v in entry["versions"]] == [{"eps": 10}, {"eps": 12}]
    latest = next(v for v in entry["versions"] if v["revisions"] == [2])
    assert entry["latest_version_fingerprint"] == latest["fingerprint"]


def test_observed_at_alone_never_establishes_revision_order():
    result = build_revision_delta(
        [
            _rec({"eps": 10}, observed_at="2026-11-27T09:00:00+09:00"),
            _rec({"eps": 12}, observed_at="2026-11-27T15:00:00+09:00"),
        ]
    )
    entry = _entry(result)
    assert entry["status"] == REVISION_ORDER_UNKNOWN
    assert entry["latest_version_fingerprint"] is None
    assert entry["version_count"] == 2
    window = entry["observation_window"]
    assert window["first_observed_at"] == "2026-11-27T00:00:00+00:00"
    assert window["last_observed_at"] == "2026-11-27T06:00:00+00:00"


@pytest.mark.parametrize("bad_revision", ["2", 2.0, True, None])
def test_missing_or_incomparable_revision_is_unknown(bad_revision):
    records = [_rec({"eps": 10}, revision=1), _rec({"eps": 12})]
    if bad_revision is not None:
        records[1]["revision"] = bad_revision
    entry = _entry(build_revision_delta(records))
    assert entry["status"] == REVISION_ORDER_UNKNOWN
    assert entry["latest_version_fingerprint"] is None


def test_same_revision_with_different_content_is_conflict_and_both_kept():
    entry = _entry(build_revision_delta([_rec({"eps": 10}, revision=3), _rec({"eps": 11}, revision=3)]))
    assert entry["status"] == CONFLICT
    assert entry["version_count"] == 2
    assert entry["latest_version_fingerprint"] is None


def test_one_content_under_several_revisions_with_other_version_is_unknown():
    entry = _entry(
        build_revision_delta(
            [_rec({"eps": 10}, revision=1), _rec({"eps": 10}, revision=3), _rec({"eps": 12}, revision=2)]
        )
    )
    assert entry["status"] == REVISION_ORDER_UNKNOWN


def test_correction_of_older_as_of_is_not_latest_observation():
    result = build_revision_delta(
        [
            _rec({"eps": 10}, as_of="2026-11-26", revision=1),
            _rec({"eps": 20}, as_of="2026-11-27", revision=1),
            # correction of the older day arrives last
            _rec({"eps": 11}, as_of="2026-11-26", revision=2, observed_at="2026-11-28T09:00:00+09:00"),
        ]
    )
    older = _entry(result, "2026-11-26")
    assert older["status"] == REVISED
    assert older["correction_of_older_as_of"] is True
    assert result["latest_as_of"] == [{"source": "tdnet", "id": "8035-q2", "as_of": "2026-11-27"}]
    assert _entry(result, "2026-11-27")["status"] == SINGLE


def test_different_sources_or_ids_are_separate_keys():
    result = build_revision_delta(
        [_rec({"eps": 10}), _rec({"eps": 12}, source="edinet"), _rec({"eps": 13}, rid="other")]
    )
    assert [e["status"] for e in result["entries"]] == [SINGLE, SINGLE, SINGLE]
    assert len(result["latest_as_of"]) == 3


def test_content_key_order_does_not_create_a_version():
    entry = _entry(build_revision_delta([_rec({"a": 1, "b": 2}), _rec({"b": 2, "a": 1})]))
    assert entry["status"] == SINGLE


@pytest.mark.parametrize(
    "record, reason",
    [
        ("text", RECORD_INVALID),
        ({"source": "x", "id": "y", "as_of": "2026-11-27"}, RECORD_INVALID),
        ({"source": "", "id": "y", "as_of": "2026-11-27", "content": 1}, RECORD_INVALID),
        ({"source": "x", "id": "y", "as_of": "2026/11/27", "content": 1}, RECORD_INVALID),
        ({"source": "x", "id": "y", "as_of": "2026-11-27", "content": float("nan")}, CONTENT_INVALID),
        ({"source": "x", "id": "y", "as_of": "2026-11-27", "content": {"v": object()}}, CONTENT_INVALID),
    ],
)
def test_invalid_records_are_reported_not_merged(record, reason):
    result = build_revision_delta([record])
    assert result["invalid_records"] == [{"index": 0, "reason": reason}]
    assert result["entries"] == []


@pytest.mark.parametrize("observed_at", ["2026-11-27T09:00:00", "yesterday", 5, "2026-11-27"])
def test_invalid_or_naive_observed_at_is_counted_not_used(observed_at):
    entry = _entry(build_revision_delta([_rec({"eps": 10}, observed_at=observed_at)]))
    assert entry["versions"][0]["observed_at"] == []
    assert entry["versions"][0]["observed_at_invalid_count"] == 1
    assert entry["observation_window"]["first_observed_at"] is None


def test_inputs_not_mutated_and_counts():
    records = [_rec({"eps": [1, 2]}, revision=1), _rec({"eps": [1, 3]}, revision=2)]
    snapshot = json.dumps(records, sort_keys=True)
    result = build_revision_delta(records)
    assert json.dumps(records, sort_keys=True) == snapshot
    result["entries"][0]["versions"][0]["content"]["eps"].append(9)
    assert records[0]["content"]["eps"] == [1, 2]
    assert result["counts"] == {SINGLE: 0, REVISED: 1, REVISION_ORDER_UNKNOWN: 0, CONFLICT: 0}


@pytest.mark.parametrize("records", [5, "text", b"x", {"source": "x"}])
def test_non_list_records_are_unknown_not_crash_or_clean(records):
    result = build_revision_delta(records)
    assert result["unknown_reason"] == RECORDS_INVALID
    assert result["entries"] == [] and result["counts"] is None


def test_none_and_tuple_records_are_accepted():
    assert build_revision_delta(None)["unknown_reason"] is None
    result = build_revision_delta((_rec({"eps": 1}),))
    assert result["unknown_reason"] is None and result["counts"][SINGLE] == 1


def test_single_content_under_several_revisions_is_unknown_without_latest():
    entry = _entry(build_revision_delta([_rec({"eps": 10}, revision=1), _rec({"eps": 10}, revision=2)]))
    assert entry["status"] == REVISION_ORDER_UNKNOWN
    assert entry["latest_version_fingerprint"] is None
    assert entry["version_count"] == 1


def test_single_content_with_one_revision_and_missing_revision_stays_single():
    entry = _entry(build_revision_delta([_rec({"eps": 10}, revision=1), _rec({"eps": 10})]))
    assert entry["status"] == SINGLE


@pytest.mark.parametrize(
    "observed_at", ["0001-01-01T00:00:00+09:00", "9999-12-31T23:59:59-12:00"]
)
def test_observed_at_overflow_is_invalid_not_crash(observed_at):
    entry = _entry(build_revision_delta([_rec({"eps": 10}, observed_at=observed_at)]))
    assert entry["versions"][0]["observed_at"] == []
    assert entry["versions"][0]["observed_at_invalid_count"] == 1


def _circular():
    item: dict = {}
    item["self"] = item
    return item


def _deep():
    root: list = []
    cursor = root
    for _ in range(100):  # beyond MAX_NESTING_DEPTH; rejection must not depend on the interpreter
        nxt: list = []
        cursor.append(nxt)
        cursor = nxt
    return root


@pytest.mark.parametrize(
    "content",
    [
        lambda: {"v": float("inf")},
        lambda: {1: "a", "b": 2},
        _circular,
        _deep,
        lambda: {"note": "\ud800"},
    ],
)
def test_unserializable_content_is_content_invalid(content):
    result = build_revision_delta([_rec(content())])
    assert result["invalid_records"] == [{"index": 0, "reason": CONTENT_INVALID}]
    assert result["entries"] == []


def test_moderately_nested_content_is_valid():
    result = build_revision_delta([_rec({"v": [[[{"a": [1, 2]}]]]})])
    assert result["invalid_records"] == []
    assert result["counts"][SINGLE] == 1
