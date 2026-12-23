"""#1704（#1677 S5）: 容量・ツリー・読込負荷・Actions の保存済み出力を、日報に貼れる「状態と異常」の短い要約にまとめる。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1704（🎐リン）。説明は ``docs/process/repo-health-budget.md`` の
「日報用の要約」の節。

- 入力（すべて任意）: ``--size``（``repo-size-budget-v1``）、``--tree``（``repo-tree-breakdown-v1``）、
  ``--read-load``（``issue-read-load-v1``）、``--actions``（``actions-usage-v1``）。``--as-of`` は必須。
- 出力: Markdown（既定は標準出力、``--output`` でファイル）と ``repo-health-digest-v1``（``--json-output``）。
- ``digest(documents, as_of)``: 判定の本体（純関数）。Markdown と JSON は同じ判定から作る。

ネットワークに出ない。取得・保存先・日次実行・日報への自動投稿は後続 slice の範囲。
未計測の入力を 0 や「正常」として出さない。各 CLI の計算・閾値は変えない（出力を読むだけ）。
投資判断・売買推奨ではない。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

OUTPUT_SCHEMA = "repo-health-digest-v1"
DOC = "docs/process/repo-health-budget.md"

JST = timezone(timedelta(hours=9))

# 入力の基準時刻が --as-of よりこの時間以上前なら STALE（値は出すが「古い」と明記する）。閾値はここ1か所。
STALE_AFTER = timedelta(hours=48)

BYTES_PER_MIB = 1024 * 1024
READ_LOAD_TOP = 3

# 入力の種類: (キー, CLI のオプション名, 期待する schema, 日本語の名前)
SOURCES: tuple[tuple[str, str, str, str], ...] = (
    ("size", "--size", "repo-size-budget-v1", "容量"),
    ("tree", "--tree", "repo-tree-breakdown-v1", "ツリー"),
    ("read_load", "--read-load", "issue-read-load-v1", "読込負荷"),
    ("actions", "--actions", "actions-usage-v1", "Actions"),
)
LABELS = {key: label for key, _, _, label in SOURCES}

STATE_OK = "OK"
STATE_NOT_PROVIDED = "NOT_PROVIDED"
STATE_INVALID = "INVALID"
STATE_STALE = "STALE"

# INVALID の理由コード（入力の値は含めない）
REASON_UNREADABLE = "unreadable"
REASON_INVALID_JSON = "invalid_json"
REASON_WRONG_SCHEMA = "wrong_schema"
REASON_MISSING_FIELD = "missing_field"
REASON_FUTURE_AS_OF = "future_as_of"
# 基準時刻を持たない入力（ツリー）の reason。INVALID ではない。
REASON_NO_SOURCE_AS_OF = "no_source_as_of"

# 異常の種類（anomalies[].kind）
ANOMALY_INPUT_INVALID = "INPUT_INVALID"
ANOMALY_INPUT_STALE = "INPUT_STALE"
ANOMALY_SIZE_WARNING = "SIZE_WARNING"
ANOMALY_SIZE_REPO_STALE = "SIZE_REPO_STALE"
ANOMALY_SIZE_REPO_NO_DATA = "SIZE_REPO_NO_DATA"
ANOMALY_TREE_SIZE_WARNING = "TREE_SIZE_WARNING"
ANOMALY_PARTIAL_INVALID = "PARTIAL_INVALID"
# #1707（S5-F）: 「測れなかった」状態。ツリーの前回比が取れない／#99 等の broadcast-head マーカーに対応するコメントがない。
ANOMALY_TREE_COMPARE_INVALID = "TREE_COMPARE_INVALID"
ANOMALY_BROADCAST_HEAD_NOT_FOUND = "BROADCAST_HEAD_NOT_FOUND"

# 下位 CLI（S2・S3）の状態値。比較するだけで、出力には自分の定数・整数だけを出す。
TREE_COMPARE_INVALID = "INVALID"
HEAD_NOT_FOUND = "NOT_FOUND"

CODE_RE = re.compile(r"[A-Za-z0-9_]{1,64}")
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA_RE = re.compile(r"[0-9a-f]{7,64}")

NOTE = "保存済みの出力を読むだけの要約。未計測を 0 や「正常」にしない。投資判断・売買推奨ではない。"


class Invalid(Exception):
    """入力1つが読めない・形が違うとき。code は理由コード。"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class UsageError(ValueError):
    """CLI の引数が不正なとき（終了コード 2）。"""


