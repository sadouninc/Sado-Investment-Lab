"""#1530 E1: 💰ユメの判断記録（#1531 のコメント）の取り込み・検証・編集検知。

入力は GitHub API の Issue コメント JSON（``id``・``created_at``・``updated_at``・
``body``・``html_url``）の配列。各コメントから ``yume-decision-v1`` ブロックを
取り出して検証し、決まった形の JSON（``yume-decisions-v1``）に正規化する。

契約の正本は ``docs/platform/yume-virtual-trading-v1.md``（§2 時刻の正、§3 記録の
種類）。約定・損益（E2）と GitHub API からの取得・定期実行（E3）はここでは
扱わない。

- ``records``: 取り込めた記録。``status`` が ``OK`` のものだけが約定の対象になる。
- ``rejected``: 記録として取り出せなかったコメント（名乗り違い・ブロックなし・
  JSON 不正・必須項目の欠けなど）と、🎐リンの運用記録（``OPERATOR_NOTE``）。
- ``POSTMORTEM`` の記録には ``evidence_status`` を付ける（契約 v1.1、#1589）。
  ``fill_evidence`` を明示的に ``null`` と書いたものは ``PENDING``（証跡待ち）、
  参照が書かれていれば ``LINKED``。後から ``CORRECTION``（``fill_evidence`` を
  ``null`` → 参照）で結びつけたら ``LINKED`` にし、その ``CORRECTION`` の
  ``decision_id`` を ``evidence_linked_by`` に残す（元の記録は書き換えない）。

前回の出力（``--previous``）を渡すと、すでに取り込んだ記録の中身
（``body_sha256``）が変わっていれば ``EDITED`` にし、最初に取り込んだ版を残す。
同じ入力からは常に同じ出力になる（キー順・並び順を固定）。

仮想運用であり、実資金・実発注・投資助言ではない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

OUTPUT_SCHEMA = "yume-decisions-v1"
DECISION_SCHEMA = "yume-decision-v1"
SOURCE_ISSUE = 1531
# 契約 §1・§3: 初期仮想資金は 4,000,000 円で固定。START は後から直せないので、違う値は取り込まない。
INITIAL_CASH_JPY = 4_000_000

JST = timezone(timedelta(hours=9))

YUME_FROM_RE = re.compile(r"^From:\s*💰ユメ\s*\[YUME_CHATGPT_SCHEDULED\](?:\s|$)")
OPERATOR_FROM_RE = re.compile(r"^From:\s*🎐リン\s*\[RIN_CLAUDE_(?:INTERACTIVE|SCHEDULED)\](?:\s|$)")

BLOCK_OPEN_RE = re.compile(r"^[ \t]*```[ \t]*yume-decision-v1[ \t]*$", re.MULTILINE)
BLOCK_RE = re.compile(
    r"^[ \t]*```[ \t]*yume-decision-v1[ \t]*\r?\n(?P<content>.*?)^[ \t]*```[ \t]*$",
    re.MULTILINE | re.DOTALL,
)

DECISION_ID_RE = re.compile(r"^YD-\d{8}-\d{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DECISION_TYPES = ("START", "ORDER", "CANCEL", "SKIP", "HOLD", "POSTMORTEM", "CORRECTION")
TARGETED_TYPES = ("CANCEL", "POSTMORTEM", "CORRECTION")
JUDGEMENT_TYPES = ("ORDER", "SKIP", "HOLD")
HYPOTHESIS_OUTCOMES = ("CONFIRMED", "FALSIFIED", "UNRESOLVED")
# POSTMORTEM の約定の参照（契約 §3、v1.1）。正式台帳ができる前は null と書いてよい。
EVIDENCE_FIELD = "fill_evidence"
EVIDENCE_PENDING = "PENDING"
EVIDENCE_LINKED = "LINKED"

# 状態の優先順位（先にあるものが record["status"] になる）。全部は status_reasons に残す。
STATUS_PRECEDENCE = (
    "SOURCE_DELETED",
    "EDITED",
    "DUPLICATE",
    "START_DUPLICATE",
    "LOOKAHEAD_SUSPECT",
    "ORPHAN",
)


class InputError(ValueError):
    """入力ファイルの形が契約と違う（取り込みを始められない）。"""


# ---------------------------------------------------------------------------
# 時刻
# ---------------------------------------------------------------------------

def _parse_github_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise InputError(f"timestamp must be a string: {value!r}")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InputError(f"invalid timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise InputError(f"timestamp without timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def _utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_info_time(value: Any) -> datetime | date | None:
    """``as_of`` / ``fetched_at``: ``YYYY-MM-DD``（JST の日付）か、タイムゾーン付きの日時。

    解釈できなければ None（呼び出し側で項目の不正として扱う）。
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if DATE_RE.match(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _is_calendar_date(value: Any) -> bool:
    """``YYYY-MM-DD`` で、実在する日付（2026-02-30 などは不可）。"""
    if not isinstance(value, str) or not DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_after(info_time: datetime | date, recorded_at: datetime) -> bool:
    """情報の時点が判断時刻（§2）より後なら True。日付だけのときは JST の日付で比べる。"""
    if isinstance(info_time, datetime):
        return info_time > recorded_at
    return info_time > recorded_at.astimezone(JST).date()


# ---------------------------------------------------------------------------
# ブロックの取り出しと検証
# ---------------------------------------------------------------------------

def _first_line(body: str) -> str:
    for line in body.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _extract_block(body: str) -> tuple[str | None, str | None]:
    """(ブロックの中身, 取り出せない理由)。"""
    opens = len(BLOCK_OPEN_RE.findall(body))
    if opens == 0:
        return None, "NO_BLOCK"
    if opens > 1:
        return None, "MULTIPLE_BLOCKS"
    match = BLOCK_RE.search(body)
    if match is None:
        return None, "UNCLOSED_BLOCK"
    return match.group("content"), None


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key: {key}")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number: {name}")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"non-finite number: {text}")
    return value


