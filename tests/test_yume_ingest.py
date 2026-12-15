"""#1530 E1: 💰ユメの判断記録の取り込み・検証・編集検知（合成 fixture のみ）。

担当: 🪐ソラ（SORA_SCHEDULED）。契約: docs/platform/yume-virtual-trading-v1.md §2・§3。

fixture（tests/fixtures/yume/）はすべて合成で、実在の判断・銘柄ではない。
- comments_run1.json: 各状態を1件ずつ含む #1531 のコメント（時刻順ではない並びで保存）。
- comments_run2.json: run1 から 1003 のブロックを書き換え、1013 を削除し、1006 の
  壊れた JSON を直したもの（前回の出力を渡して EDITED / SOURCE_DELETED を確かめる）。
"""
from __future__ import annotations

import copy
import json
import random
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from scripts.yume import ingest_decisions as yume

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "yume"
SCHEMA = REPO / "data" / "contracts" / "yume-decision-v1.schema.json"
YUME = "From: 💰ユメ [YUME_CHATGPT_SCHEDULED]"


def _load(name: str):
    return json.loads((FIXTURE / name).read_text(encoding="utf-8"))


def _by_comment(output: dict) -> dict[int, dict]:
    return {item["comment_id"]: item for item in output["records"] + output["rejected"]}


@pytest.fixture(scope="module")
def run1() -> dict:
    return yume.ingest(_load("comments_run1.json"))


@pytest.fixture(scope="module")
def run2(run1) -> dict:
    return yume.ingest(_load("comments_run2.json"), previous=json.loads(yume.dumps(run1)))


def _comment(cid: int, created: str, decision: dict | None, *, updated: str | None = None, raw: str | None = None) -> dict:
    body = YUME + "\n\n合成。\n"
    if decision is not None or raw is not None:
        text = raw if raw is not None else json.dumps(decision, ensure_ascii=False)
        body += "\n```yume-decision-v1\n" + text + "\n```\n"
    return {
        "id": cid,
        "created_at": created,
        "updated_at": updated or created,
        "html_url": f"https://example.invalid/{cid}",
        "body": body,
    }


def _order(decision_id: str = "YD-20261213-01", **override) -> dict:
    decision = {
        "schema": "yume-decision-v1",
        "decision_id": decision_id,
        "type": "ORDER",
        "order": {"side": "BUY", "code": "9999", "quantity": 100, "order_type": "MARKET_NEXT_OPEN"},
        "information": [{"source": "pages:/", "as_of": "2026-12-12", "fetched_at": "2026-12-13T08:00:00+09:00"}],
        "market_context": "合成",
        "reasons": {"selection": "s", "timing": "t", "size": "z"},
        "lab_inputs": [],
        "hypothesis": "合成",
        "expectation": {"gain": "UNKNOWN", "loss": "UNKNOWN", "horizon": "UNKNOWN"},
        "counter_evidence": [],
        "uncertainty": "合成",
        "invalidation": ["合成"],
        "alternatives": ["現金のまま待つ"],
        "missing_info": [],
    }
    decision.update(override)
    return decision


# ---------------------------------------------------------------------------
# 各状態（Acceptance Criteria）
# ---------------------------------------------------------------------------

EXPECTED_RUN1 = {
    1001: "OPERATOR_NOTE",
    1002: "OK",  # START
    1003: "OK",  # LIMIT の ORDER
    1004: "UNAUTHORIZED_AUTHOR",
    1005: "NO_BLOCK",
    1006: "INVALID_JSON",
    1007: "MISSING_FIELDS",
    1008: "EDITED",
    1009: "DUPLICATE",
    1010: "LOOKAHEAD_SUSPECT",
    1011: "START_DUPLICATE",
    1012: "ORPHAN",  # 存在しない decision_id への POSTMORTEM
    1013: "OK",  # CORRECTION（参照先あり）
    1014: "MULTIPLE_BLOCKS",
    1015: "OK",  # SKIP（情報の日付 = 記録の JST 日付は先読みではない）
    1016: "OK",  # CANCEL（参照先あり）
    1017: "ORPHAN",  # 後から書かれる判断への POSTMORTEM
    1018: "OK",  # HOLD
    1019: "INVALID_JSON",  # キーの重複
    1020: "UNCLOSED_BLOCK",
}


def test_run1_assigns_each_state(run1):
    by = _by_comment(run1)
    actual = {cid: item.get("status", item.get("reason")) for cid, item in by.items()}
    assert actual == EXPECTED_RUN1
    assert run1["schema"] == "yume-decisions-v1"
    assert run1["source_issue"] == 1531
    assert set(run1) == {"schema", "source_issue", "records", "rejected"}


def test_record_fields(run1):
    record = _by_comment(run1)[1003]
    assert record["comment_id"] == 1003
    assert record["recorded_at"] == "2026-12-13T00:10:00Z"  # created_at（§2）
    assert record["decision_id"] == "YD-20261213-02"
    assert record["type"] == "ORDER"
    assert record["status"] == "OK" and record["status_reasons"] == []
    assert len(record["body_sha256"]) == 64
    assert record["decision"]["order"]["order_type"] == "LIMIT"


def test_rejected_details(run1):
    by = _by_comment(run1)
    assert by[1007]["details"] == ["hypothesis", "invalidation"]
    assert by[1019]["details"] == ["duplicate key: decision_id"]
    assert by[1004]["details"] == ["From: 🌙ルナ [LUNA_CHATGPT_SCHEDULED]"]
    for item in run1["rejected"]:
        assert "decision" not in item  # 取り込まない


