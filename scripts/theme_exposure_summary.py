"""Read-only theme concentration summary of current holdings (#1046).

Computes market-value based theme concentration and the unclassified share of the
current portfolio from explicit CANONICAL theme membership. It reuses the existing
membership validation and valuation of ``portfolio_risk_membership_exposure`` (#233)
instead of introducing a parallel framework.

Principles:
- Themes are non-exclusive: one security may count toward several themes, so theme
  weights may add up to more than 100%.
- Cash (現物) and margin positions (信用買 / 信用売) are reported separately.
- A position without a market price is never counted as zero; aggregate weights then
  become UNKNOWN while known subtotals are kept for diagnostics.
- A security absent from the catalog is "unclassified" and never guessed.
- No thresholds, judgements, orders or holdings updates.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from scripts.portfolio_risk_membership_exposure import (
    MembershipExposureError,
    _position_notionals,
    _validated_membership_catalog,
)

SCHEMA = "theme_exposure_summary_v1"
POSITION_COMPONENTS = ("cash", "margin_long", "margin_short")


class ThemeExposureSummaryError(MembershipExposureError):
    pass


def _entry_source_refs(catalog: Mapping[str, Any]) -> dict[str, str]:
    """Per-security classification source; falls back to the catalog source_ref."""

    default_ref = str(catalog.get("source_ref") or "").strip()
    refs: dict[str, str] = {}
    for raw_code, value in (catalog.get("memberships") or {}).items():
        code = str(raw_code).strip()
        raw_ref = value.get("source_ref") if isinstance(value, Mapping) else None
        if raw_ref is None:
            refs[code] = default_ref
            continue
        if not isinstance(raw_ref, str) or not raw_ref.strip():
            raise ThemeExposureSummaryError(
                f"membership[{code}].source_ref must be a non-empty string"
            )
        refs[code] = raw_ref.strip()
    return refs


def _empty_components() -> dict[str, float]:
    return {component: 0.0 for component in POSITION_COMPONENTS}


def _weight(value: float, denominator: float | None) -> float | None:
    if denominator is None or denominator <= 0:
        return None
    return value / denominator


def summarize_theme_exposure(
    portfolio: Mapping[str, Any],
    *,
    market_prices: Mapping[str, Any],
    membership_catalog: Mapping[str, Any],
) -> dict[str, Any]:
    """Summarize current theme concentration by market value.

    ``portfolio.positions`` uses the existing schema
    (``security_code`` / ``position_type`` in cash, margin_long, margin_short /
    ``quantity``). Weights use the gross market value of all positions as the
    denominator and are ``None`` unless every position has a price.
    """

    if not isinstance(market_prices, Mapping):
        raise ThemeExposureSummaryError("market_prices must be an object")
    portfolio_copy = deepcopy(dict(portfolio))
    catalog_copy = deepcopy(dict(membership_catalog))
    memberships = _validated_membership_catalog(catalog_copy)
    source_refs = _entry_source_refs(catalog_copy)
    valued_positions, missing_prices = _position_notionals(portfolio_copy, market_prices)

    themes: dict[str, dict[str, Any]] = {}
    unclassified = _empty_components()
    unclassified_codes: set[str] = set()
    no_theme = _empty_components()
    no_theme_codes: set[str] = set()
    gross_by_component = _empty_components()

    for position in valued_positions:
        code = position["security_code"]
        component = position["position_type"]
        notional = position["notional"]
        membership = memberships.get(code)

        if membership is None:
            unclassified_codes.add(code)
            if notional is not None:
                unclassified[component] += notional
        elif not membership["themes"]:
            no_theme_codes.add(code)
            if notional is not None:
                no_theme[component] += notional

        if notional is None:
            continue
        gross_by_component[component] += notional
        if membership is None:
            continue
        for theme in membership["themes"]:
            entry = themes.setdefault(
                theme,
                {"components": _empty_components(), "codes": set(), "source_refs": set()},
            )
            entry["components"][component] += notional
            entry["codes"].add(code)
            entry["source_refs"].add(source_refs.get(code, ""))

    # Securities with a missing price still belong to their themes; list them so the
    # theme row is visibly incomplete instead of silently smaller.
    missing_set = set(missing_prices)
    for code in sorted(missing_set):
        membership = memberships.get(code)
        if membership is None:
            continue
        for theme in membership["themes"]:
            entry = themes.setdefault(
                theme,
                {"components": _empty_components(), "codes": set(), "source_refs": set()},
            )
            entry["codes"].add(code)
            entry["source_refs"].add(source_refs.get(code, ""))

    complete_prices = not missing_prices
    has_positions = bool(valued_positions)
    gross_total = sum(gross_by_component.values()) if complete_prices else None
    denominator = gross_total if has_positions else None

    if not has_positions:
        status = "NO_POSITIONS"
    elif not complete_prices or not gross_total or gross_total <= 0:
        # Quantities and prices are validated as positive, so a zero gross total is
        # not expected; keep it UNKNOWN rather than CURRENT with empty weights.
        status = "UNKNOWN"
    else:
        status = "CURRENT"

    theme_rows: list[dict[str, Any]] = []
    for theme, entry in themes.items():
        components = entry["components"]
        gross = sum(components.values())
        theme_missing = sorted(entry["codes"] & missing_set)
        theme_rows.append(
            {
                "theme": theme,
                "known_gross_notional": gross,
                "known_components": dict(components),
                "gross_weight": _weight(gross, denominator) if complete_prices else None,
                "security_codes": sorted(entry["codes"]),
                "missing_price_security_codes": theme_missing,
                "classification_source_refs": sorted(entry["source_refs"]),
                "status": "UNKNOWN" if theme_missing or not complete_prices else "CURRENT",
            }
        )
    theme_rows.sort(key=lambda row: (-row["known_gross_notional"], row["theme"]))

    unclassified_gross = sum(unclassified.values())
    no_theme_gross = sum(no_theme.values())

    return {
        "schema": SCHEMA,
        "status": status,
        "membership_authority": catalog_copy.get("authority"),
        "membership_source_ref": catalog_copy.get("source_ref"),
        "themes_are_exclusive": False,
        "weights_may_exceed_one_in_total": True,
        "weight_basis": "gross_market_value",
        "gross_market_value": gross_total if has_positions else None,
        "known_gross_by_component": dict(gross_by_component),
        "themes": theme_rows,
        "unclassified": {
            "known_gross_notional": unclassified_gross,
            "known_components": dict(unclassified),
            "gross_weight": _weight(unclassified_gross, denominator)
            if complete_prices
            else None,
            "security_codes": sorted(unclassified_codes),
        },
        "classified_without_theme": {
            "known_gross_notional": no_theme_gross,
            "known_components": dict(no_theme),
            "gross_weight": _weight(no_theme_gross, denominator) if complete_prices else None,
            "security_codes": sorted(no_theme_codes),
        },
        "coverage": {
            "status": status,
            "missing_price_security_codes": sorted(missing_prices),
            "unclassified_security_codes": sorted(unclassified_codes),
        },
        "risk_rule_evaluation": None,
        "trade_action": None,
    }
