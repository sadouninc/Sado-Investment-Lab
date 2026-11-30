"""#1120: 投資仮説の支持・反証（#1048）と根拠の経過日数（#1069）の横断契約テスト。

担当: 🪐ソラ（SORA_SCHEDULED）

マージ済みの2つの公開関数を、同じ合成 fixture・同じ基準時点（as_of）で呼び、
次を固定する。どちらの関数も変更しない。

* as_of より後に分かった情報（後日の確認・後日の分類・後日の公表）は、
  as_of 時点の支持・反証にも、as_of 時点の「最終確認」にも混ざらない。
* 日付の異常（UTC に変換できない日時、確認日の矛盾、不正な as_of）は、
  推測で埋めずに UNKNOWN（または不正入力）として扱われる。
* as_of 時点の過去 status を復元したとは主張しない。ledger の現在の status
  がそのまま使われることを固定する。

合成データのみ。実在の企業・記事・投資判断は含まない。
"""
from __future__ import annotations

import copy
import json

import pytest

from scripts.evidence_provenance import deterministic_source_id
from scripts.research_evidence_age import (
    AS_OF_INVALID,
    CHECK_CONFLICT,
    CHECKED_IN_FUTURE,
    PUBLISHED_IN_FUTURE,
    SOURCE_INVALID,
    STATUS_OK,
    STATUS_PARTIAL,
    STATUS_UNKNOWN,
    TIMESTAMP_UNPARSEABLE,
    compute_evidence_age,
)
from scripts.thesis_evidence_delta import (
    STATE_SUPPORTING_ONLY,
    STATE_UNDETERMINED,
    STATE_UNKNOWN,
    build_thesis_evidence_delta,
)

HYP = "HYP:SYN1:synthetic-thesis"
AS_OF = "2026-11-25T09:00:00+09:00"
AS_OF_UTC = "2026-11-25T00:00:00Z"  # AS_OF と同じ瞬間の別表記
BEFORE = "2026-11-20T09:00:00+09:00"
AFTER = "2026-11-26T09:00:00+09:00"


def source(ref="synthetic://news/a", *, published=BEFORE, observed="2026-11-20T10:00:00+09:00",
           status="CURRENT", publisher="合成通信"):
    raw = {
        "source_type": "NEWS",
        "publisher": publisher,
        "published_at": published,
        "observed_at": observed,
        "canonical_ref": ref,
        "authority": "SECONDARY",
        "status": status,
    }
    try:
        raw["source_id"] = deterministic_source_id(
            source_type="NEWS", publisher=publisher, published_at=published, canonical_ref=ref, content_hash=None
        )
    except (OverflowError, ValueError):
        # UTC に変換できない日時では ID を作れない。ID なしのまま両関数へ渡す。
        pass
    return raw


def edge(src, relation="SUPPORTS", *, created="2026-11-21T09:00:00+09:00", to=HYP):
    assert "source_id" in src, f"source() could not build a source_id for {src.get('published_at')!r}"
    return {"from": src["source_id"], "to": to, "relation": relation, "created_at": created, "actor": "RESEARCH"}


def ledger(sources=(), edges=()):
    return {"sources": list(sources), "facts": [], "edges": list(edges)}


def delta(payload, as_of=AS_OF):
    return build_thesis_evidence_delta(payload, hypothesis_ids=[HYP], as_of=as_of)


def age(sources, as_of=AS_OF):
    return compute_evidence_age(as_of=as_of, sources=list(sources))


def hyp(result):
    (only,) = result["hypotheses"]
    return only


def supporting_ids(result):
    return sorted(sid for item in hyp(result)["supporting"] for sid in item["source_ids"])


def by_id(result):
    return {entry["source_id"]: entry for entry in result["sources"]}


def stance_view(result):
    """支持・反証の結論部分だけ（除外一覧や件数メタ情報を除く）。"""
    return [
        {k: h[k] for k in ("hypothesis_id", "state", "supporting", "contradicting", "conflicting_articles",
                           "referenced_unclassified")}
        for h in result["hypotheses"]
    ]