def test_lookahead_lists_every_offending_item(run1):
    record = _by_comment(run1)[1010]
    assert record["lookahead_items"] == ["information[0].as_of", "information[1].fetched_at"]


def test_duplicate_keeps_first_decision(run1):
    by = _by_comment(run1)
    assert by[1003]["status"] == "OK"
    assert by[1009]["status"] == "DUPLICATE"
    assert by[1003]["decision_id"] == by[1009]["decision_id"]


def test_only_ok_records_are_eligible(run1):
    eligible = [r["comment_id"] for r in run1["records"] if r["status"] == "OK"]
    assert eligible == [1002, 1003, 1013, 1015, 1016, 1018]


# ---------------------------------------------------------------------------
# 前回の出力との差分（最初の版を残す）
# ---------------------------------------------------------------------------

def test_previous_output_detects_block_change_and_keeps_first_version(run1, run2):
    first = _by_comment(run1)[1003]
    record = _by_comment(run2)[1003]
    assert record["status"] == "EDITED"
    assert record["decision"] == first["decision"]  # 最初の版
    assert record["decision"]["order"]["limit_price"] == 1234.5
    assert record["body_sha256"] == first["body_sha256"]
    assert record["current_body_sha256"] != first["body_sha256"]
    assert record["recorded_at"] == first["recorded_at"]
    assert record["updated_at"] == "2026-12-14T00:00:00Z"


def test_previous_output_block_change_detected_even_if_updated_at_unchanged(run1):
    comments = _load("comments_run1.json")
    for comment in comments:
        if comment["id"] == 1015:
            comment["body"] = comment["body"].replace("合成の仮説（fixture）", "書き換えた仮説")
            assert comment["updated_at"] == comment["created_at"]
    output = yume.ingest(comments, previous=json.loads(yume.dumps(run1)))
    record = _by_comment(output)[1015]
    assert record["status"] == "EDITED"
    assert record["decision"]["hypothesis"] == "合成の仮説（fixture）"


def test_previous_output_kept_when_comment_becomes_invalid(run1):
    comments = _load("comments_run1.json")
    for comment in comments:
        if comment["id"] == 1018:
            comment["body"] = YUME + "\n\nブロックを消した。"
            comment["updated_at"] = "2026-12-14T00:00:00Z"
    record = _by_comment(yume.ingest(comments, previous=json.loads(yume.dumps(run1))))[1018]
    assert record["status"] == "EDITED"
    assert record["current_rejected_reason"] == "NO_BLOCK"
    assert record["decision"]["type"] == "HOLD"


def test_deleted_comment_is_kept_as_source_deleted(run1, run2):
    record = _by_comment(run2)[1013]
    assert record["status"] == "SOURCE_DELETED"
    assert record["decision"] == _by_comment(run1)[1013]["decision"]


def test_deleted_edited_record_keeps_edited_history(run2):
    comments = [c for c in _load("comments_run2.json") if c["id"] != 1003]
    record = _by_comment(yume.ingest(comments, previous=json.loads(yume.dumps(run2))))[1003]
    assert record["status"] == "SOURCE_DELETED"
    assert record["status_reasons"] == ["SOURCE_DELETED", "EDITED"]


def test_rejected_then_edited_comment_is_edited(run2):
    record = _by_comment(run2)[1006]
    assert record["status"] == "EDITED"
    assert record["decision_id"] == "YD-20261213-14"


def test_edited_status_is_sticky(run2):
    again = yume.ingest(_load("comments_run2.json"), previous=json.loads(yume.dumps(run2)))
    assert yume.dumps(again) == yume.dumps(run2)


def test_unchanged_previous_is_idempotent(run1):
    again = yume.ingest(_load("comments_run1.json"), previous=json.loads(yume.dumps(run1)))
    assert yume.dumps(again) == yume.dumps(run1)


# ---------------------------------------------------------------------------
# 決まった出力（キー順・並び順）
# ---------------------------------------------------------------------------

def test_same_input_same_bytes_regardless_of_input_order(run1):
    comments = _load("comments_run1.json")
    expected = yume.dumps(run1)
    for seed in range(5):
        shuffled = copy.deepcopy(comments)
        random.Random(seed).shuffle(shuffled)
        assert yume.dumps(yume.ingest(shuffled)) == expected


def test_output_is_sorted(run1):
    keys = [(r["recorded_at"], r["comment_id"]) for r in run1["records"]]
    assert keys == sorted(keys)
    keys = [(r["recorded_at"], r["comment_id"]) for r in run1["rejected"]]
    assert keys == sorted(keys)
    text = yume.dumps(run1)
    assert text.endswith("}\n")
    assert json.dumps(json.loads(text), ensure_ascii=False, indent=2, sort_keys=True) + "\n" == text


# ---------------------------------------------------------------------------
# 個別の判定
# ---------------------------------------------------------------------------

def test_lookahead_datetime_boundary():
    equal = _order(information=[{"source": "x", "as_of": "2026-12-13T09:00:00+09:00", "fetched_at": "2026-12-13T00:00:00Z"}])
    later = _order(information=[{"source": "x", "as_of": "2026-12-13", "fetched_at": "2026-12-13T00:00:01Z"}])
    out = yume.ingest([
        _comment(1, "2026-12-13T00:00:00Z", equal),
        _comment(2, "2026-12-13T00:00:00Z", dict(later, decision_id="YD-20261213-02")),
    ])
    by = _by_comment(out)
    assert by[1]["status"] == "OK"
    assert by[2]["status"] == "LOOKAHEAD_SUSPECT"
    assert by[2]["lookahead_items"] == ["information[0].fetched_at"]


