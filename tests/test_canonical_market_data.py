from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from scripts.boj_market_data import PROVIDER_CREDENTIAL_MISSING, PROVIDER_OK, MarketDataRecord
from scripts.canonical_market_data import (
    CANONICAL_FRESH,
    CANONICAL_STALE,
    CANONICAL_UNKNOWN,
    IDENTITY_FAILED,
    IDENTITY_VERIFIED,
    PRICE_CLOSE,
    PRICE_INTRADAY,
    PriceIdentityExpectation,
    canonical_from_daily_record,
    evaluate_price_identity_gate,
)


def _sony_daily(*, market_date: date = date(2026, 8, 14), source_timestamp: str = "2026-08-15T08:00:00+09:00", basis: str = "split_adjusted") -> MarketDataRecord:
    return MarketDataRecord(
        instrument_code="6758",
        instrument_kind="security",
        market_date=market_date,
        source="JQUANTS_V2",
        source_timestamp=source_timestamp,
        open=4010.0,
        high=4050.0,
        low=3990.0,
        close=4030.0,
        volume=10_000_000.0,
        adjustment_basis=basis,
    )


def _expected() -> PriceIdentityExpectation:
    return PriceIdentityExpectation(
        security_id="JP:6758",
        symbol="6758",
        exchange="TSE",
        trading_date=date(2026, 8, 14),
        price_type=PRICE_CLOSE,
        currency="JPY",
        adjustment_basis="split_adjusted",
    )


def _canonical(record: MarketDataRecord, *, security_id: str = "JP:6758"):
    return canonical_from_daily_record(
        record,
        security_id=security_id,
        provider_status=PROVIDER_OK,
        not_market_truth=False,
    )


def test_sony_exact_identity_fresh_close_is_usable() -> None:
    record = _canonical(_sony_daily())
    result = evaluate_price_identity_gate(record, expected=_expected())

    assert result.identity_status == IDENTITY_VERIFIED
    assert result.freshness_status == CANONICAL_FRESH
    assert result.validation_reasons == ()
    assert result.usable_for_current_valuation is True


def test_previous_year_same_calendar_date_is_blocked() -> None:
    record = _canonical(
        _sony_daily(market_date=date(2025, 8, 14), source_timestamp="2025-08-15T08:00:00+09:00")
    )
    result = evaluate_price_identity_gate(record, expected=_expected())

    assert result.identity_status == IDENTITY_FAILED
    assert "TRADING_DATE_MISMATCH" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_symbol_mismatch_is_blocked() -> None:
    record = _canonical(_sony_daily())
    result = evaluate_price_identity_gate(replace(record, symbol="6753"), expected=_expected())

    assert result.identity_status == IDENTITY_FAILED
    assert "SYMBOL_MISMATCH" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_security_id_mismatch_with_matching_symbol_is_blocked() -> None:
    record = _canonical(_sony_daily(), security_id="JP:6753")
    result = evaluate_price_identity_gate(record, expected=_expected())

    assert record.symbol == "6758"
    assert result.identity_status == IDENTITY_FAILED
    assert "SECURITY_ID_MISMATCH" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_intraday_when_close_expected_is_blocked() -> None:
    record = _canonical(_sony_daily())
    result = evaluate_price_identity_gate(replace(record, price_type=PRICE_INTRADAY), expected=_expected())

    assert result.identity_status == IDENTITY_FAILED
    assert "PRICE_TYPE_MISMATCH" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_stale_source_is_blocked() -> None:
    record = _canonical(_sony_daily(source_timestamp="2026-08-16T13:00:00+09:00"))
    result = evaluate_price_identity_gate(record, expected=_expected())

    assert result.freshness_status == CANONICAL_STALE
    assert "STALE_SOURCE" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_split_basis_mismatch_is_blocked() -> None:
    record = _canonical(_sony_daily(basis="raw"))
    result = evaluate_price_identity_gate(record, expected=_expected())

    assert result.identity_status == IDENTITY_FAILED
    assert "ADJUSTMENT_BASIS_MISMATCH" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_naive_source_timestamp_is_unknown_and_blocked() -> None:
    record = _canonical(_sony_daily(source_timestamp="2026-08-15T08:00:00"))
    result = evaluate_price_identity_gate(record, expected=_expected())

    assert result.freshness_status == CANONICAL_UNKNOWN
    assert "NAIVE_TIMESTAMP" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_fixture_not_market_truth_and_missing_credential_are_blocked() -> None:
    record = canonical_from_daily_record(
        _sony_daily(),
        security_id="JP:6758",
        provider_status=PROVIDER_CREDENTIAL_MISSING,
        not_market_truth=True,
    )
    result = evaluate_price_identity_gate(record, expected=_expected())

    assert result.provider_status == PROVIDER_CREDENTIAL_MISSING
    assert "PROVIDER_CREDENTIAL_MISSING" in result.validation_reasons
    assert "NOT_MARKET_TRUTH" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_provenance_must_be_explicit() -> None:
    with pytest.raises(TypeError):
        canonical_from_daily_record(_sony_daily(), security_id="JP:6758")


