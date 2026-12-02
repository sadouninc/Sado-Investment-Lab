from __future__ import annotations

import json
from copy import deepcopy
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, Iterable, Mapping

STATES = {"COLD", "WARMING", "INFLOW", "HOT", "OVERHEATED"}
STATE_RANK = {"COLD": 0, "WARMING": 1, "INFLOW": 2, "HOT": 3, "OVERHEATED": 4}
REQUIRED_SCORE_AXES = {"relative_strength", "activity", "breadth", "heat", "acceleration"}
DEFAULT_TRADING_SESSIONS = "data/reference/jpx-trading-sessions.json"
HISTORY_GAP_UNKNOWN = "UNKNOWN"
# Sentinel for callers (tests, legacy imports) that do not request the B0 gap check at all.
# ``None`` instead means "the check was requested but B0 is unavailable" -> UNVERIFIED.
HISTORY_GAP_NOT_CHECKED: Any = object()


class PolicyStateSequenceError(ValueError):
    pass


def _parse_date(value: Any, field: str) -> date:
    if not isinstance(value, str) or not value.strip():
        raise PolicyStateSequenceError(f"{field} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise PolicyStateSequenceError(f"{field} must be YYYY-MM-DD") from exc


def _is_reliable(row: Mapping[str, Any]) -> bool:
    if str(row.get("data_completeness") or "").upper() != "OK":
        return False
    scores = row.get("scores")
    if not isinstance(scores, Mapping):
        return False
    return all(axis in scores and scores.get(axis) is not None for axis in REQUIRED_SCORE_AXES)


def _normalize(history: Iterable[Mapping[str, Any]], *, theme_id: str | None) -> tuple[list[dict[str, Any]], str | None]:
    rows: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}
    observed_theme_ids: set[str] = set()
    for raw in history:
        if not isinstance(raw, Mapping):
            raise PolicyStateSequenceError("history rows must be objects")
        if raw.get("kind") not in (None, "THEME"):
            continue
        raw_theme_id = raw.get("id")
        if not isinstance(raw_theme_id, str) or not raw_theme_id.strip():
            raise PolicyStateSequenceError("history.id must be a non-empty theme identity")
        row_theme_id = raw_theme_id.strip()
        if theme_id is not None and row_theme_id != theme_id:
            continue
        observed_theme_ids.add(row_theme_id)
        if theme_id is None and len(observed_theme_ids) > 1:
            raise PolicyStateSequenceError("theme_id is required when history contains multiple theme identities")
        as_of = _parse_date(raw.get("as_of"), "history.as_of").isoformat()
        state = str(raw.get("state") or "").upper()
        if state not in STATES:
            raise PolicyStateSequenceError(f"unsupported state: {state}")
        row = {
            "as_of": as_of,
            "state": state,
            "data_completeness": str(raw.get("data_completeness") or "UNKNOWN").upper(),
            "reliable": _is_reliable(raw),
        }
        previous = seen.get(as_of)
        if previous is not None and previous != row:
            raise PolicyStateSequenceError(f"conflicting history rows for {as_of}")
        seen[as_of] = row
    rows = sorted(seen.values(), key=lambda row: row["as_of"])
    resolved_theme_id = theme_id if theme_id is not None else next(iter(observed_theme_ids), None)
    return rows, resolved_theme_id


def _parse_trading_sessions(trading_sessions: Mapping[str, Any]) -> tuple[date, date, set[date]]:
    """Validate the B0 scheduled-session list. Never infers sessions from weekdays."""
    if not isinstance(trading_sessions, Mapping):
        raise PolicyStateSequenceError("trading_sessions must be an object")
    bounds = trading_sessions.get("range")
    if not isinstance(bounds, Mapping):
        raise PolicyStateSequenceError("trading_sessions.range must be an object")
    start = _parse_date(bounds.get("start"), "trading_sessions.range.start")
    end = _parse_date(bounds.get("end"), "trading_sessions.range.end")
    if end < start:
        raise PolicyStateSequenceError("trading_sessions.range.end must not precede start")
    raw_sessions = trading_sessions.get("sessions")
    if not isinstance(raw_sessions, list):
        raise PolicyStateSequenceError("trading_sessions.sessions must be an array")
    sessions: set[date] = set()
    for value in raw_sessions:
        session = _parse_date(value, "trading_sessions.sessions[]")
        if session < start or session > end:
            raise PolicyStateSequenceError("trading_sessions.sessions must stay within range")
        sessions.add(session)
    return start, end, sessions


def load_trading_sessions(path: str | Path = DEFAULT_TRADING_SESSIONS) -> dict[str, Any] | None:
    """Load the B0 session list; return None (gap UNKNOWN) when it cannot be read or validated.

    A list whose ``coverage_confirmed`` is not exactly ``true`` is not used either
    (same rule as the Morning Dataset ``SESSIONS_NOT_CONFIRMED``, #1251).
    """
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        _parse_trading_sessions(payload)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, Mapping) or payload.get("coverage_confirmed") is not True:
        return None
    return payload


def _missing_sessions(first: date, last: date, *, observed: set[date], sessions: set[date]) -> int:
    """Count scheduled sessions in [first, last] that have no observation row."""
    return sum(1 for session in sessions if first <= session <= last and session not in observed)


