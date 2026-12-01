"""Read-only comparison of two valuation assumption snapshots (#1065).

担当: ♦️ソラ

A "valuation assumption snapshot" is the existing #117 Forward Earnings / PER
simulator input (``scripts.forward_per_simulator``): ``security_code``,
``research_as_of``, ``target_fiscal_year``, ``price``, ``share_basis`` and Bear /
Base / Bull ``scenarios`` (``eps`` / ``net_income`` with provenance). This module
does not define a new contract: EPS and Forward PER for each snapshot come from
``forward_per_simulator.simulate`` and are only compared here.

For each scenario it reports before / after / delta / delta_pct of EPS, Forward
PER and net income, plus the price and diluted share count each snapshot used.
Facts only: no target price, fair value, threshold, ranking or recommendation
(the simulator's implied prices are deliberately not carried over).

Non-comparable values are never forced into a delta:

* the snapshots are for different securities or different target fiscal years,
  or the share basis (``assumption`` / ``basis``) changed (per-share values on
  different bases, e.g. across a split) → ``NOT_COMPARABLE``;
* net income is compared only when both sides declare the same unit in
  provenance (``net_income_unit_output`` from the #117 research adapter, or
  ``net_income_unit``, compared case-insensitively); an undeclared or
  different unit is ``NOT_COMPARABLE``;
* EPS / PER the simulator derived from net income (``NET_INCOME_DIV_SHARES``)
  is compared only when that side declares the net income unit as ``jpy``;
* EPS that is non-positive on either side makes PER ``NOT_COMPARABLE`` (``N/M``);
* a missing value is ``UNAVAILABLE`` (never estimated);
* missing identity / period / as-of metadata, an ``after`` snapshot older than
  ``before``, or a snapshot the simulator rejects → overall ``UNKNOWN``.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from math import isfinite
from typing import Any

from scripts.forward_per_simulator import SCENARIOS, simulate

SCHEMA = "valuation_assumption_delta_v1"
STATUS_OK = "OK"
STATUS_NOT_COMPARABLE = "NOT_COMPARABLE"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_UNAVAILABLE = "UNAVAILABLE"
DISCLAIMER = ("Differences between recorded valuation assumptions only; not a target price, fair value, "
              "threshold or recommendation.")
_SIDES = ("before", "after")
# forward_per_simulator derives EPS = net_income / diluted_shares; the #117 research
# adapter normalises net income to JPY before that, so only a declared JPY unit is used.
_DERIVED_EPS_UNIT = "jpy"


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _iso_date(value: Any) -> date | None:
    text = _text(value)
    if text is None:
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == text else None


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) else None


def _shape_problem(snapshot: Any) -> str | None:
    if not isinstance(snapshot, Mapping):
        return "snapshot is not an object"
    for key in ("price", "share_basis", "scenarios"):
        if snapshot.get(key) is not None and not isinstance(snapshot.get(key), Mapping):
            return f"{key} is not an object"
    scenarios = snapshot.get("scenarios") or {}
    for name in SCENARIOS:
        item = scenarios.get(name)
        if item is not None and not isinstance(item, Mapping):
            return f"scenarios.{name} is not an object"
        if isinstance(item, Mapping) and item.get("provenance") is not None \
                and not isinstance(item.get("provenance"), Mapping):
            return f"scenarios.{name}.provenance is not an object"
    return None


def _simulate(snapshot: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    try:
        return simulate(dict(snapshot)), None
    except (ValueError, TypeError, OverflowError, AttributeError, ZeroDivisionError) as exc:
        return None, f"rejected by forward_per_simulator: {exc}"


def _unit(scenario: Mapping[str, Any] | None) -> str | None:
    provenance = (scenario or {}).get("provenance") or {}
    unit = _text(provenance.get("net_income_unit_output")) or _text(provenance.get("net_income_unit"))
    # producers differ only in case ("jpy" from forward_per_research_adapter, "JPY" from
    # earnings_driver_forward_per_adapter), so units are compared case-insensitively
    return unit.casefold() if unit else None


def _basis(snapshot: Mapping[str, Any]) -> str | None:
    share_basis = snapshot.get("share_basis") or {}
    return _text(share_basis.get("assumption")) or _text(share_basis.get("basis"))


def _pair(before: Any, after: Any, *, blocked: str | None = None, digits: int = 4) -> dict[str, Any]:
    out: dict[str, Any] = {"status": STATUS_OK, "before": None, "after": None, "delta": None,
                           "delta_pct": None, "reason": None}
    b, a = _finite(before), _finite(after)
    out["before"], out["after"] = b, a
    if blocked is not None:
        out.update(status=STATUS_NOT_COMPARABLE, reason=blocked)
        return out
    if b is None or a is None:
        out.update(status=STATUS_UNAVAILABLE,
                   reason="value missing on " + " and ".join(s for s, v in zip(_SIDES, (b, a)) if v is None))
        return out
    delta = a - b
    if not isfinite(delta):
        out.update(status=STATUS_UNAVAILABLE, reason="delta is not finite")
        return out
    out["delta"] = round(delta, digits)
    if b != 0:
        pct = delta / abs(b)
        out["delta_pct"] = round(pct, 6) if isfinite(pct) else None
    return out


def build_valuation_assumption_delta(before: Any, after: Any) -> dict[str, Any]:
    """Compare two #117 simulator input snapshots. Never raises for malformed snapshot data."""
    base: dict[str, Any] = {"schema": SCHEMA, "disclaimer": DISCLAIMER,
                            "side_effects": "none (offline; no fetch, persistence, target price or order)"}
    reasons: list[str] = []

    def result(status: str, **extra: Any) -> dict[str, Any]:
        return {**base, "status": status, "reasons": list(reasons), "security_code": extra.get("code"),
                "snapshots": extra.get("snapshots"), "share_basis": extra.get("share_basis"),
                "price": extra.get("price"), "scenarios": extra.get("scenarios")}

    snapshots = {"before": before, "after": after}
    for side, snapshot in snapshots.items():
        problem = _shape_problem(snapshot)
        if problem is not None:
            reasons.append(f"{side}: {problem}")
    if reasons:
        return result(STATUS_UNKNOWN)

    meta: dict[str, dict[str, Any]] = {}
    for side, snapshot in snapshots.items():
        code, fy = _text(snapshot.get("security_code")), _text(snapshot.get("target_fiscal_year"))
        as_of = _iso_date(snapshot.get("research_as_of"))
        price_as_of = _text((snapshot.get("price") or {}).get("as_of"))
        for label, value in (("security_code", code), ("target_fiscal_year", fy),
                             ("research_as_of (YYYY-MM-DD)", as_of), ("price.as_of", price_as_of)):
            if value is None:
                reasons.append(f"{side}: {label} missing or invalid")
        meta[side] = {"security_code": code, "target_fiscal_year": fy,
                      "research_as_of": as_of.isoformat() if as_of else None,
                      "price_as_of": price_as_of, "share_basis": _basis(snapshot)}
    if reasons:
        return result(STATUS_UNKNOWN, snapshots=meta)
    if meta["after"]["research_as_of"] < meta["before"]["research_as_of"]:
        reasons.append("after.research_as_of is earlier than before.research_as_of")
        return result(STATUS_UNKNOWN, snapshots=meta)

    simulated: dict[str, dict[str, Any]] = {}
    for side, snapshot in snapshots.items():
        output, problem = _simulate(snapshot)
        if problem is not None:
            reasons.append(f"{side}: {problem}")
        else:
            simulated[side] = output
    if reasons:
        return result(STATUS_UNKNOWN, snapshots=meta)

    code = meta["before"]["security_code"]
    whole_blocker = None
    if meta["before"]["security_code"] != meta["after"]["security_code"]:
        whole_blocker = "snapshots are for different securities"
        code = None
    elif meta["before"]["target_fiscal_year"] != meta["after"]["target_fiscal_year"]:
        whole_blocker = "snapshots target different fiscal years"
    if whole_blocker:
        reasons.append(whole_blocker)

    bases = (meta["before"]["share_basis"], meta["after"]["share_basis"])
    per_share_blocker = whole_blocker
    if per_share_blocker is None and bases[0] != bases[1]:
        per_share_blocker = f"share basis changed ({bases[0]!r} -> {bases[1]!r}); per-share values are on different bases"
        reasons.append(per_share_blocker)

    shares = [(snapshots[s].get("share_basis") or {}).get("diluted_shares") for s in _SIDES]
    share_info = {"basis": {"before": bases[0], "after": bases[1]},
                  "diluted_shares": _pair(*shares, blocked=whole_blocker, digits=0)}
    prices = [simulated[s]["price"]["value"] for s in _SIDES]
    price_info = {**_pair(*prices, blocked=whole_blocker),
                  "as_of": {"before": meta["before"]["price_as_of"], "after": meta["after"]["price_as_of"]}}

    scenarios_out: dict[str, Any] = {}
    for name in SCENARIOS:
        raw = {s: (snapshots[s].get("scenarios") or {}).get(name) or {} for s in _SIDES}
        sim = {s: simulated[s]["scenario_results"][name] for s in _SIDES}
        units = {s: _unit(raw[s]) for s in _SIDES}
        with_income = [s for s in _SIDES if _finite(raw[s].get("net_income")) is not None]
        unit_blocker = None
        if len(with_income) == 2 and (units["before"] is None or units["before"] != units["after"]):
            unit_blocker = f"net income unit undeclared or different ({units['before']!r} -> {units['after']!r})"
        derived = [s for s in _SIDES if sim[s]["eps_source"] == "NET_INCOME_DIV_SHARES"]
        derived_blocker = None
        if any(units[s] != _DERIVED_EPS_UNIT for s in derived):
            derived_blocker = (f"EPS derived from net income whose unit is not declared as "
                               f"{_DERIVED_EPS_UNIT!r} ({', '.join(derived)})")
        eps_blocker = per_share_blocker or derived_blocker
        per_blocker = eps_blocker
        if per_blocker is None and any(isinstance(sim[s]["forward_per"], str) for s in _SIDES):
            per_blocker = "EPS is zero or negative on at least one side (PER not meaningful)"
        scenarios_out[name] = {
            "eps": {**_pair(sim["before"]["eps"], sim["after"]["eps"], blocked=eps_blocker),
                    "source": {s: sim[s]["eps_source"] for s in _SIDES}},
            "forward_per": _pair(*(sim[s]["forward_per"] if not isinstance(sim[s]["forward_per"], str) else None
                                   for s in _SIDES), blocked=per_blocker),
            "net_income": {**_pair(raw["before"].get("net_income"), raw["after"].get("net_income"),
                                   blocked=whole_blocker or unit_blocker, digits=0),
                           "unit": units},
            "confidence": {s: _text(sim[s]["confidence"]) for s in _SIDES},  # labels only; never non-finite numbers
            "simulator_warnings": {s: list(sim[s]["warnings"]) for s in _SIDES},
        }

    status = STATUS_NOT_COMPARABLE if whole_blocker else STATUS_OK
    return result(status, code=code, snapshots=meta, share_basis=share_info, price=price_info,
                  scenarios=scenarios_out)