def test_provider_ok_is_explicitly_preserved() -> None:
    record = _canonical(_sony_daily())
    result = evaluate_price_identity_gate(record, expected=_expected())

    assert result.provider_status == PROVIDER_OK


@pytest.mark.parametrize("symbol", ["6501", "6503", "6622"])
def test_ai_dc_price_fixture_v1_exact_identity_fresh_close_is_usable(symbol: str) -> None:
    trading_date = date(2026, 8, 14)
    source_observed_at = "2026-08-15T08:00:00+09:00"
    security_id = f"JP:{symbol}"

    daily = MarketDataRecord(
        instrument_code=symbol,
        instrument_kind="security",
        market_date=trading_date,
        source="JQUANTS_V2",
        source_timestamp=source_observed_at,
        open=3000.0,
        high=3050.0,
        low=2980.0,
        close=3020.0,
        volume=5_000_000.0,
        adjustment_basis="split_adjusted",
    )
    expected = PriceIdentityExpectation(
        security_id=security_id,
        symbol=symbol,
        exchange="TSE",
        trading_date=trading_date,
        price_type=PRICE_CLOSE,
        currency="JPY",
        adjustment_basis="split_adjusted",
    )
    record = canonical_from_daily_record(
        daily,
        security_id=security_id,
        provider_status=PROVIDER_OK,
        not_market_truth=False,
    )
    result = evaluate_price_identity_gate(record, expected=expected)

    assert result.identity_status == IDENTITY_VERIFIED
    assert result.freshness_status == CANONICAL_FRESH
    assert result.validation_reasons == ()
    assert result.usable_for_current_valuation is True


@pytest.mark.parametrize("symbol", ["6501", "6503", "6622"])
def test_ai_dc_price_fixture_v1_fail_closed_behavior(symbol: str) -> None:
    trading_date = date(2026, 8, 14)
    source_observed_at = "2026-08-15T08:00:00+09:00"
    security_id = f"JP:{symbol}"

    daily = MarketDataRecord(
        instrument_code=symbol,
        instrument_kind="security",
        market_date=trading_date,
        source="JQUANTS_V2",
        source_timestamp=source_observed_at,
        open=3000.0,
        high=3050.0,
        low=2980.0,
        close=3020.0,
        volume=5_000_000.0,
        adjustment_basis="split_adjusted",
    )
    expected = PriceIdentityExpectation(
        security_id=security_id,
        symbol=symbol,
        exchange="TSE",
        trading_date=trading_date,
        price_type=PRICE_CLOSE,
        currency="JPY",
        adjustment_basis="split_adjusted",
    )

    # Stale source timestamp
    stale_record = canonical_from_daily_record(
        replace(daily, source_timestamp="2026-08-16T13:00:00+09:00"),
        security_id=security_id,
        provider_status=PROVIDER_OK,
        not_market_truth=False,
    )
    stale_res = evaluate_price_identity_gate(stale_record, expected=expected)
    assert stale_res.freshness_status == CANONICAL_STALE
    assert stale_res.usable_for_current_valuation is False

    # Identity / symbol mismatch
    mismatch_record = canonical_from_daily_record(
        replace(daily, instrument_code="9999"),
        security_id=security_id,
        provider_status=PROVIDER_OK,
        not_market_truth=False,
    )
    mismatch_res = evaluate_price_identity_gate(mismatch_record, expected=expected)
    assert mismatch_res.identity_status == IDENTITY_FAILED
    assert mismatch_res.usable_for_current_valuation is False

    # Not market truth & provider failure
    fake_record = canonical_from_daily_record(
        daily,
        security_id=security_id,
        provider_status=PROVIDER_CREDENTIAL_MISSING,
        not_market_truth=True,
    )
    fake_res = evaluate_price_identity_gate(fake_record, expected=expected)
    assert fake_res.provider_status == PROVIDER_CREDENTIAL_MISSING
    assert fake_res.not_market_truth is True
    assert fake_res.usable_for_current_valuation is False


