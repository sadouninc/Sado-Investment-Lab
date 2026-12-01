"""Read-only fee-inclusive P&L confirmation status for closed trades (#1059).

Reads rows that follow the canonical SQLite contract created by
``scripts/import_sbi_executions.py`` (``executions`` and ``closed_trades``) and
reports, for each closed lot, whether its fee-inclusive P&L can be confirmed from
explicit fees and taxes.

Principles:
- Only explicit ``fee`` / ``tax`` values are counted. A missing value (``None``) is
  never treated as zero: the lot becomes ``COST_UNKNOWN`` and is excluded from the
  confirmed totals. (The existing ``build_closed_trades.py`` writes
  ``allocated_costs`` with ``(fee or 0)``, so that column is not trusted here; costs
  are recomputed from the executions.)
- Costs are allocated with the same pro-rata rule as ``build_closed_trades.py``:
  ``cost * closed_quantity / execution_quantity`` for the opening and the closing
  execution.
- Duplicate execution ids or duplicate (open, close) lot pairs reject the whole
  summary (``REJECTED``) and no totals are produced.
- The executions contract has no currency column (amounts are imported in yen).
  If rows carry a ``currency`` key, mixed values or a partial presence reject the
  whole summary (``CURRENCY_MISMATCH``) instead of adding different currencies.
- Negative fees, non-finite numbers, numbers outside the technical limits
  (``|x| >= 10**15``, more than 28 significant digits (#1174), or non-zero
  ``|x| < 1e-12`` (#1179)) and inconsistent
  quantities make the lot
  ``INVALID``; other lots are still reported. This includes several lots that
  together draw more than an execution's quantity (``*_execution_overallocated``:
  every lot referencing that execution is INVALID, because costs would be counted
  twice) and a lot whose ``security_code`` / ``account`` differs from a referenced
  execution when both sides carry a value.
- No database writes, thresholds, judgements or orders.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

SCHEMA = "trade_fee_context_v1"
CONTRACT_CURRENCY_NOTE = "executions契約（通貨列なし・円建て取込）"
TOLERANCE = Decimal("0.000000001")
NUMBER_ABS_LIMIT = Decimal(10) ** 15  # technical limit shared with portfolio_state (#1174)
NUMBER_MIN_NONZERO = Decimal("1e-12")  # technical lower bound for non-zero values (#1179)
NUMBER_MAX_SIGNIFICANT_DIGITS = 28


class NumberOutOfRangeError(ValueError):
    """A finite number beyond the technical data-validity limit (#1174)."""

LOT_CONFIRMED = "CONFIRMED"
LOT_COST_UNKNOWN = "COST_UNKNOWN"
LOT_INVALID = "INVALID"

STATUS_COMPLETE = "COMPLETE"
STATUS_PARTIAL = "PARTIAL"
STATUS_EMPTY = "EMPTY"
STATUS_REJECTED = "REJECTED"


def _get(row: Mapping[str, Any] | Any, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def _has_key(row: Mapping[str, Any] | Any, key: str) -> bool:
    if isinstance(row, Mapping):
        return key in row
    keys = getattr(row, "keys", None)
    return bool(keys) and key in keys()


def _significant_digits(number: Decimal) -> int:
    """Significant digits of a finite Decimal, counted exactly.

    ``normalize()`` is not used because it rounds to the context precision (28), which
    would hide a 29th digit. Trailing zeros of the coefficient are not counted.
    """
    digits = number.as_tuple().digits
    end = len(digits)
    while end > 1 and digits[end - 1] == 0:
        end -= 1
    start = 0
    while start < end - 1 and digits[start] == 0:
        start += 1
    return end - start


def _number(value: Any) -> Decimal | None:
    """Explicit finite number as Decimal; ``None`` stays ``None``.

    Raises ``ValueError`` for values that are present but not a finite number.
    """

    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"not a number: {value!r}")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"not a number: {value!r}") from exc
    if not number.is_finite():
        raise ValueError(f"not a finite number: {value!r}")
    # Same technical data-validity limit as portfolio_state._quantity (#1174): values this
    # large or long would turn into inf / lose precision; the lot becomes INVALID instead.
    if number.copy_abs() >= NUMBER_ABS_LIMIT:  # copy_abs: no context, so no decimal.Overflow
        raise NumberOutOfRangeError(f"exceeds technical limit (|x| < 10**15): {value!r}")
    if not number.is_zero() and number.copy_abs() < NUMBER_MIN_NONZERO:  # zero stays allowed
        raise NumberOutOfRangeError(f"non-zero value below technical limit (|x| >= 1e-12): {value!r}")
    if _significant_digits(number) > NUMBER_MAX_SIGNIFICANT_DIGITS:
        raise NumberOutOfRangeError(f"more than {NUMBER_MAX_SIGNIFICANT_DIGITS} significant digits: {value!r}")
    return number


