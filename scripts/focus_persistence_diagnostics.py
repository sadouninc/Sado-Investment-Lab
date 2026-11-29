"""Read-only history diagnostics for verified focus picks (#1044).

担当: ♦️ソラ

Explains, from several daily Morning datasets, *why* a verified focus may look
fixed: how long the same security has been verified, when its evidence date
(``last_researched_at``) last changed, and which days had no usable data. It
never judges quality, never changes the Candidate Selector and never forces a
replacement (``assessment: NOT_ASSESSED``).

Each day is verified with the existing #949 contract
(``scripts.ai_morning_analyst.candidate_focus_verification``); nothing here
re-implements that verification.

Separation that this module keeps explicit:

* ``observed_days`` counts snapshots in which the security was verified;
  ``consecutive_sessions`` counts trading sessions in an unbroken run up to the
  latest session and is reported only when the caller supplies the session
  calendar (business days are never inferred from weekdays);
* a day with no usable snapshot (missing, malformed, source not OK, or
  conflicting copies) is a data gap, distinct from a day on which the
  security was simply not verified. A gap inside a run makes the run length a
  lower bound, never a guess.
"""
from __future__ import annotations

from datetime import date
import json
import re
from typing import Any, Iterable

from scripts.ai_morning_analyst import _verified_row_code, candidate_focus_verification

SCHEMA = "focus_persistence_diagnostics_v1"
DAY_OK, DAY_MISSING, DAY_SOURCE_NOT_OK, DAY_MALFORMED, DAY_CONFLICT = (
    "OK", "MISSING", "SOURCE_NOT_OK", "MALFORMED", "CONFLICT")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DISCLAIMER = ("Persistence facts only: a long-running focus is not evidence of poor quality, "
              "and this diagnostic never re-ranks, replaces or recommends securities.")


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return value if type(value) is date else None
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _canonical(value: Any) -> str | None:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return None


def _evidence_dates(dataset: dict[str, Any], codes: Iterable[str], as_of: date) -> dict[str, date | None]:
    """``last_researched_at`` of the rows that the #949 row contract itself verifies.

    Uses the same ``_verified_row_code`` predicate as ``candidate_focus_verification``
    so the evidence date always comes from a row that made the code verified.
    """
    wanted = set(codes)
    found: dict[str, set[date]] = {}
    rows = dataset.get("candidates") if isinstance(dataset.get("candidates"), list) else []
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = _verified_row_code(row, as_of)
        day = _date(row.get("last_researched_at"))
        if code in wanted and day is not None:
            found.setdefault(code, set()).add(day)
    # several verified rows for one code with different evidence dates: ambiguous
    return {code: (next(iter(found[code])) if len(found.get(code, ())) == 1 else None) for code in wanted}