def test_date_only_lookahead_uses_jst_date():
    # 2026-12-12T15:30Z は JST では 12/13 0:30。as_of 12/13 は先読みではない。
    decision = _order(information=[{"source": "x", "as_of": "2026-12-13", "fetched_at": "2026-12-13"}])
    out = yume.ingest([_comment(1, "2026-12-12T15:30:00Z", decision)])
    assert out["records"][0]["status"] == "OK"
    out = yume.ingest([_comment(1, "2026-12-12T14:30:00Z", decision)])
    assert out["records"][0]["status"] == "LOOKAHEAD_SUSPECT"


# #1542: created_at は秒単位。同じ秒の中の fetched_at / as_of は先読みでないと証明できない。
@pytest.mark.parametrize(
    ("fetched_at", "status", "same_second"),
    [
        ("2026-12-12T17:42:15.999Z", "OK", False),
        ("2026-12-12T17:42:16Z", "OK", False),  # 同時刻は先読みではない
        ("2026-12-12T17:42:16.176Z", "LOOKAHEAD_SUSPECT", True),
        ("2026-12-13T02:42:16.999+09:00", "LOOKAHEAD_SUSPECT", True),  # 別のタイムゾーン表記でも同じ秒
        ("2026-12-12T17:42:17Z", "LOOKAHEAD_SUSPECT", False),
        ("2026-12-12T17:42:17.001Z", "LOOKAHEAD_SUSPECT", False),
    ],
)
def test_same_second_lookahead_boundary(fetched_at, status, same_second):
    decision = _order(information=[{"source": "x", "as_of": "2026-12-12", "fetched_at": fetched_at}])
    record = yume.ingest([_comment(1, "2026-12-12T17:42:16Z", decision)])["records"][0]
    assert record["status"] == status
    if status == "OK":
        assert "lookahead_items" not in record
    else:
        assert record["lookahead_items"] == ["information[0].fetched_at"]
    if same_second:
        assert record["lookahead_same_second_items"] == ["information[0].fetched_at"]
    else:
        assert "lookahead_same_second_items" not in record


def test_date_only_as_of_is_never_same_second():
    # 日付だけの as_of は JST の日付で比べる（従来どおり）。同じ秒の一覧には入らない。
    decision = _order(information=[{"source": "x", "as_of": "2026-12-13", "fetched_at": "2026-12-12T17:42:16Z"}])
    record = yume.ingest([_comment(1, "2026-12-12T14:42:16Z", decision)])["records"][0]
    assert record["status"] == "LOOKAHEAD_SUSPECT"
    assert record["lookahead_items"] == ["information[0].as_of", "information[0].fetched_at"]
    assert "lookahead_same_second_items" not in record


def test_same_second_items_are_a_subset_when_mixed():
    decision = _order(information=[
        {"source": "a", "as_of": "2026-12-12T17:42:16.500Z", "fetched_at": "2026-12-12T17:42:16.176Z"},
        {"source": "b", "as_of": "2026-12-12", "fetched_at": "2026-12-12T17:42:18Z"},
        {"source": "c", "as_of": "2026-12-12T17:42:15Z", "fetched_at": "2026-12-12T17:42:16Z"},
    ])
    record = yume.ingest([_comment(1, "2026-12-12T17:42:16Z", decision)])["records"][0]
    assert record["status"] == "LOOKAHEAD_SUSPECT"
    assert record["lookahead_items"] == [
        "information[0].as_of",
        "information[0].fetched_at",
        "information[1].fetched_at",
    ]
    assert record["lookahead_same_second_items"] == ["information[0].as_of", "information[0].fetched_at"]
    assert set(record["lookahead_same_second_items"]) <= set(record["lookahead_items"])


def test_same_second_survives_carry_forward():
    # 前回の出力から引き継いだ記録でも、同じ秒の区別は毎回計算し直す。
    decision = _order(information=[{"source": "x", "as_of": "2026-12-12", "fetched_at": "2026-12-12T17:42:16.176Z"}])
    comments = [_comment(1, "2026-12-12T17:42:16Z", decision)]
    first = yume.ingest(comments)
    second = yume.ingest(comments, previous=json.loads(yume.dumps(first)))
    assert yume.dumps(second) == yume.dumps(first)
    assert second["records"][0]["lookahead_same_second_items"] == ["information[0].fetched_at"]


def _without_evidence_fields(output: dict) -> dict:
    stripped = copy.deepcopy(output)
    for record in stripped["records"]:
        record.pop("evidence_status", None)
        record.pop("evidence_linked_by", None)
    return stripped


def test_existing_outputs_unchanged_by_same_second_field(run1, run2):
    # 該当なしの記録には項目を出さない: #1542 前（main 6c58c0a）の出力と1バイトも変わらない。
    # #1589 で POSTMORTEM に足した evidence_status を除くと、#1589 前の出力と1バイトも変わらない。
    import hashlib

    assert hashlib.sha256(yume.dumps(_without_evidence_fields(run1)).encode("utf-8")).hexdigest() == (
        "582c5b64dcd0c3a9b31b0b885ccf26f8a8bae81a52c45f1d521fae657e7f038a"
    )
    assert hashlib.sha256(yume.dumps(_without_evidence_fields(run2)).encode("utf-8")).hexdigest() == (
        "9ece15d5c0b5f918803dc53881893efd012cab5008dace0dcbe0130551ac0584"
    )
    for record in run1["records"] + run2["records"]:
        assert "lookahead_same_second_items" not in record


