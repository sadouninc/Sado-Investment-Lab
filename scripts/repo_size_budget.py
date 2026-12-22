"""#1681（#1677 S1）: リポジトリ容量の観測履歴から、増分・1GiB 到達予測・警戒レベル・早期警告を計算する。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1681・#1684（🎐リン）。入出力の契約と暫定閾値の説明は
``docs/process/repo-health-budget.md``。

- 入力: ``repo-size-observations-v1``（JSON）。``observations[]`` に GitHub API の ``size`` の観測を並べる。
- 出力: ``repo-size-budget-v1``（JSON）。既定は標準出力、``--output`` を指定したときだけその1ファイルに書く。
- ``evaluate(document, as_of, allowed_repos, previous)``: 計算の本体（純関数）。

この計算はネットワークに出ない。API の呼び出し・保存先・日次実行・通知は後続 slice の範囲。
取得失敗や欠けた日を 0 や「変化なし」として埋めない。過去の値を補間・捏造しない。
警戒レベルは Lab の暫定の目安で、GitHub の強制上限ではない。投資判断・売買推奨ではない。
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

INPUT_SCHEMA = "repo-size-observations-v1"
OUTPUT_SCHEMA = "repo-size-budget-v1"
DOC = "docs/process/repo-health-budget.md"

JST = timezone(timedelta(hours=9))

# --- 単位 -------------------------------------------------------------------------------------
# GitHub API の ``size`` は KB（= 1024 バイト、つまり KiB）として扱う。
KIB_PER_MIB = 1024
KIB_PER_GIB = 1024 * 1024  # 1GiB = 1,048,576 KB

# --- 暫定の閾値（#1677 の提案値）。ここ1か所にまとめる。GitHub の強制上限ではない。 -------------------
LEVEL_THRESHOLDS_KIB: tuple[tuple[str, int], ...] = (
    # (レベル, そのレベルになる下限 KiB)。大きい順に判定する。
    ("REDESIGN_SOON", 4 * KIB_PER_GIB),
    ("ANALYZE", 1 * KIB_PER_GIB),
    ("CAUTION", KIB_PER_GIB // 2),
)
LEVEL_NORMAL = "NORMAL"
LEVEL_UNKNOWN = "UNKNOWN"
PROJECTION_TARGET_KIB = KIB_PER_GIB
RAPID_GROWTH_7D_KIB = 50 * KIB_PER_MIB
PROJECTION_WARNING_DAYS = 90
STALE_AFTER = timedelta(days=2)
PROJECTION_MIN_HISTORY_DAYS = 30
# 到達予測の傾きの基準（30日前以前で最も近い OK）が最新の OK からこの日数（JST 日付の差）を超えて離れていたら、
# 直近の増え方を表さないので予測しない（UNKNOWN / base_too_old）。30日の 1.5 倍。#1684 P3-1。
PROJECTION_MAX_BASE_GAP_DAYS = 45
PROJECTION_METHOD = "linear_base_30d_or_earlier"
NOT_A_GITHUB_LIMIT = "警戒レベルと早期警告は Lab の暫定の目安で、GitHub の強制上限ではない。"

DEFAULT_ALLOWED_REPOS = ("sadouninc/Sado-Investment-Lab",)

STATUS_OK = "OK"
STATUSES = (STATUS_OK, "FETCH_FAILED", "FORBIDDEN")
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")

WARNING_ALERT_LEVEL = "ALERT_LEVEL"
WARNING_RAPID_GROWTH_7D = "RAPID_GROWTH_7D"
WARNING_PROJECTED_1GIB_90D = "PROJECTED_1GIB_WITHIN_90D"


class InputError(ValueError):
    """入力ファイル全体が読めない・形式が違うとき。"""


# --- 小さな道具 -----------------------------------------------------------------------------------


def mib(kib: int | float) -> float:
    """KiB を MiB（小数1桁）にする。"""
    return round(kib / KIB_PER_MIB, 1)


def size_view(kib: int) -> dict[str, Any]:
    return {"kib": kib, "mib": mib(kib)}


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


def jst_date(moment: datetime) -> date:
    return moment.astimezone(JST).date()


def level_for(kib: int) -> str:
    for level, floor in LEVEL_THRESHOLDS_KIB:
        if kib >= floor:
            return level
    return LEVEL_NORMAL


def _is_size(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _canonical_repo(repo: str, allowed: dict[str, str]) -> str | None:
    """許可リストに入っていれば許可リスト側の表記を返す（GitHub の名前は大文字小文字を区別しない）。"""
    return allowed.get(repo.lower())


# --- 1件の検査 ------------------------------------------------------------------------------------


def validate_observation(item: Any) -> tuple[dict[str, Any] | None, str | None]:
    """1件を検査する。合格なら (正規化した観測, None)、不合格なら (None, 理由コード)。

    理由コードには入力の値を含めない（許可リスト外の repo の名前や値を出力へ漏らさないため）。
    """
    if not isinstance(item, dict):
        return None, "not_an_object"
    repo = item.get("repo")
    if not isinstance(repo, str) or not REPO_RE.fullmatch(repo):
        return None, "invalid_repo"
    observed_at = parse_aware(item.get("observed_at"))
    if observed_at is None:
        return None, "invalid_observed_at"
    status = item.get("status")
    if status not in STATUSES:
        return None, "invalid_status"
    if "size_kb" not in item:
        return None, "missing_size_kb"
    size_kb = item.get("size_kb")
    if size_kb is not None and not _is_size(size_kb):
        return None, "invalid_size_kb"
    source = item.get("source")
    if not isinstance(source, str) or not source.strip():
        return None, "invalid_source"
    return {
        "repo": repo,
        "observed_at": observed_at,
        "status": status,
        "size_kb": size_kb,
        "source": source,
    }, None


def _is_usable(obs: dict[str, Any]) -> bool:
    """容量として使える観測か。OK で size_kb が整数のものだけ。"""
    return obs["status"] == STATUS_OK and obs["size_kb"] is not None


def _missing_reason(obs: dict[str, Any]) -> str:
    if obs["status"] != STATUS_OK:
        return obs["status"]
    return "NULL_SIZE"


# --- 1 repo の計算 ----------------------------------------------------------------------------------


def _latest_on_or_before(daily_ok: dict[date, dict[str, Any]], day: date) -> dict[str, Any] | None:
    candidates = [d for d in daily_ok if d <= day]
    if not candidates:
        return None
    return daily_ok[max(candidates)]


def _point(obs: dict[str, Any]) -> dict[str, Any]:
    return {
        "observed_at": obs["observed_at"].isoformat(),
        "jst_date": jst_date(obs["observed_at"]).isoformat(),
        "size": size_view(obs["size_kb"]),
    }


def _delta(latest: dict[str, Any], daily_ok: dict[date, dict[str, Any]], as_of_day: date, days: int) -> dict[str, Any]:
    base = _latest_on_or_before(daily_ok, as_of_day - timedelta(days=days))
    if base is None:
        return {"status": "UNKNOWN", "reason": "insufficient_history", "window_days": days}
    if base is latest:
        # 最新の OK 自体が窓の基準日（as_of の JST 日付 − days）以前にある＝最新が古すぎて窓の中に OK が無い。
        # 履歴の長さの不足とは区別する（#1684 P3-3）。このとき最新は 6日を超えて古いので state は必ず STALE（2日超）。
        return {"status": "UNKNOWN", "reason": "stale_latest", "window_days": days}
    change = latest["size_kb"] - base["size_kb"]
    span_days = (latest["observed_at"] - base["observed_at"]).total_seconds() / 86400
    return {
        "status": "OK",
        "window_days": days,
        "base": _point(base),
        "span_days": round(span_days, 2),
        "change": {"kib": change, "mib": mib(change)},
    }


def _projection(latest: dict[str, Any], delta_30: dict[str, Any], daily_ok: dict[date, dict[str, Any]], as_of_day: date) -> dict[str, Any]:
    target = {"target": size_view(PROJECTION_TARGET_KIB)}
    if latest["size_kb"] >= PROJECTION_TARGET_KIB:
        return {"status": "ALREADY_REACHED", **target}
    if delta_30["status"] != "OK":
        # 理由は delta_30d と同じ（insufficient_history / stale_latest）。
        return {"status": "UNKNOWN", "reason": delta_30.get("reason", "insufficient_history"), **target}
    base = _latest_on_or_before(daily_ok, as_of_day - timedelta(days=PROJECTION_MIN_HISTORY_DAYS))
    if base is None:
        # delta_30 が OK なら必ずあるが、assert に頼らず UNKNOWN に倒す（python -O でも同じ動き）。
        return {"status": "UNKNOWN", "reason": "insufficient_history", **target}
    span_days = (latest["observed_at"] - base["observed_at"]).total_seconds() / 86400
    base_view = {"base": _point(base), "span_days": round(span_days, 2), "method": PROJECTION_METHOD}
    gap_days = (jst_date(latest["observed_at"]) - jst_date(base["observed_at"])).days
    if gap_days > PROJECTION_MAX_BASE_GAP_DAYS:
        # 基準が古すぎると直近の急増が薄まり、早期警告が遅れる。予測せず UNKNOWN に倒す（#1684 P3-1）。
        return {"status": "UNKNOWN", "reason": "base_too_old", **target, **base_view}
    change = latest["size_kb"] - base["size_kb"]
    if span_days <= 0 or change <= 0:
        return {"status": "NOT_APPLICABLE", "reason": "non_positive_growth", **target, **base_view}
    slope = change / span_days
    remaining = PROJECTION_TARGET_KIB - latest["size_kb"]
    days_to_target = math.ceil(remaining / slope)
    projected = latest["observed_at"] + timedelta(days=days_to_target)
    return {
        "status": "PROJECTED",
        **target,
        **base_view,
        "slope_per_day": {"kib": round(slope, 1), "mib": mib(slope)},
        "days_to_target": days_to_target,
        "projected_jst_date": jst_date(projected).isoformat(),
    }


def _missing_days(observations: list[dict[str, Any]], daily_ok: dict[date, dict[str, Any]], as_of_day: date) -> list[dict[str, str]]:
    """OK の観測が無い日。取得失敗の日はその理由、観測そのものが無い日は NO_OBSERVATION。"""
    if not observations:
        return []
    failures: dict[date, str] = {}
    # observed_at の順（同時刻は入力順）に並べ、同じ日の最後の失敗の理由を使う。入力順に依存しない（#1684 P3-2）。
    ordered = sorted(enumerate(observations), key=lambda pair: (pair[1]["observed_at"], pair[0]))
    for _, obs in ordered:
        day = jst_date(obs["observed_at"])
        if day not in daily_ok:
            failures[day] = _missing_reason(obs)
    first_day = min(jst_date(o["observed_at"]) for o in observations)
    result = []
    day = first_day
    while day <= as_of_day:
        if day not in daily_ok:
            result.append({"jst_date": day.isoformat(), "reason": failures.get(day, "NO_OBSERVATION")})
        day += timedelta(days=1)
    return result


def _unchanged_days(daily_ok: dict[date, dict[str, Any]]) -> list[str]:
    """前の OK の日と同じ値だった OK の日（取得失敗とは別に数える）。"""
    days = sorted(daily_ok)
    return [
        day.isoformat()
        for prev, day in zip(days, days[1:])
        if daily_ok[day]["size_kb"] == daily_ok[prev]["size_kb"]
    ]


def evaluate_repo(repo: str, observations: list[dict[str, Any]], as_of: datetime) -> dict[str, Any]:
    """1 repo 分の観測（as_of 以前・検査済み）から結果を作る。"""
    as_of_day = jst_date(as_of)
    ordered = sorted(enumerate(observations), key=lambda pair: (pair[1]["observed_at"], pair[0]))
    by_day: dict[date, list[dict[str, Any]]] = {}
    for _, obs in ordered:
        by_day.setdefault(jst_date(obs["observed_at"]), []).append(obs)

    daily_ok: dict[date, dict[str, Any]] = {}
    duplicates_dropped = 0
    for day, items in by_day.items():
        duplicates_dropped += len(items) - 1
        usable = [o for o in items if _is_usable(o)]
        if usable:
            daily_ok[day] = usable[-1]  # 同じ JST 日付は最後の OK を採用

    result: dict[str, Any] = {
        "repo": repo,
        "observations_used": len(observations),
        "duplicates_dropped": duplicates_dropped,
        "missing_days": _missing_days(observations, daily_ok, as_of_day),
        "unchanged_days": _unchanged_days(daily_ok),
    }
    if not daily_ok:
        result.update(
            {
                "state": "NO_DATA",
                "latest": None,
                "level": LEVEL_UNKNOWN,
                "delta_7d": {"status": "UNKNOWN", "reason": "no_ok_observation", "window_days": 7},
                "delta_30d": {"status": "UNKNOWN", "reason": "no_ok_observation", "window_days": 30},
                "projection_1gib": {"status": "UNKNOWN", "reason": "no_ok_observation", "target": size_view(PROJECTION_TARGET_KIB)},
                "warnings": [],
            }
        )
        return result

    latest = daily_ok[max(daily_ok)]
    stale = as_of - latest["observed_at"] > STALE_AFTER
    delta_7 = _delta(latest, daily_ok, as_of_day, 7)
    delta_30 = _delta(latest, daily_ok, as_of_day, 30)
    projection = _projection(latest, delta_30, daily_ok, as_of_day)
    level = level_for(latest["size_kb"])

    warnings: list[dict[str, Any]] = []
    if level != LEVEL_NORMAL:
        warnings.append({"kind": WARNING_ALERT_LEVEL, "level": level})
    if delta_7["status"] == "OK" and delta_7["change"]["kib"] >= RAPID_GROWTH_7D_KIB:
        warnings.append({"kind": WARNING_RAPID_GROWTH_7D, "level": level, "change": delta_7["change"]})
    if projection["status"] == "PROJECTED" and projection["days_to_target"] <= PROJECTION_WARNING_DAYS:
        warnings.append({"kind": WARNING_PROJECTED_1GIB_90D, "level": level, "days_to_target": projection["days_to_target"]})
    for warning in warnings:
        warning["repo"] = repo

    result.update(
        {
            "state": "STALE" if stale else "OK",
            "latest": _point(latest),
            "level": level,
            "delta_7d": delta_7,
            "delta_30d": delta_30,
            "projection_1gib": projection,
            "warnings": warnings,
        }
    )
    return result


# --- 再通知の抑制 ----------------------------------------------------------------------------------


def previous_warning_keys(previous: Any, allowed: dict[str, str]) -> tuple[set[tuple[str, str, str]], str]:
    """前回の出力から (repo, kind, level) の集合を取り出す。読めなければ空（＝抑制しない、安全側）。"""
    if previous is None:
        return set(), "NOT_PROVIDED"
    if not isinstance(previous, dict) or previous.get("schema") != OUTPUT_SCHEMA or not isinstance(previous.get("repos"), list):
        return set(), "INVALID"
    keys: set[tuple[str, str, str]] = set()
    for repo_result in previous["repos"]:
        if not isinstance(repo_result, dict):
            continue
        for warning in repo_result.get("warnings") or []:
            if not isinstance(warning, dict):
                continue
            repo, kind, level = warning.get("repo"), warning.get("kind"), warning.get("level")
            if not all(isinstance(v, str) for v in (repo, kind, level)):
                continue
            canonical = _canonical_repo(repo, allowed)
            if canonical is None:
                continue
            keys.add((canonical, kind, level))
    return keys, "USED"


# --- 全体 -------------------------------------------------------------------------------------------


def evaluate(
    document: Any,
    as_of: datetime,
    allowed_repos: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_REPOS,
    previous: Any = None,
) -> dict[str, Any]:
    """観測の文書全体を評価して ``repo-size-budget-v1`` の dict を返す。"""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise InputError("as_of にはタイムゾーンが必要です")
    if not isinstance(document, dict) or document.get("schema") != INPUT_SCHEMA:
        raise InputError(f"入力の schema が {INPUT_SCHEMA} ではありません")
    items = document.get("observations")
    if not isinstance(items, list):
        raise InputError("observations が配列ではありません")

    allowed = {repo.lower(): repo for repo in allowed_repos}
    rejected: list[dict[str, Any]] = []
    future_excluded = 0
    excluded_non_public = 0
    per_repo: dict[str, list[dict[str, Any]]] = {repo: [] for repo in allowed.values()}
    for index, item in enumerate(items):
        obs, reason = validate_observation(item)
        if obs is None:
            rejected.append({"index": index, "reason": reason})
            continue
        canonical = _canonical_repo(obs["repo"], allowed)
        if canonical is None:
            excluded_non_public += 1
            continue
        if obs["observed_at"] > as_of:
            future_excluded += 1
            continue
        obs["repo"] = canonical
        per_repo[canonical].append(obs)

    repos = [evaluate_repo(repo, observations, as_of) for repo, observations in sorted(per_repo.items())]
    keys, previous_status = previous_warning_keys(previous, allowed)
    for repo_result in repos:
        for warning in repo_result["warnings"]:
            warning["suppressed"] = (warning["repo"], warning["kind"], warning["level"]) in keys

    active = [w for r in repos for w in r["warnings"] if not w["suppressed"]]
    return {
        "schema": OUTPUT_SCHEMA,
        "doc": DOC,
        "as_of": as_of.isoformat(),
        "units": {
            "input_size_kb": "GitHub API の size を KB（1024 バイト）として扱う",
            "kib_per_gib": KIB_PER_GIB,
        },
        "thresholds": {
            "levels": {level: size_view(floor) for level, floor in LEVEL_THRESHOLDS_KIB},
            "rapid_growth_7d": size_view(RAPID_GROWTH_7D_KIB),
            "projection_warning_days": PROJECTION_WARNING_DAYS,
            "projection_max_base_gap_days": PROJECTION_MAX_BASE_GAP_DAYS,
            "stale_after_days": STALE_AFTER.days,
            "note": NOT_A_GITHUB_LIMIT,
        },
        "counts": {
            "input": len(items),
            "rejected": len(rejected),
            "future_excluded": future_excluded,
            "excluded_non_public": excluded_non_public,
        },
        "rejected": rejected,
        "previous": previous_status,
        "repos": repos,
        "active_warning_count": len(active),
        "note": NOT_A_GITHUB_LIMIT + " 投資判断・売買推奨ではない。",
    }


# --- CLI ------------------------------------------------------------------------------------------


def _load_json(path: str, label: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"{label} を JSON として読めません: {type(exc).__name__}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="リポジトリ容量の観測履歴から増分・到達予測・警戒レベルを計算する（読み取り専用）")
    parser.add_argument("observations", help=f"{INPUT_SCHEMA} の JSON ファイル")
    parser.add_argument("--as-of", help="基準時刻（タイムゾーン付き ISO 8601）。省略時は現在時刻")
    parser.add_argument(
        "--allow-repo",
        action="append",
        dest="allow_repos",
        help="出力に出してよい repo（owner/name）。複数指定可。省略時は sadouninc/Sado-Investment-Lab だけ",
    )
    parser.add_argument("--previous", help="前回の出力（repo-size-budget-v1）。同じ警告を suppressed にする")
    parser.add_argument("--output", help="出力先ファイル。省略時は標準出力")
    args = parser.parse_args(argv)

    try:
        if args.as_of:
            as_of = parse_aware(args.as_of)
            if as_of is None:
                raise InputError("--as-of はタイムゾーン付き ISO 8601 で指定してください")
        else:
            as_of = datetime.now(timezone.utc)
        allowed = tuple(args.allow_repos) if args.allow_repos else DEFAULT_ALLOWED_REPOS
        for repo in allowed:
            if not REPO_RE.fullmatch(repo):
                raise InputError("--allow-repo は owner/name の形で指定してください")
        document = _load_json(args.observations, "観測ファイル")
        previous = None
        if args.previous:
            try:
                previous = _load_json(args.previous, "前回の出力")
            except InputError:
                # 前回の出力が壊れていても警告は止めない（抑制しない側に倒す）。
                previous = {"schema": "unreadable"}
        result = evaluate(document, as_of, allowed, previous)
    except InputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
