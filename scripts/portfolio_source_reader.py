"""Read verified cash and derived margin as separate observations (#1232).

``data/portfolio/current.json`` carries the VERIFIED observation of cash (現物)
holdings. ``data/portfolio/margin-positions.json`` carries the Owner-approved public
projection of margin positions, whose quantities are DERIVED from the broker screen.
Readers must not upgrade DERIVED quantities to VERIFIED, and must not treat a missing
or unreadable margin observation as "no margin" (#1232 7417098723 / 7498770100).

Every validation failure raises ``ValueError`` (a missing file raises
``FileNotFoundError``), so callers can fail closed with a single ``except``.
"""
import json
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASH_PATH = ROOT / "data" / "portfolio" / "current.json"
DEFAULT_MARGIN_PATH = ROOT / "data" / "portfolio" / "margin-positions.json"
MARGIN_TYPES = frozenset({"margin_long", "margin_short"})


def _read(path: Path) -> dict:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("positions"), list):
        raise ValueError(f"{Path(path).name}: invalid portfolio document")
    return value


def _cash_date(cash: dict) -> date:
    value = cash.get("verification_as_of") or cash.get("as_of")
    if not isinstance(value, str):
        raise ValueError("cash observation requires as_of")
    return date.fromisoformat(value)


def _rows(label: str, rows: list, as_of: date, origin: str) -> list[dict]:
    output = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{label}: invalid position")
        if label == "cash" and row.get("position_type") in MARGIN_TYPES:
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
    return output


def read_cash_source(cash_path: Path) -> dict:
    """VERIFIED cash rows of ``current.json``; legacy margin rows in it are dropped."""
    cash = _read(cash_path)
    if cash.get("verification_status") != "VERIFIED":
        raise ValueError("cash observation is not verified")
    as_of = _cash_date(cash)
    return dict(as_of=as_of.isoformat(), positions=_rows("cash", cash["positions"], as_of, "VERIFIED"))


def read_margin_source(margin_path: Path) -> dict:
    """DERIVED margin rows of ``margin-positions.json``, dated by its own JST observation."""
    margin = _read(margin_path)
    observed_at = margin.get("observed_at")
    if not isinstance(observed_at, str):
        raise ValueError("margin observation requires observed_at")
    timestamp = datetime.fromisoformat(observed_at)
    if timestamp.utcoffset() != timedelta(hours=9):
        raise ValueError("margin observation must carry a JST timestamp")
    as_of = timestamp.date()
    return dict(as_of=as_of.isoformat(), positions=_rows("margin", margin["positions"], as_of, "DERIVED"))


def read_portfolio_sources(cash_path: Path, margin_path: Path) -> dict:
    """Return source-separated rows; never upgrade derived quantities to verified."""
    return dict(cash=read_cash_source(cash_path), margin=read_margin_source(margin_path))


def observation_status(as_of: str, today: date, max_age_days: int) -> str:
    """CURRENT / STALE by the observation's own date; a future date is UNKNOWN."""
    age = (today - date.fromisoformat(as_of)).days
    if age < 0:
        return "UNKNOWN"
    return "STALE" if age > max_age_days else "CURRENT"


def margin_label(sources: dict) -> str:
    """Japanese label for the margin side, e.g. ``信用建玉：推定（基準日 2026-12-01、3銘柄）``."""
    margin = sources["margin"]
    count = len({row["security_code"] for row in margin["positions"]})
    if not count:
        return f"信用建玉：なし（基準日 {margin['as_of']} の観測）"
    return f"信用建玉：推定（基準日 {margin['as_of']}、{count}銘柄）"


def combined_positions(sources: dict) -> list[dict]:
    """Cash and margin rows in the existing ``positions`` schema, each with its own provenance.

    Rows keep ``quantity_source`` (VERIFIED / DERIVED) and ``as_of`` so a reader can never
    present a derived margin quantity as verified.
    """
    return [dict(row) for row in sources["cash"]["positions"]] + [
        dict(row) for row in sources["margin"]["positions"]
    ]
