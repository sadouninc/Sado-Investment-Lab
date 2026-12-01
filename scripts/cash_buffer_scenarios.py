"""Read-only comparison of keeping cash vs redeploying it, over hypothetical amounts (#1045).

担当: ♦️ソラ

Builds on the existing capital-risk result (#233 / #307):
``scripts.portfolio_risk_preflight.calculate_trade_impact``. Its ``before``
block is the baseline (``cash_available``, ``portfolio_equity``,
``margin_exposure``); this module does not recompute that result or re-run its
guardrails. The user supplies hypothetical deployment amounts (``0`` = keep the
cash), and for each one this shows cash before / after and, when the portfolio
equity is known, the cash share of equity before / after (a cash purchase moves
value from cash into positions, so equity is taken as unchanged).

Facts only: no new minimum-cash threshold, no PASS/WARN judgement, no order and
no update of real holdings. A scenario that needs more cash than is available is
reported as a fact (``exceeds_available_cash``), not as a rule result.

Margin is never mixed with cash: ``margin_exposure`` and any margin deposit /
collateral fields on ``before`` are echoed separately under
``margin_not_cash`` and never added to or subtracted from cash.

Fail closed (``UNKNOWN`` with reasons):

* the capital result is not an object with a ``before`` object, or its
  ``data_status`` is not ``CURRENT``;
* ``cash_available`` is missing, negative, bool, non-numeric or non-finite;
* a scenario amount is missing, negative, bool, non-numeric or non-finite, or
  its unit differs from ``capital_unit`` (the capital result carries no unit,
  so the caller states it; nothing is converted).

``portfolio_equity`` and margin values are informational (never used for
cash): when present but invalid they are hidden and listed in ``notes``,
without making the result UNKNOWN.

``ValueError`` is raised only for invalid arguments (``capital_unit`` or the
scenario list itself).
"""
from __future__ import annotations

from collections.abc import Mapping
from math import isfinite
from typing import Any

SCHEMA = "cash_buffer_scenarios_v1"
STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"
_MARGIN_FIELDS = ("margin_exposure", "margin_deposit", "margin_collateral", "collateral_value")
DISCLAIMER = ("Hypothetical cash before/after only; not a minimum-cash rule, recommendation, order or "
              "update of real holdings.")


