"""Read-only context comparing confirmed exits with a verified current price."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping


def _unknown(reason: str) -> dict[str, Any]:
    return {"status": "UNKNOWN", "reason": reason}


def _decimal(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() and result > 0 else None


def _day(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _business_days(start: date, end: date, holidays: set[date]) -> int:
    if end < start:
        return 0
    cursor = start
    count = 0
    while cursor < end:
        cursor = date.fromordinal(cursor.toordinal() + 1)
        if cursor.weekday() < 5 and cursor not in holidays:
            count += 1
    return count


def build_reentry_exit_price_context(
    exits: Iterable[Mapping[str, Any]],
    current_price: Mapping[str, Any],
    *,
    as_of: str,
    max_price_age_seconds: int = 86_400,
    holidays: Iterable[str] = (),
) -> dict[str, Any]:
    """Return a fail-closed, non-authoritative comparison for one security.

    Multiple confirmed exit fills are aggregated using quantity-weighted average
    price.  The elapsed period starts at the latest fill, when the position was
    fully exited.  This function never emits a trade recommendation.
    """

    rows = list(exits)
    if not rows:
        return _unknown("NO_CONFIRMED_EXIT")
    if not isinstance(max_price_age_seconds, int) or max_price_age_seconds < 0:
        return _unknown("INVALID_FRESHNESS_POLICY")

    now = _instant(as_of)
    observed = _instant(current_price.get("observed_at"))
    if now is None or observed is None or observed > now:
        return _unknown("INVALID_PRICE_TIMESTAMP")
    if current_price.get("verified") is not True:
        return _unknown("CURRENT_PRICE_UNVERIFIED")
    if (now - observed).total_seconds() > max_price_age_seconds:
        return _unknown("CURRENT_PRICE_STALE")

    security_codes = {row.get("security_code") for row in rows}
    asset_types = {row.get("asset_type") for row in rows}
    price_code = current_price.get("security_code")
    if len(security_codes) != 1 or None in security_codes or price_code not in security_codes:
        return _unknown("SECURITY_MISMATCH")
    if len(asset_types) != 1 or asset_types - {"CASH_EQUITY"}:
        return _unknown("CREDIT_CASH_MIXED_OR_UNSUPPORTED")
    if current_price.get("asset_type") != "CASH_EQUITY":
        return _unknown("CREDIT_CASH_MIXED_OR_UNSUPPORTED")

    total_qty = Decimal(0)
    total_value = Decimal(0)
    exit_days: list[date] = []
    for row in rows:
        if row.get("side") != "SELL" or row.get("settlement_status") != "CONFIRMED":
            return _unknown("EXIT_NOT_CONFIRMED")
        if row.get("split_factor", 1) not in (1, "1", "1.0"):
            return _unknown("STOCK_SPLIT_UNSUPPORTED")
        price = _decimal(row.get("price"))
        quantity = _decimal(row.get("quantity"))
        traded_on = _day(row.get("traded_on"))
        if price is None or quantity is None or traded_on is None:
            return _unknown("INVALID_EXIT_FILL")
        total_qty += quantity
        total_value += price * quantity
        exit_days.append(traded_on)

    latest_exit = max(exit_days)
    current = _decimal(current_price.get("price"))
    observed_day = observed.date()
    if current is None or observed_day < latest_exit:
        return _unknown("INVALID_CURRENT_PRICE")

    parsed_holidays = {_day(value) for value in holidays}
    if None in parsed_holidays:
        return _unknown("INVALID_HOLIDAY")
    exit_price = total_value / total_qty
    difference = current - exit_price
    return {
        "status": "AVAILABLE",
        "security_code": price_code,
        "aggregation": "QUANTITY_WEIGHTED_AVERAGE_CONFIRMED_SELLS",
        "exit_price": float(exit_price),
        "current_price": float(current),
        "price_difference": float(difference),
        "percentage_difference": float(difference / exit_price * Decimal(100)),
        "latest_exit_date": latest_exit.isoformat(),
        "elapsed_business_days": _business_days(latest_exit, observed_day, parsed_holidays),
        "decision_authority": "NONE",
    }