# --- #1030: price value and price_as_of / source timestamp integrity ---------

def _fresh_record():
    return _canonical(_sony_daily())


@pytest.mark.parametrize("price,reason", [
    (0.0, "PRICE_NON_POSITIVE"),
    (-1.0, "PRICE_NON_POSITIVE"),
    (float("nan"), "PRICE_NON_FINITE"),
    (float("inf"), "PRICE_NON_FINITE"),
    (float("-inf"), "PRICE_NON_FINITE"),
    (True, "PRICE_INVALID_TYPE"),
    (False, "PRICE_INVALID_TYPE"),
    ("4030", "PRICE_INVALID_TYPE"),
    (None, "PRICE_INVALID_TYPE"),
])
def test_invalid_price_is_not_usable(price, reason) -> None:
    result = evaluate_price_identity_gate(replace(_fresh_record(), price=price), expected=_expected())
    assert reason in result.validation_reasons
    assert result.usable_for_current_valuation is False
    # identity fields still match: value problems are reported separately from identity
    assert result.identity_status == IDENTITY_VERIFIED


def test_positive_integer_price_is_accepted() -> None:
    result = evaluate_price_identity_gate(replace(_fresh_record(), price=4030), expected=_expected())
    assert result.usable_for_current_valuation is True


@pytest.mark.parametrize("price_as_of,reason", [
    ("2026-08-14 15:30", "PRICE_AS_OF_NAIVE"),
    ("2026-08-14 15:30:00+09:00", "PRICE_AS_OF_NOT_JST_CONTRACT"),
    ("not-a-time", "PRICE_AS_OF_INVALID"),
    ("2026-02-30T15:30:00+09:00", "PRICE_AS_OF_INVALID"),
    (None, "PRICE_AS_OF_INVALID"),
    (20260814, "PRICE_AS_OF_INVALID"),
    ("2026-08-14T15:30:00", "PRICE_AS_OF_NAIVE"),
    ("2026-08-14T06:30:00+00:00", "PRICE_AS_OF_NOT_JST_CONTRACT"),
    ("2026-08-14T06:30:00Z", "PRICE_AS_OF_NOT_JST_CONTRACT"),
    ("2026-08-14T15:30:00.123+09:00", "PRICE_AS_OF_NOT_JST_CONTRACT"),
    ("2026-08-13T15:30:00+09:00", "PRICE_AS_OF_TRADING_DATE_MISMATCH"),
    ("2026-08-15T09:00:00+09:00", "PRICE_AS_OF_TRADING_DATE_MISMATCH"),
])
def test_invalid_or_inconsistent_price_as_of_is_not_usable(price_as_of, reason) -> None:
    result = evaluate_price_identity_gate(replace(_fresh_record(), price_as_of=price_as_of), expected=_expected())
    assert reason in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_utc_instant_on_previous_utc_day_is_still_rejected_not_reinterpreted() -> None:
    # 2026-08-13T23:00:00Z is 2026-08-14 08:00 JST, but the contract requires the JST form
    result = evaluate_price_identity_gate(replace(_fresh_record(), price_as_of="2026-08-13T23:00:00+00:00"),
                                          expected=_expected())
    assert "PRICE_AS_OF_NOT_JST_CONTRACT" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_price_as_of_after_source_observation_is_not_usable() -> None:
    record = replace(_fresh_record(), price_as_of="2026-08-14T15:30:00+09:00",
                     source_observed_at="2026-08-14T15:00:00+09:00")
    result = evaluate_price_identity_gate(record, expected=_expected())
    assert "PRICE_AS_OF_AFTER_SOURCE_OBSERVATION" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_intraday_price_with_any_jst_time_on_trading_date_is_usable_without_session_hours() -> None:
    expected = replace(_expected(), price_type=PRICE_INTRADAY)
    record = replace(_fresh_record(), price_type=PRICE_INTRADAY, price_as_of="2026-08-14T20:45:00+09:00")
    result = evaluate_price_identity_gate(record, expected=expected)
    assert result.validation_reasons == ()
    assert result.usable_for_current_valuation is True


