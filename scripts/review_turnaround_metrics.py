"""Review wait and revision turnaround intervals from a PR timeline (#1000, #479).

担当: ♦️ソラ

Independent helper (not yet wired into the existing KPI collectors
``build_productivity_baseline.py`` / ``telemetry_collector.py``). From a
normalized PR timeline it computes, per cycle:

* ``ready_to_review``       ready_for_review -> first submitted review
* ``changes_to_revision``   changes requested -> next pushed head
* ``revision_to_rereview``  that push -> next review on the new head
* ``merge_wait``            last review on the merged head -> merge

Fail closed: missing/invalid timestamps, order contradictions and reviews
that do not name the head current at that time make the affected interval
UNKNOWN (never a guessed duration). Any malformed event may hide a head
change, so it makes every interval UNKNOWN. Identical events are counted
once (an optional stable ``id`` keeps otherwise identical events distinct),
but an identical lifecycle event separated from its copy by another
lifecycle transition is ambiguous and makes the lifecycle invalid. A
non-list timeline is reported as an invalid lifecycle, never ``valid``.
Same-second events are ordered by their position in the timeline.

``changes_to_revision`` is measured **per revision**: from the first change
request after the previous revision to the push that answers it; further
change requests answered by the same push are folded into that cycle.

Lifecycle (#1019): ``opened`` / ``closed`` / ``reopened`` / ``merged`` are
replayed in timeline order as a state machine (open -> closed -> reopened ->
... -> merged). An invalid transition (reopen of an open PR, close or merge
of a closed PR, anything lifecycle-related after merge, a second ``opened``)
makes every interval UNKNOWN. No interval is measured across a closed period:
if a close/reopen lies between its start and end, or it starts while the PR
is closed, it is UNKNOWN. The reported terminal state is the state after the
last lifecycle event (a closed-then-reopened PR is ``open``).

UNKNOWN entries keep the observed ``start``/``end`` (when known) for
diagnosis; ``seconds`` is always ``None`` for them.
Review bodies are never read; a team verdict such as a COMMENTED review that
requires changes must be passed as the normalized field
``verdict: "CHANGES_REQUIRED"``.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from statistics import median
from typing import Any

SCHEMA_VERSION = 1
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
EVENT_TYPES = {"opened", "ready_for_review", "push", "review", "merged", "closed", "reopened"}
LIFECYCLE_TYPES = {"opened", "closed", "reopened", "merged"}
REVIEW_STATES = {"APPROVED", "CHANGES_REQUESTED", "COMMENTED"}
INTERVALS = ("ready_to_review", "changes_to_revision", "revision_to_rereview", "merge_wait")


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not _UTC_RE.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _sha(value: Any) -> str | None:
    return value if isinstance(value, str) and _SHA_RE.fullmatch(value) else None


MAX_EVENT_ID = 2**63 - 1  # GitHub ids fit in a signed 64-bit integer
MAX_EVENT_ID_LENGTH = 256


def _event_id(value: Any) -> Any:
    """Optional stable event id: bounded positive int or non-empty bounded string; ``False`` if invalid.

    Bounded before any serialization, so a huge integer can never reach
    ``json.dumps`` (Python's int-to-str digit limit would raise).
    """
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value if 0 < value <= MAX_EVENT_ID else False
    if isinstance(value, str) and value.strip() and len(value) <= MAX_EVENT_ID_LENGTH:
        return value
    return False


def normalize(timeline: Any) -> tuple[list[dict[str, Any]], int, int, int, int]:
    """Validate, order and de-duplicate events.

    Returns (events, malformed, duplicates, ambiguous_lifecycle,
    conflicting_ids). The same stable ``id`` on events whose content differs
    is contradictory identity evidence and is counted in ``conflicting_ids``.
    Identical
    events are counted once, except a lifecycle event whose identical copy is
    separated from it by another lifecycle transition (e.g. same-second
    close -> reopen -> close without stable ids): that cannot be told apart
    from a duplicate, so it is reported as ambiguous instead of being dropped
    silently. An optional stable ``id`` makes otherwise identical events
    distinct.
    """
    if not isinstance(timeline, list):
        return [], 0, 0, 0, 0
    candidates: list[tuple[str, dict[str, Any]]] = []
    malformed = duplicates = ambiguous = 0
    for index, raw in enumerate(timeline):
        kind = raw.get("type") if isinstance(raw, dict) else None
        if not isinstance(kind, str) or kind not in EVENT_TYPES:
            malformed += 1
            continue
        at = _time(raw.get("at"))
        if at is None:
            malformed += 1
            continue
        event: dict[str, Any] = {"type": kind, "at": at, "_index": index}
        if kind in {"opened", "push", "merged"}:
            event["head_sha"] = _sha(raw.get("head_sha"))
            if event["head_sha"] is None:
                malformed += 1
                continue
        if kind == "reopened" and raw.get("head_sha") is not None:
            # optional: the head GitHub reports on reopen; when given it must be valid
            event["head_sha"] = _sha(raw.get("head_sha"))
            if event["head_sha"] is None:
                malformed += 1
                continue
        event_id = _event_id(raw.get("id"))
        if event_id is False:
            malformed += 1
            continue
        if event_id is not None:
            event["event_id"] = event_id
        if kind == "opened":
            draft = raw.get("draft")
            if not isinstance(draft, bool):
                malformed += 1  # unknown draft state must not be read as "ready"
                continue
            event["draft"] = draft
        if kind == "review":
            state, commit, verdict = raw.get("state"), _sha(raw.get("commit_id")), raw.get("verdict")
            if not isinstance(state, str) or state not in REVIEW_STATES or commit is None \
                    or not (verdict is None or isinstance(verdict, str)):
                malformed += 1
                continue
            event["state"] = state
            event["commit_id"] = commit
            event["changes"] = state == "CHANGES_REQUESTED" or verdict == "CHANGES_REQUIRED"
        key = json.dumps({k: (v.isoformat() if isinstance(v, datetime) else v)
                          for k, v in event.items() if k != "_index"}, sort_keys=True)
        candidates.append((key, event))
    # De-duplicate in timeline order so lifecycle repeats can be judged by position.
    candidates.sort(key=lambda item: (item[1]["at"], item[1]["_index"]))
    seen: set[str] = set()
    lifecycle_seq = 0  # number of kept lifecycle events so far
    last_lifecycle_seq: dict[str, int] = {}
    events: list[dict[str, Any]] = []
    for key, event in candidates:
        is_lifecycle = event["type"] in LIFECYCLE_TYPES
        if key in seen:
            duplicates += 1
            if is_lifecycle and last_lifecycle_seq.get(key) != lifecycle_seq:
                ambiguous += 1  # another transition happened since the identical copy
            continue
        seen.add(key)
        events.append(event)
        if is_lifecycle:
            lifecycle_seq += 1
            last_lifecycle_seq[key] = lifecycle_seq
    payloads_by_id: dict[str, set[str]] = {}
    for key, event in candidates:
        if "event_id" in event:
            ident = json.dumps([type(event["event_id"]).__name__, event["event_id"]])
            payloads_by_id.setdefault(ident, set()).add(key)
    conflicting_ids = sum(1 for keys in payloads_by_id.values() if len(keys) > 1)
    for position, event in enumerate(events):
        event["_pos"] = position
    return events, malformed, duplicates, ambiguous, conflicting_ids


def _base_interval(name: str, start: dict | None, end: dict | None, *, head: str | None,
                   reason: str | None = None) -> dict[str, Any]:
    entry = {"interval": name, "head_sha": head, "start": None, "end": None, "seconds": None,
             "status": "UNKNOWN", "reason": reason}
    if start is not None:
        entry["start"] = start["at"].strftime("%Y-%m-%dT%H:%M:%SZ")
    if end is not None:
        entry["end"] = end["at"].strftime("%Y-%m-%dT%H:%M:%SZ")
    if reason is None and start is not None and end is not None:
        seconds = int((end["at"] - start["at"]).total_seconds())
        if seconds < 0 or end["_pos"] < start["_pos"]:
            entry["reason"] = "order contradiction (end before start)"
        else:
            entry.update(seconds=seconds, status="OK")
    elif reason is None:
        entry["reason"] = "matching event not observed"
    return entry


def _after(events: list[dict[str, Any]], anchor: dict[str, Any], predicate) -> dict[str, Any] | None:
    """First event strictly after ``anchor`` in timeline order matching predicate."""
    return next((e for e in events if e["_pos"] > anchor["_pos"] and predicate(e)), None)


def _replay_lifecycle(events: list[dict[str, Any]]) -> tuple[str, str | None]:
    """Annotate ``_life`` (state at each event) and return (terminal, invalid reason).

    States: ``unobserved`` (no ``opened`` seen: partial timeline, treated as
    open for close/merge), ``open``, ``closed``, ``merged``.
    """
    state = "unobserved"
    invalid: str | None = None
    for event in events:
        kind = event["type"]
        if invalid is None and kind in LIFECYCLE_TYPES | {"push"}:
            if state == "merged":
                invalid = f"{kind} after the pull request was merged"
            elif kind == "opened" and state != "unobserved":
                invalid = "opened observed more than once or after other lifecycle events"
            elif kind == "closed" and state == "closed":
                invalid = "closed while already closed (missing reopen)"
            elif kind == "reopened" and state != "closed":
                invalid = "reopened without a preceding close"
            elif kind == "merged" and state == "closed":
                invalid = "merged while closed (missing reopen)"
        if kind == "opened":
            state = "open"
        elif kind == "closed":
            state = "closed"
        elif kind == "reopened":
            state = "open"
        elif kind == "merged":
            state = "merged"
        event["_life"] = state
    terminal = {"merged": "merged", "closed": "closed_unmerged"}.get(state, "open")
    return terminal, invalid


def compute_turnaround(timeline: Any) -> dict[str, Any]:
    """Pure computation over a normalized PR timeline."""
    events, malformed, duplicates, ambiguous, conflicting_ids = normalize(timeline)
    intervals: list[dict[str, Any]] = []
    head: str | None = None
    for event in events:  # head current at each event (opened/push/reopen-with-head set it)
        if event["type"] in {"opened", "push"} or (event["type"] == "reopened" and "head_sha" in event):
            head = event["head_sha"]
        event["_head"] = head
    terminal, lifecycle_invalid = _replay_lifecycle(events)
    if not isinstance(timeline, list):
        lifecycle_invalid = "timeline input is not a list"
    elif conflicting_ids:
        lifecycle_invalid = (f"{conflicting_ids} stable event id(s) used for events with different content"
                             " (contradictory identity evidence)")
    elif ambiguous:
        lifecycle_invalid = (f"{ambiguous} repeated lifecycle observation(s) separated by another"
                             " transition cannot be told from duplicates (no stable event id)")
    boundaries = [e["_pos"] for e in events if e["type"] in {"closed", "reopened"}]

    def _interval(name: str, start: dict | None, end: dict | None, *, head: str | None,
                  reason: str | None = None) -> dict[str, Any]:
        if reason is None and start is not None and start["_life"] == "closed":
            reason = "interval starts while the pull request is closed"
        if reason is None and start is not None and end is not None \
                and any(start["_pos"] < b < end["_pos"] for b in boundaries):
            reason = "interval spans a close/reopen; duration across a closed period is not measured"
        return _base_interval(name, start, end, head=head, reason=reason)

    def head_ok(review: dict[str, Any]) -> bool:
        return review["_head"] is not None and review["commit_id"] == review["_head"]

    reviews = [e for e in events if e["type"] == "review"]

    # ready_to_review: explicit ready_for_review, or opened with draft=False.
    ready = next((e for e in events if e["type"] == "ready_for_review"
                  or (e["type"] == "opened" and e["draft"] is False)), None)
    if ready is None:
        intervals.append(_interval("ready_to_review", None, None, head=None,
                                   reason="ready lifecycle not observed"))
    else:
        first = _after(events, ready, lambda e: e["type"] == "review")
        if first is not None and not head_ok(first):
            intervals.append(_interval("ready_to_review", ready, first, head=first["_head"],
                                       reason="review does not name the head current at that time"))
        else:
            intervals.append(_interval("ready_to_review", ready, first, head=ready["_head"]))

    # Revision cycles, measured per revision (push).
    answered_pushes: set[int] = set()
    for review in reviews:
        if not review["changes"]:
            continue
        if not head_ok(review):
            intervals.append(_interval("changes_to_revision", review, None, head=review["_head"],
                                       reason="change request does not name the head current at that time"))
            continue
        push = _after(events, review, lambda e: e["type"] == "push" and e["head_sha"] != review["commit_id"])
        if push is not None and push["_pos"] in answered_pushes:
            continue  # folded into the cycle of the earlier request answered by this push
        intervals.append(_interval("changes_to_revision", review, push, head=review["commit_id"]))
        if push is None:
            continue
        answered_pushes.add(push["_pos"])
        rereview = _after(events, push, lambda e: e["type"] == "review")
        if rereview is not None and rereview["commit_id"] != push["head_sha"]:
            intervals.append(_interval("revision_to_rereview", push, rereview, head=push["head_sha"],
                                       reason="re-review names a different head than the revision"))
        elif rereview is not None and not head_ok(rereview):
            # e.g. push A -> push B -> review A: the review names the revision
            # but that revision was no longer the current head when reviewed.
            intervals.append(_interval("revision_to_rereview", push, rereview, head=push["head_sha"],
                                       reason="re-review names a head that was not current at that time"))
        else:
            intervals.append(_interval("revision_to_rereview", push, rereview, head=push["head_sha"]))

    merged = next((e for e in events if e["type"] == "merged"), None)
    if merged is not None:
        if merged["_head"] is not None and merged["head_sha"] != merged["_head"]:
            intervals.append(_interval("merge_wait", None, merged, head=merged["head_sha"],
                                       reason="merged head differs from the head observed at merge time"))
        else:
            on_head = [r for r in reviews if r["_pos"] < merged["_pos"]
                       and r["commit_id"] == merged["head_sha"] and head_ok(r)]
            if not on_head:
                intervals.append(_interval("merge_wait", None, merged, head=merged["head_sha"],
                                           reason="no review on the merged head (current at review time) before merge"))
            else:
                intervals.append(_interval("merge_wait", on_head[-1], merged, head=merged["head_sha"]))

    if malformed:
        for entry in intervals:
            entry.update(status="UNKNOWN", seconds=None,
                         reason=f"timeline contains {malformed} malformed event(s) that may hide a head change")
    elif lifecycle_invalid is not None:
        for entry in intervals:
            entry.update(status="UNKNOWN", seconds=None,
                         reason=f"invalid lifecycle transition: {lifecycle_invalid}")

    lifecycle = terminal
    summary = {}
    for name in INTERVALS:
        values = [i["seconds"] for i in intervals if i["interval"] == name and i["status"] == "OK"]
        summary[name] = {
            "ok_count": len(values),
            "unknown_count": sum(1 for i in intervals if i["interval"] == name and i["status"] == "UNKNOWN"),
            "total_seconds": sum(values) if values else None,
            "median_seconds": median(values) if values else None,
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "lifecycle": {
            "terminal": lifecycle,
            "ready_observed": ready is not None,
            "valid": malformed == 0 and lifecycle_invalid is None,
            "invalid_reason": lifecycle_invalid,
            "close_reopen_events": len(boundaries),
        },
        "intervals": intervals,
        "summary": summary,
        "event_counts": {"accepted": len(events), "malformed": malformed, "duplicates": duplicates,
                         "ambiguous_lifecycle": ambiguous, "conflicting_ids": conflicting_ids},
        "limits": [
            "synthetic/normalized timeline only; no GitHub API access",
            "review bodies are not parsed; team verdicts must be normalized by the caller",
            "changes_to_revision is per revision (requests answered by the same push are folded)",
            "independent helper; not wired into existing KPI collectors",
        ],
    }
