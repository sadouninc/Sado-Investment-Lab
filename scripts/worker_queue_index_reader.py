"""Read-only reader / validator for ``WORKER_QUEUE_INDEX_V1`` comments (#738, #1001).

AGENTS.md "Startup: discover assigned work" tells every implementation worker
to locate the latest Flow-Authority-issued ``WORKER_QUEUE_INDEX_V1`` comment on
Issue #738, verify that the comment tail was actually reached, and then select
only its own ``review_prs`` and ``NOW -> NEXT -> RESERVE`` pointers.  This
module codifies that discovery contract so the checks are deterministic and
testable instead of re-done by hand in every run.

What it does (local JSON input only, no network, no GitHub writes):

* parses fenced ``json`` blocks whose ``schema`` is ``worker_queue_index_v1``
  out of a list of comment payloads (``id``, ``created_at``, ``body``,
  optional ``user.login`` / ``user``);
* verifies the tail was reached when the caller supplies the Issue's
  ``comments`` count (and optionally the expected last comment id);
* validates schema, ``authority`` (default allow-list: ``LUNA``), integer
  ``revision``, ``semantics: discovery_only`` and the worker table shape;
* detects duplicate comment ids, duplicate/conflicting revisions, revision
  regressions, an issue listed twice for one worker and an issue listed for
  more than one worker;
* selects exactly the explicitly requested worker identity (never inferred,
  case-sensitive) and returns its pointers;
* parses publication and CLI JSON strictly (#1016): duplicate object keys,
  ``NaN`` / ``Infinity`` and floats that overflow to infinity are rejected;
* tells an explicitly marked publication (a line starting with
  ``WORKER_QUEUE_INDEX_V1 revision N``, any ``json`` fence, or the schema name)
  from a prose reference to the marker.  A marked publication that is
  incomplete (unclosed fence, no JSON block, header/payload revision mismatch)
  counts as a failed publication, so it can never silently fall back to an
  older revision.

What it deliberately does NOT do:

* it never authenticates the comment author (every team member may post as
  the same GitHub account), so the report always lists that limit;
* it never fetches or judges live Issue/PR state; ``READY_FOR_IMPLEMENTATION``
  in the index is reported as a pointer, not as a READY determination;
* it grants no permission, Lease, dispatch or merge authority.

Exit codes: ``0`` = ``INDEX_VERIFIED`` (pointers usable for live re-check),
``1`` = ``QUEUE_UNVERIFIED`` (report explains why), ``2`` = unreadable input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

SCHEMA = "worker_queue_index_v1"
MARKER = "WORKER_QUEUE_INDEX_V1"
DEFAULT_AUTHORITIES = ("LUNA",)
QUEUE_LANES = ("now", "next", "reserve")
READY_STATE = "READY_FOR_IMPLEMENTATION"
KNOWN_STATES = frozenset(
    {
        READY_STATE,
        "IMPLEMENTING",
        "CONDITIONAL",
        "DEPENDENCY_HOLD",
        "ASSIGNED_PREFLIGHT",
        "REVIEW_WAIT",
        "CI_WAIT",
        "REVISION_REQUIRED",
        "BLOCKED",
    }
)
# Issue/PR numbers that must never surface as actionable discovery pointers.
HARD_DENY_NUMBERS = frozenset({79})

STATUS_VERIFIED = "INDEX_VERIFIED"
STATUS_UNVERIFIED = "QUEUE_UNVERIFIED"

EVIDENCE_LIMITS = (
    "comment author identity is not authenticated; the marker and JSON are pointers only",
    "live Issue/PR state, exact head, owner and path conflicts were not fetched or checked",
    "index state values are not READY determinations and grant no permission, Lease or dispatch",
)

_OPEN_FENCE_RE = re.compile(r"```json[ \t]*\r?\n")
_CLOSE_FENCE_RE = re.compile(r"^[ \t]*```[ \t]*\r?$", re.MULTILINE)
# An explicit publication header: the marker plus a revision at the start of a line.
_HEADER_RE = re.compile(rf"^[ \t]*{MARKER} revision (\d+)\b", re.MULTILINE)
# Header revisions longer than this are malformed (never converted with int()).
MAX_HEADER_REVISION_DIGITS = 9
MALFORMED = "<malformed>"
UNCLOSED = "<unclosed>"


class StrictJSONError(ValueError):
    """Raised for JSON that the standard parser accepts but the contract does not."""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise StrictJSONError(f"duplicate object key {key!r}")
        out[key] = value
    return out


def _reject_constant(name: str) -> Any:
    raise StrictJSONError(f"non-finite number {name} is not allowed")


def _finite_float(text: str) -> float:
    value = float(text)
    if value != value or value in (float("inf"), float("-inf")):
        raise StrictJSONError(f"number {text} overflows to a non-finite value")
    return value


def strict_json_loads(text: str) -> Any:
    """``json.loads`` that rejects duplicate keys and non-finite / overflowing numbers."""

    return json.loads(
        text,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_constant,
        parse_float=_finite_float,
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_pos_int(value: Any) -> bool:
    return _is_int(value) and value > 0


def _author(comment: Mapping[str, Any]) -> str | None:
    user = comment.get("user")
    if isinstance(user, Mapping):
        login = user.get("login")
        return login if isinstance(login, str) else None
    return user if isinstance(user, str) else None


def extract_index_payloads(body: str) -> list[Any]:
    """Return parsed JSON objects from fenced ``json`` blocks declaring the schema.

    Blocks that mention the schema name but are not strictly valid JSON are
    returned as ``MALFORMED``; a ``json`` fence that is never closed and
    mentions the schema is returned as ``UNCLOSED``.  Callers fail closed on
    both sentinels.
    """

    found: list[Any] = []
    pos = 0
    while True:
        opening = _OPEN_FENCE_RE.search(body, pos)
        if opening is None:
            break
        closing = _CLOSE_FENCE_RE.search(body, opening.end())
        if closing is None:
            if SCHEMA in body[opening.end():]:
                found.append(UNCLOSED)
            break
        raw = body[opening.end():closing.start()]
        pos = closing.end()
        if SCHEMA not in raw:
            continue
        try:
            found.append(strict_json_loads(raw))
        except (ValueError, RecursionError):
            found.append(MALFORMED)
    return found


def publication_markers(body: str) -> dict[str, Any]:
    """Describe why ``body`` is (or is not) an explicit index publication.

    A prose reference only names the marker.  A publication starts a line with
    ``WORKER_QUEUE_INDEX_V1 revision N``, opens a ``json`` fence, or contains
    the schema name.
    """

    headers: list[int] = []
    malformed_headers = 0
    for match in _HEADER_RE.finditer(body):
        digits = match.group(1)
        # Bound before converting: an unbounded digit run would hit Python's
        # int-conversion limit (ValueError) instead of failing closed.
        if len(digits) > MAX_HEADER_REVISION_DIGITS:
            malformed_headers += 1
        else:
            headers.append(int(digits))
    has_fence = _OPEN_FENCE_RE.search(body) is not None
    has_schema = SCHEMA in body
    return {
        "is_publication": bool(headers) or malformed_headers > 0 or has_fence or has_schema,
        "header_revisions": headers,
        "malformed_headers": malformed_headers,
    }


def validate_index(payload: Any, allowed_authorities: Iterable[str]) -> list[str]:
    """Return structural problems for one index payload (empty list = valid)."""

    if not isinstance(payload, dict):
        return ["payload is not a JSON object"]
    problems: list[str] = []
    if payload.get("schema") != SCHEMA:
        problems.append(f"schema must be {SCHEMA!r}")
    authority = payload.get("authority")
    if not isinstance(authority, str) or authority not in set(allowed_authorities):
        problems.append(f"authority {payload.get('authority')!r} is not an allowed Flow Authority")
    revision = payload.get("revision")
    if not _is_int(revision) or revision < 1:
        problems.append("revision must be a positive integer")
    if payload.get("semantics") != "discovery_only":
        problems.append("semantics must be 'discovery_only'")
    workers = payload.get("workers")
    if not isinstance(workers, dict) or not workers:
        problems.append("workers must be a non-empty object")
        return problems
    for name, table in sorted(workers.items()):
        if not isinstance(table, dict):
            problems.append(f"worker {name}: entry must be an object")
            continue
        review = table.get("review_prs", [])
        if not isinstance(review, list) or not all(_is_int(n) and n > 0 for n in review):
            problems.append(f"worker {name}: review_prs must be a list of positive integers")
        for lane in QUEUE_LANES:
            items = table.get(lane, [])
            if not isinstance(items, list):
                problems.append(f"worker {name}: {lane} must be a list")
                continue
            for pos, item in enumerate(items):
                if not isinstance(item, dict):
                    problems.append(f"worker {name}: {lane}[{pos}] must be an object")
                    continue
                if not _is_int(item.get("issue")) or item["issue"] <= 0:
                    problems.append(f"worker {name}: {lane}[{pos}].issue must be a positive integer")
                state = item.get("state")
                if not isinstance(state, str) or not state or state != state.strip():
                    problems.append(
                        f"worker {name}: {lane}[{pos}].state must be a non-empty string without surrounding whitespace"
                    )
    return problems


def _issue_conflicts(workers: Mapping[str, Any]) -> list[str]:
    """Report duplicate / cross-worker issue assignments.

    Callers pass only payloads that already passed ``validate_index``. The
    shape guards below are defensive: if a malformed entry ever reaches this
    function it is reported as a conflict (fail-closed) instead of raising, so
    ``build_report`` keeps its never-raise contract.
    """

    conflicts: list[str] = []
    owners: dict[int, set[str]] = {}
    for name, table in sorted(workers.items()):
        if not isinstance(table, Mapping):
            conflicts.append(f"worker {name}: malformed worker entry")
            continue
        seen: set[int] = set()
        for lane in QUEUE_LANES:
            items = table.get(lane, [])
            if not isinstance(items, list):
                conflicts.append(f"worker {name}: malformed {lane} lane")
                continue
            for pos, item in enumerate(items):
                issue = item.get("issue") if isinstance(item, Mapping) else None
                if not _is_int(issue) or issue <= 0:
                    conflicts.append(f"worker {name}: {lane}[{pos}] has no valid issue number")
                    continue
                if issue in seen:
                    conflicts.append(f"worker {name}: issue #{issue} listed more than once")
                seen.add(issue)
                owners.setdefault(issue, set()).add(name)
    for issue, names in sorted(owners.items()):
        if len(names) > 1:
            conflicts.append(f"issue #{issue} assigned to multiple workers: {', '.join(sorted(names))}")
    return conflicts


def build_report(
    comments: list[Mapping[str, Any]],
    *,
    worker: str,
    expected_comment_count: int | None = None,
    expected_last_comment_id: int | None = None,
    expected_broadcast_head: int | None = None,
    allowed_authorities: Iterable[str] = DEFAULT_AUTHORITIES,
) -> dict[str, Any]:
    """Build a deterministic discovery report. Never raises on bad content."""

    authorities = tuple(sorted(set(allowed_authorities)))
    blockers: list[str] = []
    warnings: list[str] = []

    # --- input shape / tail verification ------------------------------------
    if not all(isinstance(c, Mapping) for c in comments):
        blockers.append("malformed comment object in input")
        comments = [c for c in comments if isinstance(c, Mapping)]
    ids = [c.get("id") for c in comments]
    if not all(_is_pos_int(i) for i in ids):
        blockers.append("comment without positive integer id in input")
    elif len(set(ids)) != len(ids):
        blockers.append("duplicate comment ids in input (pagination overlap?)")
    elif ids != sorted(ids):
        blockers.append("comments are not in ascending id order")

    if expected_comment_count is None:
        blockers.append("tail not verified: expected comment count not supplied")
    elif not _is_int(expected_comment_count) or expected_comment_count < 0:
        blockers.append("tail not verified: expected comment count must be a non-negative integer")
    elif expected_comment_count != len(comments):
        blockers.append(
            f"tail not verified: fetched {len(comments)} comments, issue reports {expected_comment_count}"
        )
    last_id = ids[-1] if ids and _is_pos_int(ids[-1]) else None
    if expected_last_comment_id is not None and not _is_pos_int(expected_last_comment_id):
        blockers.append("tail not verified: expected last comment id must be a positive integer")
    elif expected_last_comment_id is not None and last_id != expected_last_comment_id:
        blockers.append(f"tail not verified: last fetched id {last_id} != expected {expected_last_comment_id}")

    # --- collect candidate index comments ---------------------------------
    candidates: list[dict[str, Any]] = []
    # (position, comment id) of comments carrying a schema JSON block that failed validation
    invalid_publications: list[tuple[int, Any]] = []
    for position, comment in enumerate(comments):
        body = comment.get("body")
        if not isinstance(body, str) or (MARKER not in body and SCHEMA not in body):
            continue  # neither the marker nor the schema name: not index-related
        payloads = extract_index_payloads(body)
        markers = publication_markers(body)
        if markers["malformed_headers"]:
            warnings.append(
                f"comment {comment.get('id')}: publication header revision exceeds"
                f" {MAX_HEADER_REVISION_DIGITS} digits (malformed explicit publication)"
            )
            invalid_publications.append((position, comment.get("id")))
            continue
        if not payloads:
            if not markers["is_publication"]:
                warnings.append(f"comment {comment.get('id')}: marker without {SCHEMA} JSON block")
            else:
                # Explicitly marked publication with no complete index JSON:
                # treat as a failed publication, never as prose.
                warnings.append(
                    f"comment {comment.get('id')}: marked index publication without a complete {SCHEMA} JSON block"
                )
                invalid_publications.append((position, comment.get("id")))
            continue
        if len(payloads) > 1:
            blockers.append(f"comment {comment.get('id')}: multiple index JSON blocks in one comment")
            invalid_publications.append((position, comment.get("id")))
            continue
        payload = payloads[0]
        if payload == UNCLOSED:
            warnings.append(f"comment {comment.get('id')}: index JSON fence is not closed (incomplete publication)")
        elif payload == MALFORMED:
            warnings.append(
                f"comment {comment.get('id')}: index JSON block is not strictly valid JSON"
                " (syntax, duplicate key or non-finite number)"
            )
        problems = validate_index(payload, authorities)
        headers = markers["header_revisions"]
        if not problems and headers and (len(set(headers)) > 1 or headers[0] != payload["revision"]):
            problems = [f"header revision(s) {headers} do not match payload revision {payload['revision']}"]
        if problems:
            warnings.extend(f"comment {comment.get('id')}: {p}" for p in problems)
            invalid_publications.append((position, comment.get("id")))
            continue
        candidates.append(
            {
                "comment_id": comment.get("id"),
                "position": position,
                "created_at": comment.get("created_at"),
                "author": _author(comment),
                "payload": payload,
            }
        )

    selected: dict[str, Any] | None = None
    if not candidates:
        blockers.append("no valid WORKER_QUEUE_INDEX_V1 comment found")
    else:
        by_revision: dict[int, list[dict[str, Any]]] = {}
        for cand in candidates:
            by_revision.setdefault(cand["payload"]["revision"], []).append(cand)
        for rev, group in sorted(by_revision.items()):
            bodies = {json.dumps(c["payload"], sort_keys=True) for c in group}
            if len(bodies) > 1:
                blockers.append(f"revision {rev} published with conflicting content")
        for prev, cur in zip(candidates, candidates[1:]):
            if cur["payload"]["revision"] < prev["payload"]["revision"]:
                blockers.append(
                    f"index comment {cur['comment_id']} revision {cur['payload']['revision']}"
                    f" follows revision {prev['payload']['revision']} (regression)"
                )
        max_rev = max(by_revision)
        selected = by_revision[max_rev][-1]
        later_invalid = [cid for pos, cid in invalid_publications if pos > selected["position"]]
        if later_invalid:
            blockers.append(
                "index publication(s) after the selected revision failed validation: "
                + ", ".join(str(c) for c in later_invalid)
            )

    # --- worker selection --------------------------------------------------
    queue: dict[str, Any] | None = None
    if selected is not None:
        payload = selected["payload"]
        workers = payload["workers"]
        blockers.extend(_issue_conflicts(workers))
        if expected_broadcast_head is not None and payload.get("broadcast_head") != expected_broadcast_head:
            blockers.append(
                f"index broadcast_head {payload.get('broadcast_head')!r} != verified head {expected_broadcast_head}"
            )
        if not isinstance(worker, str) or worker not in workers:
            blockers.append(f"worker identity {worker!r} not present in index (not inferred)")
        else:
            table = workers[worker]
            denied = sorted(
                {n for n in table.get("review_prs", []) if n in HARD_DENY_NUMBERS}
                | {i["issue"] for lane in QUEUE_LANES for i in table.get(lane, []) if i["issue"] in HARD_DENY_NUMBERS}
            )
            if denied:
                blockers.append(
                    "hard-deny number(s) present in worker queue: " + ", ".join(f"#{n}" for n in denied)
                )
            unknown = sorted(
                {i["state"] for lane in QUEUE_LANES for i in table.get(lane, []) if i["state"] not in KNOWN_STATES}
            )
            if unknown:
                warnings.append("unknown state value(s) treated as not ready: " + ", ".join(unknown))
            queue = {"review_prs": list(table.get("review_prs", []))}
            for lane in QUEUE_LANES:
                queue[lane] = [
                    {
                        "issue": item["issue"],
                        "index_state": item["state"],
                        "pointer_only": True,
                        "known_state": item["state"] in KNOWN_STATES,
                        "not_ready_by_index": item["state"] != READY_STATE,
                    }
                    for item in table.get(lane, [])
                ]

    status = STATUS_VERIFIED if not blockers else STATUS_UNVERIFIED
    return {
        "schema": "worker_queue_index_report_v1",
        "status": status,
        "worker": worker,
        "allowed_authorities": list(authorities),
        "source": {
            "fetched_comments": len(comments),
            "expected_comment_count": expected_comment_count,
            "last_comment_id": last_id,
            "index_comment_id": selected["comment_id"] if selected else None,
            "index_created_at": selected["created_at"] if selected else None,
            "index_author_login": selected["author"] if selected else None,
            "index_revision": selected["payload"]["revision"] if selected else None,
            "index_broadcast_head": selected["payload"].get("broadcast_head") if selected else None,
        },
        "queue": queue if status == STATUS_VERIFIED else None,
        "blockers": blockers,
        "warnings": warnings,
        "evidence_limits": list(EVIDENCE_LIMITS),
        "grants_authority": False,
        "ready_determination": "not_performed",
    }


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--comments", type=Path, required=True, help="JSON list of comment payloads")
    parser.add_argument("--worker", required=True, help="explicit worker identity, e.g. SORA_SCHEDULED")
    parser.add_argument("--expected-comment-count", type=int)
    parser.add_argument("--expected-last-comment-id", type=int)
    parser.add_argument("--expected-broadcast-head", type=int)
    parser.add_argument("--authority", action="append", dest="authorities")
    parser.add_argument("--output", type=Path)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        comments = strict_json_loads(args.comments.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"error: cannot read comments: {exc}", file=sys.stderr)
        return 2
    if not isinstance(comments, list) or not all(isinstance(c, dict) for c in comments):
        print("error: comments must be a JSON list of objects", file=sys.stderr)
        return 2
    report = build_report(
        comments,
        worker=args.worker,
        expected_comment_count=args.expected_comment_count,
        expected_last_comment_id=args.expected_last_comment_id,
        expected_broadcast_head=args.expected_broadcast_head,
        allowed_authorities=args.authorities or DEFAULT_AUTHORITIES,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0 if report["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":
    raise SystemExit(main())