def test_existing_outputs_with_evidence_status(run1, run2):
    # #1589 後の出力そのもの。違いは POSTMORTEM（1012・1017、fill_evidence = "ledger:none"）の
    # evidence_status = LINKED だけ。
    import hashlib

    assert hashlib.sha256(yume.dumps(run1).encode("utf-8")).hexdigest() == (
        "b771b98909ada3e9f09b37144be27fd7be655cd77a75aeb6a23413d8e93d35a1"
    )
    assert hashlib.sha256(yume.dumps(run2).encode("utf-8")).hexdigest() == (
        "190b2c0e72573f28f8a3f98a947c93f0b0ca6a6da20d36fdc7e07fd2db1886bf"
    )
    for output in (run1, run2):
        with_status = {r["comment_id"]: r["evidence_status"] for r in output["records"] if "evidence_status" in r}
        assert with_status == {1012: "LINKED", 1017: "LINKED"}
        assert all("evidence_linked_by" not in r for r in output["records"])


@pytest.mark.parametrize(
    ("override", "detail"),
    [
        ({"information": [{"source": "x", "as_of": "2026-12-12T10:00:00", "fetched_at": "2026-12-12"}]}, "information[0].as_of"),
        ({"information": []}, "information"),
        ({"order": {"side": "BUY", "code": "9999", "quantity": 100, "order_type": "LIMIT", "valid_until": "2026-12-20"}}, "order.limit_price"),
        ({"order": {"side": "BUY", "code": "9999", "quantity": 100, "order_type": "LIMIT", "limit_price": 100, "valid_until": "2026-02-30"}}, "order.valid_until"),
        ({"order": {"side": "BUY", "code": "9999", "quantity": 100, "order_type": "LIMIT", "limit_price": 100, "valid_until": "2026-13-01"}}, "order.valid_until"),
        ({"order": {"side": "HOLD", "code": "9999", "quantity": 100, "order_type": "MARKET_NEXT_OPEN"}}, "order.side"),
        ({"order": {"side": "BUY", "code": "9999", "quantity": 0, "order_type": "MARKET_NEXT_OPEN"}}, "order.quantity"),
        ({"order": {"side": "BUY", "code": "9999", "quantity": True, "order_type": "MARKET_NEXT_OPEN"}}, "order.quantity"),
        ({"alternatives": []}, "alternatives"),
        ({"decision_id": "YD-2026121-01"}, "decision_id"),
        ({"schema": "yume-decision-v0"}, "schema"),
        ({"type": "BUY"}, "type"),
    ],
)
def test_invalid_fields_are_rejected(override, detail):
    out = yume.ingest([_comment(1, "2026-12-13T00:00:00Z", _order(**override))])
    assert out["records"] == []
    rejected = out["rejected"][0]
    assert rejected["reason"] in {"INVALID_FIELDS", "MISSING_FIELDS"}
    assert detail in rejected["details"]


def test_correction_requires_target():
    decision = {"schema": "yume-decision-v1", "decision_id": "YD-20261213-02", "type": "CORRECTION"}
    out = yume.ingest([_comment(1, "2026-12-13T00:00:00Z", decision)])
    assert out["rejected"][0]["reason"] == "MISSING_FIELDS"
    assert out["rejected"][0]["details"] == ["corrections", "target_decision_id"]


# 契約 §3（PR #1533 HEAD 05aae8d）の START / CANCEL / CORRECTION の項目。
START = {"schema": "yume-decision-v1", "decision_id": "YD-20261213-01", "type": "START", "initial_cash_jpy": 4000000, "start_date": "2026-12-14"}
CANCEL = {"schema": "yume-decision-v1", "decision_id": "YD-20261213-03", "type": "CANCEL", "target_decision_id": "YD-20261213-02", "reason": "合成"}
FIX = {"field": "reasons.size", "before": "a", "after": "b", "reason": "記述の誤り"}
CORRECTION = {"schema": "yume-decision-v1", "decision_id": "YD-20261213-04", "type": "CORRECTION", "target_decision_id": "YD-20261213-02", "corrections": [FIX]}


def test_start_cancel_correction_contract_fields_ok():
    out = yume.ingest([
        _comment(1, "2026-12-13T00:00:00Z", START),
        _comment(2, "2026-12-13T00:01:00Z", _order("YD-20261213-02")),
        _comment(3, "2026-12-13T00:02:00Z", CANCEL),
        _comment(4, "2026-12-13T00:03:00Z", CORRECTION),
        _comment(5, "2026-12-13T00:04:00Z", dict(START, decision_id="YD-20261213-05", start_date="2026-12-13", note="合成")),
    ])
    assert [r["status"] for r in out["records"]] == ["OK", "OK", "OK", "OK", "START_DUPLICATE"]
    assert out["rejected"] == []


