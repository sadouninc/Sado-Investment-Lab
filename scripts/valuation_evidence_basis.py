"""Read-only view of the price evidence and assumption basis behind a valuation result (#1096).

担当: ♦️ソラ

Given one existing valuation result, this keeps two things apart that are easy
to conflate:

* **price evidence** -- where the price came from and when it was observed;
* **assumption basis** -- when the EPS / PER assumptions were set, and from
  which sources.

It then states how the two dates relate (price after / on the same day as /
before the assumptions). It never recomputes a valuation, PER or assumption
delta, and does not copy those values: only sources and timestamps.

Supported inputs (existing contracts, no new framework):

* ``scripts.sony_canonical_valuation.SonyCanonicalValuation`` (#1032 / #633),
  or its ``SonyValuationConsumers`` pair (both consumers must be identical);
* the output of ``scripts.forward_per_simulator.simulate`` (#117, also the
  basis of ``valuation_assumption_delta`` #1065).

Missing or non-comparable evidence is explicit, never filled in:

* the price is ``UNAVAILABLE`` when the result carries no price timestamp (for
  #1032 this is the Price Identity Gate failing; its reasons are kept), and
  ``NOT_MARKET_EVIDENCE`` for a user-supplied ``CUSTOM`` simulator price;
* the assumption basis is ``UNAVAILABLE`` without a basis date, and ``MIXED``
  when scenario provenance dates disagree with each other or with the research
  date, and ``INVALID`` when any scenario provenance date cannot be read;
* a timestamp that is not ``YYYY-MM-DD`` or a timezone-aware ISO-8601 instant is
  ``INVALID`` (dates are compared in JST);
* any of the above makes ``timing.relation`` ``NOT_COMPARABLE`` with reasons.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any

from scripts.forward_per_simulator import SCENARIOS
from scripts.sony_canonical_valuation import (
    SonyCanonicalValuation,
    SonyValuationConsumers,
)

SCHEMA = "valuation_evidence_basis_v1"
STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"
EVIDENCE_OK = "OK"
EVIDENCE_UNAVAILABLE = "UNAVAILABLE"
EVIDENCE_INVALID = "INVALID"
EVIDENCE_MIXED = "MIXED"
EVIDENCE_NOT_MARKET = "NOT_MARKET_EVIDENCE"
RELATION_PRICE_AFTER = "PRICE_AFTER_ASSUMPTION"
RELATION_SAME_DAY = "SAME_DAY"
RELATION_PRICE_BEFORE = "PRICE_BEFORE_ASSUMPTION"
RELATION_NOT_COMPARABLE = "NOT_COMPARABLE"
KIND_SONY = "sony_canonical_valuation"
KIND_SIMULATION = "forward_per_simulation"
_JST = timezone(timedelta(hours=9))
DISCLAIMER = ("Sources and as-of times of an existing valuation only; no valuation, PER or assumption "
              "delta is recomputed, and this is not a recommendation.")


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _jst_date(value: Any) -> tuple[date | None, str | None]:
    """Parse a basis timestamp. Returns (JST date, problem)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "missing"
    if isinstance(value, date) and not isinstance(value, datetime):
        return value, None
    if not isinstance(value, str):
        return None, f"not a string: {type(value).__name__}"
    text = value.strip()
    try:
        parsed_date = date.fromisoformat(text)
    except ValueError:
        parsed_date = None
    if parsed_date is not None and parsed_date.isoformat() == text:
        return parsed_date, None
    try:
        instant = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, f"not a YYYY-MM-DD date or ISO-8601 instant: {text!r}"
    if instant.tzinfo is None or instant.utcoffset() is None:
        return None, f"instant has no timezone: {text!r}"
    try:
        return instant.astimezone(_JST).date(), None
    except OverflowError:
        return None, f"instant out of range: {text!r}"


def _raw(value: Any) -> str | None:
    """Echo an input timestamp as text (JSON-safe), never as an arbitrary object."""
    if value is None:
        return None
    return value.isoformat() if isinstance(value, date) else value if isinstance(value, str) else repr(value)


def _evidence(as_of: Any, *, label: str, reasons: list[str], absent_status: str = EVIDENCE_UNAVAILABLE,
              absent_reason: str | None = None) -> dict[str, Any]:
    day, problem = _jst_date(as_of)
    if problem == "missing":
        reasons.append(absent_reason or f"{label} as-of is missing")
        return {"status": absent_status, "as_of": None, "as_of_date_jst": None}
    if problem is not None:
        reasons.append(f"{label} as-of is invalid ({problem})")
        return {"status": EVIDENCE_INVALID, "as_of": _raw(as_of), "as_of_date_jst": None}
    return {"status": EVIDENCE_OK, "as_of": _raw(as_of), "as_of_date_jst": day.isoformat()}


def _from_sony(valuation: SonyCanonicalValuation, reasons: list[str]) -> tuple[dict, dict]:
    identity = valuation.canonical_identity
    trading_date = getattr(identity, "trading_date", None)
    price = _evidence(valuation.price_as_of, label="price", reasons=reasons,
                      absent_reason="price as-of is missing (Price Identity Gate did not pass or price unusable)")
    price.update({
        "source": _text(getattr(identity, "source", None)),
        "source_observed_at": _text(getattr(identity, "source_observed_at", None)),
        "trading_date": trading_date.isoformat() if isinstance(trading_date, date) else None,
        "security_id": _text(getattr(identity, "security_id", None)),
        "exchange": _text(getattr(identity, "exchange", None)),
        "price_type": _text(getattr(identity, "price_type", None)),
        "adjustment_basis": _text(getattr(identity, "adjustment_basis", None)),
        "validation_reasons": ([str(r) for r in valuation.validation_reasons]
                               if isinstance(valuation.validation_reasons, (tuple, list)) else []),
    })
    assumption = _evidence(valuation.scenario_as_of, label="assumption", reasons=reasons)
    assumption.update({"source_refs": None, "source_refs_note": "not recorded by this contract",
                       "scenarios": None, "share_basis_as_of": None})
    return price, assumption