# --- 正常 ---------------------------------------------------------------


def test_known_source_is_visible_in_both_with_same_identity_and_point_in_time():
    src = source()
    d = delta(ledger([src], [edge(src)]))
    a = age([src])

    assert d["status"] == "OK" and hyp(d)["state"] == STATE_SUPPORTING_ONLY
    assert supporting_ids(d) == [src["source_id"]]
    assert a["status"] == STATUS_OK
    entry = by_id(a)[src["source_id"]]
    assert entry["status"] == STATUS_OK
    assert entry["published_age_days"] == 5 and entry["checked_age_days"] == 5
    # 2つの結果は同じ瞬間を基準にしている（表記は違ってよい）
    assert d["point_in_time"]["applied"] is True
    assert d["as_of"] == "2026-11-25T00:00:00+00:00"
    assert a["as_of"] == AS_OF


def test_age_ok_does_not_imply_classification():
    """経過日数が出ていても、分類がない根拠は支持にも反証にも数えない。"""
    src = source()
    d = delta(ledger([src], [edge(src, "REFERENCES")]))
    a = age([src])
    assert by_id(a)[src["source_id"]]["status"] == STATUS_OK
    assert hyp(d)["state"] == STATE_UNDETERMINED
    assert hyp(d)["referenced_unclassified"] == 1


# --- as_of 後の情報が混ざらない ------------------------------------------


def test_future_check_is_neither_evidence_nor_last_check():
    src = source(observed=AFTER)  # 公表は as_of 前、確認は as_of 後
    d = delta(ledger([src], [edge(src)]))
    a = age([src])

    assert hyp(d)["state"] == STATE_UNDETERMINED
    assert {"source_id": src["source_id"], "reason": "observed after as_of (not yet known at that point)"} in d[
        "excluded_sources"
    ]
    entry = by_id(a)[src["source_id"]]
    assert entry["status"] == STATUS_UNKNOWN and CHECKED_IN_FUTURE in entry["reasons"]
    assert entry["last_checked_at"] is None and entry["checked_age_days"] is None


def test_later_recheck_never_becomes_the_last_check_at_as_of():
    """同じ根拠を as_of 後にもう一度確認した記録は、as_of 時点の最終確認として使われない。"""
    first = source()
    recheck = source(observed=AFTER)
    assert first["source_id"] == recheck["source_id"]  # observed_at は ID に含まれない

    entry = by_id(age([first, recheck]))[first["source_id"]]
    assert entry["status"] == STATUS_UNKNOWN
    assert CHECKED_IN_FUTURE in entry["reasons"]
    assert entry["last_checked_at"] is None and entry["check_state"] is None


def test_classification_created_after_as_of_is_not_counted_and_age_is_unaffected():
    src = source()
    d = delta(ledger([src], [edge(src, created=AFTER)]))
    a = age([src])
    assert hyp(d)["state"] == STATE_UNDETERMINED
    assert d["point_in_time"]["edges_created_after_as_of"] == 1
    assert by_id(a)[src["source_id"]]["status"] == STATUS_OK


def test_future_publication_is_excluded_by_delta_and_unknown_in_age():
    src = source(published=AFTER, observed=AFTER)
    d = delta(ledger([src], [edge(src, created=AFTER)]))
    a = age([src])
    assert hyp(d)["state"] == STATE_UNDETERMINED
    assert {"source_id": src["source_id"], "reason": "published after as_of"} in d["excluded_sources"]
    entry = by_id(a)[src["source_id"]]
    assert entry["status"] == STATUS_UNKNOWN and PUBLISHED_IN_FUTURE in entry["reasons"]


