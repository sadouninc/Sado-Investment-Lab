#!/usr/bin/env python3
"""Check whether a sector's money-flow state was related to what its price did next (#1466).

Read-only. For every sector row, the state on the base date is paired with the sector's
return relative to TOPIX over the next 5 / 20 trading sessions. That return is already
recorded: the row dated exactly N sessions later holds the N-session relative return
(``source_metrics.relative_returns_pct``) ending on its own date, so it starts at the base
date's close. Nothing else is taken from the later row.

Sessions come only from ``data/reference/jpx-trading-sessions.json``; they are never counted
by rows or calendar days. Rows that cannot be used are counted by reason, never guessed.

This is a summary of past records, not a forecast. Pairs overlap in time, so they are not
independent samples.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.money_flow_detector import STATES
from scripts.money_flow_history import MoneyFlowHistoryError, load_history

HISTORY_PATH = ROOT / "data/generated/public/money-flow/sector-history.jsonl"
SESSIONS_PATH = ROOT / "data/reference/jpx-trading-sessions.json"
SESSIONS_SCHEMA = "jpx_trading_sessions_v1"
OUTPUT_SCHEMA = "money_flow_outcome_check_v1"

# Sessions ahead -> key of the relative return covering exactly that many sessions
# (windows in data/config/money-flow-sector-v1.json).
HORIZONS = {5: "short", 20: "medium"}
# Recorded during trading hours, so neither its state nor its returns are closing values (#1237).
INTRADAY_DATES = frozenset({"2026-12-02"})
MIN_PAIRS = 30
MIN_DATES = 10

NOTICE = (
    "過去の記録の集計で、予測ではない。期間が重なる組が多く、独立した標本ではない。"
    "売買の判断に使えることを示すものでもない。"
)
TOO_FEW = "少なすぎて判断できない"
STATE_LABELS = {
    "COLD": "静穏", "WARMING": "温まり始め", "INFLOW": "資金流入", "HOT": "高温", "OVERHEATED": "過熱",
}
REASON_LABELS = {
    "base_before_calendar": "基準日が営業日の表の範囲より前",
    "base_not_a_session": "基準日が営業日の表に無い",
    "base_intraday": "基準日が途中の値の日（2026-12-02）",
    "base_not_ok": "基準日のデータが OK でない",
    "base_market_date_differs": "基準日の行の株価の日付が違う",
    "target_not_reached": "目標の日がまだ来ていない",
    "target_row_missing": "目標の日の行が無い",
    "target_intraday": "目標の日が途中の値の日（2026-12-02）",
    "target_not_ok": "目標の日のデータが OK でない",
    "target_market_date_differs": "目標の日の行の株価の日付が違う",
    "target_value_missing": "目標の日の値が無い",
    "previous_row_missing": "1営業日前の行が無く、変わった日か分からない",
    "previous_intraday": "1営業日前が途中の値の日（2026-12-02）で、変わった日か分からない",
}


class OutcomeCheckError(ValueError):
    pass


def load_sessions(path: Path) -> list[str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise OutcomeCheckError(f"trading sessions could not be read: {path}") from exc
    if not isinstance(raw, dict) or raw.get("schema") != SESSIONS_SCHEMA or raw.get("coverage_confirmed") is not True:
        raise OutcomeCheckError("trading sessions are not a confirmed jpx_trading_sessions_v1 list")
    sessions = raw.get("sessions")
    if not isinstance(sessions, list) or not sessions or not all(_is_iso_date(day) for day in sessions):
        raise OutcomeCheckError("trading sessions must be a list of YYYY-MM-DD dates")
    if sessions != sorted(set(sessions)):
        raise OutcomeCheckError("trading sessions must be sorted and unique")
    return sessions


def _is_iso_date(value: Any) -> bool:
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def load_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise OutcomeCheckError(f"sector history not found: {path}")
    rows = [row for row in load_history(path) if row["kind"] == "SECTOR"]
    if not rows:
        raise OutcomeCheckError("sector history has no SECTOR rows")
    return rows


def _index(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (row["id"], row["as_of"])
        if key in by_key:
            raise OutcomeCheckError(f"duplicate sector row: {key}")
        by_key[key] = row
    return by_key


def _metrics(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("source_metrics")
    return value if isinstance(value, dict) else {}


def _row_problem(row: dict[str, Any]) -> str | None:
    """Why a row's recorded values cannot be used, without the base_/target_ prefix."""
    if row.get("data_completeness") != "OK":
        return "not_ok"
    if _metrics(row).get("market_data_as_of") != row["as_of"]:
        return "market_date_differs"
    return None


