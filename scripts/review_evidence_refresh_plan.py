"""Refresh planning for PR review evidence after CI / review events (#999).

担当: ♦️ソラ

The #983 collector (``scripts/pr_review_evidence.py``) runs on pull_request
events, so CI is usually still PENDING when it samples. This module decides,
from *observed* events only, whether a fresh read-only evidence collection is
warranted. It is a pure function: it never schedules, dispatches, calls an API
or approves anything, and it does not modify the #983 collector.

Decisions:
* ``REFRESH``  - collect evidence again for ``latest_head`` (with ``refresh_key``).
* ``WAIT``     - nothing new since the last evidence, or runs still in progress.
* ``DONE``     - the PR is closed/merged, or the per-head refresh bound is reached.
* ``UNKNOWN``  - inputs malformed or the latest head cannot be determined.

Stable source event identity (#1018):
* An event may carry an optional ``event_id`` (e.g. the source review /
  check-run / delivery id). It must be a string of 1-128 characters from
  ``[A-Za-z0-9._:/-]`` or a positive int; anything else present is malformed.
* Identity is scoped by ``kind``: ``(kind, event_id)``.
* Same identity + identical normalized content -> one duplicate (deduplicated).
* Same identity + different content -> conflict -> decision ``UNKNOWN``.
* Distinct ids are distinct events even when their content and second match.
* Legacy events without ``event_id`` keep content-based de-duplication, so two
  genuinely distinct but normalized-identical events in the same second are
  collapsed. That is reported as an explicit evidence limitation, never
  silently. Id-bearing and legacy events are not merged with each other; the
  worst case is one extra (still bounded) refresh.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import re
from typing import Any, Iterable

SCHEMA_VERSION = 1
DEFAULT_MAX_REFRESHES_PER_HEAD = 6
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
_ABSENT = object()
HEAD_EVENTS = {"opened", "synchronize", "reopened", "ready_for_review"}
LIFECYCLE_ACTIONS = HEAD_EVENTS | {"closed"}
# pull_request actions that neither move the head nor end the PR.
IRRELEVANT_PR_ACTIONS = {
    "edited", "labeled", "unlabeled", "assigned", "unassigned", "review_requested",
    "review_request_removed", "converted_to_draft", "auto_merge_enabled", "auto_merge_disabled",
    "locked", "unlocked", "milestoned", "demilestoned",
}
OBSERVATION_KINDS = {"workflow_run", "check_suite", "check_run", "review", "review_comment", "review_thread"}
KINDS = OBSERVATION_KINDS | {"pull_request"}
EVIDENCE_STATUSES = {"EVIDENCE_COLLECTED", "BLOCKED", "PENDING", "STALE", "UNKNOWN"}


def _utc(value: Any) -> str | None:
    if not isinstance(value, str) or not _UTC_RE.fullmatch(value):
        return None
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return value


def _sha(value: Any) -> str | None:
    return value if isinstance(value, str) and _SHA_RE.fullmatch(value) else None


def _pos_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _event_id(value: Any) -> str | None | object:
    """Validated stable id as a string; ``None`` when absent; ``_ABSENT`` when present but invalid."""
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value) if value > 0 else _ABSENT
    if isinstance(value, str) and _EVENT_ID_RE.fullmatch(value):
        return value
    return _ABSENT  # present but invalid


def _normalize(events: Any) -> tuple[list[dict[str, Any]], dict[str, int]]:
    stats = {"malformed": 0, "duplicates": 0, "malformed_lifecycle": 0,
             "with_id": 0, "without_id": 0, "id_conflicts": 0, "legacy_duplicates": 0}
    if not isinstance(events, list):
        return [], stats
    seen: set[str] = set()
    by_id: dict[tuple[str, str], str] = {}
    conflicted: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for index, raw in enumerate(events):
        kind = raw.get("kind") if isinstance(raw, dict) else None
        if not isinstance(kind, str) or kind not in KINDS:
            stats["malformed"] += 1
            stats["malformed_lifecycle"] += 1  # unknown kind could have been a lifecycle event
            continue
        at = _utc(raw.get("at"))
        head = _sha(raw.get("head_sha"))
        event_id = _event_id(raw.get("event_id"))
        if at is None or head is None or event_id is _ABSENT:
            stats["malformed"] += 1
            stats["malformed_lifecycle"] += kind == "pull_request"
            continue
        action = raw.get("action")
        if kind == "pull_request" and not (isinstance(action, str)
                                           and action in LIFECYCLE_ACTIONS | IRRELEVANT_PR_ACTIONS):
            # An unrecognised or missing action could be a hidden synchronize/close.
            stats["malformed"] += 1
            stats["malformed_lifecycle"] += 1
            continue
        event = {
            "kind": raw["kind"],
            "at": at,
            "head_sha": head,
            "action": raw.get("action") if isinstance(raw.get("action"), str) else None,
            "name": raw.get("name") if isinstance(raw.get("name"), str) else None,
            "run_id": _pos_int(raw.get("run_id")),
            "run_attempt": _pos_int(raw.get("run_attempt")),
            "status": raw.get("status") if isinstance(raw.get("status"), str) else None,
            "conclusion": raw.get("conclusion") if isinstance(raw.get("conclusion"), str) else None,
            "merged": raw.get("merged") is True,
            "_index": index,
        }
        if event["kind"] == "workflow_run" and (event["run_id"] is None or event["name"] is None):
            stats["malformed"] += 1
            continue
        content = json.dumps({k: v for k, v in event.items() if k != "_index"}, sort_keys=True)
        event["event_id"] = event_id
        if event_id is not None:
            slot = (kind, event_id)
            if slot in by_id:
                if by_id[slot] == content:
                    stats["duplicates"] += 1
                elif slot not in conflicted:
                    conflicted.add(slot)
                    stats["id_conflicts"] += 1
                continue
            by_id[slot] = content
            stats["with_id"] += 1
            key = json.dumps({"kind": kind, "event_id": event_id, "content": content}, sort_keys=True)
        else:
            key = content
            if key in seen:
                stats["duplicates"] += 1
                stats["legacy_duplicates"] += 1
                continue
            seen.add(key)
            stats["without_id"] += 1
        event["_identity"] = key
        out.append(event)
    if conflicted:
        # Keep no event for a conflicting identity: which content is true is unknown.
        out = [e for e in out if e["event_id"] is None or (e["kind"], e["event_id"]) not in conflicted]
    out.sort(key=lambda e: (e["at"], e["_index"]))
    for position, event in enumerate(out):
        event["_pos"] = position  # total order used for same-second comparisons
    return out, stats


def normalize_events(events: Any) -> tuple[list[dict[str, Any]], int, int, int]:
    """Validate and de-duplicate observed events.

    Returns (events, malformed, duplicates, malformed_lifecycle). A malformed
    lifecycle event (pull_request kind, or an unreadable kind) may hide the
    current head or a close, so callers must fail closed on it. Identity
    conflicts are only reported by :func:`plan_refresh` (see module docstring).
    """
    out, stats = _normalize(events)
    return out, stats["malformed"], stats["duplicates"], stats["malformed_lifecycle"]


def latest_runs(events: Iterable[dict[str, Any]], head: str) -> list[dict[str, Any]]:
    """Latest observation per workflow on ``head`` (time order; attempts not compared across runs)."""
    latest: dict[str, dict[str, Any]] = {}
    for event in events:
        if event["kind"] != "workflow_run" or event["head_sha"] != head:
            continue
        previous = latest.get(event["name"])
        order = (event["at"], event["run_id"], event["run_attempt"] or 0)
        if previous is None or order >= previous["_order"]:
            latest[event["name"]] = {**event, "_order": order}
    return [
        {"name": e["name"], "run_id": e["run_id"], "run_attempt": e["run_attempt"],
         "status": e["status"], "conclusion": e["conclusion"], "at": e["at"]}
        for e in sorted(latest.values(), key=lambda item: item["name"])
    ]


def plan_refresh(events: Any, previous: Any = None, *,
                 max_refreshes_per_head: int = DEFAULT_MAX_REFRESHES_PER_HEAD) -> dict[str, Any]:
    """Decide whether review evidence should be collected again. Pure; no I/O."""
    normalized, stats = _normalize(events)
    malformed, duplicates, malformed_lifecycle = stats["malformed"], stats["duplicates"], stats["malformed_lifecycle"]
    identity = {
        "with_event_id": stats["with_id"],
        "without_event_id": stats["without_id"],
        "id_conflicts": stats["id_conflicts"],
        "legacy_content_duplicates": stats["legacy_duplicates"],
        "limitation": (
            "events without event_id are de-duplicated by content; distinct but "
            "normalized-identical events in the same second cannot be distinguished"
            if stats["without_id"] else None),
    }
    previous_invalid = previous is not None and not isinstance(previous, dict)
    previous = previous if isinstance(previous, dict) else None
    reasons: list[str] = []

    def result(decision: str, *, head: str | None = None, runs: list | None = None,
               key: str | None = None, terminal: bool = False) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "decision": decision,
            "terminal": terminal,
            "latest_head": head,
            "refresh_key": key,
            "latest_runs": runs or [],
            "reasons": list(reasons),
            "event_counts": {"accepted": len(normalized), "malformed": malformed, "duplicates": duplicates},
            "event_identity": dict(identity),
            "side_effects": "none (plan only; no scheduling, API call, dispatch or approval)",
        }

    if not isinstance(events, list):
        reasons.append("events input is not a list")
        return result("UNKNOWN")
    if (not isinstance(max_refreshes_per_head, int) or isinstance(max_refreshes_per_head, bool)
            or max_refreshes_per_head < 1):
        reasons.append("max_refreshes_per_head must be a positive integer")
        return result("UNKNOWN")
    if malformed:
        reasons.append(f"{malformed} malformed event(s) ignored")
    if malformed_lifecycle:
        reasons.append(f"{malformed_lifecycle} malformed lifecycle event(s) may hide the current head or a close")
        return result("UNKNOWN")
    if stats["id_conflicts"]:
        reasons.append(f"{stats['id_conflicts']} event_id(s) reported with conflicting content; "
                       "which observation is true is unknown")
        return result("UNKNOWN")
    if stats["legacy_duplicates"]:
        reasons.append(f"{stats['legacy_duplicates']} event(s) without event_id collapsed by content "
                       "(evidence limitation: distinct identical events cannot be told apart)")
    if previous_invalid or (previous is not None and _sha(previous.get("head_sha")) is None):
        # Absent previous evidence is fine; present-but-invalid evidence must be
        # reconciled by the caller (it could otherwise bypass the per-head bound).
        reasons.append("previous evidence record malformed; caller must reconcile before refreshing")
        return result("UNKNOWN")

    closes = [e for e in normalized if e["kind"] == "pull_request" and e["action"] == "closed"]
    reopens = [e for e in normalized if e["kind"] == "pull_request" and e["action"] == "reopened"]
    if closes and (not reopens or closes[-1]["_pos"] > reopens[-1]["_pos"]):
        reasons.append("pull request merged" if closes[-1]["merged"] else "pull request closed")
        return result("DONE", head=closes[-1]["head_sha"], terminal=True)

    head_events = [e for e in normalized if e["kind"] == "pull_request" and e["action"] in HEAD_EVENTS]
    if head_events:
        newest_at = head_events[-1]["at"]
        if len({e["head_sha"] for e in head_events if e["at"] == newest_at}) > 1:
            reasons.append("conflicting heads reported in the same second; current head is ambiguous")
            return result("UNKNOWN")
    head = head_events[-1]["head_sha"] if head_events else _sha(previous.get("head_sha")) if previous else None
    if head is None:
        reasons.append("latest head cannot be determined from events or previous evidence")
        return result("UNKNOWN")

    relevant = [e for e in normalized if e["kind"] in OBSERVATION_KINDS and e["head_sha"] == head]
    stale_count = sum(1 for e in normalized if e["kind"] in OBSERVATION_KINDS and e["head_sha"] != head)
    if stale_count:
        reasons.append(f"{stale_count} event(s) for older heads ignored")
    runs = latest_runs(normalized, head)
    pending = [r["name"] for r in runs if r["status"] != "completed"]

    # The refresh key covers the identity of every observation on this head,
    # so distinct CI/review events in the same second are never collapsed.
    trigger_events = sorted(e["_identity"] for e in relevant + [e for e in head_events if e["head_sha"] == head])
    key = (hashlib.sha256((head + "|" + "\n".join(trigger_events)).encode()).hexdigest()[:16]
           if trigger_events else None)

    prev_head = _sha(previous.get("head_sha")) if previous else None
    prev_at = _utc(previous.get("collected_at")) if previous else None
    prev_status = previous.get("status") if previous else None
    prev_status = prev_status if isinstance(prev_status, str) else None
    prev_key = previous.get("refresh_key") if previous else None
    prev_key = prev_key if isinstance(prev_key, str) or prev_key is None else False
    prev_count = previous.get("refresh_count") if previous else 0
    prev_count = prev_count if isinstance(prev_count, int) and not isinstance(prev_count, bool) and prev_count >= 0 else None

    if previous is not None and (prev_at is None or prev_status not in EVIDENCE_STATUSES
                                 or prev_count is None or prev_key is False):
        # Do not bypass the per-head bound on a corrupted record; the caller
        # must reconcile it.
        reasons.append("previous evidence record malformed; caller must reconcile before refreshing")
        return result("UNKNOWN", head=head, runs=runs, key=key)
    if previous is None or prev_head != head:
        reasons.append("no evidence for the latest head yet" if previous is None else "head changed since last evidence")
        return result("REFRESH", head=head, runs=runs, key=key)

    if prev_count >= max_refreshes_per_head:
        reasons.append(f"refresh bound reached for this head ({prev_count}/{max_refreshes_per_head})")
        return result("DONE", head=head, runs=runs, key=key, terminal=True)
    if key is not None and prev_key == key:
        reasons.append("already refreshed for this trigger (duplicate suppressed)")
        return result("WAIT", head=head, runs=runs, key=key)

    newer = [e for e in relevant if e["at"] > prev_at]
    same_second = [e for e in relevant if e["at"] == prev_at]
    if not newer and same_second and key != prev_key:
        # An observation in the same second as the last collection may or may
        # not have been included; the trigger set changed, so refresh once
        # (the new key then suppresses repeats).
        reasons.append("observation in the same second as last evidence and trigger set changed; refreshing once")
        return result("REFRESH", head=head, runs=runs, key=key)
    if not newer:
        reasons.append("no new CI or review observation since last evidence")
        return result("WAIT", head=head, runs=runs, key=key)
    if pending and not any(e["kind"] != "workflow_run" for e in newer):
        reasons.append("workflow run(s) still in progress: " + ", ".join(pending))
        return result("WAIT", head=head, runs=runs, key=key)
    reasons.append(f"{len(newer)} new observation(s) on the latest head since last evidence")
    return result("REFRESH", head=head, runs=runs, key=key)
