"""Investment hypothesis files and their observation ledger (#130 H-A).

担当: 🪐ソラ

Read-only and offline. Two stores are joined here, nothing new is invented:

* hypotheses: ``data/research/hypotheses/<hypothesis_id>.json`` following
  ``data/contracts/investment-hypothesis-v1.schema.json`` (one file per
  hypothesis; a hypothesis may name several securities or none).
* observations: the existing Evidence Provenance ledger
  (``scripts.evidence_provenance``, ``evidence-provenance-v1``) stored at
  ``data/research/evidence/ledger-v1.json``. An observation is a lineage edge
  ``SUPPORTS`` / ``CHALLENGES`` / ``INVALIDATES`` from a source or fact to a
  hypothesis id.

Rules enforced here:

* An observation whose source has no http(s) URL (``canonical_ref``) is
  rejected and never enters the ledger.
* An observation pointing to a hypothesis id that has no file stops the check.
* Per-security summaries list each hypothesis separately; nothing is summed or
  netted across hypotheses, so good news for one cannot hide another's
  deterioration.

Values that cannot be recovered from the original material stay ``null``
(UNKNOWN). No personal holdings or trades, no thesis verdict and no
BUY/SELL/HOLD output.

Contract notes (#130 H-B1):

* ``invalidation_conditions`` needs at least one entry. A hypothesis that
  cannot be shown wrong does not enter the ledger.
* An empty ``leading_indicators`` / ``must_happen`` means "not set yet"
  (UNKNOWN), never "nothing to watch"; the read model lists it in
  ``incomplete_fields``.

Hypothesis status read model (#130 H-B1, ``build_hypothesis_status``), the
input for the company page / morning cockpit (H-B2). Top-level keys are
``STATUS_KEYS`` and each row has exactly ``STATUS_ROW_KEYS``:

* ``latest_observation_date``: newest publication date (as_of's timezone) of
  the evidence counted for that hypothesis, or ``null`` when there is none.
* ``evidence_age_days``: days from that date to as_of, ``null`` without one.
* ``next_check_date``: earliest ``checkpoints`` entry written as a
  ``YYYY-MM-DD`` date on or after as_of; ``null`` otherwise (free-text
  checkpoints are never turned into dates).
* ``incomplete_fields``: fields that are empty lists or ``null`` (UNKNOWN).

Rows are per hypothesis and are never summed or netted.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from scripts.evidence_provenance import ProvenanceLedger, ProvenanceValidationError
from scripts.thesis_evidence_delta import build_thesis_evidence_delta

ROOT = Path(__file__).resolve().parents[1]
HYPOTHESES_DIR = ROOT / "data" / "research" / "hypotheses"
LEDGER_PATH = ROOT / "data" / "research" / "evidence" / "ledger-v1.json"

SCHEMA = "investment-hypothesis-v1"
HYPOTHESIS_ID_RE = re.compile(r"^hyp-[a-z0-9]+(-[a-z0-9]+)*$")
SECURITY_CODE_RE = re.compile(r"^[0-9][0-9A-Z]{3}$")
STRICT_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
STATUSES = {"ACTIVE", "PAUSED", "INVALIDATED", "RETIRED", "UNKNOWN"}
OBSERVATION_RELATIONS = {"SUPPORTS", "CHALLENGES", "INVALIDATES"}
REQUIRED = (
    "schema", "hypothesis_id", "version", "discovery", "statement", "leading_indicators",
    "must_happen", "invalidation_conditions", "time_horizon", "status", "security_codes",
)
OPTIONAL = ("checkpoints", "source_refs", "derived_from", "revision_log", "owner_summary")
# #1875 (#1867 D13): a short summary for 👑Owner, written by Research. Display is a separate slice.
OWNER_SUMMARY_REQUIRED = ("conclusion", "caution", "next_check")
OWNER_SUMMARY_OPTIONAL = ("tailwind",)
OWNER_SUMMARY_MAX_CHARS = 60  # code points, counted after stripping surrounding whitespace
# the characters str.splitlines() breaks on; none may appear anywhere in an owner_summary value
LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"
DISCOVERY_FIELDS = ("by", "at", "origin_ref", "why_now")
STATUS_SCHEMA = "investment_hypothesis_status_v1"
STATUS_KEYS = ("schema", "status", "reason", "as_of", "securities", "unlinked", "disclaimer")
STATUS_ROW_KEYS = (
    "hypothesis_id", "version", "status", "evidence_state", "supporting", "contradicting",
    "latest_observation_date", "evidence_age_days", "next_check_date", "incomplete_fields",
)
UNKNOWN_IF_EMPTY = ("leading_indicators", "must_happen")
UNKNOWN_IF_NULL = ("time_horizon", "discovery.by", "discovery.at", "discovery.origin_ref", "discovery.why_now")
DISCLAIMER = ("Lists observations already classified by people or Research, per hypothesis; "
              "it does not judge whether a hypothesis is right and is not an investment recommendation.")


class HypothesisValidationError(ValueError):
    """A hypothesis file or an observation violates the H-A contract."""


def _text(value: Any, field: str, *, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value.strip():
        raise HypothesisValidationError(f"{field} must be a non-empty string" + (" or null" if nullable else ""))
    return value


def _text_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list):
        raise HypothesisValidationError(f"{field} must be a list")
    for i, item in enumerate(value):
        _text(item, f"{field}[{i}]")
    return list(value)


def _date(value: Any, field: str, *, nullable: bool = False) -> str | None:
    text = _text(value, field, nullable=nullable)
    if text is None:
        return None
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise HypothesisValidationError(f"{field} must be YYYY-MM-DD") from exc
    return text


def _version(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise HypothesisValidationError(f"{field} must be an integer >= 1")
    return value


def _owner_summary(value: Any) -> None:
    if not isinstance(value, dict):
        raise HypothesisValidationError("owner_summary must be an object")
    missing = [key for key in OWNER_SUMMARY_REQUIRED if key not in value]
    if missing:
        raise HypothesisValidationError("owner_summary is missing required fields: " + ", ".join(missing))
    unknown = sorted(set(value) - set(OWNER_SUMMARY_REQUIRED) - set(OWNER_SUMMARY_OPTIONAL))
    if unknown:
        raise HypothesisValidationError("owner_summary has unsupported fields: " + ", ".join(unknown))
    for key, text in value.items():
        field = f"owner_summary.{key}"
        if not isinstance(text, str):
            raise HypothesisValidationError(f"{field} must be a string")
        if any(ch in LINE_BREAKS for ch in text):
            raise HypothesisValidationError(f"{field} must be a single line (no line breaks)")
        length = len(text.strip())
        if not 1 <= length <= OWNER_SUMMARY_MAX_CHARS:
            raise HypothesisValidationError(
                f"{field} must be 1-{OWNER_SUMMARY_MAX_CHARS} characters after trimming spaces (got {length})")


def validate_hypothesis(raw: Any) -> dict[str, Any]:
    """Validate one hypothesis object against investment-hypothesis-v1. Returns it unchanged."""
    if not isinstance(raw, dict):
        raise HypothesisValidationError("hypothesis must be an object")
    missing = [key for key in REQUIRED if key not in raw]
    if missing:
        raise HypothesisValidationError("missing required fields: " + ", ".join(missing))
    unknown = sorted(set(raw) - set(REQUIRED) - set(OPTIONAL))
    if unknown:
        raise HypothesisValidationError("unsupported fields: " + ", ".join(unknown))
    if raw["schema"] != SCHEMA:
        raise HypothesisValidationError(f"schema must be {SCHEMA}")
    hid = raw["hypothesis_id"]
    if not isinstance(hid, str) or len(hid) > 96 or not HYPOTHESIS_ID_RE.match(hid):
        raise HypothesisValidationError(f"hypothesis_id is not a valid id: {hid!r}")
    _version(raw["version"], "version")

    discovery = raw["discovery"]
    if not isinstance(discovery, dict):
        raise HypothesisValidationError("discovery must be an object")
    if set(discovery) != set(DISCOVERY_FIELDS):
        raise HypothesisValidationError("discovery must have exactly: " + ", ".join(DISCOVERY_FIELDS)
                                        + " (use null when unknown)")
    _text(discovery["by"], "discovery.by", nullable=True)
    _date(discovery["at"], "discovery.at", nullable=True)
    _text(discovery["origin_ref"], "discovery.origin_ref", nullable=True)
    _text(discovery["why_now"], "discovery.why_now", nullable=True)

    _text(raw["statement"], "statement")
    for field in ("leading_indicators", "must_happen", "invalidation_conditions"):
        _text_list(raw[field], field)
    if not raw["invalidation_conditions"]:
        raise HypothesisValidationError("invalidation_conditions must have at least one entry "
                                        "(a hypothesis without one cannot be shown wrong)")
    _text(raw["time_horizon"], "time_horizon", nullable=True)
    if raw["status"] not in STATUSES:
        raise HypothesisValidationError(f"status must be one of {sorted(STATUSES)}")
    codes = raw["security_codes"]
    if not isinstance(codes, list) or not all(isinstance(c, str) and SECURITY_CODE_RE.match(c) for c in codes):
        raise HypothesisValidationError("security_codes must be a list of 4-character security codes")
    if len(set(codes)) != len(codes):
        raise HypothesisValidationError("security_codes must be unique")

    for field in ("checkpoints", "source_refs"):
        if field in raw:
            _text_list(raw[field], field)
    if "derived_from" in raw:
        _text(raw["derived_from"], "derived_from", nullable=True)
    if "revision_log" in raw:
        log = raw["revision_log"]
        if not isinstance(log, list):
            raise HypothesisValidationError("revision_log must be a list")
        for i, entry in enumerate(log):
            if not isinstance(entry, dict) or set(entry) != {"version", "at", "by", "note"}:
                raise HypothesisValidationError(f"revision_log[{i}] must have exactly version, at, by, note")
            _version(entry["version"], f"revision_log[{i}].version")
            _date(entry["at"], f"revision_log[{i}].at")
            _text(entry["by"], f"revision_log[{i}].by")
            _text(entry["note"], f"revision_log[{i}].note")
    if "owner_summary" in raw:
        _owner_summary(raw["owner_summary"])
    return raw


def load_hypotheses(directory: Path | str = HYPOTHESES_DIR) -> dict[str, dict[str, Any]]:
    """Load and validate every ``*.json`` in ``directory``; file name must be ``<hypothesis_id>.json``."""
    base = Path(directory)
    result: dict[str, dict[str, Any]] = {}
    if not base.is_dir():
        return result
    for path in sorted(base.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise HypothesisValidationError(f"{path.name}: invalid JSON: {exc}") from exc
        try:
            validate_hypothesis(raw)
        except HypothesisValidationError as exc:
            raise HypothesisValidationError(f"{path.name}: {exc}") from exc
        hid = raw["hypothesis_id"]
        if path.stem != hid:
            raise HypothesisValidationError(f"{path.name}: file name must be {hid}.json")
        result[hid] = raw  # file names are unique, so ids are unique too
    return result


def _is_url(value: Any) -> bool:
    return isinstance(value, str) and re.match(r"^https?://[^\s/]+\S*$", value) is not None


def check_ledger(ledger: Any, hypotheses: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Validate the ledger against the provenance contract and the known hypotheses.

    Raises HypothesisValidationError when an observation has no source URL or
    points to a hypothesis id without a file. Returns counts on success.
    """
    if not isinstance(ledger, dict):
        raise HypothesisValidationError("ledger must be an object")
    if ledger.get("schema_version") != 1:
        raise HypothesisValidationError("ledger schema_version must be 1")
    unknown = sorted(set(ledger) - {"schema_version", "sources", "facts", "edges"})
    if unknown:
        raise HypothesisValidationError("ledger has unsupported fields: " + ", ".join(unknown))
    parts = {}
    for key in ("sources", "facts", "edges"):
        value = ledger.get(key)
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise HypothesisValidationError(f"ledger {key} must be a list of objects")
        parts[key] = value
    registry = ProvenanceLedger()
    try:
        registry.ingest(**parts)
    except (ProvenanceValidationError, TypeError, ValueError, OverflowError) as exc:
        raise HypothesisValidationError(f"ledger failed provenance validation: {exc}") from exc
    data = registry.to_dict()
    sources = {s["source_id"]: s for s in data["sources"]}
    fact_source = {f["fact_id"]: f["source_id"] for f in data["facts"]}

    observations = 0
    for edge in data["edges"]:
        if edge["relation"] not in OBSERVATION_RELATIONS:
            continue
        observations += 1
        if edge["to"] not in hypotheses:
            raise HypothesisValidationError(
                f"observation {edge['edge_id']} points to unknown hypothesis_id: {edge['to']}")
        sid = edge["from"] if edge["from"] in sources else fact_source.get(edge["from"])
        if sid is None or not _is_url(sources[sid]["canonical_ref"]):
            raise HypothesisValidationError(
                f"observation {edge['edge_id']} has no evidence URL (source canonical_ref must be http(s))")
    return {"sources": len(data["sources"]), "facts": len(data["facts"]),
            "edges": len(data["edges"]), "observations": observations}


