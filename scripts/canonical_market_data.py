from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import isfinite
import re

from scripts.boj_market_data import (
    FRESHNESS_STALE_SOURCE,
    FRESHNESS_UNKNOWN,
    FRESHNESS_VERIFIED_SAME_DAY,
    FRESHNESS_VERIFIED_T_PLUS_1,
    PROVIDER_CREDENTIAL_MISSING,
    PROVIDER_OK,
    PROVIDER_UNAVAILABLE,
    MarketDataRecord,
    _observation_freshness,
)

IDENTITY_VERIFIED = "VERIFIED"
IDENTITY_FAILED = "FAILED"
IDENTITY_UNKNOWN = "UNKNOWN"
CANONICAL_FRESH = "FRESH"
CANONICAL_STALE = "STALE"
CANONICAL_UNKNOWN = "UNKNOWN"
PRICE_CLOSE = "close"
PRICE_INTRADAY = "intraday"
PRICE_TYPES = frozenset({PRICE_CLOSE, PRICE_INTRADAY})
# #633 contract: price_as_of is ``YYYY-MM-DDTHH:MM:SS+09:00`` (JST). Trading
# hours are not part of the contract, so no session window is enforced.
_PRICE_AS_OF_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00$")
_JST_OFFSET = timedelta(hours=9)


@dataclass(frozen=True)
class CanonicalMarketDataRecord:
    security_id: str
    symbol: str
    exchange: str
    price: float
    price_type: str
    price_as_of: str
    trading_date: date
    currency: str
    adjustment_basis: str
    source: str
    source_observed_at: str
    provider_status: str
    not_market_truth: bool


@dataclass(frozen=True)
class PriceIdentityExpectation:
    security_id: str
    symbol: str
    exchange: str
    trading_date: date
    price_type: str
    currency: str
    adjustment_basis: str


@dataclass(frozen=True)
class PriceIdentityGateResult:
    identity_status: str
    freshness_status: str
    provider_status: str
    expected_trading_date: date
    observed_trading_date: date
    expected_adjustment_basis: str
    observed_adjustment_basis: str
    validation_reasons: tuple[str, ...]
    usable_for_current_valuation: bool
    not_market_truth: bool


def canonical_from_daily_record(
    record: MarketDataRecord,
    *,
    security_id: str,
    provider_status: str,
    not_market_truth: bool,
    exchange: str = "TSE",
    currency: str = "JPY",
) -> CanonicalMarketDataRecord:
    """Normalize one daily record with explicit provider/provenance state."""

    return CanonicalMarketDataRecord(
        security_id=security_id,
        symbol=record.instrument_code,
        exchange=exchange,
        price=record.close,
        price_type=PRICE_CLOSE,
        price_as_of=f"{record.market_date.isoformat()}T15:30:00+09:00",
        trading_date=record.market_date,
        currency=currency,
        adjustment_basis=record.adjustment_basis,
        source=record.source,
        source_observed_at=record.source_timestamp,
        provider_status=provider_status,
        not_market_truth=not_market_truth,
    )


def _price_reasons(price: object) -> list[str]:
    """Usable prices are real, finite and positive numbers (never bool)."""
    if isinstance(price, bool) or not isinstance(price, (int, float)):
        return ["PRICE_INVALID_TYPE"]
    try:
        finite = isfinite(price)
    except OverflowError:  # an int too large for a float is not a usable price
        return ["PRICE_OUT_OF_RANGE"]
    if not finite:
        return ["PRICE_NON_FINITE"]
    if price <= 0:
        return ["PRICE_NON_POSITIVE"]
    return []


