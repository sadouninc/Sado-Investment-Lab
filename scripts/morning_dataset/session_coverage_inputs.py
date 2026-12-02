#!/usr/bin/env python3
"""Inputs for per-session coverage in the Morning Dataset (#1143 slice B1).

担当: 🪐ソラ（SORA_SCHEDULED）

Builds ``coverage_by_source`` for the Morning Dataset by feeding the merged
#1066 ``compute_session_coverage`` with:

- expected sessions from the JPX scheduled trading-session list
  (``data/reference/jpx-trading-sessions.json``, #1143 slice B0), and
- one observation per trading day aggregated from the canonical Sector Money
  Flow history (``sector-history.jsonl``).

Contract:
- Sessions are never inferred from weekdays or holidays. A missing, broken or
  unconfirmed session list, or a dataset date outside its range, makes the
  coverage ``UNKNOWN`` through the existing #1066 paths, with an extra
  ``input_problem`` code saying why.
- Rows of one day are aggregated into a single observation per "layer": the
  first occurrence of every id forms layer 0, a second occurrence layer 1, and
  so on. A day without repeated ids is therefore exactly one observation. A
  repeated id yields a second observation for that day, which #1066 reports as
  ``DUPLICATE`` (identical layers) or ``CONFLICT`` (different layers). Repeats
  are never dropped.
- A row without a valid date or id is passed on as an invalid observation
  (#1066 ``INVALID_OBSERVATION``); it is never silently skipped.
- History dated before the window is not passed on (it is outside this check,
  not an anomaly). Dates after the window up to ``as_of`` stay, so #1066 still
  flags them.
- An unreadable history is ``UNKNOWN`` (``OBSERVATIONS_INVALID``), never
  "every session missing".
- No freshness threshold, no trade judgement. Read-only file IO only.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from scripts.market_session_coverage import compute_session_coverage

TRADING_SESSIONS_PATH = Path("data/reference/jpx-trading-sessions.json")
SECTOR_HISTORY_PATH = Path("data/generated/public/money-flow/sector-history.jsonl")
THEME_HISTORY_PATH = Path("data/generated/public/money-flow/history.jsonl")
TRADING_SESSIONS_SCHEMA = "jpx_trading_sessions_v1"

# Identity used by #1117: must equal ``source_status[].name`` of the sector row
# in the Morning Dataset (``SectorRotationProvider.name``). The history path is
# that row's ``source_reference``, not its name.
SECTOR_SOURCE_NAME = "sector_rotation"

# Window: the 20 scheduled sessions strictly before the dataset date. 20
# sessions is roughly one trading month, the period over which sector flow is
# compared on Home. The dataset date itself is excluded because the Morning
# Dataset is generated before that day's close and reports the previous
# session's confirmed sector values; including it would mark today MISSING on
# every normal morning.
COVERAGE_WINDOW_SESSIONS = 20

# ``input_problem`` codes (why coverage is UNKNOWN or the window was not built).
SESSIONS_FILE_MISSING = "SESSIONS_FILE_MISSING"
SESSIONS_FILE_INVALID = "SESSIONS_FILE_INVALID"
SESSIONS_NOT_CONFIRMED = "SESSIONS_NOT_CONFIRMED"
AS_OF_OUT_OF_SESSIONS_RANGE = "AS_OF_OUT_OF_SESSIONS_RANGE"
SESSIONS_WINDOW_SHORT = "SESSIONS_WINDOW_SHORT"
HISTORY_FILE_MISSING = "HISTORY_FILE_MISSING"
HISTORY_FILE_UNREADABLE = "HISTORY_FILE_UNREADABLE"

# #1143 slice A-1: key of the single whole-history entry in ``theme_coverage_by_id``
# when the theme history cannot be read, so no theme id can be identified. The
# mapping is then never empty (an empty mapping would read as "nothing missing").
THEME_COVERAGE_ALL_THEMES = "*"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _strict_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def load_trading_sessions(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Read the B0 list: ``(payload, problem)``. Shape is checked, not repaired."""
    if not path.is_file():
        return None, SESSIONS_FILE_MISSING
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None, SESSIONS_FILE_INVALID
    if not isinstance(payload, dict) or payload.get("schema") != TRADING_SESSIONS_SCHEMA:
        return None, SESSIONS_FILE_INVALID
    raw_range = payload.get("range")
    sessions = payload.get("sessions")
    if not isinstance(raw_range, dict) or not isinstance(sessions, list):
        return None, SESSIONS_FILE_INVALID
    start = _strict_date(raw_range.get("start"))
    end = _strict_date(raw_range.get("end"))
    days = [_strict_date(value) for value in sessions]
    if start is None or end is None or start > end or not days or any(day is None for day in days):
        return None, SESSIONS_FILE_INVALID
    if days != sorted(set(days)) or days[0] < start or days[-1] > end:  # type: ignore[type-var]
        return None, SESSIONS_FILE_INVALID
    if payload.get("coverage_confirmed") is not True:
        return payload, SESSIONS_NOT_CONFIRMED
    return payload, None