def test_adding_only_future_information_does_not_change_the_past_stance():
    """as_of 後の情報だけを足した ledger でも、as_of 時点の支持・反証は変わらない。"""
    past = source("synthetic://news/past")
    later = source("synthetic://news/later", published=AFTER, observed=AFTER)
    late_seen = source("synthetic://news/late-seen", observed=AFTER)
    past_only = ledger([past], [edge(past)])
    with_future = ledger(
        [past, later, late_seen],
        [
            edge(past),
            edge(past, "CHALLENGES", created=AFTER),  # 後日の反対分類
            edge(later, "CHALLENGES", created=AFTER),
            edge(late_seen, "INVALIDATES"),  # 分類は as_of 前だが、根拠を知ったのは as_of 後
        ],
    )
    baseline = delta(past_only)
    mixed = delta(with_future)
    assert stance_view(mixed) == stance_view(baseline)
    assert hyp(mixed)["state"] == STATE_SUPPORTING_ONLY
    assert mixed["point_in_time"]["edges_created_after_as_of"] == 2

    # 後の時点で見れば、後日の情報は反映される（情報そのものは捨てていない）
    assert hyp(delta(with_future, as_of="2026-11-27T09:00:00+09:00"))["state"] != STATE_SUPPORTING_ONLY


# --- 境界 ---------------------------------------------------------------


def test_information_exactly_at_as_of_is_known_in_both():
    src = source(published=AS_OF, observed=AS_OF)
    d = delta(ledger([src], [edge(src, created=AS_OF)]))
    entry = by_id(age([src]))[src["source_id"]]
    assert hyp(d)["state"] == STATE_SUPPORTING_ONLY
    assert entry["status"] == STATUS_OK
    assert entry["published_age_days"] == 0 and entry["checked_age_days"] == 0


def test_one_second_after_as_of_is_unknown_in_both():
    just_after = "2026-11-25T09:00:01+09:00"
    src = source(published=BEFORE, observed=just_after)
    d = delta(ledger([src], [edge(src)]))
    entry = by_id(age([src]))[src["source_id"]]
    assert hyp(d)["state"] == STATE_UNDETERMINED
    assert entry["status"] == STATUS_UNKNOWN and CHECKED_IN_FUTURE in entry["reasons"]


def test_same_instant_as_of_written_with_another_offset_gives_same_results():
    past = source("synthetic://news/past")
    late = source("synthetic://news/late", observed=AFTER)
    payload = ledger([past, late], [edge(past), edge(late, "CHALLENGES")])
    assert delta(payload, AS_OF) == delta(payload, AS_OF_UTC)
    jst, utc = age([past, late], AS_OF), age([past, late], AS_OF_UTC)
    assert jst["sources"] == utc["sources"] and jst["status"] == utc["status"]


# --- 日付の異常は UNKNOWN -------------------------------------------------


def test_timestamp_that_cannot_be_converted_to_utc_is_unknown_in_both():
    src = source(published="0001-01-01T00:00:00+09:00")
    assert "source_id" not in src
    d = delta(ledger([src]))
    a = age([src])
    assert d["status"] == "UNKNOWN" and hyp(d)["state"] == STATE_UNKNOWN
    assert a["status"] == STATUS_PARTIAL and a["counts"][STATUS_OK] == 0
    assert [p["problem"] for p in a["problems"]] == [SOURCE_INVALID]


def test_far_future_timestamp_is_not_counted_and_not_aged():
    src = source(published="9999-12-31T23:59:59Z", observed="9999-12-31T23:59:59Z")
    # Z（UTC）表記なので UTC 変換は桁あふれせず、ID は作れる。前提を明示する。
    assert "source_id" in src
    d = delta(ledger([src], [edge(src)]))
    entry = by_id(age([src]))[src["source_id"]]
    assert hyp(d)["state"] == STATE_UNDETERMINED
    assert entry["status"] == STATUS_UNKNOWN and entry["reasons"] == [TIMESTAMP_UNPARSEABLE]
    assert entry["published_age_days"] is None


def test_missing_check_time_is_unknown_or_invalid_never_defaulted():
    src = source()
    del src["observed_at"]
    d = delta(ledger([src]))
    a = age([src])
    assert d["status"] == "UNKNOWN" and hyp(d)["state"] == STATE_UNKNOWN
    assert a["status"] == STATUS_PARTIAL and a["sources"] == []
    assert a["problems"][0]["problem"] == SOURCE_INVALID


