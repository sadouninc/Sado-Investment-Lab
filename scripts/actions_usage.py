"""#1699（#1677 S4）: 保存済みの Actions の実行記録・artifact 一覧から実行数・失敗率・所要時間・保持容量を数える。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1699（🎐リン）。入力の形式と出力項目の説明は
``docs/process/actions-usage.md``。

- 入力: GitHub REST ``actions/runs`` の応答 ``{"workflow_runs": [...]}``（``--runs``、1つ以上。複数ページは複数ファイル）と、
  任意の ``actions/artifacts`` の応答 ``{"artifacts": [...]}``（``--artifacts``）。``--as-of`` は必須
  （タイムゾーン付き ISO 8601）。暗黙の現在時刻は使わない。
- 出力: ``actions-usage-v1``（JSON）。既定は標準出力、``--output`` を指定したときだけその1ファイルに書く。
- ``evaluate(run_sources, artifact_sources, as_of, top)``: 計算の本体（純関数）。

この計算はネットワークに出ない。取得（API 呼び出し）・日次実行・通知は範囲外。
出力には actor・triggering_actor・head_commit（メッセージ）・display_title・ブランチ名を出さない
（workflow 名・path・id・件数・日時・サイズだけ）。
所要時間 ``wall_clock_seconds_approx`` は ``run_started_at`` → ``updated_at`` の **壁時計の概算** で、
課金対象の分数・実行枠の残量ではない。残量・課金は推測で作らない。
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

OUTPUT_SCHEMA = "actions-usage-v1"
DOC = "docs/process/actions-usage.md"

JST = timezone(timedelta(hours=9))

RECENT_WINDOWS_DAYS = (7, 30)
DEFAULT_TOP = 10

CONCLUSION_BUCKETS = ("success", "failure", "cancelled", "skipped")
# 失敗率の分子に入れる conclusion。failure のほか、時間切れ・起動失敗も「失敗」とみなす。
FAILURE_LIKE = ("failure", "timed_out", "startup_failure")
# 失敗率の分母から外す conclusion（成否が決まっていない終わり方）。
NOT_DECISIVE = ("cancelled", "skipped")

DURATION_NOTE = (
    "wall_clock_seconds_approx は run_started_at → updated_at の壁時計の概算で、課金対象の分数・実行枠の残量ではない。"
)

# INVALID の理由コード
INVALID_UNREADABLE = "UNREADABLE"
INVALID_JSON = "INVALID_JSON"
INVALID_NOT_OBJECT = "NOT_OBJECT"
INVALID_MISSING_WORKFLOW_RUNS = "MISSING_WORKFLOW_RUNS"
INVALID_BAD_RUN = "BAD_RUN"
INVALID_MISSING_ARTIFACTS = "MISSING_ARTIFACTS"
INVALID_BAD_ARTIFACT = "BAD_ARTIFACT"

UNKNOWN = "UNKNOWN"


class InputError(ValueError):
    """CLI の引数が使えないとき。"""


class _Invalid(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# --- 小さな道具 -----------------------------------------------------------------------------------


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_aware(value: Any) -> datetime | None:
    """タイムゾーン付きの ISO 8601 だけを受け付ける（GitHub の ``Z`` も可）。"""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None or moment.utcoffset() is None:
        return None
    return moment


def optional_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def plain_number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(value, 3)


def rate(numerator: int, denominator: int) -> dict[str, Any]:
    """分子と分母を併記する。分母 0 は UNKNOWN（0% にしない）。"""
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": UNKNOWN if denominator == 0 else round(numerator / denominator, 4),
    }


# --- 1ファイルの検査 ---------------------------------------------------------------------------------


def validate_runs(document: Any) -> list[dict[str, Any]]:
    """``{"workflow_runs": [...]}`` から計算に使う項目だけを取り出す。形式が違えば _Invalid。

    必須: ``id``（整数）と、``name`` か ``path`` の少なくとも一方（文字列）。
    時刻（created_at・run_started_at・updated_at）は読めなくても INVALID にしない。
    actor・head_commit・display_title・head_branch などは読まない。
    """
    if not isinstance(document, dict):
        raise _Invalid(INVALID_NOT_OBJECT)
    runs = document.get("workflow_runs")
    if not isinstance(runs, list):
        raise _Invalid(INVALID_MISSING_WORKFLOW_RUNS)
    parsed: list[dict[str, Any]] = []
    for run in runs:
        if not isinstance(run, dict):
            raise _Invalid(INVALID_BAD_RUN)
        run_id = run.get("id")
        name, path = optional_str(run.get("name")), optional_str(run.get("path"))
        attempt = run.get("run_attempt", 1)
        if not is_int(run_id) or (name is None and path is None):
            raise _Invalid(INVALID_BAD_RUN)
        if attempt is None:
            attempt = 1
        if not is_int(attempt) or attempt < 1:
            raise _Invalid(INVALID_BAD_RUN)
        status = run.get("status")
        conclusion = run.get("conclusion")
        parsed.append(
            {
                "id": run_id,
                "run_attempt": attempt,
                "name": name,
                "path": path,
                "status": status if isinstance(status, str) else None,
                "conclusion": conclusion if isinstance(conclusion, str) else None,
                "created_at": parse_aware(run.get("created_at")),
                "run_started_at": parse_aware(run.get("run_started_at")),
                "updated_at": parse_aware(run.get("updated_at")),
            }
        )
    return parsed


def validate_artifacts(document: Any) -> list[dict[str, Any]]:
    """``{"artifacts": [...]}`` から計算に使う項目だけを取り出す。

    必須: ``id``（整数）・``size_in_bytes``（0 以上の整数）・``expired``（真偽値）。
    """
    if not isinstance(document, dict):
        raise _Invalid(INVALID_NOT_OBJECT)
    artifacts = document.get("artifacts")
    if not isinstance(artifacts, list):
        raise _Invalid(INVALID_MISSING_ARTIFACTS)
    parsed: list[dict[str, Any]] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise _Invalid(INVALID_BAD_ARTIFACT)
        artifact_id = artifact.get("id")
        size = artifact.get("size_in_bytes")
        expired = artifact.get("expired")
        if not is_int(artifact_id) or not is_int(size) or size < 0 or not isinstance(expired, bool):
            raise _Invalid(INVALID_BAD_ARTIFACT)
        workflow_run = artifact.get("workflow_run")
        run_id = workflow_run.get("id") if isinstance(workflow_run, dict) else None
        parsed.append(
            {
                "id": artifact_id,
                "name": optional_str(artifact.get("name")),
                "size_in_bytes": size,
                "expired": expired,
                "expires_at": parse_aware(artifact.get("expires_at")),
                "workflow_run_id": run_id if is_int(run_id) else None,
            }
        )
    return parsed


# --- 計算 ----------------------------------------------------------------------------------------


def dedupe_runs(runs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """(id, run_attempt) が同じものは1件にまとめる（ページの重なり）。

    同じ試行が複数あれば updated_at の新しい方（読めなければ後に読んだ方）を残す。
    同じ id でも run_attempt が違えば別の試行として残す。
    """
    kept: dict[tuple[int, int], dict[str, Any]] = {}
    duplicates = 0
    for run in runs:
        key = (run["id"], run["run_attempt"])
        previous = kept.get(key)
        if previous is None:
            kept[key] = run
            continue
        duplicates += 1
        old, new = previous["updated_at"], run["updated_at"]
        if old is None or (new is not None and new >= old):
            kept[key] = run
    ordered = sorted(kept.values(), key=lambda r: (r["id"], r["run_attempt"]))
    return ordered, duplicates


def window_date(run: dict[str, Any]) -> datetime | None:
    """窓に入れる時刻。created_at、読めなければ run_started_at。"""
    return run["created_at"] or run["run_started_at"]


def wall_clock_seconds(run: dict[str, Any]) -> float | None:
    """完了した run だけ、run_started_at → updated_at の秒数。読めない・逆順なら None。"""
    if run["status"] != "completed":
        return None
    start, end = run["run_started_at"], run["updated_at"]
    if start is None or end is None or end < start:
        return None
    return (end - start).total_seconds()


def conclusion_bucket(run: dict[str, Any]) -> str:
    if run["status"] != "completed":
        return "incomplete"
    if run["conclusion"] in CONCLUSION_BUCKETS:
        return run["conclusion"]
    return "other"


def summarize_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    conclusions = {key: 0 for key in (*CONCLUSION_BUCKETS, "other", "incomplete")}
    other_breakdown: dict[str, int] = {}
    failure_like = 0
    decisive = 0
    durations: list[float] = []
    duration_excluded = 0
    for run in runs:
        bucket = conclusion_bucket(run)
        conclusions[bucket] += 1
        if bucket == "other":
            label = run["conclusion"] if run["conclusion"] is not None else "null"
            other_breakdown[label] = other_breakdown.get(label, 0) + 1
        if bucket != "incomplete":
            if run["conclusion"] not in NOT_DECISIVE:
                decisive += 1
            if run["conclusion"] in FAILURE_LIKE:
                failure_like += 1
            seconds = wall_clock_seconds(run)
            if seconds is None:
                duration_excluded += 1
            else:
                durations.append(seconds)
    return {
        "runs": len(runs),
        "retry_attempts": sum(1 for r in runs if r["run_attempt"] > 1),
        "conclusions": conclusions,
        "other_breakdown": dict(sorted(other_breakdown.items())),
        "failure_rate": rate(failure_like, decisive),
        "wall_clock_seconds_approx": {
            "runs_measured": len(durations),
            "runs_excluded": duration_excluded,
            "total": plain_number(sum(durations)) if durations else 0,
            "median": plain_number(statistics.median(durations)) if durations else None,
            "max": plain_number(max(durations)) if durations else None,
        },
    }


def split_windows(runs: list[dict[str, Any]], as_of: datetime) -> dict[str, Any]:
    """as_of の JST 日付を含む直近 N 日（as_of−(N−1) 〜 as_of の JST 日付）に作られた run を窓ごとにまとめる。

    as_of の時刻より後に作られた run はどの窓にも入れず ``after_as_of`` に件数だけ出す。
    時刻が読めない run は ``undated`` に件数だけ出す。
    """
    as_of_date = as_of.astimezone(JST).date()
    result: dict[str, Any] = {}
    for days in RECENT_WINDOWS_DAYS:
        start = as_of_date - timedelta(days=days - 1)
        window = [
            r
            for r in runs
            if (moment := window_date(r)) is not None
            and moment <= as_of
            and start <= moment.astimezone(JST).date() <= as_of_date
        ]
        summary = summarize_runs(window)
        result[f"last_{days}d"] = {"from_jst": start.isoformat(), "to_jst": as_of_date.isoformat(), **summary}
    oldest = as_of_date - timedelta(days=max(RECENT_WINDOWS_DAYS) - 1)
    result["after_as_of"] = sum(1 for r in runs if (m := window_date(r)) is not None and m > as_of)
    result["before_window"] = sum(
        1 for r in runs if (m := window_date(r)) is not None and m <= as_of and m.astimezone(JST).date() < oldest
    )
    result["undated"] = sum(1 for r in runs if window_date(r) is None)
    return result


def workflow_key(run: dict[str, Any]) -> tuple[str, str]:
    return (run["path"] or "", run["name"] or "")


def evaluate_runs(runs: list[dict[str, Any]], as_of: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for run in runs:
        groups.setdefault(workflow_key(run), []).append(run)
    workflows = []
    for (path, name), members in sorted(groups.items()):
        workflows.append({"name": name or None, "path": path or None, "runs_in_input": len(members), **split_windows(members, as_of)})
    workflows.sort(key=lambda w: (-w["last_30d"]["runs"], w["path"] or "", w["name"] or ""))
    totals = {"workflows": len(workflows), "runs_in_input": len(runs), **split_windows(runs, as_of)}
    return workflows, totals


def remaining_bucket(artifact: dict[str, Any], as_of: datetime) -> str:
    """expired でない artifact の、expires_at までの残り日数の区分。"""
    expires = artifact["expires_at"]
    if expires is None:
        return "unknown"
    remaining = (expires - as_of).total_seconds() / 86400
    if remaining <= 7:
        return "within_7d"
    if remaining <= 30:
        return "within_30d"
    return "over_30d"


def evaluate_artifacts(artifacts: list[dict[str, Any]], as_of: datetime, top: int) -> dict[str, Any]:
    kept: dict[int, dict[str, Any]] = {}
    duplicates = 0
    for artifact in artifacts:
        if artifact["id"] in kept:
            duplicates += 1
        kept[artifact["id"]] = artifact  # 後に読んだ方を残す
    unique = sorted(kept.values(), key=lambda a: a["id"])
    active = [a for a in unique if not a["expired"]]
    expired = [a for a in unique if a["expired"]]
    remaining = {"within_7d": 0, "within_30d": 0, "over_30d": 0, "unknown": 0}
    for artifact in active:
        remaining[remaining_bucket(artifact, as_of)] += 1
    largest = sorted(unique, key=lambda a: (-a["size_in_bytes"], a["id"]))[:top]
    return {
        "artifacts": len(unique),
        "duplicates_merged": duplicates,
        "expired": {"false": len(active), "true": len(expired)},
        "size_in_bytes": {
            "total": sum(a["size_in_bytes"] for a in unique),
            "not_expired": sum(a["size_in_bytes"] for a in active),
            "expired": sum(a["size_in_bytes"] for a in expired),
        },
        "remaining_days_not_expired": remaining,
        "largest_first": [
            {"name": a["name"], "size_in_bytes": a["size_in_bytes"], "workflow_run_id": a["workflow_run_id"], "expired": a["expired"]}
            for a in largest
        ],
    }


def evaluate(
    run_sources: list[tuple[str, Any]],
    artifact_sources: list[tuple[str, Any]],
    as_of: datetime,
    top: int = DEFAULT_TOP,
) -> dict[str, Any]:
    """sources: (表示名, 読み込んだ JSON か _Invalid の理由コード) の並び。"""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise InputError("as_of はタイムゾーン付きで指定してください")
    if not is_int(top) or top < 0:
        raise InputError("top は 0 以上の整数で指定してください")
    invalid: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    valid_run_files = 0
    for name, document in run_sources:
        try:
            if isinstance(document, _Invalid):
                raise document
            runs.extend(validate_runs(document))
            valid_run_files += 1
        except _Invalid as exc:
            invalid.append({"source": name, "kind": "runs", "status": "INVALID", "reason": exc.code})
    artifacts: list[dict[str, Any]] = []
    valid_artifact_files = 0
    for name, document in artifact_sources:
        try:
            if isinstance(document, _Invalid):
                raise document
            artifacts.extend(validate_artifacts(document))
            valid_artifact_files += 1
        except _Invalid as exc:
            invalid.append({"source": name, "kind": "artifacts", "status": "INVALID", "reason": exc.code})

    unique_runs, run_duplicates = dedupe_runs(runs)
    workflows, totals = evaluate_runs(unique_runs, as_of)
    totals["duplicates_merged"] = run_duplicates
    return {
        "schema": OUTPUT_SCHEMA,
        "doc": DOC,
        "as_of": as_of.isoformat(),
        "as_of_jst_date": as_of.astimezone(JST).date().isoformat(),
        "counts": {
            "run_files": len(run_sources),
            "artifact_files": len(artifact_sources),
            "valid": valid_run_files + valid_artifact_files,
            "invalid": len(invalid),
        },
        "failure_rate_definition": {
            "numerator": list(FAILURE_LIKE),
            "denominator": "completed から " + "・".join(NOT_DECISIVE) + " を除いたもの",
        },
        "workflows": workflows,
        "totals": totals,
        "artifacts": evaluate_artifacts(artifacts, as_of, top) if valid_artifact_files else None,
        "invalid": invalid,
        "note": DURATION_NOTE,
    }


# --- CLI ------------------------------------------------------------------------------------------


def load_source(path: str) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return _Invalid(INVALID_UNREADABLE)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return _Invalid(INVALID_JSON)


def parse_as_of(value: str) -> datetime:
    moment = parse_aware(value)
    if moment is None:
        raise InputError("--as-of はタイムゾーン付きの ISO 8601（例 2026-12-23T16:00:00+09:00）で指定してください")
    return moment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="保存済みの Actions の実行記録・artifact 一覧から実行数・失敗率・所要時間・保持容量を数える（読み取り専用）"
    )
    parser.add_argument("--runs", action="append", required=True, help='{"workflow_runs": [...]} の JSON。複数指定可')
    parser.add_argument("--artifacts", action="append", default=[], help='{"artifacts": [...]} の JSON。複数指定可')
    parser.add_argument("--as-of", required=True, help="基準時刻（タイムゾーン付き ISO 8601）。必須")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help=f"大きい artifact の上位件数（既定 {DEFAULT_TOP}）")
    parser.add_argument("--output", help="出力先ファイル。省略時は標準出力")
    args = parser.parse_args(argv)

    try:
        as_of = parse_as_of(args.as_of)
        # 出力にはファイル名だけを出す（手元のディレクトリ構成を出さない）。
        run_sources = [(Path(p).name, load_source(p)) for p in args.runs]
        artifact_sources = [(Path(p).name, load_source(p)) for p in args.artifacts]
        result = evaluate(run_sources, artifact_sources, as_of, args.top)
    except InputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    if result["counts"]["valid"] == 0:
        print("ERROR: すべての入力が INVALID でした", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