def _row_id(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not (text.isascii() and text.isdecimal()):
        return None
    return int(text)


def _currency_check(rows: Iterable[Any]) -> tuple[str | None, list[str]]:
    """Return (currency_label, problems)."""

    present: set[str] = set()
    missing = 0
    for row in rows:
        raw = _get(row, "currency") if _has_key(row, "currency") else None
        text = str(raw).strip().upper() if raw is not None else ""
        if text:
            present.add(text)
        else:
            missing += 1
    if not present:
        return CONTRACT_CURRENCY_NOTE, []
    if len(present) > 1:
        return None, [f"CURRENCY_MISMATCH: {', '.join(sorted(present))}"]
    if missing:
        return None, [f"CURRENCY_MISMATCH: {next(iter(present))} と通貨未記載が混在"]
    return next(iter(present)), []


def _execution_cost(execution: Any) -> tuple[Decimal | None, Decimal | None, list[str], list[str]]:
    """Return (fee, tax, unknown_fields, invalid_reasons) for one execution."""

    unknown: list[str] = []
    invalid: list[str] = []
    values: dict[str, Decimal | None] = {}
    for field in ("fee", "tax"):
        try:
            values[field] = _number(_get(execution, field))
        except NumberOutOfRangeError:  # finite, but beyond the technical limit (#1174)
            values[field] = None
            invalid.append(f"{field}_out_of_range")
            continue
        except ValueError:
            values[field] = None
            invalid.append(f"{field}_not_finite")
            continue
        if values[field] is None:
            unknown.append(field)
    fee = values["fee"]
    if fee is not None and fee < 0:
        invalid.append("negative_fee")
    return values["fee"], values["tax"], unknown, invalid


def _identity_mismatches(lot: Any, opening: Any, closing: Any) -> list[str]:
    """Fields present on both the lot and an execution that do not match."""

    reasons: list[str] = []
    for field in ("security_code", "account"):
        expected = _get(lot, field)
        if expected is None or str(expected).strip() == "":
            continue
        for role, execution in (("open", opening), ("close", closing)):
            actual = _get(execution, field)
            if actual is None or str(actual).strip() == "":
                continue
            if str(actual).strip() != str(expected).strip():
                reasons.append(f"{role}_{field}_mismatch")
    return reasons


def _execution_usage(lots: Iterable[Any]) -> dict[int, Decimal]:
    """Total closed quantity that all lots draw from each execution id."""

    usage: dict[int, Decimal] = {}
    for lot in lots:
        try:
            quantity = _number(_get(lot, "quantity"))
        except ValueError:
            continue
        if quantity is None or quantity <= 0:
            continue
        ids = {_row_id(_get(lot, "open_execution_id")), _row_id(_get(lot, "close_execution_id"))}
        for row_id in ids - {None}:
            usage[row_id] = usage.get(row_id, Decimal(0)) + quantity
    return usage


def _lot_status(
    lot: Any,
    executions: Mapping[int, Any],
    usage: Mapping[int, Decimal] | None = None,
) -> dict[str, Any]:
    open_id = _row_id(_get(lot, "open_execution_id"))
    close_id = _row_id(_get(lot, "close_execution_id"))
    result: dict[str, Any] = {
        "open_execution_id": open_id,
        "close_execution_id": close_id,
        "security_code": _get(lot, "security_code"),
        "security_name": _get(lot, "security_name"),
        "close_date": _get(lot, "close_date"),
        "status": LOT_INVALID,
        "gross_pnl": None,
        "fee": None,
        "tax": None,
        "allocated_costs": None,
        "net_pnl": None,
        "unknown_fields": [],
        "reasons": [],
    }
    reasons: list[str] = result["reasons"]

    opening = executions.get(open_id) if open_id is not None else None
    closing = executions.get(close_id) if close_id is not None else None
    if opening is None:
        reasons.append("open_execution_missing")
    if closing is None:
        reasons.append("close_execution_missing")
    if open_id is not None and open_id == close_id:
        reasons.append("same_open_and_close_execution")

    try:
        quantity = _number(_get(lot, "quantity"))
    except ValueError:
        quantity = None
    if quantity is None or quantity <= 0:
        reasons.append("invalid_lot_quantity")

    try:
        gross = _number(_get(lot, "gross_pnl"))
    except ValueError:
        gross = None
    if gross is None:
        reasons.append("gross_pnl_missing_or_invalid")
    result["gross_pnl"] = float(gross) if gross is not None else None

    if reasons:
        return result
    reasons.extend(_identity_mismatches(lot, opening, closing))

    fee_total = Decimal(0)
    tax_total = Decimal(0)
    unknown: list[str] = []
    for role, execution in (("open", opening), ("close", closing)):
        try:
            exec_qty = _number(_get(execution, "quantity"))
        except ValueError:
            exec_qty = None
        if exec_qty is None or exec_qty <= 0:
            reasons.append(f"{role}_execution_invalid_quantity")
            continue
        if quantity - exec_qty > TOLERANCE:
            reasons.append(f"lot_quantity_exceeds_{role}_execution")
            continue
        used = (usage or {}).get(_row_id(_get(execution, "id")))
        if used is not None and used - exec_qty > TOLERANCE:
            # Several lots together draw more than the execution quantity, so the
            # pro-rata costs would be counted more than once.
            reasons.append(f"{role}_execution_overallocated")
            continue
        fee, tax, missing, invalid = _execution_cost(execution)
        reasons.extend(f"{role}_{reason}" for reason in invalid)
        unknown.extend(f"{role}.{field}" for field in missing)
        share = quantity / exec_qty
        if fee is not None:
            fee_total += fee * share
        if tax is not None:
            tax_total += tax * share

    if reasons:
        return result
    result["unknown_fields"] = unknown
    if unknown:
        result["status"] = LOT_COST_UNKNOWN
        return result

    costs = fee_total + tax_total
    result.update(
        status=LOT_CONFIRMED,
        fee=float(fee_total),
        tax=float(tax_total),
        allocated_costs=float(costs),
        net_pnl=float(gross - costs),
    )
    return result


def summarize_trade_fee_context(
    executions: Iterable[Mapping[str, Any] | Any],
    closed_trades: Iterable[Mapping[str, Any] | Any],
) -> dict[str, Any]:
    """Summarize fee-inclusive P&L confirmation status of closed trade lots."""

    execution_rows = list(executions)
    lot_rows = list(closed_trades)
    problems: list[str] = []

    by_id: dict[int, Any] = {}
    for row in execution_rows:
        row_id = _row_id(_get(row, "id"))
        if row_id is None:
            problems.append("EXECUTION_ID_INVALID")
            continue
        if row_id in by_id:
            problems.append(f"DUPLICATE_EXECUTION: id={row_id}")
            continue
        by_id[row_id] = row

    seen_pairs: set[tuple[Any, Any]] = set()
    for lot in lot_rows:
        pair = (_row_id(_get(lot, "open_execution_id")), _row_id(_get(lot, "close_execution_id")))
        if pair in seen_pairs:
            problems.append(f"DUPLICATE_LOT: open={pair[0]} close={pair[1]}")
        seen_pairs.add(pair)

    currency, currency_problems = _currency_check(execution_rows)
    problems.extend(currency_problems)

    base: dict[str, Any] = {
        "schema": SCHEMA,
        "read_only": True,
        "currency": currency,
        "lot_count": len(lot_rows),
        "problems": problems,
    }
    if problems:
        base.update(status=STATUS_REJECTED, lots=[], counts=None, totals=None)
        return base

    usage = _execution_usage(lot_rows)
    lots = [_lot_status(lot, by_id, usage) for lot in lot_rows]
    counts = {
        LOT_CONFIRMED: sum(1 for lot in lots if lot["status"] == LOT_CONFIRMED),
        LOT_COST_UNKNOWN: sum(1 for lot in lots if lot["status"] == LOT_COST_UNKNOWN),
        LOT_INVALID: sum(1 for lot in lots if lot["status"] == LOT_INVALID),
    }
    confirmed = [lot for lot in lots if lot["status"] == LOT_CONFIRMED]
    totals = {
        "confirmed_lot_count": len(confirmed),
        "gross_pnl": _sum(lot["gross_pnl"] for lot in confirmed),
        "fee": _sum(lot["fee"] for lot in confirmed),
        "tax": _sum(lot["tax"] for lot in confirmed),
        "allocated_costs": _sum(lot["allocated_costs"] for lot in confirmed),
        "net_pnl": _sum(lot["net_pnl"] for lot in confirmed),
        "scope": "CONFIRMED lots only; COST_UNKNOWN / INVALID lots are excluded, not zero",
    }
    if not lots:
        status = STATUS_EMPTY
    elif counts[LOT_CONFIRMED] == len(lots):
        status = STATUS_COMPLETE
    else:
        status = STATUS_PARTIAL
    base.update(status=status, lots=lots, counts=counts, totals=totals)
    return base


def _sum(values: Iterable[float]) -> float:
    total = Decimal(0)
    for value in values:
        total += Decimal(str(value))
    return float(total)