@pytest.mark.parametrize(
    ("decision", "reason", "detail"),
    [
        ({k: v for k, v in START.items() if k != "initial_cash_jpy"}, "MISSING_FIELDS", "initial_cash_jpy"),
        (dict(START, initial_cash_jpy=4000000.0), "INVALID_FIELDS", "initial_cash_jpy"),
        (dict(START, initial_cash_jpy=0), "INVALID_FIELDS", "initial_cash_jpy"),
        # 契約 §1 の初期資金は 4,000,000 円で固定（桁の書き間違いを起点にしない）。
        (dict(START, initial_cash_jpy=40000000), "INVALID_FIELDS", "initial_cash_jpy"),
        (dict(START, initial_cash_jpy=3999999), "INVALID_FIELDS", "initial_cash_jpy"),
        (dict(START, start_date="2026-02-30"), "INVALID_FIELDS", "start_date"),
        # 2026-12-13T00:00Z は JST 12/13。記録時刻より前の開始日は不可。
        (dict(START, start_date="2026-12-12"), "INVALID_FIELDS", "start_date"),
        (dict(START, note=1), "INVALID_FIELDS", "note"),
        ({k: v for k, v in CANCEL.items() if k != "reason"}, "MISSING_FIELDS", "reason"),
        (dict(CANCEL, reason=" "), "INVALID_FIELDS", "reason"),
        (dict(CORRECTION, corrections=[]), "INVALID_FIELDS", "corrections"),
        (dict(CORRECTION, corrections=[{k: v for k, v in FIX.items() if k != "before"}]), "INVALID_FIELDS", "corrections[0].before"),
        (dict(CORRECTION, corrections=[dict(FIX, reason="")]), "INVALID_FIELDS", "corrections[0].reason"),
        (dict(CORRECTION, corrections=[dict(FIX, field="order.limit_price")]), "INVALID_FIELDS", "corrections[0].field"),
        (dict(CORRECTION, corrections=[dict(FIX, field="order")]), "INVALID_FIELDS", "corrections[0].field"),
        (dict(CORRECTION, corrections=[dict(FIX, field="Order.price")]), "INVALID_FIELDS", "corrections[0].field"),
        (dict(CORRECTION, corrections=[dict(FIX, field=" ORDER[0]")]), "INVALID_FIELDS", "corrections[0].field"),
    ],
)
def test_start_cancel_correction_contract_fields_rejected(decision, reason, detail):
    out = yume.ingest([_comment(1, "2026-12-13T00:00:00Z", decision)])
    assert out["records"] == []
    assert out["rejected"][0]["reason"] == reason
    assert detail in out["rejected"][0]["details"]
    # JSON Schema では表せないもの（取り込み側だけが確かめる）: 記録時刻との比較、
    # 実在しない日付（pattern のみ）、4000000.0（JSON Schema では integer 扱い）。
    schema_limits = (
        decision.get("start_date") in {"2026-12-12", "2026-02-30"}
        or isinstance(decision.get("initial_cash_jpy"), float)
    )
    if not schema_limits:
        validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
        assert not validator.is_valid(decision)


def test_correction_of_non_order_field_named_like_order_is_allowed():
    fix = dict(FIX, field="orderly_note")
    out = yume.ingest([
        _comment(1, "2026-12-13T00:01:00Z", _order("YD-20261213-02")),
        _comment(2, "2026-12-13T00:03:00Z", dict(CORRECTION, corrections=[fix])),
    ])
    assert [r["status"] for r in out["records"]] == ["OK", "OK"]


def test_non_object_block_is_invalid_json():
    out = yume.ingest([_comment(1, "2026-12-13T00:00:00Z", None, raw="[1, 2]")])
    assert out["rejected"][0]["reason"] == "INVALID_JSON"
    out = yume.ingest([_comment(1, "2026-12-13T00:00:00Z", None, raw='{"a": NaN}')])
    assert out["rejected"][0]["reason"] == "INVALID_JSON"


def test_crlf_body_is_read_like_lf():
    lf = _comment(1, "2026-12-13T00:00:00Z", _order())
    crlf = dict(lf, body=lf["body"].replace("\n", "\r\n"))
    out_lf = yume.ingest([lf])
    out_crlf = yume.ingest([crlf])
    assert out_crlf["records"][0]["status"] == "OK"
    assert out_crlf["records"][0]["body_sha256"] == out_lf["records"][0]["body_sha256"]
    assert yume.dumps(out_crlf) == yume.dumps(out_lf)


def test_crlf_only_change_is_not_a_block_change(run1):
    comments = _load("comments_run1.json")
    for comment in comments:
        comment["body"] = comment["body"].replace("\n", "\r\n")
    again = yume.ingest(comments, previous=json.loads(yume.dumps(run1)))
    assert yume.dumps(again) == yume.dumps(run1)


@pytest.mark.parametrize("number", ["1e400", "-1e400"])
def test_overflowing_float_is_invalid_json(number):
    raw = json.dumps(_order(), ensure_ascii=False)[:-1] + f', "extra": {number}}}'
    out = yume.ingest([_comment(1, "2026-12-13T00:00:00Z", None, raw=raw)])
    assert out["records"] == []
    assert out["rejected"][0]["reason"] == "INVALID_JSON"


def test_from_line_must_be_first_line():
    comment = _comment(1, "2026-12-13T00:00:00Z", _order())
    comment["body"] = "前置き\n" + comment["body"]
    out = yume.ingest([comment])
    assert out["rejected"][0]["reason"] == "UNAUTHORIZED_AUTHOR"


# ---------------------------------------------------------------------------
# 入力の形
# ---------------------------------------------------------------------------

def test_duplicate_comment_id_in_input_is_an_error():
    comment = _comment(1, "2026-12-13T00:00:00Z", _order())
    with pytest.raises(yume.InputError):
        yume.ingest([comment, comment])