def add_observation(
    ledger: Mapping[str, Any],
    hypotheses: Mapping[str, Mapping[str, Any]],
    *,
    source: Mapping[str, Any],
    edge: Mapping[str, Any],
    facts: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Return a new ledger payload with one observation added; the input is not mutated.

    The observation is rejected (nothing is added) when its source has no
    http(s) URL, its edge is not SUPPORTS/CHALLENGES/INVALIDATES, or its
    hypothesis id has no file.
    """
    if not _is_url(source.get("canonical_ref")):
        raise HypothesisValidationError("observation rejected: source canonical_ref must be an http(s) URL")
    if str(edge.get("relation", "")).upper() not in OBSERVATION_RELATIONS:
        raise HypothesisValidationError("observation edge must be SUPPORTS, CHALLENGES or INVALIDATES")
    if edge.get("to") not in hypotheses:
        raise HypothesisValidationError(f"observation rejected: unknown hypothesis_id: {edge.get('to')}")
    check_ledger(ledger, hypotheses)
    registry = ProvenanceLedger()
    try:
        registry.ingest(sources=[*ledger["sources"], source], facts=[*ledger["facts"], *facts],
                        edges=[*ledger["edges"], edge])
    except (ProvenanceValidationError, TypeError, ValueError, OverflowError) as exc:
        raise HypothesisValidationError(f"observation rejected: {exc}") from exc
    updated = registry.to_dict()
    check_ledger(updated, hypotheses)
    return updated


def summarize_by_security(
    ledger: Any, hypotheses: Mapping[str, Mapping[str, Any]], *, as_of: Any = None
) -> dict[str, Any]:
    """Per security, list each hypothesis with its own evidence state. Never sums across hypotheses."""
    counts = check_ledger(ledger, hypotheses)
    if not hypotheses:
        return {"schema": "investment_hypothesis_summary_v1", "status": "OK", "as_of": None, "ledger": counts,
                "securities": {}, "unlinked": [], "disclaimer": DISCLAIMER}
    delta = build_thesis_evidence_delta(ledger, hypothesis_ids=sorted(hypotheses), as_of=as_of)
    if delta["status"] != "OK":
        return {"schema": "investment_hypothesis_summary_v1", "status": "UNKNOWN", "reason": delta["reason"],
                "ledger": counts, "securities": {}, "unlinked": [], "disclaimer": DISCLAIMER}
    by_id = {row["hypothesis_id"]: row for row in delta["hypotheses"]}
    securities: dict[str, list[dict[str, Any]]] = {}
    unlinked: list[dict[str, Any]] = []
    for hid in sorted(hypotheses):
        row = by_id[hid]
        entry = {
            "hypothesis_id": hid,
            "version": hypotheses[hid]["version"],
            "status": hypotheses[hid]["status"],
            "evidence_state": row["state"],
            "supporting": len(row["supporting"]),
            "contradicting": len(row["contradicting"]),
            "conflicting_articles": len(row["conflicting_articles"]),
        }
        codes = hypotheses[hid]["security_codes"]
        if not codes:
            unlinked.append(entry)
        for code in codes:
            securities.setdefault(code, []).append(dict(entry))
    return {
        "schema": "investment_hypothesis_summary_v1",
        "status": "OK",
        "as_of": delta["as_of"],
        "ledger": counts,
        "securities": {code: securities[code] for code in sorted(securities)},
        "unlinked": unlinked,
        "disclaimer": DISCLAIMER,
    }


def _as_of_instant(value: Any) -> datetime:
    if isinstance(value, datetime):
        instant = value
    elif isinstance(value, str):
        try:
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HypothesisValidationError("as_of must be a timezone-aware ISO-8601 instant") from exc
    else:
        raise HypothesisValidationError("as_of must be a timezone-aware ISO-8601 instant")
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise HypothesisValidationError("as_of must be a timezone-aware ISO-8601 instant")
    return instant


def incomplete_fields(hypothesis: Mapping[str, Any]) -> list[str]:
    """Fields left UNKNOWN in a hypothesis: empty lists in UNKNOWN_IF_EMPTY, null in UNKNOWN_IF_NULL."""
    missing = [field for field in UNKNOWN_IF_EMPTY if not hypothesis[field]]
    for field in UNKNOWN_IF_NULL:
        value: Any = hypothesis
        for part in field.split("."):
            value = value[part]
        if value is None:
            missing.append(field)
    return missing


def _next_check_date(hypothesis: Mapping[str, Any], today: date) -> str | None:
    dates = []
    for entry in hypothesis.get("checkpoints", []):
        # Only an exact YYYY-MM-DD counts (#130 H-B2, ❤️レイ P3-1); strptime alone accepts "2026-1-5".
        if not STRICT_DATE_RE.fullmatch(entry):
            continue
        try:
            parsed = date.fromisoformat(entry)
        except ValueError:
            continue  # free text such as "FY2027 Q2 earnings" is not a date and is not guessed into one
        if parsed >= today:
            dates.append(parsed)
    return min(dates).isoformat() if dates else None


def build_hypothesis_status(
    ledger: Any, hypotheses: Mapping[str, Mapping[str, Any]], *, as_of: Any
) -> dict[str, Any]:
    """Per security, one row per hypothesis with its evidence freshness (#130 H-B1).

    ``as_of`` is a timezone-aware instant; evidence published, observed or
    classified after it is not counted (point-in-time, via
    ``build_thesis_evidence_delta``). Raises HypothesisValidationError on a
    bad ledger, like ``check_ledger``. Never sums or nets across hypotheses.
    """
    instant = _as_of_instant(as_of)
    today = instant.date()

    def result(status: str, reason: str | None, securities: dict, unlinked: list) -> dict[str, Any]:
        return {"schema": STATUS_SCHEMA, "status": status, "reason": reason, "as_of": instant.isoformat(),
                "securities": securities, "unlinked": unlinked, "disclaimer": DISCLAIMER}

    check_ledger(ledger, hypotheses)
    if not hypotheses:
        return result("OK", None, {}, [])
    delta = build_thesis_evidence_delta(ledger, hypothesis_ids=sorted(hypotheses), as_of=instant.isoformat())
    if delta["status"] != "OK":
        return result("UNKNOWN", delta["reason"], {}, [])
    by_id = {row["hypothesis_id"]: row for row in delta["hypotheses"]}
    securities: dict[str, list[dict[str, Any]]] = {}
    unlinked: list[dict[str, Any]] = []
    for hid in sorted(hypotheses):
        hyp, row = hypotheses[hid], by_id[hid]
        published = [datetime.fromisoformat(item["published_at"].replace("Z", "+00:00")).astimezone(instant.tzinfo)
                     for item in (*row["supporting"], *row["contradicting"])]
        latest = max(published).date() if published else None
        entry = {
            "hypothesis_id": hid,
            "version": hyp["version"],
            "status": hyp["status"],
            "evidence_state": row["state"],
            "supporting": len(row["supporting"]),
            "contradicting": len(row["contradicting"]),
            "latest_observation_date": latest.isoformat() if latest else None,
            "evidence_age_days": (today - latest).days if latest else None,
            "next_check_date": _next_check_date(hyp, today),
            "incomplete_fields": incomplete_fields(hyp),
        }
        if not hyp["security_codes"]:
            unlinked.append(entry)
        for code in hyp["security_codes"]:
            securities.setdefault(code, []).append(copy.deepcopy(entry))
    return result("OK", None, {code: securities[code] for code in sorted(securities)}, unlinked)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check hypothesis files and the observation ledger (#130 H-A/H-B1).")
    parser.add_argument("--hypotheses-dir", default=str(HYPOTHESES_DIR))
    parser.add_argument("--ledger", default=str(LEDGER_PATH))
    parser.add_argument("--status-json", action="store_true",
                        help="print the hypothesis status read model (H-B1) instead of the summary")
    parser.add_argument("--as-of", default=None,
                        help="timezone-aware ISO-8601 instant for --status-json (default: now, UTC)")
    args = parser.parse_args(argv)
    try:
        hypotheses = load_hypotheses(args.hypotheses_dir)
        ledger = json.loads(Path(args.ledger).read_text(encoding="utf-8"))
        if args.status_json:
            as_of = args.as_of if args.as_of is not None else datetime.now(timezone.utc)
            output: dict[str, Any] = build_hypothesis_status(ledger, hypotheses, as_of=as_of)
            status = output["status"]
        else:
            summary = summarize_by_security(ledger, hypotheses)  # validates the ledger once
            output = {"hypotheses": len(hypotheses), "ledger": summary["ledger"], "summary": summary}
            status = summary["status"]
    except (HypothesisValidationError, OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if status != "OK":
        print(f"ERROR: status is {status}, not OK", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
