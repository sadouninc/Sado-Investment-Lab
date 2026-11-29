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
    return build_reentry_exit_price_context(
        [_exit()] if exits is None else exits,
        _price() if price is None else price,
        as_of="2026-11-27T06:30:00Z",
        **changes,
    )


def test_compares_weighted_exit_price_and_counts_business_days():
    result = _run(
        exits=[
            _exit(price="1000", quantity="100", traded_on="2026-11-19"),
            _exit(price="1100", quantity="100", traded_on="2026-11-20"),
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