@pytest.mark.parametrize(
    "previous",
    [
        {"schema": "other", "source_issue": 1531, "records": []},
        {"schema": "yume-decisions-v1", "source_issue": 1532, "records": []},
        {"schema": "yume-decisions-v1", "source_issue": 1531, "records": [{"comment_id": 1}]},
    ],
)
def test_bad_previous_is_an_error(previous):
    with pytest.raises(yume.InputError):
        yume.ingest([], previous=previous)


def test_naive_github_timestamp_is_an_error():
    comment = _comment(1, "2026-12-13T00:00:00", _order())
    with pytest.raises(yume.InputError):
        yume.ingest([comment])


# ---------------------------------------------------------------------------
# JSON Schema と取り込みの判定が一致する
# ---------------------------------------------------------------------------

def _decision_blocks(name: str) -> dict[int, dict]:
    blocks = {}
    for comment in _load(name):
        content, problem = yume._extract_block(comment["body"])
        if problem is None:
            decision, _error = yume._parse_block(content)
            if decision is not None:
                blocks[comment["id"]] = decision
    return blocks


def test_schema_agrees_with_ingest(run1):
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    by = _by_comment(run1)
    blocks = _decision_blocks("comments_run1.json")
    assert blocks  # 空の比較で通らないように
    for cid, decision in blocks.items():
        if by[cid].get("reason") in {"OPERATOR_NOTE", "UNAUTHORIZED_AUTHOR"}:
            continue
        schema_ok = validator.is_valid(decision)
        ingest_ok = "status" in by[cid]
        assert schema_ok == ingest_ok, cid


@pytest.mark.parametrize(
    "override",
    [
        {"information": [{"source": "x", "as_of": "2026-12-12T10:00:00", "fetched_at": "2026-12-12"}]},
        {"order": {"side": "BUY", "code": "9999", "quantity": 100, "order_type": "LIMIT", "valid_until": "2026-12-20"}},
        {"alternatives": []},
        {"hypothesis": "  "},
    ],
)
def test_schema_rejects_what_ingest_rejects(override):
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    decision = _order(**override)
    assert not validator.is_valid(decision)
    out = yume.ingest([_comment(1, "2026-12-13T00:00:00Z", decision)])
    assert out["records"] == []


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def test_cli_writes_deterministic_output(tmp_path, run1):
    first = tmp_path / "out1.json"
    cmd = [sys.executable, "-m", "scripts.yume.ingest_decisions", "--comments", str(FIXTURE / "comments_run1.json"), "--output", str(first)]
    result = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert first.read_text(encoding="utf-8") == yume.dumps(run1)
    assert "records=12 rejected=8" in result.stdout

    second = tmp_path / "out2.json"
    cmd = [
        sys.executable, "-m", "scripts.yume.ingest_decisions",
        "--comments", str(FIXTURE / "comments_run2.json"),
        "--previous", str(first),
        "--output", str(second),
    ]
    result = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    output = json.loads(second.read_text(encoding="utf-8"))
    assert _by_comment(output)[1003]["status"] == "EDITED"
    assert _by_comment(output)[1013]["status"] == "SOURCE_DELETED"


def test_cli_rejects_bad_input(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"not": "a list"}', encoding="utf-8")
    out = tmp_path / "out.json"
    cmd = [sys.executable, "-m", "scripts.yume.ingest_decisions", "--comments", str(bad), "--output", str(out)]
    result = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert not out.exists()


# ---------------------------------------------------------------------------
# #1589（💰ユメ YR-20261215-04）: fill_evidence が null の POSTMORTEM は「証跡待ち」
# ---------------------------------------------------------------------------

def _postmortem(decision_id: str = "YD-20261213-03", target: str = "YD-20261213-02", **override) -> dict:
    decision = {
        "schema": "yume-decision-v1",
        "decision_id": decision_id,
        "type": "POSTMORTEM",
        "target_decision_id": target,
        "fill_evidence": None,
        "result": "台帳待ち",
        "hypothesis_outcome": "UNRESOLVED",
        "decision_quality": "合成",
        "luck_vs_skill": "合成",
        "improvement_requests": [],
        "lab_contribution_hypothesis": "合成",
    }
    decision.update(override)
    return decision


def _evidence_fix(decision_id: str = "YD-20261213-04", target: str = "YD-20261213-03", **fix) -> dict:
    item = {"field": "fill_evidence", "before": None, "after": "ledger:fills/YD-20261213-02", "reason": "正式台帳ができた"}
    item.update(fix)
    return {
        "schema": "yume-decision-v1",
        "decision_id": decision_id,
        "type": "CORRECTION",
        "target_decision_id": target,
        "corrections": [item],
    }


def _pending_comments(*extra: dict) -> list[dict]:
    comments = [
        _comment(1, "2026-12-13T00:00:00Z", START),
        _comment(2, "2026-12-13T00:01:00Z", _order("YD-20261213-02")),
        _comment(3, "2026-12-14T09:00:00Z", _postmortem()),
    ]
    return comments + list(extra)


def _record(output: dict, cid: int) -> dict:
    return {record["comment_id"]: record for record in output["records"]}[cid]


def test_null_fill_evidence_is_taken_in_as_pending():
    out = yume.ingest(_pending_comments())
    assert out["rejected"] == []
    record = _record(out, 3)
    assert record["status"] == "OK"
    assert record["evidence_status"] == "PENDING"
    assert "evidence_linked_by" not in record
    assert record["decision"]["fill_evidence"] is None
    # START・ORDER には付けない
    assert "evidence_status" not in _record(out, 1) and "evidence_status" not in _record(out, 2)


