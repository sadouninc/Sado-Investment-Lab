from scripts.reentry_exit_price_context import build_reentry_exit_price_context


def _exit(**changes):
    row = {
        "security_code": "6702",
        "asset_type": "CASH_EQUITY",
        "side": "SELL",
        "settlement_status": "CONFIRMED",
        "price": "1000",
        "quantity": "100",
        "traded_on": "2026-11-20",
        "split_factor": 1,
        "fill_id": "fill-1",
    }
    row.update(changes)
    return row


def _price(**changes):
    row = {
        "security_code": "6702",
        "asset_type": "CASH_EQUITY",
        "price": "900",
        "verified": True,
        "observed_at": "2026-11-27T06:00:00Z",
    }
    row.update(changes)
    return row


def _run(exits=None, price=None, **changes):
    options = {
        "as_of": "2026-11-27T06:30:00Z",
        "exit_group_complete": True,
        "trading_calendar_complete": True,
        "holidays": [],
    }
    options.update(changes)
    return build_reentry_exit_price_context(
        [_exit()] if exits is None else exits,
        _price() if price is None else price,
        **options,
    )


def test_compares_weighted_exit_price_and_counts_business_days():
    result = _run(
        exits=[
            _exit(fill_id="fill-1", price="1000", quantity="100", traded_on="2026-11-19"),
            _exit(fill_id="fill-2", price="1100", quantity="100", traded_on="2026-11-20"),
        ],
        holidays=["2026-11-23"],
    )

    assert result == {
        "status": "AVAILABLE",
        "security_code": "6702",
        "aggregation": "QUANTITY_WEIGHTED_AVERAGE_CONFIRMED_SELLS",
        "exit_price": 1050.0,
        "current_price": 900.0,
        "price_difference": -150.0,
        "percentage_difference": -14.285714285714286,
        "latest_exit_date": "2026-11-20",
        "elapsed_business_days": 4,
        "decision_authority": "NONE",
    }


def test_requires_a_verified_fresh_current_price():
    assert _run(price=_price(verified=False))["reason"] == "CURRENT_PRICE_UNVERIFIED"
    assert _run(price=_price(observed_at="2026-11-25T06:00:00Z"))["reason"] == "CURRENT_PRICE_STALE"


def test_rejects_unconfirmed_exit_and_security_mismatch():
    assert _run(exits=[_exit(settlement_status="PENDING")])["reason"] == "EXIT_NOT_CONFIRMED"
    assert _run(price=_price(security_code="6758"))["reason"] == "SECURITY_MISMATCH"


def test_rejects_credit_cash_mix_and_stock_split():
    assert _run(exits=[_exit(asset_type="MARGIN_EQUITY")])["reason"] == "CREDIT_CASH_MIXED_OR_UNSUPPORTED"
    assert _run(exits=[_exit(split_factor="2")])["reason"] == "STOCK_SPLIT_UNSUPPORTED"
    assert _run(exits=[_exit(split_factor="1.00")])["status"] == "AVAILABLE"
    missing_split = _exit()
    del missing_split["split_factor"]
    assert _run(exits=[missing_split])["reason"] == "SPLIT_FACTOR_UNVERIFIED"


def test_invalid_values_and_missing_exit_fail_closed():
    assert _run(exits=[])["reason"] == "NO_CONFIRMED_EXIT"
    assert _run(exits=[_exit(price="NaN")])["reason"] == "INVALID_EXIT_FILL"
    assert _run(price=_price(price="Infinity"))["reason"] == "INVALID_CURRENT_PRICE"


def test_does_not_mutate_inputs():
    exits = [_exit()]
    price = _price()
    before = (exits[0].copy(), price.copy())
    _run(exits=exits, price=price)
    assert (exits[0], price) == before


def test_requires_complete_unique_exit_group_and_trading_calendar():
    assert _run(exit_group_complete=False)["reason"] == "EXIT_GROUP_NOT_COMPLETE"
    duplicate = [_exit(), _exit()]
    assert _run(exits=duplicate)["reason"] == "INVALID_OR_DUPLICATE_FILL"
    assert _run(holidays=None)["reason"] == "TRADING_CALENDAR_REQUIRED"
    assert _run(trading_calendar_complete=False)["reason"] == "TRADING_CALENDAR_INCOMPLETE"


def test_rejects_invalid_shapes_policy_bool_and_unhashable_code():
    assert _run(exits=[None])["reason"] == "INVALID_EXIT_GROUP"
    assert _run(exits=[_exit(security_code=["6702"])])["reason"] == "INVALID_SECURITY_CODE"
    assert _run(exits=[_exit(asset_type=[])])["reason"] == "INVALID_ASSET_TYPE"
    assert _run(max_price_age_seconds=True)["reason"] == "INVALID_FRESHNESS_POLICY"
    assert _run(holidays=1)["reason"] == "INVALID_HOLIDAY"


def test_numeric_overflow_fails_closed():
    assert _run(exits=[_exit(price="1e1000000")])["reason"] == "NUMERIC_OUT_OF_RANGE"
    assert _run(price=_price(price="1e400"))["reason"] == "NUMERIC_OUT_OF_RANGE"
    assert _run(price=_price(price="1e-400"))["reason"] == "NUMERIC_OUT_OF_RANGE"


def test_observed_day_uses_japan_exchange_date():
    result = _run(
        exits=[_exit(traded_on="2026-11-28")],
        price=_price(observed_at="2026-11-27T15:30:00Z"),
        as_of="2026-11-27T16:00:00Z",
    )
    assert result["status"] == "AVAILABLE"
    assert result["elapsed_business_days"] == 0


def test_datetime_year_boundary_overflow_fails_closed():
    result = _run(
        price=_price(observed_at="0001-01-01T00:00:00+14:00"),
        as_of="2026-11-27T06:30:00Z",
    )
    assert result["reason"] == "INVALID_PRICE_TIMESTAMP"