def expected_window(payload: dict[str, Any], *, as_of: date) -> tuple[list[str] | None, str | None]:
    """The ``COVERAGE_WINDOW_SESSIONS`` sessions strictly before ``as_of``."""
    raw_range = payload["range"]
    start = date.fromisoformat(raw_range["start"])
    end = date.fromisoformat(raw_range["end"])
    if as_of < start or as_of > end:
        return None, AS_OF_OUT_OF_SESSIONS_RANGE
    before = [value for value in payload["sessions"] if date.fromisoformat(value) < as_of]
    if len(before) < COVERAGE_WINDOW_SESSIONS:
        # The list does not reach back far enough: never shorten the window silently.
        return None, SESSIONS_WINDOW_SHORT
    return before[-COVERAGE_WINDOW_SESSIONS:], None


def _row_digest(row: dict[str, Any]) -> str:
    encoded = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8", "surrogatepass")).hexdigest()


def sector_day_observations(lines: list[str]) -> list[dict[str, Any]]:
    """Aggregate SECTOR history lines into per-day observations (see module doc)."""
    observations: list[dict[str, Any]] = []
    # day -> list of layers; each layer maps id -> row digest.
    layers_by_day: dict[str, list[dict[str, str]]] = {}
    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            observations.append({"date": None, "line": line_no, "problem": "UNPARSEABLE_ROW"})
            continue
        if not isinstance(row, dict):
            observations.append({"date": None, "line": line_no, "problem": "ROW_NOT_OBJECT"})
            continue
        if row.get("kind") != "SECTOR":
            continue  # same filter as SectorRotationProvider
        day = _strict_date(row.get("as_of"))
        row_id = row.get("id")
        if day is None:
            observations.append({"date": None, "line": line_no, "problem": "ROW_DATE_INVALID"})
            continue
        if not isinstance(row_id, str) or not row_id.strip():
            observations.append({"date": None, "line": line_no, "problem": "ROW_ID_INVALID"})
            continue
        try:
            digest = _row_digest(row)
        except (TypeError, ValueError, RecursionError):
            observations.append({"date": None, "line": line_no, "problem": "ROW_NOT_ENCODABLE"})
            continue
        layers = layers_by_day.setdefault(day.isoformat(), [])
        key = row_id.strip()
        for layer in layers:
            if key not in layer:
                layer[key] = digest
                break
        else:
            layers.append({key: digest})
    for day in sorted(layers_by_day):
        for layer in layers_by_day[day]:
            observations.append(
                {
                    "date": day,
                    "row_count": len(layer),
                    "rows": dict(sorted(layer.items())),
                }
            )
    return observations


def _with_problem(result: dict[str, Any], problem: str | None) -> dict[str, Any]:
    result["input_problem"] = problem
    return result


def build_sector_coverage(
    *,
    as_of: date,
    sessions_path: Path = TRADING_SESSIONS_PATH,
    history_path: Path = SECTOR_HISTORY_PATH,
) -> dict[str, Any]:
    """#1066 coverage for the sector source, UNKNOWN with ``input_problem`` on bad inputs."""
    as_of_text = as_of.isoformat()
    payload, problem = load_trading_sessions(sessions_path)
    expected: list[str] | None = None
    if problem is None and payload is not None:
        expected, problem = expected_window(payload, as_of=as_of)
    if problem is not None or expected is None:
        # Existing #1066 path: no authoritative sessions -> EXPECTED_SESSIONS_INVALID.
        return _with_problem(
            compute_session_coverage(as_of=as_of_text, expected_sessions=None, observations=[]),
            problem,
        )

    if not history_path.is_file():
        history_problem: str | None = HISTORY_FILE_MISSING
    else:
        try:
            lines = history_path.read_text(encoding="utf-8").splitlines()
            history_problem = None
        except (OSError, UnicodeError):
            history_problem = HISTORY_FILE_UNREADABLE
    if history_problem is not None:
        # A mapping is not a list of observations: #1066 answers OBSERVATIONS_INVALID
        # instead of reporting every session MISSING from an unread file.
        return _with_problem(
            compute_session_coverage(as_of=as_of_text, expected_sessions=expected, observations={}),
            history_problem,
        )

    # History older than the window is not part of this check (otherwise every
    # older day would be an OUT_OF_RANGE anomaly). Rows without a usable date
    # cannot be placed and are always passed on.
    window_start = expected[0]
    observations = [
        item
        for item in sector_day_observations(lines)
        if item["date"] is None or item["date"] >= window_start
    ]
    return _with_problem(
        compute_session_coverage(
            as_of=as_of_text,
            expected_sessions=expected,
            observations=observations,
        ),
        None,
    )