def _from_simulation(result: Mapping[str, Any], reasons: list[str]) -> tuple[dict, dict]:
    market = result.get("price") if isinstance(result.get("price"), Mapping) else {}
    if market.get("mode") == "CUSTOM":
        reasons.append("price is a user-supplied CUSTOM price, not market evidence")
        price = {"status": EVIDENCE_NOT_MARKET, "as_of": _raw(market.get("as_of")), "as_of_date_jst": None}
    else:
        price = _evidence(market.get("as_of"), label="price", reasons=reasons)
    price.update({"source": _text(market.get("source")), "mode": _text(market.get("mode"))})

    assumption = _evidence(result.get("research_as_of"), label="assumption", reasons=reasons)
    scenarios_in = result.get("scenario_results") if isinstance(result.get("scenario_results"), Mapping) else {}
    scenarios: dict[str, Any] = {}
    other_days: set[str] = set()
    invalid_scenarios: list[str] = []
    for name in SCENARIOS:
        item = scenarios_in.get(name)
        provenance = item.get("provenance") if isinstance(item, Mapping) else None
        provenance = provenance if isinstance(provenance, Mapping) else {}
        refs = provenance.get("source_refs")
        entry = {"source_type": _text(provenance.get("source_type")),
                 "source_refs": [str(r) for r in refs] if isinstance(refs, (list, tuple)) else None,
                 "as_of": _raw(provenance.get("as_of")), "as_of_date_jst": None, "status": EVIDENCE_UNAVAILABLE}
        day, problem = _jst_date(provenance.get("as_of"))
        if problem == "missing":  # absent or empty: UNAVAILABLE, like research/price as-of
            entry["as_of"] = None
        else:
            if problem is not None:
                entry["status"] = EVIDENCE_INVALID
                invalid_scenarios.append(name)
                reasons.append(f"scenario {name} provenance as-of is invalid ({problem})")
            else:
                entry.update(status=EVIDENCE_OK, as_of_date_jst=day.isoformat())
                other_days.add(day.isoformat())
        scenarios[name] = entry
    research_day = assumption["as_of_date_jst"]
    mixed = bool(other_days - {research_day}) if assumption["status"] == EVIDENCE_OK else len(other_days) > 1
    if mixed:
        reasons.append("scenario provenance dates differ from each other or from research_as_of: "
                       + ", ".join(sorted(other_days | ({research_day} if research_day else set()))))
        if assumption["status"] in (EVIDENCE_OK, EVIDENCE_UNAVAILABLE):
            assumption["status"] = EVIDENCE_MIXED  # an INVALID research date stays INVALID; the reason is still listed
    if invalid_scenarios and assumption["status"] in (EVIDENCE_OK, EVIDENCE_UNAVAILABLE):
        # fail closed: an unreadable scenario basis date means the assumption basis is not established
        assumption["status"] = EVIDENCE_INVALID
    share_basis = result.get("share_basis") if isinstance(result.get("share_basis"), Mapping) else {}
    assumption.update({"scenarios": scenarios, "share_basis_as_of": _raw(share_basis.get("as_of")),
                       "target_fiscal_year": _text(result.get("target_fiscal_year"))})
    return price, assumption


def build_valuation_evidence_basis(valuation: Any) -> dict[str, Any]:
    """Separate price evidence from assumption basis for one valuation result. Never raises."""
    reasons: list[str] = []
    base = {"schema": SCHEMA, "disclaimer": DISCLAIMER,
            "side_effects": "none (offline; no fetch, persistence, recomputation or recommendation)"}

    def unknown(kind: str | None) -> dict[str, Any]:
        return {**base, "kind": kind, "status": STATUS_UNKNOWN, "reasons": list(reasons),
                "price_evidence": None, "assumption_basis": None,
                "timing": {"relation": RELATION_NOT_COMPARABLE, "days_price_after_assumption": None}}

    if isinstance(valuation, SonyValuationConsumers):
        if valuation.decision_board != valuation.fair_per_consumer:
            reasons.append("decision_board and fair_per_consumer differ (not one valuation run)")
            return unknown(KIND_SONY)
        valuation = valuation.decision_board
    if isinstance(valuation, SonyCanonicalValuation):
        kind = KIND_SONY
        price, assumption = _from_sony(valuation, reasons)
    elif isinstance(valuation, Mapping) and isinstance(valuation.get("scenario_results"), Mapping) \
            and isinstance(valuation.get("price"), Mapping):
        kind = KIND_SIMULATION
        price, assumption = _from_simulation(valuation, reasons)
    else:
        reasons.append("unsupported valuation result (expected SonyCanonicalValuation or forward_per_simulator output)")
        return unknown(None)

    relation, days = RELATION_NOT_COMPARABLE, None
    if price["status"] == EVIDENCE_OK and assumption["status"] == EVIDENCE_OK:
        delta = (date.fromisoformat(price["as_of_date_jst"]) - date.fromisoformat(assumption["as_of_date_jst"])).days
        days = delta
        relation = RELATION_PRICE_AFTER if delta > 0 else RELATION_SAME_DAY if delta == 0 else RELATION_PRICE_BEFORE
    status = STATUS_OK if relation != RELATION_NOT_COMPARABLE else STATUS_UNKNOWN
    return {**base, "kind": kind, "status": status, "reasons": reasons, "price_evidence": price,
            "assumption_basis": assumption,
            "timing": {"relation": relation, "days_price_after_assumption": days}}