def _amount(value: Any) -> float | None:
    """A non-negative finite real number (bool and strings rejected), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) and number >= 0 else None


def _share(cash: float | None, equity: float | None) -> float | None:
    if cash is None or equity is None or equity <= 0:
        return None
    share = cash / equity
    return share if isfinite(share) else None


def _scenarios_argument(scenarios: Any) -> list[Mapping[str, Any]]:
    if isinstance(scenarios, (str, bytes, Mapping)) or scenarios is None:
        raise ValueError("scenarios must be a list of {label, amount, unit} objects")
    try:
        items = list(scenarios)
    except TypeError as exc:
        raise ValueError("scenarios must be a list of {label, amount, unit} objects") from exc
    if not items or not all(isinstance(item, Mapping) for item in items):
        raise ValueError("scenarios must be a non-empty list of objects")
    labels = [item.get("label") for item in items]
    if not all(isinstance(label, str) and label.strip() for label in labels) or len(set(labels)) != len(labels):
        raise ValueError("each scenario needs a unique non-empty label")
    return items


def build_cash_buffer_scenarios(capital_result: Any, *, scenarios: Any, capital_unit: str) -> dict[str, Any]:
    """Compare cash before/after for each hypothetical amount. Raises ValueError only for invalid arguments."""
    if not isinstance(capital_unit, str) or not capital_unit.strip():
        raise ValueError("capital_unit must be a non-empty string (the unit of the capital result's amounts)")
    items = _scenarios_argument(scenarios)
    unit = capital_unit.strip()

    reasons: list[str] = []
    base = {"schema": SCHEMA, "capital_unit": unit, "disclaimer": DISCLAIMER,
            "side_effects": "none (offline; no order, holdings update, threshold or persistence)"}

    before = capital_result.get("before") if isinstance(capital_result, Mapping) else None
    shaped = isinstance(before, Mapping)  # an empty before ({}) is still a capital result: judge its contents
    if not shaped:
        reasons.append("capital result is not an object with a 'before' object "
                       "(expected portfolio_risk_preflight.calculate_trade_impact output)")
        before = {}
    data_status = capital_result.get("data_status") if isinstance(capital_result, Mapping) else None
    if shaped and data_status != "CURRENT":
        reasons.append(f"capital result data_status is {data_status!r}, not 'CURRENT'")
    raw_cash = before.get("cash_available")
    cash = _amount(raw_cash)
    if shaped and cash is None:
        reasons.append("cash_available is missing, negative or not a finite number"
                       if raw_cash is not None else "cash_available is missing")
    whole_unknown = bool(reasons)

    # informational fields: never used for cash, so an invalid value is hidden with a note, not UNKNOWN
    notes: list[str] = []
    raw_equity = before.get("portfolio_equity")
    equity = _amount(raw_equity)
    if raw_equity is not None and (equity is None or equity == 0):
        notes.append("portfolio_equity is not a positive finite number; cash share not shown")
    if equity == 0:
        equity = None
    proposed = capital_result.get("proposed_action") if isinstance(capital_result, Mapping) else None
    account_type = proposed.get("account_type") if isinstance(proposed, Mapping) else None

    margin = {field: _amount(before.get(field)) for field in _MARGIN_FIELDS if field in before}
    for field, value in margin.items():
        if value is None and before.get(field) is not None:
            notes.append(f"{field} is negative or not a finite number; not shown")

    rows: list[dict[str, Any]] = []
    for item in items:
        label = item["label"].strip()
        row_reasons: list[str] = []
        amount = _amount(item.get("amount"))
        if amount is None:
            row_reasons.append("amount is missing, negative or not a finite number")
        item_unit = item.get("unit")
        if not isinstance(item_unit, str) or item_unit.strip() != unit:
            row_reasons.append(f"unit {item_unit!r} does not match capital_unit {unit!r} (no conversion)")
        if whole_unknown:
            row_reasons.append("baseline cash is UNKNOWN")
        row: dict[str, Any] = {"label": label, "amount": amount, "unit": item_unit if isinstance(item_unit, str) else None,
                               "status": STATUS_UNKNOWN, "reasons": row_reasons, "cash_after": None,
                               "cash_change": None, "cash_share_after": None, "exceeds_available_cash": None}
        if not row_reasons and cash is None:  # defensive: never subtract from an unknown baseline
            row_reasons.append("baseline cash is UNKNOWN")
        if not row_reasons:
            after = cash - amount
            if isfinite(after):
                row.update(status=STATUS_OK, cash_after=after, cash_change=-amount,
                           cash_share_after=_share(after, equity), exceeds_available_cash=after < 0)
            else:
                row_reasons.append("cash after is not finite")
        rows.append(row)

    status = STATUS_OK if not whole_unknown and all(r["status"] == STATUS_OK for r in rows) else STATUS_UNKNOWN
    if not whole_unknown and status == STATUS_UNKNOWN:
        reasons.append("one or more scenarios are UNKNOWN")
    return {
        **base,
        "status": status,
        "reasons": reasons,
        "notes": notes,
        "data_status": data_status if isinstance(data_status, str) else None,
        "account_type": account_type if isinstance(account_type, str) else None,
        "before": {"cash_available": None if whole_unknown else cash,
                   "portfolio_equity": None if whole_unknown else equity,  # same untrusted baseline
                   "cash_share": None if whole_unknown else _share(cash, equity)},
        "margin_not_cash": {"values": margin,
                            "note": "margin exposure / deposit is not cash and is not changed by these scenarios"},
        "scenarios": rows,
    }
