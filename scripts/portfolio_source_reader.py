"""Read verified cash and derived margin as separate observations."""
import json
from datetime import date, datetime, timedelta
from pathlib import Path


def _read(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("positions"), list):
        raise ValueError(f"{path.name}: invalid portfolio document")
    return value


def read_portfolio_sources(cash_path: Path, margin_path: Path) -> dict:
    """Return source-separated rows; never upgrade derived quantities to verified."""
    cash, margin = _read(cash_path), _read(margin_path)
    if cash.get("verification_status") != "VERIFIED":
        raise ValueError("cash observation is not verified")
    cash_date = date.fromisoformat(cash.get("verification_as_of") or cash["as_of"])
    observed_at = margin.get("observed_at")
    if not isinstance(observed_at, str):
        raise ValueError("margin observation requires observed_at")
    timestamp = datetime.fromisoformat(observed_at)
    if timestamp.utcoffset() != timedelta(hours=9):
        raise ValueError("margin observation must carry a JST timestamp")
    result = {}
    for label, rows, as_of, origin in (
        ("cash", cash["positions"], cash_date, "VERIFIED"),
        ("margin", margin["positions"], timestamp.date(), "DERIVED"),
    ):
        output = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"{label}: invalid position")
            if label == "cash" and row.get("position_type") in {"margin_long", "margin_short"}:
                continue  # Legacy combined snapshot; margin comes only from its own source.
            code, name, quantity = (row.get(k) for k in ("security_code", "security_name", "quantity"))
            if not isinstance(code, str) or not code or not isinstance(name, str) or not name:
                raise ValueError(f"{label}: invalid security identity")
            if type(quantity) is not int or quantity <= 0:
                raise ValueError(f"{label}: invalid quantity")
            if label == "margin":
                if row.get("quantity_source") != "DERIVED" or row.get("side") not in ("BUY", "SELL"):
                    raise ValueError("margin: invalid side or provenance")
                kind = "margin_long" if row["side"] == "BUY" else "margin_short"
            elif row.get("position_type") == "cash":
                kind = "cash"
            else:
                raise ValueError("cash: invalid position type")
            output.append(dict(security_code=code, security_name=name, quantity=quantity,
                               position_type=kind, quantity_source=origin, as_of=as_of.isoformat()))
        result[label] = dict(as_of=as_of.isoformat(), positions=output)
    return result
