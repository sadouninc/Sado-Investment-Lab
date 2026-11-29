"""Offline weekly rollup of Development Diary daily snapshots (#1023, #890).

担当: ♦️ソラ

Pure contract: it consumes already-normalized daily snapshots (schema
``development-diary-daily-v1``, validated with the existing
``scripts.development_diary_collector.validate_snapshot``) plus an optional,
caller-supplied ``weekly_merge_metrics_v1`` result from
``scripts/weekly_merge_metrics.py`` (#1011). It never fetches, persists,
schedules or publishes anything, and it never recomputes merge counts: merge
numbers come only from the supplied #1011 result.

Week: ISO week in JST (Asia/Tokyo, UTC+9, no DST), Monday 00:00 JST to the
next Monday 00:00 JST, identified as ``YYYY-Www``. This matches #1011's
Monday-labelled weeks.

Fail closed:

* each of the seven JST days is ``OK`` only with exactly one valid snapshot
  (identical re-deliveries count once); a missing day is ``MISSING``, two
  differing snapshots for one day are ``CONFLICT``, a snapshot that fails the
  schema or whose observation window is not that JST day is ``MALFORMED``;
* a snapshot whose day cannot even be read is counted as unplaced and makes
  coverage incomplete (it might belong to this week);
* flow totals are reported only when all seven days are ``OK``; otherwise the
  total is ``None`` and the observed sum is labelled as a lower bound;
* nullable metrics are never aggregated: each day's value is kept as given,
  so ``0`` (observed zero) and ``None`` (unknown) stay distinct;
* the week is ``VERIFIED`` only with full seven-day coverage, no anomalies and
  a supplied #1011 week row that is itself ``VERIFIED``.

Evidence links (capability-change and correction ``evidence_refs``, merged PR
numbers from #1011) are carried through unchanged with their source day.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

SCHEMA = "weekly_development_rollup_v1"
STATUS_VERIFIED = "VERIFIED"
STATUS_UNKNOWN = "UNKNOWN"
DAY_OK, DAY_MISSING, DAY_CONFLICT, DAY_MALFORMED = "OK", "MISSING", "CONFLICT", "MALFORMED"
JST = timezone(timedelta(hours=9), "JST")
_ISO_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Flow counters that are meaningful to sum over a week.
FACTORY_COUNTS = (
    "ready_count", "implementation_start_count", "pr_opened", "pr_merged", "pr_closed_unmerged",
    "durable_output_count", "productive_step_count",
)
FLOW_EVENT_COUNTS = (
    "path_owner_conflict_count", "ci_stall_count", "blocked_escape_count", "human_intervention_count",
)
ECONOMICS_COUNTS = ("paid_fallback_count",)
EXECUTOR_COUNTS = (
    "dispatch_count", "ack_count", "execution_evidence_count", "pr_count", "merge_count", "success_count",
    "failure_count", "terminal_noop_count", "rework_count", "duplicate_conflict_waste_count",
)
# Per-day values kept as-is (gauges or nullable values; never summed or averaged).
DAILY_VALUES = {
    "factory_output": ("lead_time_minutes",),
    "flow_health": ("active_implementation_wip", "waiting_work_count", "ready_nonconflicting_count",
                    "queue_replenish_latency_minutes", "starvation_state", "durable_output_interval_minutes"),
    "economics": ("free_executor_ratio", "copilot_usage_count", "copilot_credits",
                  "ai_cost_per_accepted_unit", "ai_cost_per_merge"),
}

EVIDENCE_LIMITS = (
    "aggregates only the supplied snapshots and #1011 result; nothing was fetched or persisted",
    "snapshot completeness and #1011 source coverage are the callers' claims, not independently verified",
    "merge counts are taken from the supplied #1011 result and are never recomputed here",
    "nullable and gauge metrics are listed per day, not aggregated",
)


def parse_iso_week(value: Any) -> date | None:
    """Monday of ``YYYY-Www`` (ISO week), or None if malformed or out of range."""
    if not isinstance(value, str):
        return None
    match = _ISO_WEEK_RE.fullmatch(value)
    if match is None:
        return None
    try:
        monday = date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1)
        monday + timedelta(days=7)  # the whole half-open week window must be representable
    except (ValueError, OverflowError):
        return None
    return monday


def _validate(snapshot: Any) -> str | None:
    """Return a problem description, or None if the snapshot is schema-valid."""
    from scripts.development_diary_collector import validate_snapshot  # reuse #725/#730 contract

    if not isinstance(snapshot, dict):
        return "snapshot is not an object"
    try:
        _canonical(snapshot)
    except (TypeError, ValueError, RecursionError):
        return "snapshot is not plain finite JSON (non-finite, unserializable or too deeply nested)"
    try:
        validate_snapshot(snapshot)
    except Exception as exc:  # jsonschema.ValidationError and friends
        return f"schema validation failed: {getattr(exc, 'message', exc)}"
    return None


def _day_of(snapshot: Any) -> date | None:
    raw = snapshot.get("diary_date_jst") if isinstance(snapshot, dict) else None
    if not isinstance(raw, str) or not _DATE_RE.fullmatch(raw):
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _window_matches(snapshot: dict[str, Any], day: date) -> bool:
    start = datetime(day.year, day.month, day.day, tzinfo=JST)
    try:
        got_start = datetime.fromisoformat(snapshot["source_window_start_jst"].replace("Z", "+00:00"))
        got_end = datetime.fromisoformat(snapshot["source_window_end_jst"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, ValueError):
        return False
    if got_start.tzinfo is None or got_end.tzinfo is None:
        return False
    return got_start == start and got_end == start + timedelta(days=1)


def _canonical(snapshot: Any) -> str:
    return json.dumps(snapshot, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _merge_row(merge_metrics: Any, monday: date) -> tuple[dict[str, Any] | None, str | None]:
    if merge_metrics is None:
        return None, "weekly merge metrics (#1011) not supplied"
    if not isinstance(merge_metrics, Mapping) or merge_metrics.get("schema") != "weekly_merge_metrics_v1":
        return None, "weekly merge metrics is not a weekly_merge_metrics_v1 result"
    weeks = merge_metrics.get("weeks")
    if not isinstance(weeks, list):
        return None, "weekly merge metrics has no weeks list"
    rows = [w for w in weeks if isinstance(w, Mapping) and w.get("week_start_jst") == monday.isoformat()]
    if len(rows) != 1:
        return None, ("weekly merge metrics has no row for this week" if not rows
                      else "weekly merge metrics has more than one row for this week")
    row = rows[0]
    count, prs, status, reasons = row.get("count"), row.get("prs"), row.get("status"), row.get("unknown_reasons")
    if (not isinstance(count, int) or isinstance(count, bool) or count < 0
            or not isinstance(prs, list)
            or not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in prs)
            or status not in (STATUS_VERIFIED, STATUS_UNKNOWN)
            or not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons)):
        return None, "weekly merge metrics row for this week is malformed"
    # Consistency with what summarize_weeks guarantees (checked, never recomputed):
    # count == number of unique PRs, PRs sorted and unique, VERIFIED iff no reasons.
    if prs != sorted(set(prs)) or count != len(prs) or (status == STATUS_VERIFIED) != (not reasons):
        return None, "weekly merge metrics row for this week is internally inconsistent"
    return {"count": count, "prs": list(prs), "status": status, "unknown_reasons": list(reasons)}, None


def build_weekly_rollup(snapshots: Any, *, iso_week: str, merge_metrics: Any = None) -> dict[str, Any]:
    """Deterministic weekly rollup. Raises only on an invalid ``iso_week`` argument."""
    monday = parse_iso_week(iso_week)
    if monday is None:
        raise ValueError(f"iso_week must be a valid ISO week like 2026-W48, got {iso_week!r}")
    days = [monday + timedelta(days=i) for i in range(7)]
    anomalies: list[dict[str, Any]] = []

    if not isinstance(snapshots, list):
        anomalies.append({"code": "SNAPSHOTS_NOT_A_LIST"})
        snapshots = []
    by_day: dict[date, list[tuple[int, Any]]] = {}
    outside = 0
    for index, snap in enumerate(snapshots):
        day = _day_of(snap)
        if day is None:
            anomalies.append({"code": "UNPLACED_SNAPSHOT", "index": index})
            continue
        if day not in days:
            outside += 1
            continue
        by_day.setdefault(day, []).append((index, snap))

    day_rows: list[dict[str, Any]] = []
    ok: dict[date, dict[str, Any]] = {}
    duplicates = 0
    for day in days:
        entries = by_day.get(day, [])
        row: dict[str, Any] = {"diary_date_jst": day.isoformat(), "status": DAY_MISSING, "reason": None,
                               "snapshot_count": len(entries)}
        if entries:
            problems = []
            for index, snap in entries:
                problem = _validate(snap)
                if problem is None and not _window_matches(snap, day):
                    problem = "source window is not the JST day 00:00-24:00"
                if problem is not None:
                    problems.append(f"snapshot[{index}]: {problem}")
            if problems:
                row.update(status=DAY_MALFORMED, reason="; ".join(problems))
                anomalies.append({"code": "MALFORMED_SNAPSHOT", "diary_date_jst": day.isoformat()})
            else:
                distinct = {_canonical(s) for _, s in entries}
                if len(distinct) > 1:
                    row.update(status=DAY_CONFLICT,
                               reason=f"{len(distinct)} differing snapshots for the same day")
                    anomalies.append({"code": "CONFLICTING_SNAPSHOTS", "diary_date_jst": day.isoformat()})
                else:
                    duplicates += len(entries) - 1
                    row["status"] = DAY_OK
                    ok[day] = entries[0][1]
        else:
            row["reason"] = "no snapshot for this day"
        day_rows.append(row)

    complete = len(ok) == 7 and not any(a["code"] in {"UNPLACED_SNAPSHOT", "SNAPSHOTS_NOT_A_LIST"}
                                        for a in anomalies)

    def totals(section: str, keys: tuple[str, ...]) -> dict[str, Any]:
        out = {}
        for key in keys:
            observed = sum(ok[d][section][key] for d in ok)
            out[key] = {"total": observed if complete else None,
                        "observed_sum": observed,
                        "observed_days": len(ok),
                        "lower_bound_only": not complete}
        return out

    executors: dict[tuple[str, str], dict[str, int]] = {}
    for day in sorted(ok):
        for rec in ok[day]["executor_performance"]:
            agg = executors.setdefault((rec["executor"], rec["task_class"]), {k: 0 for k in EXECUTOR_COUNTS})
            for key in EXECUTOR_COUNTS:
                agg[key] += rec[key]

    daily_values = {
        section: {key: {d.isoformat(): (ok[d][section][key] if d in ok else None) for d in days}
                  for key in keys}
        for section, keys in DAILY_VALUES.items()
    }

    capability_changes, corrections = [], []
    for day in sorted(ok):
        for change in ok[day]["factory_capability_changes"]:
            capability_changes.append({"diary_date_jst": day.isoformat(), **copy.deepcopy(change)})
        for corr in ok[day]["corrections"]:
            corrections.append({"diary_date_jst": day.isoformat(), **copy.deepcopy(corr)})

    merge_row, merge_problem = _merge_row(merge_metrics, monday)
    reasons: list[str] = []
    missing = [r["diary_date_jst"] for r in day_rows if r["status"] != DAY_OK]
    if missing:
        reasons.append("days without exactly one valid snapshot: " + ", ".join(missing))
    if any(a["code"] in {"UNPLACED_SNAPSHOT", "SNAPSHOTS_NOT_A_LIST"} for a in anomalies):
        reasons.append("input contains snapshot(s) whose day cannot be determined")
    if merge_problem is not None:
        reasons.append(merge_problem)
    elif merge_row["status"] != STATUS_VERIFIED:
        reasons.append("weekly merge metrics row for this week is UNKNOWN")

    anomalies.sort(key=lambda a: (a["code"], str(a.get("diary_date_jst", a.get("index", "")))))
    return {
        "schema": SCHEMA,
        "iso_week": iso_week,
        "timezone": "Asia/Tokyo (UTC+9)",
        "window_jst": {"start": f"{monday.isoformat()}T00:00:00+09:00",
                       "end": f"{(monday + timedelta(days=7)).isoformat()}T00:00:00+09:00"},
        "status": STATUS_VERIFIED if not reasons else STATUS_UNKNOWN,
        "unknown_reasons": reasons,
        "coverage": {"days": day_rows, "ok_days": len(ok), "complete": complete,
                     "deduplicated_snapshots": duplicates, "outside_week_snapshots": outside},
        "factory_output": totals("factory_output", FACTORY_COUNTS),
        "flow_health_events": totals("flow_health", FLOW_EVENT_COUNTS),
        "economics": totals("economics", ECONOMICS_COUNTS),
        "executor_performance": [
            {"executor": e, "task_class": t, **counts,
             "observed_days": len(ok), "lower_bound_only": not complete}
            for (e, t), counts in sorted(executors.items())
        ],
        "daily_values": daily_values,
        "merges": {"source": "weekly_merge_metrics_v1 (#1011, caller-supplied)",
                   "week_start_jst": monday.isoformat(),
                   **(merge_row or {"count": None, "prs": [], "status": STATUS_UNKNOWN,
                                    "unknown_reasons": [merge_problem]})},
        "evidence": {"capability_changes": capability_changes, "corrections": corrections,
                     "merged_prs": list(merge_row["prs"]) if merge_row else []},
        "anomalies": anomalies,
        "evidence_limits": list(EVIDENCE_LIMITS),
        "side_effects": "none (offline rollup; no fetch, persistence, workflow or publish)",
    }


class _StrictJSONError(ValueError):
    pass


def _strict_loads(text: str) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in items:
            if key in out:
                raise _StrictJSONError(f"duplicate object key {key!r}")
            out[key] = value
        return out

    def constant(name: str) -> Any:
        raise _StrictJSONError(f"non-finite number {name} is not allowed")

    def finite(text_value: str) -> float:
        value = float(text_value)
        if value != value or value in (float("inf"), float("-inf")):
            raise _StrictJSONError(f"number {text_value} overflows to a non-finite value")
        return value

    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant, parse_float=finite)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshots", type=Path, required=True, help="JSON list of daily snapshots")
    parser.add_argument("--iso-week", required=True, help="ISO week in JST, e.g. 2026-W48")
    parser.add_argument("--merge-metrics", type=Path, help="weekly_merge_metrics_v1 JSON (#1011 output)")
    args = parser.parse_args(argv)
    if parse_iso_week(args.iso_week) is None:
        print(f"error: invalid --iso-week {args.iso_week!r}", file=sys.stderr)
        return 2
    try:
        snapshots = _strict_loads(args.snapshots.read_text(encoding="utf-8"))
        merge = (_strict_loads(args.merge_metrics.read_text(encoding="utf-8"))
                 if args.merge_metrics is not None else None)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"error: cannot read input: {exc}", file=sys.stderr)
        return 2
    report = build_weekly_rollup(snapshots, iso_week=args.iso_week, merge_metrics=merge)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":
    raise SystemExit(main())
