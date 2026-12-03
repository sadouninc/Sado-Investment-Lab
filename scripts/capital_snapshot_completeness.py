"""Field completeness for raw canonical capital snapshot facts."""
from collections.abc import Mapping
from math import isfinite

from scripts.morning_dataset.providers.capital import NUMERIC_FACTS


def diagnose_capital_snapshot(snapshot: Mapping[str, object]) -> dict[str, str]:
    """Report field states without copying values or inferring unavailable facts."""
    result = {}
    for field in NUMERIC_FACTS:
        if field not in snapshot:
            status = "MISSING"
        else:
            value = snapshot[field]
            if value is None:
                status = "NULL"
            elif type(value) not in (int, float) or (
                isinstance(value, float) and not isfinite(value)
            ):
                status = "INVALID"
            else:
                status = "ZERO" if value == 0 else "PRESENT"
        result[field] = status
    return result