def _relative_return(row: dict[str, Any], key: str) -> float | None:
    returns = _metrics(row).get("relative_returns_pct")
    value = returns.get(key) if isinstance(returns, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _pair(
    row: dict[str, Any], by_key: dict[tuple[str, str], dict[str, Any]], sessions: list[str],
    position: dict[str, int], latest: str, horizon: int,
) -> tuple[float | None, str | None]:
    """(relative return over the next ``horizon`` sessions, None) or (None, reason)."""
    day = row["as_of"]
    if day < sessions[0]:
        return None, "base_before_calendar"
    if day not in position:
        return None, "base_not_a_session"
    if day in INTRADAY_DATES:
        return None, "base_intraday"
    problem = _row_problem(row)
    if problem:
        return None, f"base_{problem}"
    target_position = position[day] + horizon
    if target_position >= len(sessions) or sessions[target_position] > latest:
        return None, "target_not_reached"
    target_day = sessions[target_position]
    if target_day in INTRADAY_DATES:
        return None, "target_intraday"
    target = by_key.get((row["id"], target_day))
    if target is None:
        return None, "target_row_missing"
    problem = _row_problem(target)
    if problem:
        return None, f"target_{problem}"
    value = _relative_return(target, HORIZONS[horizon])
    return (None, "target_value_missing") if value is None else (value, None)


def _summary(values: list[float]) -> dict[str, Any]:
    return {
        "mean_pct": round(statistics.fmean(values), 3),
        "median_pct": round(statistics.median(values), 3),
        "positive_count": sum(value > 0 for value in values),
        "positive_rate": round(sum(value > 0 for value in values) / len(values), 4),
    }


def _group(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    dates = {pair["as_of"] for pair in pairs}
    return {
        "pairs": len(pairs),
        "base_dates": len(dates),
        "sectors": len({pair["id"] for pair in pairs}),
        "too_few": len(pairs) < MIN_PAIRS or len(dates) < MIN_DATES,
        # Sector minus TOPIX over the horizon.
        "vs_topix": _summary([pair["value"] for pair in pairs]) if pairs else None,
        # The same value minus the average of every usable sector on the same base date.
        "vs_same_day_average": _summary([pair["value"] - pair["day_average"] for pair in pairs]) if pairs else None,
    }


def _spaced_dates(days: list[str], position: dict[str, int], horizon: int) -> int:
    """How many base dates are left when their periods are not allowed to overlap."""
    count, free_from = 0, 0
    for day in days:
        if position[day] >= free_from:
            count, free_from = count + 1, position[day] + horizon
    return count


def _by_state(pairs: list[dict[str, Any]], states: tuple[str, ...]) -> list[dict[str, Any]]:
    return [{"state": state, **_group([pair for pair in pairs if pair["state"] == state])} for state in states]


def _cold_exit(
    row: dict[str, Any], by_key: dict[tuple[str, str], dict[str, Any]], sessions: list[str], position: dict[str, int],
) -> tuple[bool, str | None]:
    """(the state rose from COLD on this date, reason it cannot be told)."""
    if row["state"] == "COLD":
        return False, None
    index = position[row["as_of"]]
    previous_day = sessions[index - 1] if index else None
    if previous_day in INTRADAY_DATES:
        return False, "previous_intraday"
    previous = by_key.get((row["id"], previous_day)) if previous_day else None
    if previous is None:
        return False, "previous_row_missing"
    return previous["state"] == "COLD", None


def evaluate(rows: list[dict[str, Any]], sessions: list[str]) -> dict[str, Any]:
    by_key = _index(rows)
    position = {day: index for index, day in enumerate(sessions)}
    latest = max(row["as_of"] for row in rows)
    sector_ids = {row["id"] for row in rows}
    covered = [day for day in sessions if day <= latest]
    horizons = {}
    for horizon in HORIZONS:
        pairs: list[dict[str, Any]] = []
        excluded: Counter[str] = Counter()
        for row in rows:
            value, reason = _pair(row, by_key, sessions, position, latest, horizon)
            if reason:
                excluded[reason] += 1
            else:
                pairs.append({"id": row["id"], "as_of": row["as_of"], "state": row["state"], "value": value, "row": row})
        values_by_day: dict[str, list[float]] = {}
        for pair in pairs:
            values_by_day.setdefault(pair["as_of"], []).append(pair["value"])
        for pair in pairs:
            pair["day_average"] = statistics.fmean(values_by_day[pair["as_of"]])

        exits: list[dict[str, Any]] = []
        unclear: Counter[str] = Counter()
        for pair in pairs:
            is_exit, reason = _cold_exit(pair["row"], by_key, sessions, position)
            if reason:
                unclear[reason] += 1
            elif is_exit:
                exits.append(pair)
        days = sorted(values_by_day)
        horizons[str(horizon)] = {
            "sessions": horizon,
            "base_date_range": [days[0], days[-1]] if days else None,
            # Overlapping periods repeat the same prices; this is how many periods there really are.
            "non_overlapping_periods": _spaced_dates(days, position, horizon),
            "used": len(pairs),
            "excluded": dict(sorted(excluded.items())),
            "base_dates_without_every_sector": sum(len(values) < len(sector_ids) for values in values_by_day.values()),
            "all_states": _group(pairs),
            "by_state": _by_state(pairs, STATES),
            "cold_exit": {
                "all_states": _group(exits),
                "by_state": _by_state(exits, tuple(state for state in STATES if state != "COLD")),
                "excluded": dict(sorted(unclear.items())),
            },
        }
    return {
        "schema": OUTPUT_SCHEMA,
        "notice": NOTICE,
        "history": {
            "rows": len(rows),
            "sectors": len(sector_ids),
            "first_date": min(row["as_of"] for row in rows),
            "last_date": latest,
            "sessions_from": sessions[0],
            # Sessions on the calendar, up to the last record, for which a sector has no row at all.
            "base_rows_missing": sum((sector, day) not in by_key for sector in sector_ids for day in covered),
        },
        "minimum": {"pairs": MIN_PAIRS, "base_dates": MIN_DATES},
        "horizons": horizons,
    }


def _percent(value: float) -> str:
    return f"{round(value, 2) + 0.0:+.2f}%"  # + 0.0 turns -0.0 into 0.0


def _table(groups: list[tuple[str, dict[str, Any]]]) -> list[str]:
    lines = [
        "| 状態 | 組 | 基準日 | 業種 | TOPIX との差 平均 | 中央値 | プラス | 同じ日の全業種平均との差 平均 | 中央値 | プラス | 注意 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for label, group in groups:
        cells = []
        for key in ("vs_topix", "vs_same_day_average"):
            stats = group[key]
            cells += ["—"] * 3 if stats is None else [
                _percent(stats["mean_pct"]), _percent(stats["median_pct"]),
                f"{stats['positive_rate']:.0%}（{stats['positive_count']}/{group['pairs']}）",
            ]
        note = TOO_FEW if group["too_few"] else ""
        lines.append(f"| {label} | {group['pairs']} | {group['base_dates']} | {group['sectors']} | " + " | ".join(cells) + f" | {note} |")
    return lines


def _reasons(counts: dict[str, int]) -> list[str]:
    return [f"- {REASON_LABELS[reason]}: {count}件" for reason, count in counts.items()] or ["- なし"]


def _state_rows(groups: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    return [(f"{STATE_LABELS[group['state']]}（{group['state']}）", group) for group in groups]


def render_text(result: dict[str, Any]) -> str:
    history = result["history"]
    lines = [
        result["notice"],
        "",
        f"記録: {history['first_date']}〜{history['last_date']}、{history['sectors']}業種、{history['rows']}行"
        f"（営業日なのに行が無い: {history['base_rows_missing']}件）",
    ]
    for item in result["horizons"].values():
        days = item["base_date_range"]
        period = (
            f"基準日 {days[0]}〜{days[1]}、{item['used']}組。重ならない期間は{item['non_overlapping_periods']}回分"
            if days else "使える組なし"
        )
        lines += [
            "",
            f"## {item['sessions']}営業日後（{period}）",
            "",
            *_table([("全体", item["all_states"]), *_state_rows(item["by_state"])]),
            "",
            "状態が静穏（COLD）から上に変わった日だけ（状態は変わった後のもの）:",
            "",
            *_table([("全体", item["cold_exit"]["all_states"]), *_state_rows(item["cold_exit"]["by_state"])]),
            "",
            "使わなかった行:",
            *_reasons(item["excluded"]),
            "変わった日の集計だけで使わなかった組:",
            *_reasons(item["cold_exit"]["excluded"]),
        ]
        if item["base_dates_without_every_sector"]:
            lines.append(f"全業種がそろわない基準日: {item['base_dates_without_every_sector']}日")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="業種の資金の流れの状態と、その後の値動きの関係を記録から集計する（読み取りだけ）")
    parser.add_argument("--history", type=Path, default=HISTORY_PATH)
    parser.add_argument("--sessions", type=Path, default=SESSIONS_PATH)
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        result = evaluate(load_rows(args.history), load_sessions(args.sessions))
    except (OutcomeCheckError, MoneyFlowHistoryError) as exc:
        print(f"集計できません: {exc}", file=sys.stderr)
        return 1
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_text(result), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