def test_unsupported_price_type_is_not_usable_even_if_expected_matches() -> None:
    expected = replace(_expected(), price_type="vwap")
    result = evaluate_price_identity_gate(replace(_fresh_record(), price_type="vwap"), expected=expected)
    assert "PRICE_TYPE_UNSUPPORTED" in result.validation_reasons
    assert result.usable_for_current_valuation is False


@pytest.mark.parametrize("observed", [None, 20260815, b"2026-08-15T08:00:00+09:00", ["2026-08-15T08:00:00+09:00"]])
def test_non_string_source_timestamp_fails_closed_without_raising(observed) -> None:
    result = evaluate_price_identity_gate(replace(_fresh_record(), source_observed_at=observed), expected=_expected())
    assert result.freshness_status == CANONICAL_UNKNOWN
    assert "SOURCE_TIMESTAMP_INVALID" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_datetime_trading_date_is_not_treated_as_a_date() -> None:
    from datetime import datetime as _dt
    record = replace(_fresh_record(), trading_date=_dt(2026, 8, 14, 15, 30))
    result = evaluate_price_identity_gate(record, expected=_expected())
    assert result.usable_for_current_valuation is False


def test_valid_fixture_reasons_unchanged() -> None:
    result = evaluate_price_identity_gate(_fresh_record(), expected=_expected())
    assert result.validation_reasons == ()
    assert result.usable_for_current_valuation is True


# --- Rei #1055 (b750882): overflow and type guards ---------------------------

def test_integer_price_too_large_for_float_is_out_of_range_not_raised() -> None:
    result = evaluate_price_identity_gate(replace(_fresh_record(), price=10**400), expected=_expected())
    assert "PRICE_OUT_OF_RANGE" in result.validation_reasons
    assert result.usable_for_current_valuation is False


@pytest.mark.parametrize("price_type", [[], {}, None, 1, ("close",)])
def test_non_string_price_type_fails_closed_without_raising(price_type) -> None:
    result = evaluate_price_identity_gate(replace(_fresh_record(), price_type=price_type), expected=_expected())
    assert "PRICE_TYPE_UNSUPPORTED" in result.validation_reasons
    assert result.usable_for_current_valuation is False


@pytest.mark.parametrize("trading_date", [None, "2026-08-14", 20260814])
def test_malformed_trading_date_fails_closed_without_raising(trading_date) -> None:
    result = evaluate_price_identity_gate(replace(_fresh_record(), trading_date=trading_date), expected=_expected())
    assert result.freshness_status == CANONICAL_UNKNOWN
    assert "TRADING_DATE_INVALID" in result.validation_reasons
    assert result.usable_for_current_valuation is False


def test_max_trading_date_is_invalid_even_when_expected_matches() -> None:
    record = replace(_fresh_record(), trading_date=date.max, price_as_of="9999-12-31T15:30:00+09:00",
                     source_observed_at="9999-12-31T16:00:00+09:00")
    result = evaluate_price_identity_gate(record, expected=replace(_expected(), trading_date=date.max))
    assert "TRADING_DATE_INVALID" in result.validation_reasons
    assert result.usable_for_current_valuation is False


@pytest.mark.parametrize("observed", ["9999-12-31T23:59:59-23:59", "0001-01-01T00:00:00+23:59"])
def test_extreme_offset_source_timestamp_fails_closed_without_raising(observed) -> None:
    result = evaluate_price_identity_gate(replace(_fresh_record(), source_observed_at=observed), expected=_expected())
    assert result.freshness_status == CANONICAL_UNKNOWN
    assert "SOURCE_TIMESTAMP_INVALID" in result.validation_reasons
    assert result.usable_for_current_valuation is False