def test_missing_fill_evidence_key_is_still_missing_fields():
    decision = _postmortem()
    del decision["fill_evidence"]
    out = yume.ingest([_comment(3, "2026-12-14T09:00:00Z", decision)])
    assert out["records"] == []
    assert out["rejected"][0]["reason"] == "MISSING_FIELDS"
    assert out["rejected"][0]["details"] == ["fill_evidence"]


@pytest.mark.parametrize("value", ["", "  "])
def test_blank_fill_evidence_is_invalid(value):
    out = yume.ingest([_comment(3, "2026-12-14T09:00:00Z", _postmortem(fill_evidence=value))])
    assert out["records"] == []
    assert out["rejected"][0]["reason"] == "INVALID_FIELDS"
    assert out["rejected"][0]["details"] == ["fill_evidence"]


@pytest.mark.parametrize(
    "key",
    ["result", "decision_quality", "luck_vs_skill", "lab_contribution_hypothesis", "hypothesis_outcome", "improvement_requests"],
)
def test_other_postmortem_fields_are_still_required_when_null(key):
    out = yume.ingest([_comment(3, "2026-12-14T09:00:00Z", _postmortem(**{key: None}))])
    assert out["rejected"][0]["reason"] == "MISSING_FIELDS"
    assert out["rejected"][0]["details"] == [key]


def test_written_fill_evidence_is_linked():
    out = yume.ingest(_pending_comments()[:2] + [_comment(3, "2026-12-14T09:00:00Z", _postmortem(fill_evidence="ledger:x"))])
    record = _record(out, 3)
    assert record["evidence_status"] == "LINKED"
    assert "evidence_linked_by" not in record


def test_correction_links_pending_postmortem_without_rewriting_it():
    pending = yume.ingest(_pending_comments())
    out = yume.ingest(_pending_comments(_comment(4, "2026-12-16T09:00:00Z", _evidence_fix())))
    record = _record(out, 3)
    assert record["evidence_status"] == "LINKED"
    assert record["evidence_linked_by"] == "YD-20261213-04"
    # 元の記録（判断の中身・ハッシュ・状態）は変わらない
    before = _record(pending, 3)
    for key in ("decision", "body_sha256", "status", "status_reasons", "recorded_at"):
        assert record[key] == before[key]
    assert record["decision"]["fill_evidence"] is None
    assert _record(out, 4)["status"] == "OK"
    assert "evidence_status" not in _record(out, 4)


def test_link_survives_carry_forward():
    comments = _pending_comments(_comment(4, "2026-12-16T09:00:00Z", _evidence_fix()))
    first = yume.ingest(comments)
    second = yume.ingest(comments, previous=json.loads(yume.dumps(first)))
    assert yume.dumps(second) == yume.dumps(first)
    # 前回 LINKED でも、今回 CORRECTION が無ければ決め直して PENDING（前回の値は使わない）
    third = yume.ingest(_pending_comments(), previous=json.loads(yume.dumps(_without_evidence_fields(first))))
    record = _record(third, 3)
    assert record["evidence_status"] == "PENDING"
    deleted = _record(third, 4)
    assert deleted["status"] == "SOURCE_DELETED"


@pytest.mark.parametrize(
    "fix",
    [
        {"field": "result"},  # fill_evidence 以外の訂正
        {"before": "ledger:old"},  # null からの追記ではない
        {"after": None},  # 参照が無い
        {"after": " "},  # 空白だけの参照
    ],
)
def test_correction_that_does_not_add_evidence_does_not_link(fix):
    out = yume.ingest(_pending_comments(_comment(4, "2026-12-16T09:00:00Z", _evidence_fix(**fix))))
    assert _record(out, 3)["evidence_status"] == "PENDING"
    assert "evidence_linked_by" not in _record(out, 3)


def test_correction_that_is_not_ok_does_not_link():
    # 編集されたコメント（EDITED）や参照先より前の CORRECTION（ORPHAN）は結びつけない
    edited = _comment(4, "2026-12-16T09:00:00Z", _evidence_fix(), updated="2026-12-16T09:05:00Z")
    out = yume.ingest(_pending_comments(edited))
    assert _record(out, 4)["status"] == "EDITED"
    assert _record(out, 3)["evidence_status"] == "PENDING"
    early = _comment(4, "2026-12-14T08:00:00Z", _evidence_fix())
    out = yume.ingest(_pending_comments(early))
    assert _record(out, 4)["status"] == "ORPHAN"
    assert _record(out, 3)["evidence_status"] == "PENDING"


def test_correction_to_a_non_postmortem_does_not_link():
    fix = _evidence_fix(target="YD-20261213-02")
    out = yume.ingest(_pending_comments(_comment(4, "2026-12-16T09:00:00Z", fix)))
    assert _record(out, 4)["status"] == "OK"
    assert "evidence_status" not in _record(out, 2)
    assert _record(out, 3)["evidence_status"] == "PENDING"


def test_first_link_is_kept():
    out = yume.ingest(_pending_comments(
        _comment(4, "2026-12-16T09:00:00Z", _evidence_fix("YD-20261213-04")),
        # 5・6 も結びつけの条件（before null → 参照）を満たす OK の CORRECTION だが、すでに LINKED なので上書きしない
        _comment(5, "2026-12-17T09:00:00Z", _evidence_fix("YD-20261213-05", after="ledger:y")),
        _comment(6, "2026-12-18T09:00:00Z", _evidence_fix("YD-20261213-06")),
    ))
    assert [_record(out, cid)["status"] for cid in (4, 5, 6)] == ["OK", "OK", "OK"]
    assert _record(out, 3)["evidence_linked_by"] == "YD-20261213-04"