def _parse_aware(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None and parsed.utcoffset() is not None else None


def _valid_trading_date(value: object) -> bool:
    """A plain ``date`` (not a ``datetime``) whose next day is representable."""
    if not isinstance(value, date) or isinstance(value, datetime):
        return False
    try:
        value + timedelta(days=1)
    except OverflowError:
        return False
    return True


def _price_as_of_reasons(record: CanonicalMarketDataRecord) -> list[str]:
    """``price_as_of`` must follow the documented JST format and belong to the trading date.

    It also must not be later than ``source_observed_at`` (a price cannot be
    observed before the moment it describes). No trading-session hours are
    assumed for close or intraday prices.
    """
    value = record.price_as_of
    if not isinstance(value, str):
        return ["PRICE_AS_OF_INVALID"]
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return ["PRICE_AS_OF_INVALID"]
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return ["PRICE_AS_OF_NAIVE"]
    if parsed.utcoffset() != _JST_OFFSET or not _PRICE_AS_OF_RE.fullmatch(value):
        return ["PRICE_AS_OF_NOT_JST_CONTRACT"]
    reasons = []
    if not _valid_trading_date(record.trading_date) or parsed.date() != record.trading_date:
        reasons.append("PRICE_AS_OF_TRADING_DATE_MISMATCH")
    observed = _parse_aware(record.source_observed_at)
    if observed is not None:
        try:
            after = parsed > observed  # aware comparison converts offsets and can overflow
        except OverflowError:
            reasons.append("PRICE_AS_OF_ORDER_UNKNOWN")
        else:
            if after:
                reasons.append("PRICE_AS_OF_AFTER_SOURCE_OBSERVATION")
    return reasons


def _freshness(record: CanonicalMarketDataRecord) -> tuple[str, str | None]:
    if not _valid_trading_date(record.trading_date):
        return CANONICAL_UNKNOWN, "TRADING_DATE_INVALID"
    if not isinstance(record.source_observed_at, str):
        return CANONICAL_UNKNOWN, "SOURCE_TIMESTAMP_INVALID"
    try:
        observed = datetime.fromisoformat(record.source_observed_at)
    except ValueError:
        return CANONICAL_UNKNOWN, "SOURCE_TIMESTAMP_INVALID"
    if observed.tzinfo is None or observed.utcoffset() is None:
        return CANONICAL_UNKNOWN, "NAIVE_TIMESTAMP"

    probe = MarketDataRecord(
        instrument_code=record.symbol,
        instrument_kind="security",
        market_date=record.trading_date,
        source=record.source,
        source_timestamp=record.source_observed_at,
        open=record.price,
        high=record.price,
        low=record.price,
        close=record.price,
        volume=None,
        adjustment_basis=record.adjustment_basis,
    )
    try:
        state = _observation_freshness(probe, record.trading_date)
    except OverflowError:  # extreme offsets near the date range cannot be converted to JST
        return CANONICAL_UNKNOWN, "SOURCE_TIMESTAMP_INVALID"
    if state in {FRESHNESS_VERIFIED_SAME_DAY, FRESHNESS_VERIFIED_T_PLUS_1}:
        return CANONICAL_FRESH, None
    if state == FRESHNESS_STALE_SOURCE:
        return CANONICAL_STALE, "STALE_SOURCE"
    if state == FRESHNESS_UNKNOWN:
        return CANONICAL_UNKNOWN, "SOURCE_TIMESTAMP_INVALID"
    return CANONICAL_UNKNOWN, "SOURCE_CONFLICT"


def evaluate_price_identity_gate(
    record: CanonicalMarketDataRecord,
    *,
    expected: PriceIdentityExpectation,
) -> PriceIdentityGateResult:
    reasons: list[str] = []
    identity_failed = False

    checks = (
        (record.security_id == expected.security_id, "SECURITY_ID_MISMATCH"),
        (record.symbol == expected.symbol, "SYMBOL_MISMATCH"),
        (record.exchange == expected.exchange, "EXCHANGE_MISMATCH"),
        (record.trading_date == expected.trading_date, "TRADING_DATE_MISMATCH"),
        (record.price_type == expected.price_type, "PRICE_TYPE_MISMATCH"),
        (record.currency == expected.currency, "CURRENCY_MISMATCH"),
        (record.adjustment_basis == expected.adjustment_basis, "ADJUSTMENT_BASIS_MISMATCH"),
    )
    for passed, reason in checks:
        if not passed:
            identity_failed = True
            reasons.append(reason)

    price_type_ok = isinstance(record.price_type, str) and record.price_type in PRICE_TYPES
    if not price_type_ok:
        reasons.append("PRICE_TYPE_UNSUPPORTED")
    value_reasons = _price_reasons(record.price) + _price_as_of_reasons(record)
    reasons.extend(value_reasons)

    freshness_status, freshness_reason = _freshness(record)
    if freshness_reason:
        reasons.append(freshness_reason)

    if record.provider_status == PROVIDER_CREDENTIAL_MISSING:
        reasons.append("PROVIDER_CREDENTIAL_MISSING")
    elif record.provider_status == PROVIDER_UNAVAILABLE:
        reasons.append("PROVIDER_UNAVAILABLE")
    elif record.provider_status != PROVIDER_OK:
        reasons.append("PROVIDER_STATUS_UNKNOWN")

    if record.not_market_truth:
        reasons.append("NOT_MARKET_TRUTH")

    identity_status = IDENTITY_FAILED if identity_failed else IDENTITY_VERIFIED
    usable = (
        identity_status == IDENTITY_VERIFIED
        and freshness_status == CANONICAL_FRESH
        and record.provider_status == PROVIDER_OK
        and not record.not_market_truth
        and not value_reasons
        and price_type_ok
    )
    return PriceIdentityGateResult(
        identity_status=identity_status,
        freshness_status=freshness_status,
        provider_status=record.provider_status,
        expected_trading_date=expected.trading_date,
        observed_trading_date=record.trading_date,
        expected_adjustment_basis=expected.adjustment_basis,
        observed_adjustment_basis=record.adjustment_basis,
        validation_reasons=tuple(reasons),
        usable_for_current_valuation=usable,
        not_market_truth=record.not_market_truth,
    )