# --- 小さな道具 -----------------------------------------------------------------------------------


def parse_aware(value: Any) -> datetime | None:
    """タイムゾーン付き ISO 8601 だけを受け付ける。それ以外は None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_count(value: Any) -> bool:
    return is_int(value) and value >= 0


def is_number(value: Any) -> bool:
    return (isinstance(value, (int, float))) and not isinstance(value, bool)


def code(value: Any) -> str:
    """理由コード・レベル名などを出すとき、記号だけの短いコードに限る（入力の文章を出さない）。"""
    return value if isinstance(value, str) and CODE_RE.fullmatch(value) else "unknown"


def need(condition: bool) -> None:
    if not condition:
        raise Invalid(REASON_MISSING_FIELD)


def fmt_mib(value: float) -> str:
    return f"{value:.1f} MiB"


def fmt_signed_mib(value: float) -> str:
    return f"{value:+.1f} MiB"


def fmt_int(value: int) -> str:
    return f"{value:,}"


def fmt_jst(moment: datetime) -> str:
    return moment.astimezone(JST).strftime("%Y-%m-%d %H:%M JST")


# --- 入力ごとの検査と要約 ---------------------------------------------------------------------------
# 各 parse_* は (基準時刻 or None, 要約に使う値の dict) を返す。形が違えば Invalid(missing_field)。


def parse_size(doc: dict[str, Any]) -> tuple[datetime | None, dict[str, Any]]:
    source_as_of = parse_aware(doc.get("as_of"))
    need(source_as_of is not None)
    repos = doc.get("repos")
    need(isinstance(repos, list))
    counts = doc.get("counts")
    need(isinstance(counts, dict) and is_count(counts.get("excluded_non_public")))
    rows = []
    for item in repos:
        need(isinstance(item, dict))
        repo = item.get("repo")
        need(isinstance(repo, str) and REPO_RE.fullmatch(repo) is not None)
        state = item.get("state")
        need(isinstance(state, str))
        level = item.get("level")
        need(isinstance(level, str))
        latest = item.get("latest")
        latest_mib = None
        if latest is not None:
            need(isinstance(latest, dict) and isinstance(latest.get("size"), dict) and is_number(latest["size"].get("mib")))
            latest_mib = float(latest["size"]["mib"])
        delta = item.get("delta_7d")
        need(isinstance(delta, dict))
        delta_mib = None
        if delta.get("status") == "OK":
            change = delta.get("change")
            need(isinstance(change, dict) and is_number(change.get("mib")))
            delta_mib = float(change["mib"])
        warnings = item.get("warnings")
        need(isinstance(warnings, list))
        active, suppressed = [], 0
        for warning in warnings:
            need(isinstance(warning, dict) and isinstance(warning.get("suppressed"), bool))
            if warning["suppressed"] is True:
                suppressed += 1
            else:
                kind = code(warning.get("kind"))
                if kind not in active:
                    active.append(kind)
        rows.append(
            {
                "repo": repo,
                "state": code(state),
                "level": code(level),
                "latest_mib": latest_mib,
                "delta_7d_mib": delta_mib,
                "delta_7d_reason": None if delta_mib is not None else code(delta.get("reason")),
                "active_warnings": active,
                "suppressed_warnings": suppressed,
            }
        )
    return source_as_of, {"repos": rows, "excluded_non_public": counts["excluded_non_public"]}


def parse_tree(doc: dict[str, Any]) -> tuple[datetime | None, dict[str, Any]]:
    ref = doc.get("ref")
    need(isinstance(ref, str) and SHA_RE.fullmatch(ref) is not None)
    total = doc.get("total")
    need(isinstance(total, dict) and is_number(total.get("mib")))
    warnings = doc.get("size_warnings")
    need(isinstance(warnings, list))
    compare = doc.get("compare")
    need(isinstance(compare, dict) and isinstance(compare.get("status"), str))
    compare_mib = None
    if compare["status"] == "USED":
        change = (compare.get("total") or {}).get("change") if isinstance(compare.get("total"), dict) else None
        need(isinstance(change, dict) and is_number(change.get("mib")))
        compare_mib = float(change["mib"])
    return None, {
        "ref_short": ref[:7],
        "total_mib": float(total["mib"]),
        "size_warning_count": len(warnings),
        "compare_status": code(compare["status"]),
        "compare_mib": compare_mib,
    }


def parse_read_load(doc: dict[str, Any]) -> tuple[datetime | None, dict[str, Any]]:
    raw = doc.get("as_of_jst")
    need(isinstance(raw, str))
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        raise Invalid(REASON_MISSING_FIELD) from None
    # 日付だけの基準は、その JST 日付の 00:00 とみなす（古さを短く見積もらない側）。
    source_as_of = datetime.combine(day, time(0, 0), tzinfo=JST)
    heaviest = doc.get("heaviest_first")
    need(isinstance(heaviest, list))
    top = []
    for item in heaviest:
        need(isinstance(item, dict) and is_count(item.get("number")) and is_count(item.get("total_chars")) and is_count(item.get("comments")))
        top.append({"number": item["number"], "total_chars": item["total_chars"], "comments": item["comments"]})
    issues = doc.get("issues")
    need(isinstance(issues, list))
    after_head = []
    head_not_found = []
    for item in issues:
        need(isinstance(item, dict) and is_count(item.get("number")))
        head = item.get("broadcast_head")
        if isinstance(head, dict) and isinstance(head.get("after_head"), dict) and is_count(head["after_head"].get("comments")):
            after_head.append({"number": item["number"], "comments": head["after_head"]["comments"]})
        elif isinstance(head, dict) and head.get("status") == HEAD_NOT_FOUND:
            head_not_found.append(item["number"])
    invalid = doc.get("invalid")
    need(isinstance(invalid, list))
    return source_as_of, {
        "top": top[:READ_LOAD_TOP],
        "after_head": sorted(after_head, key=lambda r: r["number"]),
        "head_not_found": sorted(set(head_not_found)),
        "invalid_files": len(invalid),
    }


def parse_actions(doc: dict[str, Any]) -> tuple[datetime | None, dict[str, Any]]:
    source_as_of = parse_aware(doc.get("as_of"))
    need(source_as_of is not None)
    totals = doc.get("totals")
    need(isinstance(totals, dict) and isinstance(totals.get("last_7d"), dict))
    rate = totals["last_7d"].get("failure_rate")
    need(isinstance(rate, dict) and is_count(rate.get("numerator")) and is_count(rate.get("denominator")))
    artifacts = doc.get("artifacts")
    artifact_mib = None
    if artifacts is not None:
        need(isinstance(artifacts, dict) and isinstance(artifacts.get("size_in_bytes"), dict))
        not_expired = artifacts["size_in_bytes"].get("not_expired")
        need(is_count(not_expired))
        artifact_mib = round(not_expired / BYTES_PER_MIB, 1)
    invalid = doc.get("invalid")
    need(isinstance(invalid, list))
    return source_as_of, {
        "numerator": rate["numerator"],
        "denominator": rate["denominator"],
        "artifact_not_expired_mib": artifact_mib,
        "invalid_files": len(invalid),
    }


PARSERS: dict[str, Callable[[dict[str, Any]], tuple[datetime | None, dict[str, Any]]]] = {
    "size": parse_size,
    "tree": parse_tree,
    "read_load": parse_read_load,
    "actions": parse_actions,
}


def evaluate_source(key: str, schema: str, loaded: Any, as_of: datetime) -> dict[str, Any]:
    """1入力の状態を決める。loaded は None（指定なし）・Invalid・読み込んだ JSON のどれか。"""
    if loaded is None:
        return {"state": STATE_NOT_PROVIDED, "reason": None, "source_as_of": None, "values": None}
    try:
        if isinstance(loaded, Invalid):
            raise loaded
        if not isinstance(loaded, dict) or loaded.get("schema") != schema:
            raise Invalid(REASON_WRONG_SCHEMA)
        source_as_of, values = PARSERS[key](loaded)
        if source_as_of is not None and source_as_of > as_of:
            raise Invalid(REASON_FUTURE_AS_OF)
    except Invalid as exc:
        return {"state": STATE_INVALID, "reason": exc.code, "source_as_of": None, "values": None}
    if source_as_of is None:
        return {"state": STATE_OK, "reason": REASON_NO_SOURCE_AS_OF, "source_as_of": None, "values": values}
    state = STATE_STALE if as_of - source_as_of >= STALE_AFTER else STATE_OK
    return {"state": state, "reason": None, "source_as_of": source_as_of, "values": values}


# --- 異常の判定 -------------------------------------------------------------------------------------


def find_anomalies(results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    for key, _, _, _ in SOURCES:
        result = results[key]
        if result["state"] == STATE_INVALID:
            anomalies.append({"kind": ANOMALY_INPUT_INVALID, "source": key, "detail": result["reason"]})
        elif result["state"] == STATE_STALE:
            anomalies.append({"kind": ANOMALY_INPUT_STALE, "source": key})
        values = result["values"]
        if values is None:
            continue
        if key == "size":
            for row in values["repos"]:
                for kind in row["active_warnings"]:
                    anomalies.append({"kind": ANOMALY_SIZE_WARNING, "source": key, "detail": kind, "repo": row["repo"]})
                if row["state"] == "STALE":
                    anomalies.append({"kind": ANOMALY_SIZE_REPO_STALE, "source": key, "repo": row["repo"]})
                elif row["state"] == "NO_DATA":
                    anomalies.append({"kind": ANOMALY_SIZE_REPO_NO_DATA, "source": key, "repo": row["repo"]})
        elif key == "tree":
            if values["size_warning_count"]:
                anomalies.append({"kind": ANOMALY_TREE_SIZE_WARNING, "source": key, "count": values["size_warning_count"]})
            if values["compare_status"] == TREE_COMPARE_INVALID:
                anomalies.append({"kind": ANOMALY_TREE_COMPARE_INVALID, "source": key})
        elif key in ("read_load", "actions"):
            if values["invalid_files"]:
                anomalies.append({"kind": ANOMALY_PARTIAL_INVALID, "source": key, "count": values["invalid_files"]})
            for number in values.get("head_not_found", []):
                anomalies.append({"kind": ANOMALY_BROADCAST_HEAD_NOT_FOUND, "source": key, "issue": number})
    return anomalies


def anomaly_text(anomaly: dict[str, Any]) -> str:
    label = LABELS[anomaly["source"]]
    kind = anomaly["kind"]
    if kind == ANOMALY_INPUT_INVALID:
        return f"{label}の入力が読めない（{anomaly['detail']}）"
    if kind == ANOMALY_INPUT_STALE:
        return f"{label}の入力が古い"
    if kind == ANOMALY_SIZE_WARNING:
        return f"容量の警告 {anomaly['detail']}（{anomaly['repo']}）"
    if kind == ANOMALY_SIZE_REPO_STALE:
        return f"容量の観測が古い（{anomaly['repo']}）"
    if kind == ANOMALY_SIZE_REPO_NO_DATA:
        return f"容量の観測なし（{anomaly['repo']}）"
    if kind == ANOMALY_TREE_SIZE_WARNING:
        return f"ツリーの大きいファイル {anomaly['count']} 件"
    if kind == ANOMALY_TREE_COMPARE_INVALID:
        return "ツリーの前回比 不明（INVALID）"
    if kind == ANOMALY_BROADCAST_HEAD_NOT_FOUND:
        return f"#{anomaly['issue']} の broadcast-head 未検出"
    return f"{label}の入力に INVALID のファイル {anomaly['count']} 件"


def summary_line(anomalies: list[dict[str, Any]], not_provided: list[str]) -> str:
    unmeasured = "・".join(LABELS[key] for key in not_provided)
    suffix = f"（未計測: {unmeasured}）" if unmeasured else ""
    if anomalies:
        return "要確認: " + "・".join(anomaly_text(a) for a in anomalies) + suffix
    if unmeasured:
        # 未計測があるとき「異常なし」だけで終わらせない。
        return f"異常なし{suffix}"
    return "異常なし（4項目すべて計測済み）"


# --- 1行ずつの Markdown ----------------------------------------------------------------------------


def _state_prefix(result: dict[str, Any]) -> str:
    if result["state"] == STATE_STALE:
        return f"【古い: 基準 {fmt_jst(result['source_as_of'])}】"
    return ""


def line_size(values: dict[str, Any]) -> str:
    parts = []
    for row in values["repos"]:
        size = "データなし" if row["latest_mib"] is None else fmt_mib(row["latest_mib"])
        if row["delta_7d_mib"] is not None:
            delta = f"7日 {fmt_signed_mib(row['delta_7d_mib'])}"
        else:
            delta = f"7日増分 不明（{row['delta_7d_reason']}）"
        text = f"{row['repo']} {row['level']} {size}、{delta}"
        if row["state"] != "OK":
            text += f"、状態 {row['state']}"
        if row["active_warnings"]:
            text += "、警告 " + "・".join(row["active_warnings"])
        if row["suppressed_warnings"]:
            text += f"、抑制中の警告 {row['suppressed_warnings']} 件"
        parts.append(text)
    body = "；".join(parts) if parts else "対象の repo なし"
    if values["excluded_non_public"]:
        body += f"（非公開として除外 {values['excluded_non_public']} 件）"
    return body


def line_tree(values: dict[str, Any]) -> str:
    text = f"{values['ref_short']}（基準時刻なし） 合計 {fmt_mib(values['total_mib'])}、50MiB 超のファイル {values['size_warning_count']} 件"
    if values["compare_mib"] is not None:
        text += f"、前回比 {fmt_signed_mib(values['compare_mib'])}"
    elif values["compare_status"] == TREE_COMPARE_INVALID:
        text += "、前回比 不明（INVALID）"
    return text


def line_read_load(values: dict[str, Any]) -> str:
    if values["top"]:
        body = "重い順 " + "、".join(f"#{r['number']} {fmt_int(r['total_chars'])}字/{r['comments']}件" for r in values["top"])
    else:
        body = "対象の Issue なし"
    if values["after_head"]:
        body += "；" + "、".join(f"#{r['number']} の broadcast-head 以降 {r['comments']} 件" for r in values["after_head"])
    if values["head_not_found"]:
        body += "；" + "、".join(f"#{number} の broadcast-head 未検出" for number in values["head_not_found"])
    if values["invalid_files"]:
        body += f"；INVALID のファイル {values['invalid_files']} 件"
    return body


def line_actions(values: dict[str, Any]) -> str:
    rate = f"直近7日の失敗 {values['numerator']}/{values['denominator']}"
    if values["denominator"] == 0:
        rate += "（分母 0 のため率は不明）"
    if values["artifact_not_expired_mib"] is None:
        artifact = "artifact 未計測"
    else:
        artifact = f"残っている artifact {fmt_mib(values['artifact_not_expired_mib'])}"
    text = f"{rate}、{artifact}"
    if values["invalid_files"]:
        text += f"、INVALID のファイル {values['invalid_files']} 件"
    return text


LINE_BUILDERS: dict[str, Callable[[dict[str, Any]], str]] = {
    "size": line_size,
    "tree": line_tree,
    "read_load": line_read_load,
    "actions": line_actions,
}


def source_line(key: str, result: dict[str, Any]) -> str:
    label = LABELS[key]
    if result["state"] == STATE_NOT_PROVIDED:
        return f"- {label}: 未計測"
    if result["state"] == STATE_INVALID:
        return f"- {label}: INVALID（{result['reason']}）"
    return f"- {label}: {_state_prefix(result)}{LINE_BUILDERS[key](result['values'])}"


# --- 全体 -------------------------------------------------------------------------------------------


def digest(documents: dict[str, Any], as_of: datetime, source_files: dict[str, str] | None = None) -> dict[str, Any]:
    """documents: キー（size/tree/read_load/actions）→ None・Invalid・読み込んだ JSON。

    返り値の ``markdown`` は日報に貼る本文、``json`` は ``repo-health-digest-v1``。
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise UsageError("as_of にはタイムゾーンが必要です")
    source_files = source_files or {}
    results = {key: evaluate_source(key, schema, documents.get(key), as_of) for key, _, schema, _ in SOURCES}
    anomalies = find_anomalies(results)
    not_provided = [key for key, _, _, _ in SOURCES if results[key]["state"] == STATE_NOT_PROVIDED]
    line = summary_line(anomalies, not_provided)

    lines = [f"**リポジトリの健全性（{fmt_jst(as_of)}）** {line}"]
    lines += [source_line(key, results[key]) for key, _, _, _ in SOURCES]
    markdown = "\n".join(lines) + "\n"

    inputs = {}
    for key, _, _, _ in SOURCES:
        result = results[key]
        name = source_files.get(key)
        inputs[key] = {
            "state": result["state"],
            "reason": result["reason"],
            "source_as_of": result["source_as_of"].isoformat() if result["source_as_of"] else None,
            # ファイル名だけ。ディレクトリは出さない。
            "source_file": Path(name).name if name else None,
        }
    document = {
        "schema": OUTPUT_SCHEMA,
        "doc": DOC,
        "as_of": as_of.isoformat(),
        "stale_after_hours": int(STALE_AFTER.total_seconds() // 3600),
        "inputs": inputs,
        "anomalies": anomalies,
        "summary_line": line,
        "note": NOTE,
    }
    return {"markdown": markdown, "json": document}


# --- CLI ------------------------------------------------------------------------------------------


def load(path: str) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return Invalid(REASON_UNREADABLE)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return Invalid(REASON_INVALID_JSON)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="容量・ツリー・読込負荷・Actions の保存済み出力を、日報用の「状態と異常」の要約にまとめる（読み取り専用）"
    )
    for key, option, schema, label in SOURCES:
        parser.add_argument(option, dest=key, help=f"{label}: {schema} の JSON ファイル（任意）")
    parser.add_argument("--as-of", required=True, help="基準時刻（タイムゾーン付き ISO 8601）。必須")
    parser.add_argument("--output", help="Markdown の出力先。省略時は標準出力")
    parser.add_argument("--json-output", help=f"{OUTPUT_SCHEMA} の JSON の出力先（任意）")
    args = parser.parse_args(argv)

    as_of = parse_aware(args.as_of)
    if as_of is None:
        print("ERROR: --as-of はタイムゾーン付き ISO 8601 で指定してください", file=sys.stderr)
        return 2
    paths = {key: getattr(args, key) for key, _, _, _ in SOURCES}
    documents = {key: (load(path) if path else None) for key, path in paths.items()}
    result = digest(documents, as_of, {key: path for key, path in paths.items() if path})

    if args.output:
        Path(args.output).write_text(result["markdown"], encoding="utf-8")
    else:
        sys.stdout.write(result["markdown"])
    if args.json_output:
        Path(args.json_output).write_text(json.dumps(result["json"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