def test_correction_does_not_link_a_postmortem_that_is_not_ok():
    # 編集された POSTMORTEM（EDITED）は、OK の CORRECTION があっても証跡待ちのまま
    edited = _comment(3, "2026-12-14T09:00:00Z", _postmortem(), updated="2026-12-14T09:05:00Z")
    comments = _pending_comments()[:2] + [edited, _comment(4, "2026-12-16T09:00:00Z", _evidence_fix())]
    out = yume.ingest(comments)
    assert _record(out, 3)["status"] == "EDITED"
    assert _record(out, 4)["status"] == "OK"
    assert _record(out, 3)["evidence_status"] == "PENDING"
    assert "evidence_linked_by" not in _record(out, 3)


def test_pending_postmortem_does_not_change_the_ledger():
    # POSTMORTEM は約定の対象外: 証跡待ちの記録を足しても E2 の台帳は1バイトも変わらない
    from datetime import date

    from scripts import corporate_actions as ca
    from scripts.yume import ledger as yl

    fixture = FIXTURE / "limit_vs_open"
    decisions = json.loads((fixture / "decisions.json").read_text(encoding="utf-8"))
    target = next(r["decision_id"] for r in decisions["records"] if r["type"] == "ORDER")
    postmortem = yume.ingest([
        _comment(9001, "2026-12-13T23:59:00Z", _postmortem("YD-20261213-90", target)),
    ])["records"][0]
    assert postmortem["evidence_status"] == "PENDING"
    with_pending = copy.deepcopy(decisions)
    with_pending["records"].append(dict(postmortem, status="OK", status_reasons=[]))

    def build(source: dict) -> dict:
        return yl.build_ledger(
            source,
            fixture / "prices",
            fixture / "benchmark-1306.csv",
            date(2026, 12, 18),
            corporate_actions=ca.load_corporate_actions({"schema_version": 1, "actions": []}),
            unit_sizes=json.loads((fixture / "unit-sizes.json").read_text(encoding="utf-8")),
        )

    base = build(decisions)
    built = build(with_pending)
    # 違いは「約定に使わなかった記録」（ignored）に POSTMORTEM が1件載ることだけ
    added = [item for item in built["ignored"] if item not in base["ignored"]]
    assert [(item["decision_id"], item["type"]) for item in added] == [("YD-20261213-90", "POSTMORTEM")]
    built["ignored"] = [item for item in built["ignored"] if item not in added]
    assert yl.dumps(built) == yl.dumps(base)


# ---------------------------------------------------------------------------
# #1593（PR #1591 ❤️レイ P3）: fill_evidence は「null 可・空文字不可・参照は文字列」
# スキーマと取り込み側の判定をそろえる。
# ---------------------------------------------------------------------------

def _schema_validator():
    return jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        (None, True),
        ("ledger:fills/YD-20261213-02", True),
        ("", False),
        ("  ", False),
        (0, False),
        (1, False),
        (False, False),
        (True, False),
        ([], False),
        (["ledger:x"], False),
        ({}, False),
        ({"ref": "ledger:x"}, False),
    ],
)
def test_schema_and_ingest_agree_on_fill_evidence(value, ok):
    decision = _postmortem(fill_evidence=value)
    assert _schema_validator().is_valid(decision) is ok
    out = yume.ingest(_pending_comments()[:2] + [_comment(3, "2026-12-14T09:00:00Z", decision)])
    if ok:
        assert out["rejected"] == []
        assert _record(out, 3)["status"] == "OK"
        assert _record(out, 3)["evidence_status"] == ("PENDING" if value is None else "LINKED")
    else:
        assert [r["comment_id"] for r in out["records"]] == [1, 2]
        assert [(r["comment_id"], r["reason"], r["details"]) for r in out["rejected"]] == [
            (3, "INVALID_FIELDS", ["fill_evidence"])
        ]


@pytest.mark.parametrize("after", [0, 1, False, True, [], ["ledger:x"], {}, {"ref": "ledger:x"}])
def test_correction_with_non_string_after_stays_pending(after):
    out = yume.ingest(_pending_comments(_comment(4, "2026-12-16T09:00:00Z", _evidence_fix(after=after))))
    # CORRECTION 自体は形として正しい（after の型は訂正一般では制限しない）が、結びつけない
    assert _record(out, 4)["status"] == "OK"
    assert _record(out, 3)["evidence_status"] == "PENDING"
    assert "evidence_linked_by" not in _record(out, 3)


@pytest.mark.parametrize("field", [" Fill_Evidence ", "FILL_EVIDENCE", "fill_evidence\n"])
def test_correction_field_is_matched_like_validation(field):
    out = yume.ingest(_pending_comments(_comment(4, "2026-12-16T09:00:00Z", _evidence_fix(field=field))))
    assert _record(out, 4)["status"] == "OK"
    assert _record(out, 3)["evidence_status"] == "LINKED"
    assert _record(out, 3)["evidence_linked_by"] == "YD-20261213-04"


@pytest.mark.parametrize("field", ["fill evidence", "fill_evidences", "fill-evidence"])
def test_correction_field_must_still_name_fill_evidence(field):
    out = yume.ingest(_pending_comments(_comment(4, "2026-12-16T09:00:00Z", _evidence_fix(field=field))))
    assert _record(out, 3)["evidence_status"] == "PENDING"