def _parse_block(content: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        data = json.loads(
            content,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except ValueError as exc:
        return None, str(exc)
    if not isinstance(data, dict):
        return None, "block must be a JSON object"
    return data, None


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate(decision: dict[str, Any]) -> tuple[list[str], list[str]]:
    """契約 §3 の必須項目。(欠けている項目, 形が不正な項目) を返す。"""
    missing: list[str] = []
    invalid: list[str] = []

    def need(key: str, obj: dict[str, Any] = decision, prefix: str = "") -> bool:
        if key not in obj or obj[key] is None:
            missing.append(prefix + key)
            return False
        return True

    if need("schema") and decision["schema"] != DECISION_SCHEMA:
        invalid.append("schema")
    if need("decision_id") and not (
        isinstance(decision["decision_id"], str) and DECISION_ID_RE.match(decision["decision_id"])
    ):
        invalid.append("decision_id")
    kind = decision.get("type")
    if not need("type"):
        return missing, invalid
    if kind not in DECISION_TYPES:
        invalid.append("type")
        return missing, invalid

    if kind in TARGETED_TYPES and need("target_decision_id") and not (
        isinstance(decision["target_decision_id"], str)
        and DECISION_ID_RE.match(decision["target_decision_id"])
    ):
        invalid.append("target_decision_id")

    if kind == "START":
        cash = decision.get("initial_cash_jpy")
        if need("initial_cash_jpy") and not (isinstance(cash, int) and not isinstance(cash, bool) and cash == INITIAL_CASH_JPY):
            invalid.append("initial_cash_jpy")
        if need("start_date") and not _is_calendar_date(decision["start_date"]):
            invalid.append("start_date")
        if "note" in decision and decision["note"] is not None and not isinstance(decision["note"], str):
            invalid.append("note")

    if kind == "CANCEL" and need("reason") and not _non_empty_str(decision["reason"]):
        invalid.append("reason")

    if kind == "CORRECTION" and need("corrections"):
        _validate_corrections(decision["corrections"], invalid)

    if kind in JUDGEMENT_TYPES:
        _validate_judgement(decision, kind, need, missing, invalid)

    if kind == "POSTMORTEM":
        # fill_evidence はキーがあって値が null なら欠落ではなく「証跡待ち」（v1.1、#1589）。
        # キーが無いものは欠落。null 以外で参照（空白以外を含む文字列）でないもの
        # （空文字・空白だけ・数値・真偽値・配列・オブジェクト）は不正（v1.2、#1593）。
        if EVIDENCE_FIELD not in decision:
            missing.append(EVIDENCE_FIELD)
        elif decision[EVIDENCE_FIELD] is not None and not _is_evidence_reference(decision[EVIDENCE_FIELD]):
            invalid.append(EVIDENCE_FIELD)
        for key in ("result", "decision_quality", "luck_vs_skill", "lab_contribution_hypothesis"):
            need(key)
        if need("hypothesis_outcome") and decision["hypothesis_outcome"] not in HYPOTHESIS_OUTCOMES:
            invalid.append("hypothesis_outcome")
        if need("improvement_requests") and not isinstance(decision["improvement_requests"], list):
            invalid.append("improvement_requests")

    # information は任意の種類で書けるが、書いたなら形を確かめる（先読みの判定に使う）。
    if "information" in decision and kind not in JUDGEMENT_TYPES:
        _validate_information(decision.get("information"), invalid, allow_empty=True)
    return missing, invalid


def _is_evidence_reference(value: Any) -> bool:
    """約定の参照として扱える値: 空白以外を含む文字列だけ（v1.2、#1593）。

    null・空文字・空白だけの文字列・文字列以外の型（0・false・[]・{} など）は参照ではない。
    """
    return _non_empty_str(value)


def _evidence_link(decision: dict[str, Any]) -> bool:
    """CORRECTION が ``fill_evidence`` を null から参照へ追記するものなら True。

    ``field`` は ``_validate_corrections`` と同じく前後の空白と大文字・小文字を無視して照合する。
    ``after`` が参照（文字列）でなければ結びつけない（PENDING のまま、fail-closed）。
    """
    corrections = decision.get("corrections")
    if not isinstance(corrections, list):
        return False
    return any(
        isinstance(item, dict)
        and isinstance(item.get("field"), str)
        and item["field"].strip().lower() == EVIDENCE_FIELD
        and "before" in item
        and item["before"] is None
        and _is_evidence_reference(item.get("after"))
        for item in corrections
    )


def _validate_corrections(value: Any, invalid: list[str]) -> None:
    """契約 §3 CORRECTION: ``corrections[]``（field・before・after・reason）。注文の中身は訂正不可。"""
    if not isinstance(value, list) or not value:
        invalid.append("corrections")
        return
    for index, item in enumerate(value):
        prefix = f"corrections[{index}]."
        if not isinstance(item, dict):
            invalid.append(f"corrections[{index}]")
            continue
        field = item.get("field")
        if not _non_empty_str(field):
            invalid.append(prefix + "field")
        elif (name := field.strip().lower()) == "order" or name.startswith(("order.", "order[")):
            # 注文を変えたいときは CANCEL と新しい ORDER を使う（§3）。
            invalid.append(prefix + "field")
        for key in ("before", "after"):
            if key not in item:
                invalid.append(prefix + key)
        if not _non_empty_str(item.get("reason")):
            invalid.append(prefix + "reason")


def _validate_information(value: Any, invalid: list[str], *, allow_empty: bool) -> None:
    if not isinstance(value, list) or (not value and not allow_empty):
        invalid.append("information")
        return
    for index, item in enumerate(value):
        prefix = f"information[{index}]."
        if not isinstance(item, dict):
            invalid.append(f"information[{index}]")
            continue
        if not _non_empty_str(item.get("source")):
            invalid.append(prefix + "source")
        for key in ("as_of", "fetched_at"):
            if _parse_info_time(item.get(key)) is None:
                invalid.append(prefix + key)


def _validate_judgement(decision, kind, need, missing, invalid) -> None:
    if kind == "ORDER" and need("order"):
        order = decision["order"]
        if not isinstance(order, dict):
            invalid.append("order")
        else:
            _validate_order(order, need, invalid)
    if need("information"):
        _validate_information(decision["information"], invalid, allow_empty=False)
    need("market_context")
    if need("reasons"):
        reasons = decision["reasons"]
        if not isinstance(reasons, dict):
            invalid.append("reasons")
        elif kind == "ORDER":
            for key in ("selection", "timing", "size"):
                need(key, reasons, "reasons.")
        elif not reasons:
            invalid.append("reasons")
    if need("expectation"):
        expectation = decision["expectation"]
        if not isinstance(expectation, dict):
            invalid.append("expectation")
        else:
            for key in ("gain", "loss", "horizon"):
                need(key, expectation, "expectation.")
    for key in ("hypothesis", "uncertainty"):
        if need(key) and not _non_empty_str(decision[key]):
            invalid.append(key)
    for key in ("lab_inputs", "counter_evidence", "missing_info"):
        if need(key) and not isinstance(decision[key], list):
            invalid.append(key)
    # 反証条件と代替案（現金のまま待つ、を含む）は必ず書く（yume.md）。
    for key in ("invalidation", "alternatives"):
        if need(key) and not (isinstance(decision[key], list) and decision[key]):
            invalid.append(key)


def _validate_order(order: dict[str, Any], need, invalid: list[str]) -> None:
    p = "order."
    if need("side", order, p) and order["side"] not in ("BUY", "SELL"):
        invalid.append(p + "side")
    if need("code", order, p) and not _non_empty_str(order["code"]):
        invalid.append(p + "code")
    if need("quantity", order, p) and not (
        isinstance(order["quantity"], int) and not isinstance(order["quantity"], bool) and order["quantity"] > 0
    ):
        invalid.append(p + "quantity")
    if need("order_type", order, p):
        order_type = order["order_type"]
        if order_type not in ("MARKET_NEXT_OPEN", "LIMIT"):
            invalid.append(p + "order_type")
        elif order_type == "LIMIT":
            if need("limit_price", order, p) and not (_is_number(order["limit_price"]) and order["limit_price"] > 0):
                invalid.append(p + "limit_price")
            if need("valid_until", order, p) and not _is_calendar_date(order["valid_until"]):
                invalid.append(p + "valid_until")


def _is_same_second(info_time: datetime | date, recorded_at: datetime) -> bool:
    """判断時刻（秒単位）と同じ秒の中で、それより後の日時なら True（#1542）。

    GitHub の ``created_at`` は秒単位なので、実際の作成時刻は
    ``[recorded_at, recorded_at + 1s)`` のどこか。この範囲の情報の時刻は、
    作成より前か後かを判定できない（先読みでないと証明できない）。
    日付だけの値は対象外（JST の日付で比べる従来の判定のまま）。
    """
    if not isinstance(info_time, datetime):
        return False
    return recorded_at < info_time < recorded_at + timedelta(seconds=1)


def _lookahead_items(decision: dict[str, Any], recorded_at: datetime) -> tuple[list[str], list[str]]:
    """先読みの疑いがある項目と、そのうち判断時刻と同じ秒の中の項目（部分集合）。"""
    found: list[str] = []
    same_second: list[str] = []
    information = decision.get("information")
    if not isinstance(information, list):
        return found, same_second
    for index, item in enumerate(information):
        if not isinstance(item, dict):
            continue
        for key in ("as_of", "fetched_at"):
            parsed = _parse_info_time(item.get(key))
            if parsed is not None and _is_after(parsed, recorded_at):
                path = f"information[{index}].{key}"
                found.append(path)
                if _is_same_second(parsed, recorded_at):
                    same_second.append(path)
    return found, same_second


# ---------------------------------------------------------------------------
# コメント1件の解釈
# ---------------------------------------------------------------------------

def _comment_fields(comment: Any) -> dict[str, Any]:
    if not isinstance(comment, dict):
        raise InputError("each comment must be a JSON object")
    for key in ("id", "created_at", "updated_at", "body", "html_url"):
        if key not in comment:
            raise InputError(f"comment is missing {key!r}")
    if not isinstance(comment["id"], int) or isinstance(comment["id"], bool):
        raise InputError(f"comment id must be an integer: {comment['id']!r}")
    body = comment["body"]
    if body is None:
        body = ""
    if not isinstance(body, str):
        raise InputError(f"comment {comment['id']} body must be a string")
    # Web 画面からの投稿は CRLF になることがある。改行を LF にそろえてから取り出す
    # （body_sha256 もそろえた後のブロックで計算するので、改行の違いだけでは変わらない）。
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    return {
        "id": comment["id"],
        "created_at": _parse_github_time(comment["created_at"]),
        "updated_at": _parse_github_time(comment["updated_at"]),
        "body": body,
        "html_url": comment["html_url"],
    }


def _interpret(comment: dict[str, Any]) -> dict[str, Any]:
    """コメント1件 → {"record": ...} か {"rejected": ...}。状態の判定（重複など）はまだしない。"""
    base = {
        "comment_id": comment["id"],
        "html_url": comment["html_url"],
        "recorded_at": _utc_iso(comment["created_at"]),
    }
    body = comment["body"]
    first = _first_line(body)
    if OPERATOR_FROM_RE.match(first):
        return {"rejected": {**base, "reason": "OPERATOR_NOTE", "details": []}}
    if not YUME_FROM_RE.match(first):
        return {"rejected": {**base, "reason": "UNAUTHORIZED_AUTHOR", "details": [first[:120]]}}
    content, problem = _extract_block(body)
    if problem is not None or content is None:
        return {"rejected": {**base, "reason": problem or "NO_BLOCK", "details": []}}
    decision, error = _parse_block(content)
    if decision is None:
        return {"rejected": {**base, "reason": "INVALID_JSON", "details": [error or ""]}}
    missing, invalid = _validate(decision)
    if missing:
        return {"rejected": {**base, "reason": "MISSING_FIELDS", "details": sorted(missing) + sorted(invalid)}}
    if (
        decision["type"] == "START"
        and "start_date" not in invalid
        and date.fromisoformat(decision["start_date"]) < comment["created_at"].astimezone(JST).date()
    ):
        # start_date は START の記録時刻（JST の日付）より前にできない（§3）。
        invalid.append("start_date")
    if invalid:
        return {"rejected": {**base, "reason": "INVALID_FIELDS", "details": sorted(invalid)}}
    return {
        "record": {
            **base,
            "updated_at": _utc_iso(comment["updated_at"]),
            "body_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "decision_id": decision["decision_id"],
            "type": decision["type"],
            "decision": decision,
        }
    }


# ---------------------------------------------------------------------------
# 前回の出力
# ---------------------------------------------------------------------------

def _load_previous(previous: Any) -> dict[int, dict[str, Any]]:
    if previous is None:
        return {}
    if not isinstance(previous, dict) or previous.get("schema") != OUTPUT_SCHEMA:
        raise InputError(f"previous output must have schema {OUTPUT_SCHEMA!r}")
    if previous.get("source_issue") != SOURCE_ISSUE:
        raise InputError(f"previous output must come from issue #{SOURCE_ISSUE}")
    records = previous.get("records")
    if not isinstance(records, list):
        raise InputError("previous output must have a records list")
    result: dict[int, dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("comment_id"), int):
            raise InputError("previous record must have an integer comment_id")
        for key in ("recorded_at", "body_sha256", "decision_id", "type", "decision", "html_url"):
            if key not in record:
                raise InputError(f"previous record {record['comment_id']} is missing {key!r}")
        result[record["comment_id"]] = record
    return result


def _carry_forward(previous: dict[str, Any]) -> dict[str, Any]:
    """前回取り込んだ最初の版（判断の中身・時刻・ハッシュ）をそのまま使う。"""
    return {
        "comment_id": previous["comment_id"],
        "html_url": previous["html_url"],
        "recorded_at": previous["recorded_at"],
        "updated_at": previous.get("updated_at", previous["recorded_at"]),
        "body_sha256": previous["body_sha256"],
        "decision_id": previous["decision_id"],
        "type": previous["type"],
        "decision": previous["decision"],
    }


# ---------------------------------------------------------------------------
# 全体
# ---------------------------------------------------------------------------

def ingest(comments: list[Any], previous: Any = None) -> dict[str, Any]:
    """コメント JSON の配列（と前回の出力）から ``yume-decisions-v1`` を作る。"""
    if not isinstance(comments, (list, tuple)):
        raise InputError("comments must be a JSON array")
    parsed = [_comment_fields(comment) for comment in comments]
    seen_ids: set[int] = set()
    for comment in parsed:
        if comment["id"] in seen_ids:
            raise InputError(f"comment {comment['id']} appears twice in the input")
        seen_ids.add(comment["id"])
    previous_records = _load_previous(previous)

    records: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for comment in parsed:
        outcome = _interpret(comment)
        reasons: list[str] = []
        if comment["updated_at"] != comment["created_at"]:
            reasons.append("EDITED")
        prior = previous_records.get(comment["id"])
        if prior is not None:
            # 一度取り込んだ記録は、最初の版を残す（契約 §2・§6）。
            current = outcome.get("record")
            if current is None or current["body_sha256"] != prior["body_sha256"]:
                reasons.append("EDITED")
            if prior.get("status") == "EDITED" or "EDITED" in prior.get("status_reasons", []):
                reasons.append("EDITED")
            record = _carry_forward(prior)
            record["updated_at"] = _utc_iso(comment["updated_at"])
            if current is not None and current["body_sha256"] != prior["body_sha256"]:
                record["current_body_sha256"] = current["body_sha256"]
            elif current is None:
                record["current_rejected_reason"] = outcome["rejected"]["reason"]
            records.append({"record": record, "reasons": reasons})
        elif "record" in outcome:
            records.append({"record": outcome["record"], "reasons": reasons})
        else:
            rejected.append(outcome["rejected"])

    # 前回は取り込んだのに、今回の入力に無いコメント（削除された）も最初の版を残す。
    for comment_id, prior in previous_records.items():
        if comment_id not in seen_ids:
            # 前回の状態の履歴（EDITED など）も監査用に残す。重複などは下で再判定する。
            history = [r for r in prior.get("status_reasons", []) if r == "EDITED"]
            records.append({"record": _carry_forward(prior), "reasons": ["SOURCE_DELETED", *history]})

    def order_key(item: dict[str, Any]) -> tuple[str, int]:
        return item["record"]["recorded_at"], item["record"]["comment_id"]

    records.sort(key=order_key)

    seen_decisions: set[str] = set()
    # decision_id → 最初に取り込んだ POSTMORTEM の記録（DUPLICATE は対象にしない）。
    postmortems: dict[str, dict[str, Any]] = {}
    start_seen = False
    for item in records:
        record = item["record"]
        reasons = item["reasons"]
        decision = record["decision"]
        if record["decision_id"] in seen_decisions:
            reasons.append("DUPLICATE")
        if record["type"] == "START":
            if start_seen:
                reasons.append("START_DUPLICATE")
            start_seen = True
        recorded_at = _parse_github_time(record["recorded_at"])
        lookahead, lookahead_same_second = _lookahead_items(decision, recorded_at)
        if lookahead:
            reasons.append("LOOKAHEAD_SUSPECT")
        if record["type"] in TARGETED_TYPES and decision.get("target_decision_id") not in seen_decisions:
            # 参照先は、この記録より前に取り込まれた decision_id に限る。
            reasons.append("ORPHAN")
        seen_decisions.add(record["decision_id"])
        unique = [status for status in STATUS_PRECEDENCE if status in reasons]
        record["status"] = unique[0] if unique else "OK"
        record["status_reasons"] = unique
        if lookahead:
            record["lookahead_items"] = lookahead
        if lookahead_same_second:
            # 同じ秒の中の項目は判定できないので LOOKAHEAD_SUSPECT のまま、理由を区別して残す（#1542）。
            record["lookahead_same_second_items"] = lookahead_same_second
        if record["type"] == "POSTMORTEM":
            # 毎回 decision から決め直す（前回の出力の値は使わない）。
            record["evidence_status"] = (
                EVIDENCE_LINKED if _is_evidence_reference(decision.get(EVIDENCE_FIELD)) else EVIDENCE_PENDING
            )
            if "DUPLICATE" not in reasons:
                postmortems.setdefault(record["decision_id"], record)
        elif record["type"] == "CORRECTION" and record["status"] == "OK" and _evidence_link(decision):
            # 状態が OK の CORRECTION だけが結びつける（編集・先読みの疑いなどがあれば証跡待ちのまま）。
            # 結びつける先も状態が OK の POSTMORTEM だけ（EDITED・ORPHAN などは証跡待ちのまま）。
            target = postmortems.get(decision.get("target_decision_id"))
            if target is not None and target["status"] == "OK" and target["evidence_status"] == EVIDENCE_PENDING:
                target["evidence_status"] = EVIDENCE_LINKED
                target["evidence_linked_by"] = record["decision_id"]

    rejected.sort(key=lambda item: (item["recorded_at"], item["comment_id"]))
    return {
        "schema": OUTPUT_SCHEMA,
        "source_issue": SOURCE_ISSUE,
        "records": [item["record"] for item in records],
        "rejected": rejected,
    }


def dumps(output: dict[str, Any]) -> str:
    """決まった形で書き出す（キー順を固定、末尾に改行）。"""
    return json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--comments", required=True, type=Path, help="#1531 のコメント JSON（配列）")
    parser.add_argument("--previous", type=Path, help="前回の出力（yume-decisions-v1）")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        comments = json.loads(args.comments.read_text(encoding="utf-8"))
        previous = None
        if args.previous is not None:
            previous = json.loads(args.previous.read_text(encoding="utf-8"))
        output = ingest(comments, previous)
    except (InputError, json.JSONDecodeError, OSError) as exc:
        print(f"yume ingest failed: {exc}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(dumps(output), encoding="utf-8")
    counts: dict[str, int] = {}
    for record in output["records"]:
        counts[record["status"]] = counts.get(record["status"], 0) + 1
    print(
        f"records={len(output['records'])} rejected={len(output['rejected'])} "
        + " ".join(f"{key}={counts[key]}" for key in sorted(counts))
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
