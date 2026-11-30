#!/usr/bin/env python3
"""Offline audit of individual implementation handoffs (Issue #1085).

AGENTS.md requires, before any edit, an explicit assignment, an applicable
implementation handoff with ``Autonomy: STANDARD``, exact allowed paths,
Acceptance Criteria, Non-goals, explicit YELLOW permissions and a state that is
not a hold.  This module checks a supplied handoff body (plus the optional
``WORKER_QUEUE_INDEX_V1`` pointer state for that Issue) and lists which of
those required items are missing, ambiguous or contradictory.

Contract:
- Input is local data only: ``{"issue": int, "body": str, "pointer_state":
  str | None}`` per handoff. No fetch, no GitHub write, inputs are not mutated.
- A field counts only when it is written as a field: a line that starts with
  the field name and a colon (``Autonomy: STANDARD``; list markers and
  ``**bold**`` are tolerated) or a Markdown heading followed by content. A
  mention inside a sentence, a quoted (``>``) line or a fenced code block is
  never a field, so an example or a quotation never grants anything.
- ``Autonomy`` is STANDARD only when its value starts with the word
  ``STANDARD`` and contains no negation (``not`` / ``no`` / ``never`` /
  ``revoked`` / ``ではない`` / ``なし`` / ``不可`` ...). A STANDARD value with a
  condition (``after`` / ``only`` / ``条件`` ...) is reported as conditional.
- Allowed paths must be exact repository-relative paths: globs (in any
  segment, with or without an extension), POSIX/Windows absolute paths
  (``/x``, ``C:/x``, ``C:\\x``), URIs and ``..`` segments are reported.
- An empty owner value (``担当:`` with nothing after it) is ``OWNER_MISSING``.
- ``Status`` is read as ``CURRENT [→ TARGET ...] [; otherwise FALLBACK]``. A
  transition target with a condition (``only after`` / ``条件`` ...) is future
  and ignored; an unconditional target becomes the current state. Two
  different states in the same position (``READY_FOR_IMPLEMENTATION / HOLD``)
  are ``STATUS_AMBIGUOUS`` and a negated non-hold state (``not
  READY_FOR_IMPLEMENTATION``) is ``STATUS_NEGATED``; a hold or in-progress
  state named anywhere in such an ambiguous value still wins.
- A fenced code block closes only on a fence of the same marker character
  and at least the same length; an unclosed fence hides the rest of the body.
- ``DEPENDENCY_HOLD`` / ``HOLD`` / ``BLOCKED`` and in-progress states
  (``IMPLEMENTING``, ``REVIEW_WAIT`` ...) are never treated as ready, whichever
  of the body or the pointer carries them; a disagreement between the two is
  reported as ``STATE_CONFLICT``.
- The result never claims READY: ``verified_ready`` is always ``False`` and a
  complete contract still requires a fresh preflight and ACK. This is an
  inventory of handoff text quality, not the #991 inventory count, and it
  grants no permission, Lease or dispatch.
- Issue #79 is hard deny and is reported as such.

Exit codes for the CLI: ``0`` every handoff is a complete (conditional)
contract, ``1`` gaps / holds / conflicts exist, ``2`` unreadable input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

from scripts.worker_queue_index_reader import strict_json_loads

RESULT_OK = "OK"
RESULT_PARTIAL = "PARTIAL"
RESULT_UNKNOWN = "UNKNOWN"

# Per-handoff verdicts.
CONTRACT_COMPLETE_CONDITIONAL = "CONTRACT_COMPLETE_CONDITIONAL"
INCOMPLETE = "INCOMPLETE"
HOLD = "HOLD"
IN_PROGRESS = "IN_PROGRESS"
CONFLICT = "CONFLICT"
HARD_DENY = "HARD_DENY"
VERDICTS = (CONTRACT_COMPLETE_CONDITIONAL, INCOMPLETE, HOLD, IN_PROGRESS, CONFLICT, HARD_DENY)

# Gap codes.
OWNER_MISSING = "OWNER_MISSING"
OWNER_MISMATCH = "OWNER_MISMATCH"
STATUS_MISSING = "STATUS_MISSING"
STATUS_UNRECOGNIZED = "STATUS_UNRECOGNIZED"
STATUS_AMBIGUOUS = "STATUS_AMBIGUOUS"
STATUS_NEGATED = "STATUS_NEGATED"
AUTONOMY_MISSING = "AUTONOMY_MISSING"
AUTONOMY_NOT_STANDARD = "AUTONOMY_NOT_STANDARD"
AUTONOMY_NEGATED = "AUTONOMY_NEGATED"
PATHS_MISSING = "PATHS_MISSING"
PATHS_EMPTY = "PATHS_EMPTY"
PATH_NOT_EXACT = "PATH_NOT_EXACT"
PATH_INVALID = "PATH_INVALID"
AC_MISSING = "AC_MISSING"
NON_GOALS_MISSING = "NON_GOALS_MISSING"
YELLOW_UNSPECIFIED = "YELLOW_UNSPECIFIED"
FIELD_CONFLICT = "FIELD_CONFLICT"
STATE_CONFLICT = "STATE_CONFLICT"
POINTER_STATE_UNRECOGNIZED = "POINTER_STATE_UNRECOGNIZED"
DUPLICATE_HANDOFF = "DUPLICATE_HANDOFF"
HARD_DENY_ISSUE = "HARD_DENY_ISSUE"

# Item-level input problems.
HANDOFFS_INVALID = "HANDOFFS_INVALID"
HANDOFF_INVALID = "HANDOFF_INVALID"

HARD_DENY_NUMBERS = frozenset({79})

HOLD_STATES = frozenset({"DEPENDENCY_HOLD", "HOLD", "BLOCKED", "OWNER_WAIT", "EXTERNAL_WAIT"})
IN_PROGRESS_STATES = frozenset(
    {
        "IMPLEMENTING",
        "EXECUTION_EVIDENCE",
        "PR_OPEN",
        "REVIEW_WAIT",
        "CI_WAIT",
        "REVISION_REQUIRED",
        "CONFLICT_RESOLUTION",
        "MERGE_READY",
        "MERGED",
    }
)
CONDITIONAL_STATES = frozenset({"READY_AFTER_PREFLIGHT", "CONDITIONAL", "ASSIGNED_PREFLIGHT", "DISPATCHED", "ACKED"})
READY_CLAIM_STATES = frozenset({"READY_FOR_IMPLEMENTATION"})
KNOWN_STATES = HOLD_STATES | IN_PROGRESS_STATES | CONDITIONAL_STATES | READY_CLAIM_STATES

EVIDENCE_LIMITS = (
    "handoff text only: live Issue/PR state, main, owner/path conflicts and dependencies were not fetched",
    "comment author identity is not authenticated",
    "a complete contract is not a READY determination and grants no permission, Lease or dispatch",
)

_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_LIST_MARKER_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_FIELD_RE = re.compile(r"^([^:：]{1,60}?)\s*[:：]\s*(.*)$")
_STATE_TOKEN_RE = re.compile(r"[A-Z][A-Z_]{2,}")
_NEGATION_RE = re.compile(
    r"\b(?:not|no|never|without|revoked|withheld|denied|suspended|none)\b|n't|ではない|でない|じゃない|なし|無し|不可|禁止|取り消|取消|停止|付与しない|与えない",
    re.IGNORECASE,
)
_CONDITION_RE = re.compile(r"\b(?:after|only|once|until|unless|if|when|conditional)\b|条件|後|のみ|まで", re.IGNORECASE)
_YELLOW_NONE_RE = re.compile(r"^(?:none|no|n/a|なし|無し)\b", re.IGNORECASE)
_PATH_TOKEN_RE = re.compile(r"[^\s`'\"(),;、。]+")
_TRANSITION_RE = re.compile(r"\s*(?:→|->|⇒|=>)\s*")
_FALLBACK_RE = re.compile(r"\b(?:otherwise|else)\b|それ以外|そうでなければ|失敗時", re.IGNORECASE)
_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:")
_BOLD_KEY_RE = re.compile(r"^\*\*([^*]{1,60}?)\*\*")
_FILE_LIKE_RE = re.compile(r"^[\w-]{2,}\.[A-Za-z0-9]{1,8}$")
_GLOB_SEGMENT_RE = re.compile(r"[*?\[\]{}]")
_SEGMENT_FILE_RE = re.compile(r"^[\w-][\w.-]*\.[A-Za-z0-9]{1,8}$")


def _field_kind(key: str) -> str | None:
    norm = re.sub(r"\s+", " ", key.replace("*", "").replace("_", " ").strip()).lower()
    if not norm:
        return None
    if norm in {"担当", "owner", "implementation owner", "single implementation owner"}:
        return "owner"
    if norm in {"status", "state", "状態"}:
        return "status"
    if norm == "autonomy":
        return "autonomy"
    if norm in {"acceptance criteria", "ac", "受入条件", "受け入れ条件"}:
        return "ac"
    if norm.replace("-", " ") in {"non goals", "nongoals", "非目標", "non goal"}:
        return "non_goals"
    if norm.startswith("yellow"):
        return "yellow"
    if ("path" in norm and (norm.startswith("scope") or norm.startswith("allowed") or norm.startswith("exact"))) or norm in {
        "paths",
        "allowed paths",
        "scope paths",
    }:
        return "paths"
    return None


def _clean(line: str) -> str:
    # Only a bold field key (``**担当:**`` / ``**Status**:``) is unwrapped; a
    # ``**`` inside a value such as ``scripts/**`` is kept so that a glob is
    # never turned into a broader directory path.
    text = _LIST_MARKER_RE.sub("", line, count=1).strip()
    return _BOLD_KEY_RE.sub(r"\1", text, count=1).strip()


def parse_fields(body: str) -> dict[str, list[str]]:
    """Return recognized fields -> list of values (one per occurrence).

    Lines inside fenced code blocks and quoted (``>``) lines are ignored.
    """

    fields: dict[str, list[str]] = {}
    current: list[str] | None = None
    current_kind: str | None = None
    heading_mode = False
    fence: str | None = None  # opening marker, e.g. "```" or "~~~~"

    def close() -> None:
        nonlocal current, current_kind
        if current_kind is not None and current is not None:
            fields.setdefault(current_kind, []).append(" ".join(part for part in current if part).strip())
        current, current_kind = None, None

    for raw in body.splitlines():
        fence_match = _FENCE_RE.match(raw)
        if fence is not None:
            # Only a fence of the same character, at least as long, with
            # nothing after it closes the block (CommonMark).
            if (
                fence_match
                and fence_match.group(1)[0] == fence[0]
                and len(fence_match.group(1)) >= len(fence)
                and not fence_match.group(2).strip()
            ):
                fence = None
            continue
        if fence_match:
            close()
            fence = fence_match.group(1)
            continue
        if raw.lstrip().startswith(">"):
            continue
        heading = _HEADING_RE.match(raw)
        if heading:
            close()
            kind = _field_kind(heading.group(1).rstrip(":："))
            heading_mode = kind is not None
            if kind is not None:
                current_kind, current = kind, []
            continue
        if not raw.strip():
            continue
        is_list = bool(_LIST_MARKER_RE.match(raw))
        text = _clean(raw)
        match = _FIELD_RE.match(text)
        kind = _field_kind(match.group(1)) if match else None
        if kind is not None:
            close()
            heading_mode = False
            current_kind, current = kind, [match.group(2).strip()]
            continue
        if current is not None and (heading_mode or is_list or raw[:1].isspace()):
            current.append(text)
            continue
        # Any other line ends a colon field (a heading field keeps collecting).
        if not heading_mode:
            close()
    close()
    return fields


def _known_states(text: str) -> list[str]:
    seen: list[str] = []
    for token in _STATE_TOKEN_RE.findall(text):
        if token in KNOWN_STATES and token not in seen:
            seen.append(token)
    return seen


def _status_state(text: str) -> tuple[str | None, list[str], str | None]:
    """Return (current state, every state named, gap code or None).

    ``CURRENT [→ TARGET ...] [; otherwise FALLBACK]``: a conditional target is
    future, an unconditional one is the new current state, the fallback clause
    is ignored. Anything else naming two states in one position is ambiguous.
    """

    named = _known_states(text)
    fallback = _FALLBACK_RE.search(text)
    primary = text[: fallback.start()] if fallback else text
    segments = _TRANSITION_RE.split(primary)
    current: str | None = None
    for position, segment in enumerate(segments):
        states = _known_states(segment)
        if not states:
            if position == 0 and len(segments) > 1 and _known_states(primary):
                return None, named, STATUS_AMBIGUOUS
            continue
        if len(states) > 1:
            return None, named, STATUS_AMBIGUOUS
        state = states[0]
        if position == 0:
            if state not in HOLD_STATES | IN_PROGRESS_STATES and _NEGATION_RE.search(segment):
                return None, named, STATUS_NEGATED
            current = state
        elif not _CONDITION_RE.search(segment):
            current = state
    if current is None:
        return None, named, (STATUS_AMBIGUOUS if named else None)
    return current, named, None


def _state_class(state: str | None) -> str | None:
    if state is None:
        return None
    if state in HOLD_STATES:
        return HOLD
    if state in IN_PROGRESS_STATES:
        return IN_PROGRESS
    return "CONDITIONAL"


def _paths(value: str) -> tuple[list[str], list[dict[str, str]]]:
    paths: list[str] = []
    gaps: list[dict[str, str]] = []
    for token in _PATH_TOKEN_RE.findall(value):
        token = token.rstrip(".:")
        if not token:
            continue
        # A path names a file (last segment has an extension) or a directory
        # (trailing slash); prose such as "owner/path" is not a path.
        last = token.rstrip("/").rsplit("/", 1)[-1]
        if token.startswith(("http://", "https://")) or token.startswith("#"):
            continue
        # Windows absolute / backslash paths are never repository-relative.
        if _WINDOWS_ABS_RE.match(token) or "\\" in token:
            gaps.append({"gap": PATH_INVALID, "path": token})
            continue
        # A glob anywhere in a path-like token is never exact, even when the
        # last segment has no extension (``scripts/*/foo``).
        if _GLOB_SEGMENT_RE.search(token) and ("/" in token or "." in token):
            gaps.append({"gap": PATH_NOT_EXACT, "path": token})
            continue
        is_dir = token.endswith("/") and bool(token.rstrip("/"))
        file_re = _SEGMENT_FILE_RE if "/" in token else _FILE_LIKE_RE
        if not (is_dir or file_re.match(last) or _GLOB_SEGMENT_RE.search(last)):
            continue
        if (
            token.startswith(("/", "~"))
            or _WINDOWS_ABS_RE.match(token)
            or ":" in token
            or ".." in token.split("/")
            or "\\" in token
        ):
            gaps.append({"gap": PATH_INVALID, "path": token})
            continue
        if token not in paths:
            paths.append(token)
    return paths, gaps


def _single(fields: dict[str, list[str]], kind: str, gaps: list[dict[str, Any]]) -> str | None:
    values = fields.get(kind)
    if not values:
        return None
    distinct = sorted(set(values))
    if len(distinct) > 1:
        gaps.append({"gap": FIELD_CONFLICT, "field": kind, "values": distinct})
        return None
    return distinct[0]


def audit_handoff(
    *, issue: Any, body: Any, pointer_state: Any = None, expected_worker: str | None = None
) -> dict[str, Any]:
    """Audit one handoff body (and optional queue pointer state)."""

    gaps: list[dict[str, Any]] = []
    text = body if isinstance(body, str) else ""
    fields = parse_fields(text)

    owner = _single(fields, "owner", gaps)
    if owner is not None and not owner.strip():
        owner = None
        # An empty "担当:" names nobody, with or without an expected worker.
        gaps.append({"gap": OWNER_MISSING})
    elif owner is None and "owner" not in fields:
        gaps.append({"gap": OWNER_MISSING})
    elif owner is not None and expected_worker:
        pattern = rf"(?<![A-Za-z0-9_]){re.escape(expected_worker)}(?![A-Za-z0-9_])"
        if not re.search(pattern, owner):
            gaps.append({"gap": OWNER_MISMATCH, "expected": expected_worker, "owner": owner})

    autonomy_value = _single(fields, "autonomy", gaps)
    autonomy_standard = False
    autonomy_conditional = False
    if autonomy_value is None and "autonomy" not in fields:
        gaps.append({"gap": AUTONOMY_MISSING})
    elif autonomy_value is not None:
        words = autonomy_value.split()
        if not words or words[0].rstrip(".,;:") != "STANDARD":
            gaps.append({"gap": AUTONOMY_NOT_STANDARD, "value": autonomy_value})
        elif _NEGATION_RE.search(autonomy_value):
            gaps.append({"gap": AUTONOMY_NEGATED, "value": autonomy_value})
        else:
            autonomy_standard = True
            autonomy_conditional = bool(_CONDITION_RE.search(autonomy_value))

    status_value = _single(fields, "status", gaps)
    body_state: str | None = None
    ambiguous_states: list[str] = []
    if status_value is None and "status" not in fields:
        gaps.append({"gap": STATUS_MISSING})
    elif status_value is not None:
        body_state, named_states, status_gap = _status_state(status_value)
        if status_gap is not None:
            gaps.append({"gap": status_gap, "value": status_value, "states": named_states})
            if status_gap == STATUS_AMBIGUOUS:
                ambiguous_states = named_states
        elif body_state is None:
            gaps.append({"gap": STATUS_UNRECOGNIZED, "value": status_value})

    path_value = _single(fields, "paths", gaps)
    allowed_paths: list[str] = []
    if path_value is None and "paths" not in fields:
        gaps.append({"gap": PATHS_MISSING})
    elif path_value is not None:
        allowed_paths, path_gaps = _paths(path_value)
        gaps.extend(path_gaps)
        if not allowed_paths and not path_gaps:
            gaps.append({"gap": PATHS_EMPTY})

    if not any(value.strip() for value in fields.get("ac", [])):
        gaps.append({"gap": AC_MISSING})
    if not any(value.strip() for value in fields.get("non_goals", [])):
        gaps.append({"gap": NON_GOALS_MISSING})

    yellow_values = [value for value in fields.get("yellow", []) if value.strip()]
    yellow: str | None
    if not yellow_values:
        yellow = None
        gaps.append({"gap": YELLOW_UNSPECIFIED})
    else:
        yellow = "NONE" if all(_YELLOW_NONE_RE.match(v.strip()) for v in yellow_values) else "EXPLICIT"

    pointer: str | None = None
    if pointer_state is not None:
        if isinstance(pointer_state, str) and pointer_state in KNOWN_STATES:
            pointer = pointer_state
        else:
            gaps.append({"gap": POINTER_STATE_UNRECOGNIZED, "value": repr(pointer_state)})

    classes = {cls for cls in (_state_class(body_state), _state_class(pointer)) if cls}
    # A hold / in-progress state named in an ambiguous status still restricts.
    classes |= {cls for cls in map(_state_class, ambiguous_states) if cls in (HOLD, IN_PROGRESS)}
    if body_state and pointer and _state_class(body_state) != _state_class(pointer):
        gaps.append({"gap": STATE_CONFLICT, "body_state": body_state, "pointer_state": pointer})

    hard_deny = isinstance(issue, int) and not isinstance(issue, bool) and issue in HARD_DENY_NUMBERS
    if hard_deny:
        gaps.append({"gap": HARD_DENY_ISSUE})

    if hard_deny:
        verdict = HARD_DENY
    elif HOLD in classes:
        verdict = HOLD
    elif IN_PROGRESS in classes:
        verdict = IN_PROGRESS
    elif any(gap["gap"] in (FIELD_CONFLICT, STATE_CONFLICT, STATUS_AMBIGUOUS) for gap in gaps):
        verdict = CONFLICT
    elif gaps:
        verdict = INCOMPLETE
    else:
        verdict = CONTRACT_COMPLETE_CONDITIONAL

    return {
        "issue": issue,
        "verdict": verdict,
        "verified_ready": False,
        "requires_fresh_preflight_and_ack": True,
        "owner": owner,
        "autonomy_standard": autonomy_standard,
        "autonomy_conditional": autonomy_conditional,
        "body_state": body_state,
        "pointer_state": pointer,
        "allowed_paths": allowed_paths,
        "yellow_permissions": yellow,
        "gaps": gaps,
    }


def audit_handoffs(handoffs: Any, *, expected_worker: str | None = None) -> dict[str, Any]:
    """Audit a list of handoffs; duplicates of one Issue are reported, never merged."""

    result: dict[str, Any] = {"display_only": True, "evidence_limits": list(EVIDENCE_LIMITS)}
    if not isinstance(handoffs, (list, tuple)):
        result.update(
            {
                "result_status": RESULT_UNKNOWN,
                "problems": [{"problem": HANDOFFS_INVALID, "detail": "handoffs must be an array"}],
                "handoffs": [],
                "counts": {verdict: 0 for verdict in VERDICTS},
            }
        )
        return result

    problems: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    for index, item in enumerate(handoffs):
        if not isinstance(item, Mapping):
            problems.append({"index": index, "problem": HANDOFF_INVALID, "detail": "handoff must be an object"})
            continue
        issue = item.get("issue")
        if not (isinstance(issue, int) and not isinstance(issue, bool) and issue > 0):
            problems.append({"index": index, "problem": HANDOFF_INVALID, "detail": "issue must be a positive integer"})
            continue
        if not isinstance(item.get("body"), str):
            problems.append({"index": index, "issue": issue, "problem": HANDOFF_INVALID, "detail": "body must be a string"})
            continue
        entries.append(
            audit_handoff(
                issue=issue,
                body=item["body"],
                pointer_state=item.get("pointer_state"),
                expected_worker=expected_worker,
            )
        )

    per_issue = Counter(entry["issue"] for entry in entries)
    for entry in entries:
        if per_issue[entry["issue"]] > 1:
            entry["gaps"].append({"gap": DUPLICATE_HANDOFF, "count": per_issue[entry["issue"]]})
            if entry["verdict"] in (CONTRACT_COMPLETE_CONDITIONAL, INCOMPLETE):
                entry["verdict"] = CONFLICT

    entries.sort(key=lambda entry: entry["issue"])
    counts = Counter(entry["verdict"] for entry in entries)
    all_complete = bool(entries) and counts.get(CONTRACT_COMPLETE_CONDITIONAL, 0) == len(entries)
    result.update(
        {
            "result_status": RESULT_OK if (all_complete and not problems) else RESULT_PARTIAL,
            "problems": problems,
            "handoffs": entries,
            "counts": {verdict: counts.get(verdict, 0) for verdict in VERDICTS},
        }
    )
    if not entries:
        result["result_status"] = RESULT_UNKNOWN
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", help="local JSON: a list of handoffs or {\"handoffs\": [...]}")
    parser.add_argument("--worker", default=None, help="expected worker identity (exact, case-sensitive)")
    args = parser.parse_args(argv)
    try:
        payload = strict_json_loads(Path(args.input).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        print(json.dumps({"result_status": RESULT_UNKNOWN, "error": str(exc)}, ensure_ascii=False))
        return 2
    handoffs = payload.get("handoffs") if isinstance(payload, Mapping) else payload
    if not isinstance(handoffs, list):
        # Missing or non-array handoffs: the input itself is unreadable, not a gap.
        print(json.dumps({"result_status": RESULT_UNKNOWN, "error": "handoffs must be an array"}, ensure_ascii=False))
        return 2
    report = audit_handoffs(handoffs, expected_worker=args.worker)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["result_status"] == RESULT_OK else 1


__all__ = ["audit_handoff", "audit_handoffs", "parse_fields"]


if __name__ == "__main__":
    sys.exit(main())
