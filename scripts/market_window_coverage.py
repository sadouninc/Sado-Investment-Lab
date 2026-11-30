#!/usr/bin/env python3
"""Read-only trading-day completeness of the 1 / 5 / 20 observation windows (Issue #1087).

騰落率の観測窓（1・5・20営業日）について、窓の始点・終点として必要な営業日と、
各系列でその窓に欠けている営業日を明示する。騰落率は計算しない。

Contract:
- 営業日は呼び出し側が渡す ``expected_sessions`` だけを使う。曜日や祝日規則から
  推測しない（#1066 と同じ）。
- 営業日ごとの観測・欠損・重複・矛盾は、マージ済みの #1066
  ``compute_session_coverage`` の結果をそのまま使い、ここで再集計しない。
- 窓の数え方は #1040 ``compute_relative_returns`` と同じ前提に揃える: 終点は
  ``as_of``、窓は終点を含む直近 ``period + 1`` 本。ここでは「本」を供給された
  営業日で数え、必要な始点・終点・途中の営業日を出す。期間は #1040 の
  ``DEFAULT_PERIODS`` をそのまま使う。
- ``as_of`` が供給された営業日でない場合は、前の営業日へずらさず UNKNOWN。
- 供給された営業日が窓に足りない場合も UNKNOWN（暦が短いだけで、欠損とは言えない）。
- 窓の範囲内にある営業日以外の日付の観測は、#1040 の「本数で数える」窓をずらすので
  窓の問題として示す。未来日付・不正な観測は系列全体の問題として示す（#1040 は
  その系列を計算しない）。
- ``expected_sessions`` は一度だけ list に取り出し、暦の検証と各系列の集計で同じ
  ものを使う（generator を渡されても2回目以降が空にならない）。
- 系列の観測集計が UNKNOWN のとき、または必要な営業日の状態が得られないときは、
  その系列の窓を COMPLETE にせず UNKNOWN にする。
- 系列名は文字列だけを受け付ける。文字列でない名前は ``str()`` で読み替えず
  （``1`` と ``"1"`` が衝突するため）、結果全体を UNKNOWN にする。
- 表示専用。閾値・売買判断・ランキングはない。入力は書き換えない。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from scripts.market_session_coverage import (
    AS_OF_INVALID as COVERAGE_AS_OF_INVALID,
    CONFLICT,
    DUPLICATE,
    EXPECTED_SESSIONS_INVALID as COVERAGE_EXPECTED_SESSIONS_INVALID,
    FUTURE_OBSERVATION,
    INVALID_OBSERVATION,
    MISSING,
    NON_SESSION_OBSERVATION,
    OBSERVED,
    STATUS_UNKNOWN as COVERAGE_UNKNOWN,
    compute_session_coverage,
)
from scripts.swing_relative_returns import DEFAULT_PERIODS

SCHEMA = "market_window_coverage_v1"

STATUS_COMPLETE = "COMPLETE"
STATUS_INCOMPLETE = "INCOMPLETE"
STATUS_UNKNOWN = "UNKNOWN"

REASON_AS_OF_INVALID = "AS_OF_INVALID"
REASON_EXPECTED_SESSIONS_INVALID = "EXPECTED_SESSIONS_INVALID"
REASON_AS_OF_NOT_A_SESSION = "AS_OF_NOT_A_SESSION"
REASON_INSUFFICIENT_CALENDAR = "INSUFFICIENT_CALENDAR"
REASON_SERIES_INVALID = "SERIES_INVALID"
REASON_NO_SERIES = "NO_SERIES"
REASON_SERIES_KEY_INVALID = "SERIES_KEY_INVALID"
REASON_SERIES_COVERAGE_UNKNOWN = "SERIES_COVERAGE_UNKNOWN"
REASON_SESSION_STATE_MISSING = "SESSION_STATE_MISSING"

SERIES_BLOCKING_KINDS = (FUTURE_OBSERVATION, INVALID_OBSERVATION)

DISPLAY_NOTE = "observation windows are display-only; not trade thresholds or signals"


def _series_rows(raw: Any) -> list[Any] | None:
    if not isinstance(raw, Mapping):
        return None
    closes = raw.get("closes")
    return closes if isinstance(closes, list) else None


def _symbol(raw: Any) -> str | None:
    if not isinstance(raw, Mapping):
        return None
    symbol = raw.get("symbol")
    return symbol.strip() if isinstance(symbol, str) and symbol.strip() else None


def _materialize_sessions(raw: Any) -> Any:
    """Take ``expected_sessions`` out once so every later use sees the same values.

    文字列・None・反復できない値は #1066 がそのまま不正と判定するので、手を加えない。
    """
    if raw is None or isinstance(raw, (str, bytes)):
        return raw
    try:
        return list(raw)
    except TypeError:
        return raw


def _unknown_window(period: int, reason: str) -> dict[str, Any]:
    return {
        "period_observations": period,
        "status": STATUS_UNKNOWN,
        "reason": reason,
        "required_start": None,
        "required_end": None,
        "required_sessions": [],
        "series": {},
    }


def compute_window_coverage(*, as_of: Any, expected_sessions: Any, series: Any) -> dict[str, Any]:
    """Show, per observation window, the required sessions and what each series lacks.

    ``series`` is ``{name: {"symbol": str, "closes": [{"date": "YYYY-MM-DD", ...}]}}``,
    the same per-series shape #1040 takes.
    """

    result: dict[str, Any] = {
        "schema": SCHEMA,
        "as_of": None,
        "status": STATUS_UNKNOWN,
        "unknown_reason": None,
        "periods": [],
        "series": {},
        "display_only": True,
        "note": DISPLAY_NOTE,
    }

    if not isinstance(series, Mapping) or not series:
        result["unknown_reason"] = REASON_NO_SERIES
        result["periods"] = [_unknown_window(p, REASON_NO_SERIES) for p in DEFAULT_PERIODS]
        return result

    bad_keys = [name for name in series if not isinstance(name, str)]
    if bad_keys:
        result["unknown_reason"] = REASON_SERIES_KEY_INVALID
        result["invalid_series_keys"] = sorted(repr(name) for name in bad_keys)
        result["periods"] = [_unknown_window(p, REASON_SERIES_KEY_INVALID) for p in DEFAULT_PERIODS]
        return result

    sessions_input = _materialize_sessions(expected_sessions)

    # Calendar-level checks reuse #1066 on an empty observation list.
    calendar = compute_session_coverage(as_of=as_of, expected_sessions=sessions_input, observations=[])
    if calendar["status"] == COVERAGE_UNKNOWN:
        upstream = calendar["unknown_reason"]
        if upstream == COVERAGE_AS_OF_INVALID:
            reason = REASON_AS_OF_INVALID
        elif upstream == COVERAGE_EXPECTED_SESSIONS_INVALID:
            reason = REASON_EXPECTED_SESSIONS_INVALID
        else:
            # 想定外の上流理由は読み替えず、そのまま返す。
            reason = upstream if isinstance(upstream, str) and upstream else STATUS_UNKNOWN
        result["as_of"] = calendar["as_of"]
        result["unknown_reason"] = reason
        result["periods"] = [_unknown_window(p, reason) for p in DEFAULT_PERIODS]
        return result
    as_of_text = calendar["as_of"]
    result["as_of"] = as_of_text
    due_sessions = [item["session"] for item in calendar["sessions"] if item["session"] <= as_of_text]

    series_info: dict[str, dict[str, Any]] = {}
    states: dict[str, dict[str, str]] = {}
    extras: dict[str, list[dict[str, Any]]] = {}
    for key in sorted(series):
        raw = series[key]
        rows = _series_rows(raw)
        if rows is None:
            series_info[key] = {
                "symbol": _symbol(raw),
                "coverage_status": STATUS_UNKNOWN,
                "coverage_unknown_reason": REASON_SERIES_INVALID,
                "blocking_issues": [REASON_SERIES_INVALID],
                "coverage": None,
            }
            continue
        coverage = compute_session_coverage(as_of=as_of, expected_sessions=sessions_input, observations=rows)
        blocking = sorted({item["kind"] for item in coverage["extra_observations"] if item["kind"] in SERIES_BLOCKING_KINDS})
        if coverage["status"] != COVERAGE_UNKNOWN:
            # 上流が UNKNOWN の系列は状態表を作らない（空の表で COMPLETE にしない）。
            states[key] = {item["session"]: item["state"] for item in coverage["sessions"]}
            extras[key] = coverage["extra_observations"]
        series_info[key] = {
            "symbol": _symbol(raw),
            "coverage_status": coverage["status"],
            "coverage_unknown_reason": coverage["unknown_reason"],
            "blocking_issues": blocking,
            # #1066 の結果はそのまま添付する（再解釈しない）。
            "coverage": deepcopy(coverage),
        }
    result["series"] = series_info

    if as_of_text not in due_sessions:
        result["unknown_reason"] = REASON_AS_OF_NOT_A_SESSION
        result["periods"] = [_unknown_window(p, REASON_AS_OF_NOT_A_SESSION) for p in DEFAULT_PERIODS]
        return result

    windows: list[dict[str, Any]] = []
    for period in DEFAULT_PERIODS:
        if len(due_sessions) < period + 1:
            window = _unknown_window(period, REASON_INSUFFICIENT_CALENDAR)
            window["available_sessions"] = len(due_sessions)
            windows.append(window)
            continue
        required = due_sessions[-(period + 1):]
        start, end = required[0], required[-1]
        per_series: dict[str, Any] = {}
        for key, info in series_info.items():
            if key not in states:
                reason = REASON_SERIES_INVALID if info["coverage"] is None else REASON_SERIES_COVERAGE_UNKNOWN
                per_series[key] = {"status": STATUS_UNKNOWN, "reason": reason}
                continue
            session_state = states[key]
            absent = [day for day in required if day not in session_state]
            if absent:
                per_series[key] = {
                    "status": STATUS_UNKNOWN,
                    "reason": REASON_SESSION_STATE_MISSING,
                    "sessions_without_state": absent,
                }
                continue
            by_state: dict[str, list[str]] = {MISSING: [], DUPLICATE: [], CONFLICT: []}
            for day in required:
                state = session_state.get(day)
                if state in by_state:
                    by_state[state].append(day)
            off_session = sorted(
                item["date"]
                for item in extras[key]
                if item["kind"] == NON_SESSION_OBSERVATION and item["date"] is not None and start <= item["date"] <= end
            )
            problems = bool(any(by_state.values()) or off_session or info["blocking_issues"])
            per_series[key] = {
                "status": STATUS_INCOMPLETE if problems else STATUS_COMPLETE,
                "start_observed": session_state.get(start) == OBSERVED,
                "end_observed": session_state.get(end) == OBSERVED,
                "missing_sessions": by_state[MISSING],
                "duplicate_sessions": by_state[DUPLICATE],
                "conflict_sessions": by_state[CONFLICT],
                "non_session_dates_in_window": off_session,
                "blocking_issues": list(info["blocking_issues"]),
            }
        statuses = {item["status"] for item in per_series.values()}
        if statuses == {STATUS_COMPLETE}:
            status = STATUS_COMPLETE
        elif STATUS_INCOMPLETE in statuses:
            status = STATUS_INCOMPLETE
        else:
            status = STATUS_UNKNOWN
        windows.append(
            {
                "period_observations": period,
                "status": status,
                "reason": None,
                "required_start": start,
                "required_end": end,
                "required_sessions": list(required),
                "series": per_series,
            }
        )
    result["periods"] = windows

    window_statuses = {w["status"] for w in windows}
    if window_statuses == {STATUS_COMPLETE}:
        result["status"] = STATUS_COMPLETE
    elif STATUS_INCOMPLETE in window_statuses:
        result["status"] = STATUS_INCOMPLETE
    else:
        result["status"] = STATUS_UNKNOWN
    return result