def _history_gaps(
    rows: list[dict[str, Any]], *, start: date, end: date, sessions: set[date]
) -> list[dict[str, Any]]:
    observed = {_parse_date(row["as_of"], "history.as_of") for row in rows}
    gaps: list[dict[str, Any]] = []
    for previous, current in pairwise(rows):
        left = _parse_date(previous["as_of"], "history.as_of")
        right = _parse_date(current["as_of"], "history.as_of")
        inner_first = left + timedelta(days=1)
        inner_last = right - timedelta(days=1)
        has_inner = inner_first <= inner_last
        gaps.append(
            {
                "from": previous["as_of"],
                "to": current["as_of"],
                "missing_sessions_in_range": (
                    _missing_sessions(inner_first, inner_last, observed=observed, sessions=sessions) if has_inner else 0
                ),
                "range_complete": (not has_inner) or (inner_first >= start and inner_last <= end),
            }
        )
    return gaps


def _post_policy_history_gap(
    rows: list[dict[str, Any]], *, policy: date, start: date, end: date, sessions: set[date]
) -> bool | str:
    """True when an in-range scheduled session between policy_t0 and the last observation is missing.

    Parts of the window outside the B0 range are unverified, never assumed complete or missing.
    """
    observed = {_parse_date(row["as_of"], "history.as_of") for row in rows}
    post = sorted(day for day in observed if day >= policy)
    if not post:
        return HISTORY_GAP_UNKNOWN
    window_first, window_last = policy, post[-1]
    in_range_first, in_range_last = max(window_first, start), min(window_last, end)
    if in_range_first <= in_range_last and _missing_sessions(
        in_range_first, in_range_last, observed=observed, sessions=sessions
    ):
        return True
    if window_first >= start and window_last <= end:
        return False
    return HISTORY_GAP_UNKNOWN


def history_gap_limitation(post_policy_history_gap: Any) -> str | None:
    """Map ``post_policy_history_gap`` to a Policy Lead-Time limitation code."""
    if post_policy_history_gap is True:
        return "HISTORY_GAP"
    if post_policy_history_gap is False:
        return None
    return "HISTORY_GAP_UNVERIFIED"


def _latest(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    return deepcopy(rows[-1]) if rows else None


def _first_state(rows: list[dict[str, Any]], state: str) -> str | None:
    for row in rows:
        if row["state"] == state:
            return str(row["as_of"])
    return None


def _strongest(rows: list[dict[str, Any]]) -> str | None:
    if not rows:
        return None
    return max((row["state"] for row in rows), key=lambda state: STATE_RANK[state])


def summarize_policy_state_sequence(
    history: Iterable[Mapping[str, Any]],
    *,
    policy_t0: str,
    theme_id: str | None = None,
    trading_sessions: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize observed Money Flow states around a policy checkpoint.

    This is a read-only projection. It never rewrites Detector history and never
    promotes PARTIAL observations into reliable ones. When ``theme_id`` is
    omitted, the input must still resolve to exactly one canonical Theme identity.

    ``trading_sessions`` is the B0 scheduled-session list (``range`` + ``sessions``).
    When omitted, observation gaps are reported as ``UNKNOWN``; existing keys are
    computed exactly as before either way.
    """
    policy = _parse_date(policy_t0, "policy_t0")
    rows, resolved_theme_id = _normalize(history, theme_id=theme_id)
    before = [row for row in rows if _parse_date(row["as_of"], "history.as_of") < policy]
    at_or_before = [row for row in rows if _parse_date(row["as_of"], "history.as_of") <= policy]
    after = [row for row in rows if _parse_date(row["as_of"], "history.as_of") > policy]

    reliable_before = [row for row in before if row["reliable"]]
    reliable_after = [row for row in after if row["reliable"]]
    signal_before = [row for row in reliable_before if STATE_RANK[row["state"]] >= STATE_RANK["WARMING"]]
    signal_after = [row for row in reliable_after if STATE_RANK[row["state"]] >= STATE_RANK["WARMING"]]

    first_signal_before = signal_before[0] if signal_before else None
    cooled_after_pre_signal = False
    if first_signal_before is not None:
        first_date = _parse_date(first_signal_before["as_of"], "history.as_of")
        cooled_after_pre_signal = any(
            row["state"] == "COLD" and _parse_date(row["as_of"], "history.as_of") > first_date
            for row in at_or_before
        )

    post_policy_persistence = bool(signal_before and signal_after)
    post_policy_reacceleration = bool(signal_before and cooled_after_pre_signal and signal_after)

    if trading_sessions is None:
        history_gaps: list[dict[str, Any]] | str = HISTORY_GAP_UNKNOWN
        post_policy_history_gap: bool | str = HISTORY_GAP_UNKNOWN
    else:
        start, end, sessions = _parse_trading_sessions(trading_sessions)
        history_gaps = _history_gaps(rows, start=start, end=end, sessions=sessions)
        post_policy_history_gap = _post_policy_history_gap(
            rows, policy=policy, start=start, end=end, sessions=sessions
        )

    return {
        "policy_t0": policy.isoformat(),
        "theme_id": resolved_theme_id,
        "pre_policy_state": _latest(before),
        "state_at_or_before_policy": _latest(at_or_before),
        "first_post_policy_warming": _first_state(after, "WARMING"),
        "first_post_policy_inflow": _first_state(after, "INFLOW"),
        "reliable_first_post_policy_warming": _first_state(reliable_after, "WARMING"),
        "reliable_first_post_policy_inflow": _first_state(reliable_after, "INFLOW"),
        "strongest_pre_policy_state": _strongest(before),
        "strongest_post_policy_state": _strongest(after),
        "reliable_strongest_pre_policy_state": _strongest(reliable_before),
        "reliable_strongest_post_policy_state": _strongest(reliable_after),
        "post_policy_persistence": post_policy_persistence,
        "post_policy_reacceleration": post_policy_reacceleration,
        "sequence": deepcopy(rows),
        "last_observed_as_of": rows[-1]["as_of"] if rows else None,
        "history_gaps": history_gaps,
        "post_policy_history_gap": post_policy_history_gap,
        "policy_evidence_in_market_score": False,
    }