@pytest.mark.parametrize("bad", ["2026-11-25T09:00:00", "not-a-date", "", None, 20261125])
def test_invalid_as_of_is_unknown_in_age_and_rejected_by_delta(bad):
    src = source()
    a = age([src], as_of=bad)
    assert a["status"] == STATUS_UNKNOWN and a["sources"] == []
    assert a["problems"][0]["problem"] == AS_OF_INVALID
    if bad is None:
        # None は #1048 の契約では「時点を指定しない」なので、時点適用なしと明示される
        assert delta(ledger([src], [edge(src)]), as_of=None)["point_in_time"]["applied"] is False
    else:
        with pytest.raises(ValueError):
            delta(ledger([src], [edge(src)]), as_of=bad)


# --- 矛盾 ---------------------------------------------------------------


def test_repeated_checks_with_different_times_are_folded_by_age_and_unknown_in_delta():
    """ledger は同一 ID の別内容を受け付けないので、delta は推測せず UNKNOWN にする。"""
    first = source()
    second = source(observed="2026-11-22T10:00:00+09:00")
    d = delta(ledger([first, second], [edge(first)]))
    entry = by_id(age([first, second]))[first["source_id"]]
    assert d["status"] == "UNKNOWN" and hyp(d)["state"] == STATE_UNKNOWN
    assert entry["status"] == STATUS_OK and entry["check_count"] == 2
    assert entry["last_checked_at"] == "2026-11-22T01:00:00+00:00"


def test_disagreeing_status_at_same_check_instant_is_conflict_or_unknown():
    current = source()
    superseded = source(status="SUPERSEDED")
    d = delta(ledger([current, superseded], [edge(current)]))
    entry = by_id(age([current, superseded]))[current["source_id"]]
    assert d["status"] == "UNKNOWN" and hyp(d)["state"] == STATE_UNKNOWN
    assert entry["status"] == STATUS_UNKNOWN and CHECK_CONFLICT in entry["reasons"]


# --- 過去 status を復元しない ---------------------------------------------


def test_current_ledger_status_is_used_without_claiming_past_status():
    """as_of 時点では CURRENT だったかもしれない根拠も、ledger の現在の status で扱う。"""
    src = source(status="SUPERSEDED")
    d = delta(ledger([src], [edge(src)]))
    entry = by_id(age([src]))[src["source_id"]]
    assert hyp(d)["state"] == STATE_UNDETERMINED
    assert {"source_id": src["source_id"], "reason": "source status SUPERSEDED"} in d["excluded_sources"]
    assert entry["check_state"] == "SUPERSEDED"  # 記録された状態をそのまま表示（判定しない）
    text = json.dumps([d, entry], ensure_ascii=False).lower()
    for claim in ("status_at_as_of", "restored", "historical_status", "past_status"):
        assert claim not in text


# --- 欠損・副作用 ---------------------------------------------------------


def test_empty_inputs_are_undetermined_and_empty_not_ok_evidence():
    d = delta(ledger())
    a = age([])
    assert d["status"] == "OK" and hyp(d)["state"] == STATE_UNDETERMINED
    assert hyp(d)["supporting"] == [] and hyp(d)["contradicting"] == []
    assert a["status"] == STATUS_OK and a["sources"] == []


def test_inputs_are_not_mutated_and_results_are_deterministic():
    past = source("synthetic://news/past")
    late = source("synthetic://news/late", observed=AFTER)
    payload = ledger([past, late], [edge(past), edge(late, "CHALLENGES", created=AFTER)])
    sources = [past, late]
    payload_copy, sources_copy = copy.deepcopy(payload), copy.deepcopy(sources)
    assert delta(payload) == delta(payload)
    assert age(sources) == age(sources)
    assert payload == payload_copy and sources == sources_copy
    for text in (json.dumps(delta(payload)), json.dumps(age(sources), ensure_ascii=False)):
        for word in ("BUY", "SELL", "HOLD"):
            assert word not in text