def build_coverage_by_source(
    *,
    as_of: date,
    sessions_path: Path = TRADING_SESSIONS_PATH,
    history_path: Path = SECTOR_HISTORY_PATH,
) -> dict[str, Any]:
    """``{source name: coverage}`` for sources with a per-day observation history.

    Only the sector source has such a history today. Other sources get no entry,
    which the existing read model shows as "未確認" (never filled by guess).
    """
    return {
        SECTOR_SOURCE_NAME: build_sector_coverage(
            as_of=as_of, sessions_path=sessions_path, history_path=history_path
        )
    }


# --- #1143 slice A-1: per-theme coverage from the Money Flow theme history ---------


def _read_history(path: Path) -> tuple[list[str] | None, str | None]:
    if not path.is_file():
        return None, HISTORY_FILE_MISSING
    try:
        return path.read_text(encoding="utf-8").splitlines(), None
    except (OSError, UnicodeError):
        return None, HISTORY_FILE_UNREADABLE


def theme_day_observations(lines: list[str]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Per theme id, one observation per row: ``({theme id: observations}, unattributed)``.

    Unlike the sector aggregation, rows are never merged across ids: a theme that
    stopped updating must show its own missing days even when other themes were
    observed (B2-A finding). The same id twice on one day is two observations,
    which #1066 reports as ``DUPLICATE`` (identical rows) or ``CONFLICT``.

    A row whose id is valid but date is not is an invalid observation of that
    theme. A row that cannot be attributed to any theme (unparseable, not an
    object, no id) goes to ``unattributed``; the caller passes it to every theme,
    because any of them may be the one affected. Rows of another ``kind`` are
    skipped (``kind`` absent counts as THEME, as in ``policy_state_sequence``).
    """
    by_theme: dict[str, list[dict[str, Any]]] = {}
    unattributed: list[dict[str, Any]] = []
    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            unattributed.append({"date": None, "line": line_no, "problem": "UNPARSEABLE_ROW"})
            continue
        if not isinstance(row, dict):
            unattributed.append({"date": None, "line": line_no, "problem": "ROW_NOT_OBJECT"})
            continue
        if row.get("kind") not in (None, "THEME"):
            continue
        row_id = row.get("id")
        if not isinstance(row_id, str) or not row_id.strip():
            unattributed.append({"date": None, "line": line_no, "problem": "ROW_ID_INVALID"})
            continue
        observations = by_theme.setdefault(row_id.strip(), [])
        day = _strict_date(row.get("as_of"))
        if day is None:
            observations.append({"date": None, "line": line_no, "problem": "ROW_DATE_INVALID"})
            continue
        try:
            digest = _row_digest(row)
        except (TypeError, ValueError, RecursionError):
            observations.append({"date": None, "line": line_no, "problem": "ROW_NOT_ENCODABLE"})
            continue
        observations.append({"date": day.isoformat(), "row": digest})
    return {theme_id: by_theme[theme_id] for theme_id in sorted(by_theme)}, unattributed


def build_theme_coverage_by_id(
    *,
    as_of: date,
    sessions_path: Path = TRADING_SESSIONS_PATH,
    history_path: Path = THEME_HISTORY_PATH,
) -> dict[str, Any]:
    """``{theme id: #1066 coverage}`` over the same 20-session window as the sectors.

    - Theme ids are those present in the history. A history that cannot be read
      gives one ``THEME_COVERAGE_ALL_THEMES`` entry, ``UNKNOWN`` with the reason.
    - A session list that is missing, broken, unconfirmed or does not cover
      ``as_of`` makes every theme ``UNKNOWN`` with the reason (never "complete").
    """
    as_of_text = as_of.isoformat()
    lines, history_problem = _read_history(history_path)
    payload, problem = load_trading_sessions(sessions_path)
    expected: list[str] | None = None
    if problem is None and payload is not None:
        expected, problem = expected_window(payload, as_of=as_of)

    if lines is None:
        if problem is not None or expected is None:
            unknown = compute_session_coverage(as_of=as_of_text, expected_sessions=None, observations=[])
            return {THEME_COVERAGE_ALL_THEMES: _with_problem(unknown, problem)}
        unread = compute_session_coverage(as_of=as_of_text, expected_sessions=expected, observations={})
        return {THEME_COVERAGE_ALL_THEMES: _with_problem(unread, history_problem)}

    by_theme, unattributed = theme_day_observations(lines)
    if not by_theme:
        # Nothing to attribute: keep the whole-history entry instead of an empty mapping.
        by_theme = {THEME_COVERAGE_ALL_THEMES: []}

    result: dict[str, Any] = {}
    for theme_id, observations in by_theme.items():
        if problem is not None or expected is None:
            result[theme_id] = _with_problem(
                compute_session_coverage(as_of=as_of_text, expected_sessions=None, observations=[]),
                problem,
            )
            continue
        window_start = expected[0]
        in_scope = [
            item for item in observations if item["date"] is None or item["date"] >= window_start
        ]
        result[theme_id] = _with_problem(
            compute_session_coverage(
                as_of=as_of_text,
                expected_sessions=expected,
                observations=in_scope + unattributed,
            ),
            None,
        )
    return result
