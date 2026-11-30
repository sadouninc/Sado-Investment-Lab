"""Read-only context comparing confirmed exits with a verified current price."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, DecimalException, InvalidOperation
import math
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo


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
    try:
        return parsed.astimezone(timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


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
    exit_group_complete: bool = False,
    trading_calendar_complete: bool = False,
    max_price_age_seconds: int = 86_400,
    holidays: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Return a fail-closed, non-authoritative comparison for one security.

    Multiple confirmed exit fills are aggregated using quantity-weighted average
    price.  The elapsed period starts at the latest fill, when the position was
    fully exited. ``trading_calendar_complete`` is the caller's assertion that
    ``holidays`` covers the entire exit-to-observation interval (an empty list is
    valid only when that covered interval has no exchange holidays). Every fill
    must carry a verified ``split_factor``; omission is not treated as a known
    no-split value. This function never emits a trade recommendation.
    """

    try:
        rows = list(exits)
    except TypeError:
        return _unknown("INVALID_EXIT_GROUP")
    if not rows:
        return _unknown("NO_CONFIRMED_EXIT")
    if exit_group_complete is not True:
        return _unknown("EXIT_GROUP_NOT_COMPLETE")
    if trading_calendar_complete is not True:
        return _unknown("TRADING_CALENDAR_INCOMPLETE")
    if not isinstance(current_price, Mapping):
        return _unknown("INVALID_CURRENT_PRICE")
    if (
        not isinstance(max_price_age_seconds, int)
        or isinstance(max_price_age_seconds, bool)
        or max_price_age_seconds < 0
    ):
        return _unknown("INVALID_FRESHNESS_POLICY")

    now = _instant(as_of)
    observed = _instant(current_price.get("observed_at"))
    if now is None or observed is None or observed > now:
        return _unknown("INVALID_PRICE_TIMESTAMP")
    if current_price.get("verified") is not True:
        return _unknown("CURRENT_PRICE_UNVERIFIED")
    if (now - observed).total_seconds() > max_price_age_seconds:
        return _unknown("CURRENT_PRICE_STALE")

    if any(not isinstance(row, Mapping) for row in rows):
        return _unknown("INVALID_EXIT_GROUP")
    codes = [row.get("security_code") for row in rows]
    if any(not isinstance(code, str) or not code for code in codes):
        return _unknown("INVALID_SECURITY_CODE")
    security_codes = set(codes)
    asset_type_values = [row.get("asset_type") for row in rows]
    if any(not isinstance(value, str) for value in asset_type_values):
        return _unknown("INVALID_ASSET_TYPE")
    asset_types = set(asset_type_values)
    price_code = current_price.get("security_code")
    if not isinstance(price_code, str) or not price_code:
        return _unknown("INVALID_SECURITY_CODE")
    if len(security_codes) != 1 or None in security_codes or price_code not in security_codes:
        return _unknown("SECURITY_MISMATCH")
    if len(asset_types) != 1 or asset_types - {"CASH_EQUITY"}:
        return _unknown("CREDIT_CASH_MIXED_OR_UNSUPPORTED")
    if current_price.get("asset_type") != "CASH_EQUITY":
        return _unknown("CREDIT_CASH_MIXED_OR_UNSUPPORTED")

    total_qty = Decimal(0)
    total_value = Decimal(0)
    exit_days: list[date] = []
    fill_ids: set[str] = set()
    for row in rows:
        if row.get("side") != "SELL" or row.get("settlement_status") != "CONFIRMED":
            return _unknown("EXIT_NOT_CONFIRMED")
        split_factor = _decimal(row.get("split_factor"))
        if split_factor is None:
            return _unknown("SPLIT_FACTOR_UNVERIFIED")
        if split_factor != Decimal(1):
            return _unknown("STOCK_SPLIT_UNSUPPORTED")
        fill_id = row.get("fill_id")
        if not isinstance(fill_id, str) or not fill_id or fill_id in fill_ids:
            return _unknown("INVALID_OR_DUPLICATE_FILL")
        fill_ids.add(fill_id)
        price = _decimal(row.get("price"))
        quantity = _decimal(row.get("quantity"))
        traded_on = _day(row.get("traded_on"))
        if price is None or quantity is None or traded_on is None:
            return _unknown("INVALID_EXIT_FILL")
        try:
            total_qty += quantity
            total_value += price * quantity
        except DecimalException:
            return _unknown("NUMERIC_OUT_OF_RANGE")
        exit_days.append(traded_on)

    latest_exit = max(exit_days)
    current = _decimal(current_price.get("price"))
    try:
        observed_day = observed.astimezone(ZoneInfo("Asia/Tokyo")).date()
    except (OverflowError, OSError, ValueError):
        return _unknown("INVALID_PRICE_TIMESTAMP")
    if current is None or observed_day < latest_exit:
        return _unknown("INVALID_CURRENT_PRICE")

    if holidays is None:
        return _unknown("TRADING_CALENDAR_REQUIRED")
    try:
        parsed_holidays = {_day(value) for value in holidays}
    except TypeError:
        return _unknown("INVALID_HOLIDAY")
    if None in parsed_holidays:
        return _unknown("INVALID_HOLIDAY")
    try:
        exit_price = total_value / total_qty
        difference = current - exit_price
        percentage = difference / exit_price * Decimal(100)
        numeric = [float(value) for value in (exit_price, current, difference, percentage)]
    except (DecimalException, OverflowError):
        return _unknown("NUMERIC_OUT_OF_RANGE")
    if (
        not all(math.isfinite(value) for value in numeric)
        or numeric[0] <= 0.0
        or numeric[1] <= 0.0
    ):
        return _unknown("NUMERIC_OUT_OF_RANGE")
    return {
        "status": "AVAILABLE",
        "security_code": price_code,
        "aggregation": "QUANTITY_WEIGHTED_AVERAGE_CONFIRMED_SELLS",
        "exit_price": numeric[0],
        "current_price": numeric[1],
        "price_difference": numeric[2],
        "percentage_difference": numeric[3],
        "latest_exit_date": latest_exit.isoformat(),
        "elapsed_business_days": _business_days(latest_exit, observed_day, parsed_holidays),
        "decision_authority": "NONE",
    }

