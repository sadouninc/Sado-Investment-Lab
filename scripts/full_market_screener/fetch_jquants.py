"""J-Quants V2 fetch boundary for the full-market screener (#1319 M2).

担当: 🪐ソラ（SORA_SCHEDULED）

Same client construction as ``scripts.boj_jquants_adapter`` (``jquantsapi.ClientV2``
unless a ``client_factory`` is injected), reusing its row helpers. Tests inject a fake
client, so nothing here reaches the network during CI.

* No ``JQUANTS_API_KEY`` -> ``PROVIDER_CREDENTIAL_MISSING`` before any client is built.
* Any client / provider error -> ``PROVIDER_UNAVAILABLE`` with the exception type only.
* Nothing is written to disk here; the caller decides where (private side only).

The master-list method name and bar field names are assumptions (M1 2.1 [推測]); the
result carries ``field_mapping_status: UNCONFIRMED`` until a private real run confirms them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from math import isfinite
import os
from typing import Any, Callable, Mapping

from scripts.boj_jquants_adapter import JQuantsV2MarketDataProvider
from scripts.boj_market_data import (
    PROVIDER_CREDENTIAL_MISSING,
    PROVIDER_OK,
    PROVIDER_UNAVAILABLE,
)

FIELD_MAPPING_STATUS = "UNCONFIRMED"
# 52 weeks (250 trading days) + margin, in calendar days.
DEFAULT_LOOKBACK_CALENDAR_DAYS = 380
# Candidate method names for the listed-company master on ClientV2 [推測].
MASTER_METHODS: tuple[str, ...] = ("get_eq_master", "get_listed_info")

BASIS_SPLIT_ADJUSTED = "split_adjusted"
BASIS_RAW = "raw"

_ADJUSTED_KEYS = {"open": "AdjO", "high": "AdjH", "low": "AdjL", "close": "AdjC", "volume": "AdjVo"}
_RAW_KEYS = {"open": "O", "high": "H", "low": "L", "close": "C", "volume": "Vo"}
_TURNOVER_KEYS = ("Va", "TurnoverValue")


@dataclass(frozen=True)
class FetchResult:
    status: str
    reasons: tuple[str, ...] = ()
    master_rows: list[dict[str, Any]] = field(default_factory=list)
    bar_rows: list[dict[str, Any]] = field(default_factory=list)
    topix_rows: list[dict[str, Any]] = field(default_factory=list)
    requested_from: str | None = None
    requested_to: str | None = None
    fetched_at: str | None = None
    field_mapping_status: str = FIELD_MAPPING_STATUS


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def normalize_bar_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Map one J-Quants daily bar to the screener's neutral bar shape.

    Adjusted values are used when the adjusted close is present. A row with neither an
    adjusted nor a raw close is a no-trade day (売買不成立): its close stays ``None`` (never 0)
    and it keeps the adjusted basis when the row carries adjusted fields, so it is dropped
    by the metrics step instead of being counted as an adjustment mismatch (review P2-1).
    Only a row with a raw close but no adjusted close is labelled ``raw``, so that a real
    mix is rejected (``ADJUSTMENT_MISMATCH``).
    """
    has_adjusted_fields = any(str(key).startswith("Adj") for key in row)
    if row.get("AdjC") is not None:
        keys, basis = _ADJUSTED_KEYS, BASIS_SPLIT_ADJUSTED
    elif row.get("C") is None:
        keys = _ADJUSTED_KEYS if has_adjusted_fields else _RAW_KEYS
        basis = BASIS_SPLIT_ADJUSTED if has_adjusted_fields else BASIS_RAW
    else:
        keys, basis = _RAW_KEYS, BASIS_RAW
    try:
        day = JQuantsV2MarketDataProvider._row_date(dict(row)).isoformat()
    except (TypeError, ValueError):
        day = None
    turnover = None
    for key in _TURNOVER_KEYS:
        turnover = _number(row.get(key))
        if turnover is not None:
            break
    return {
        "code": str(row.get("Code", "")).strip() or None,
        "date": day,
        "open": _number(row.get(keys["open"])),
        "high": _number(row.get(keys["high"])),
        "low": _number(row.get(keys["low"])),
        "close": _number(row.get(keys["close"])),
        "volume": _number(row.get(keys["volume"])),
        "turnover": turnover,
        "adjustment_basis": basis,
    }


def normalize_index_row(row: Mapping[str, Any]) -> dict[str, Any]:
    try:
        day = JQuantsV2MarketDataProvider._row_date(dict(row)).isoformat()
    except (TypeError, ValueError):
        day = None
    return {"date": day, "close": _number(row.get("C", row.get("Close")))}


class JQuantsFullMarketFetcher:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        client_factory: Callable[[str], object] | None = None,
        clock: Callable[[], datetime] | None = None,
        lookback_calendar_days: int = DEFAULT_LOOKBACK_CALENDAR_DAYS,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("JQUANTS_API_KEY")
        self.client_factory = client_factory
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        if lookback_calendar_days < 1:
            raise ValueError("lookback_calendar_days must be positive")
        self.lookback_calendar_days = lookback_calendar_days

    def _make_client(self) -> object:
        if self.client_factory is not None:
            return self.client_factory(self.api_key or "")
        import jquantsapi  # type: ignore[import-not-found]

        return jquantsapi.ClientV2(api_key=self.api_key)

    def fetch(self, as_of: date) -> FetchResult:
        if not self.api_key:
            return FetchResult(PROVIDER_CREDENTIAL_MISSING, reasons=("JQUANTS_API_KEY",))
        start = (as_of - timedelta(days=self.lookback_calendar_days)).isoformat()
        end = as_of.isoformat()
        rows = JQuantsV2MarketDataProvider._rows
        try:
            client = self._make_client()
            master_method = next(
                (getattr(client, name) for name in MASTER_METHODS if callable(getattr(client, name, None))),
                None,
            )
            if master_method is None:
                return FetchResult(PROVIDER_UNAVAILABLE, reasons=("adapter_error:master_method_missing",),
                                   requested_from=start, requested_to=end)
            master_rows = rows(master_method())
            bar_rows = rows(client.get_eq_bars_daily(from_yyyymmdd=start, to_yyyymmdd=end))  # type: ignore[attr-defined]
            topix_rows = rows(client.get_idx_bars_daily_topix(from_yyyymmdd=start, to_yyyymmdd=end))  # type: ignore[attr-defined]
        except (ImportError, AttributeError, KeyError, TypeError, ValueError) as exc:
            return FetchResult(PROVIDER_UNAVAILABLE, reasons=(f"adapter_error:{type(exc).__name__}",),
                               requested_from=start, requested_to=end)
        except Exception as exc:  # provider / network errors fail closed
            return FetchResult(PROVIDER_UNAVAILABLE, reasons=(f"provider_error:{type(exc).__name__}",),
                               requested_from=start, requested_to=end)
        return FetchResult(
            PROVIDER_OK,
            master_rows=master_rows,
            bar_rows=[normalize_bar_row(r) for r in bar_rows],
            topix_rows=[normalize_index_row(r) for r in topix_rows],
            requested_from=start,
            requested_to=end,
            fetched_at=self.clock().astimezone(timezone.utc).isoformat(),
        )