def build_focus_persistence(datasets: Any, *, sessions: Any = None) -> dict[str, Any]:
    """Deterministic diagnostics. Never raises on bad dataset content.

    ``datasets``: list of daily Morning datasets (``as_of``, ``source_status``,
    ``candidates``). ``sessions``: optional list of trading-session dates
    (``YYYY-MM-DD``); without it, consecutive-session counts are UNKNOWN.
    """
    anomalies: list[dict[str, Any]] = []
    if not isinstance(datasets, list):
        anomalies.append({"code": "DATASETS_NOT_A_LIST"})
        datasets = []

    calendar: list[date] | None = None
    if sessions is not None:
        parsed = [_date(s) for s in sessions] if isinstance(sessions, list) else [None]
        if not parsed or any(p is None for p in parsed) or len(set(parsed)) != len(parsed):
            anomalies.append({"code": "SESSION_CALENDAR_INVALID"})
        else:
            calendar = sorted(parsed)

    # --- one usable verification per day --------------------------------------
    copies: dict[date, set[str]] = {}
    raw_by_day: dict[date, dict[str, Any]] = {}
    unplaced = 0
    for index, ds in enumerate(datasets):
        day = _date(ds.get("as_of")) if isinstance(ds, dict) else None
        key = _canonical(ds)
        if day is None or key is None:
            unplaced += 1
            anomalies.append({"code": "UNPLACED_DATASET", "index": index})
            continue
        copies.setdefault(day, set()).add(key)
        raw_by_day.setdefault(day, ds)

    days: dict[date, dict[str, Any]] = {}
    for day in sorted(copies):
        if len(copies[day]) > 1:
            days[day] = {"status": DAY_CONFLICT, "verified": None, "evidence": {}}
            anomalies.append({"code": "CONFLICTING_DATASETS", "as_of": day.isoformat()})
            continue
        raw = raw_by_day[day]
        candidates = raw.get("candidates")
        if not isinstance(candidates, list) or not all(isinstance(r, dict) for r in candidates):
            # a missing or broken candidate list is a data gap, never "nothing selected"
            days[day] = {"status": DAY_MALFORMED, "verified": None, "evidence": {}}
            anomalies.append({"code": "MALFORMED_CANDIDATES", "as_of": day.isoformat()})
            continue
        result = candidate_focus_verification(raw)
        if result.get("as_of") != day.isoformat():
            days[day] = {"status": DAY_MALFORMED, "verified": None, "evidence": {}}
        elif result.get("candidate_source_status") != "OK":
            days[day] = {"status": DAY_SOURCE_NOT_OK, "verified": None, "evidence": {}}
        else:
            codes = list(result.get("verified_security_codes") or [])
            evidence = _evidence_dates(raw_by_day[day], codes, day)
            days[day] = {"status": DAY_OK, "verified": set(codes), "evidence": evidence}
            for code in sorted(c for c, v in evidence.items() if v is None):
                anomalies.append({"code": "EVIDENCE_DATE_UNAVAILABLE", "as_of": day.isoformat(),
                                  "security_code": code})

    timeline = calendar if calendar is not None else sorted(days)
    if calendar is not None:
        for day in sorted(set(days) - set(calendar)):
            anomalies.append({"code": "DATASET_OUTSIDE_CALENDAR", "as_of": day.isoformat()})
        for day in calendar:
            days.setdefault(day, {"status": DAY_MISSING, "verified": None, "evidence": {}})
    usable = [d for d in timeline if days[d]["status"] == DAY_OK]
    latest = timeline[-1] if timeline else None
    latest_ok = latest is not None and days[latest]["status"] == DAY_OK

    focuses = []
    current_codes = sorted(days[latest]["verified"]) if latest_ok else []
    for code in current_codes:
        observed = [d for d in usable if code in days[d]["verified"]]
        # consecutive run ending at the latest session (calendar required)
        run = None
        run_is_lower_bound = False
        if calendar is not None:
            run = 0
            for day in reversed(calendar):
                info = days[day]
                if info["status"] != DAY_OK:
                    run_is_lower_bound = True  # data gap: run may continue past it
                    break
                if code not in info["verified"]:
                    break
                run += 1
        evidence_now = days[latest]["evidence"].get(code)
        changed_on = None
        unchanged_since = latest.isoformat() if evidence_now is not None else None
        evidence_regressed = False
        previous = evidence_now
        for day in reversed(observed[:-1]):
            ev = days[day]["evidence"].get(code)
            if ev is None or previous is None:
                unchanged_since = None
                break
            if ev != previous:
                if ev > previous:
                    evidence_regressed = True
                changed_on = next(d for d in observed if d > day).isoformat()
                break
            unchanged_since = day.isoformat()
        focuses.append({
            "security_code": code,
            "observed_days": len(observed),
            "first_observed": observed[0].isoformat() if observed else None,
            "consecutive_sessions": run,
            "consecutive_sessions_status": ("UNKNOWN_NO_CALENDAR" if calendar is None
                                            else "LOWER_BOUND_DATA_GAP" if run_is_lower_bound else "EXACT"),
            "evidence_last_researched_at": evidence_now.isoformat() if evidence_now else None,
            "evidence_unchanged_since_observation": unchanged_since,
            "evidence_last_changed_observed_on": changed_on,
            "evidence_date_regressed": evidence_regressed,
        })

    day_rows = [{"as_of": d.isoformat(), "status": days[d]["status"],
                 "verified_security_codes": sorted(days[d]["verified"]) if days[d]["verified"] is not None else None}
                for d in sorted(days)]
    gaps = [r["as_of"] for r in day_rows if r["status"] != DAY_OK]
    return {
        "schema": SCHEMA,
        "latest_session": latest.isoformat() if latest else None,
        "latest_session_usable": latest_ok,
        "calendar_supplied": calendar is not None,
        "days": day_rows,
        "data_gap_days": gaps,
        "usable_days": len(usable),
        "focuses": focuses,
        "assessment": "NOT_ASSESSED",
        "anomalies": sorted(anomalies, key=lambda a: (a["code"], str(a.get("as_of", a.get("index", ""))))),
        "unplaced_datasets": unplaced,
        "disclaimer": DISCLAIMER,
        "side_effects": "none (offline; no selector change, fetch, persistence or recommendation)",
    }
