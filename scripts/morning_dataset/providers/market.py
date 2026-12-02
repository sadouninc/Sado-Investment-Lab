from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import math
from typing import Any, Callable
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from scripts.japan_market_calendar import is_japan_market_business_day

from .base import ProviderResult

YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"

# Public market proxies used by the morning pipeline. Growth 250 is represented
# by the listed ETF because a stable public index symbol is not consistently
# available from this endpoint; the proxy is explicit in the output.
MARKET_SYMBOLS: dict[str, dict[str, Any]] = {
    "nikkei_225": {"symbol": "^N225", "kind": "index"},
    "topix": {
        "symbol": "1306.T",
        "kind": "etf_proxy",
        "proxy_for": "TOPIX",
    },
    "growth_250_proxy": {"symbol": "2516.T", "kind": "etf_proxy", "proxy_for": "TSE Growth Market 250"},
    "sp500": {"symbol": "^GSPC", "kind": "index"},
    "nasdaq": {"symbol": "^IXIC", "kind": "index"},
    "dow": {"symbol": "^DJI", "kind": "index"},
    "sox": {"symbol": "^SOX", "kind": "index"},
    "vix": {"symbol": "^VIX", "kind": "index"},
    "usdjpy": {"symbol": "JPY=X", "kind": "fx"},
    "us_10y": {"symbol": "^TNX", "kind": "yield", "scale": 0.1},
    "wti": {"symbol": "CL=F", "kind": "commodity"},
}

# #1233: the market each series trades on, for its expected latest session. Kept
# separate from MARKET_SYMBOLS so the published series payload does not change.
SERIES_MARKET: dict[str, str] = {
    "nikkei_225": "JP", "topix": "JP", "growth_250_proxy": "JP",
    "sp500": "US", "nasdaq": "US", "dow": "US", "sox": "US", "vix": "US", "us_10y": "US", "wti": "US",
    "usdjpy": "FX",
}
_MARKET_TZ = {"JP": ZoneInfo("Asia/Tokyo"), "US": ZoneInfo("America/New_York"), "FX": ZoneInfo("Europe/London")}
_JST = ZoneInfo("Asia/Tokyo")

Fetcher = Callable[[str], dict[str, Any]]


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741 - name from the published algorithm
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def _observed(day: date) -> date:
    return day - timedelta(days=1) if day.weekday() == 5 else day + timedelta(days=1) if day.weekday() == 6 else day


def us_market_holidays(year: int) -> set[date]:
    """NYSE full-day holidays by rule. Unscheduled closures are not modelled (they would
    show a series as stale, i.e. fail towards PARTIAL, never towards OK)."""
    holidays = {
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
        _easter(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),  # Memorial Day
        _observed(date(year, 7, 4)),  # Independence Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        _observed(date(year, 12, 25)),  # Christmas
    }
    new_year = date(year, 1, 1)
    if new_year.weekday() == 6:
        holidays.add(new_year + timedelta(days=1))
    elif new_year.weekday() != 5:  # NYSE does not close the preceding Friday for a Saturday New Year
        holidays.add(new_year)
    if year >= 2022:
        holidays.add(_observed(date(year, 6, 19)))  # Juneteenth
    return holidays


def is_market_business_day(market: str, day: date) -> bool:
    if day.weekday() >= 5:
        return False
    if market == "JP":
        return is_japan_market_business_day(day)
    if market == "US":
        return day not in us_market_holidays(day.year)
    return (day.month, day.day) not in {(1, 1), (12, 25)}  # FX: weekdays, no bar on New Year / Christmas


def expected_latest_session(market: str, target_date: date) -> date:
    """Latest business day of ``market`` strictly before ``target_date`` (the JST dataset date).

    The morning dataset is built before the Tokyo open, so the last completed session of
    every market is a day before the dataset date (for US markets, the US session of the
    previous US business day has closed by the JST morning).
    """
    day = target_date - timedelta(days=1)
    for _ in range(14):
        if is_market_business_day(market, day):
            return day
        day -= timedelta(days=1)
    raise ValueError(f"no {market} business day within 14 days before {target_date}")


def session_date(market: str, as_of: str) -> date:
    """Session date of a daily bar from its UTC timestamp, in the market's own time zone."""
    return datetime.fromisoformat(as_of).astimezone(_MARKET_TZ[market]).date()


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _validated_series(chart: dict[str, Any], symbol: str) -> list[tuple[int | float, int | float | None]]:
    """Return (timestamp, close) pairs after validating the chart series.

    The timestamp and close arrays must have equal length, timestamps must be
    finite numbers in strictly increasing order, and every non-null close must
    be a finite number. ``None`` closes are kept as missing (not fabricated).
    Any violation raises ValueError so the symbol is reported as failed rather
    than silently producing a misleading quote.
    """

    timestamps = chart.get("timestamp")
    indicators = chart.get("indicators") or {}
    quotes = indicators.get("quote") if isinstance(indicators, dict) else None
    if timestamps is None:
        timestamps = []
    if not isinstance(timestamps, list):
        raise ValueError(f"timestamp series for {symbol} is not a list")
    if not isinstance(quotes, list) or not quotes or not isinstance(quotes[0], dict):
        closes: Any = []
    else:
        closes = quotes[0].get("close")
        if closes is None:
            closes = []
    if not isinstance(closes, list):
        raise ValueError(f"close series for {symbol} is not a list")
    if len(timestamps) != len(closes):
        raise ValueError(
            f"timestamp/close length mismatch for {symbol}: {len(timestamps)} != {len(closes)}"
        )

    previous_ts: int | float | None = None
    pairs: list[tuple[int | float, int | float | None]] = []
    for ts, close in zip(timestamps, closes):
        if not _is_finite_number(ts):
            raise ValueError(f"invalid timestamp in series for {symbol}")
        if previous_ts is not None and ts <= previous_ts:
            raise ValueError(f"timestamps for {symbol} are not strictly increasing")
        previous_ts = ts
        if close is not None and not _is_finite_number(close):
            raise ValueError(f"invalid close value in series for {symbol}")
        pairs.append((ts, close))
    return pairs


def _latest_quote(payload: dict[str, Any], symbol: str) -> dict[str, Any]:
    result = ((payload.get("chart") or {}).get("result") or [])
    if not result:
        error = (payload.get("chart") or {}).get("error")
        raise ValueError(f"no chart result for {symbol}: {error}")
    chart = result[0]
    if not isinstance(chart, dict):
        raise ValueError(f"chart result for {symbol} is not an object")
    pairs = [(ts, close) for ts, close in _validated_series(chart, symbol) if close is not None]
    if not pairs:
        raise ValueError(f"no close values for {symbol}")
    ts, close = pairs[-1]
    previous = pairs[-2][1] if len(pairs) > 1 else None
    change = close - previous if previous not in (None, 0) else None
    change_pct = (change / previous * 100) if change is not None and previous not in (None, 0) else None
    for label, value in (("change", change), ("change_pct", change_pct)):
        if value is not None and not math.isfinite(value):
            raise ValueError(f"computed {label} for {symbol} is not finite")
    return {
        "value": close,
        "previous_close": previous,
        "change": change,
        "change_pct": change_pct,
        "as_of": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds"),
    }


def fetch_yahoo_chart(symbol: str, *, timeout: int = 15) -> dict[str, Any]:
    url = YAHOO_CHART.format(symbol=quote(symbol, safe=""))
    request = Request(url, headers={"User-Agent": "Sado-Investment-Lab/1.0"})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


class MarketProvider:
    """Collect a compact public-market snapshot without AI inference."""

    name = "market"

    def __init__(self, fetcher: Fetcher | None = None, *, today: date | None = None) -> None:
        self.fetcher = fetcher or fetch_yahoo_chart
        # #1233: the dataset date (JST). Defaults to today in JST, when the morning run happens.
        self.today = today

    def collect(self) -> ProviderResult:
        items: dict[str, Any] = {}
        failures: list[str] = []
        newest_as_of: str | None = None

        for key, spec in MARKET_SYMBOLS.items():
            symbol = str(spec["symbol"])
            try:
                quote_data = _latest_quote(self.fetcher(symbol), symbol)
                scale = float(spec.get("scale", 1.0))
                if scale != 1.0:
                    for field in ("value", "previous_close", "change"):
                        if quote_data.get(field) is not None:
                            quote_data[field] = quote_data[field] * scale
                            if not math.isfinite(quote_data[field]):
                                raise ValueError(f"scaled {field} for {symbol} is not finite")
                quote_data.update({k: v for k, v in spec.items() if k not in {"scale"}})
                quote_data["source"] = "Yahoo Finance chart endpoint"
                items[key] = quote_data
                newest_as_of = max(newest_as_of or quote_data["as_of"], quote_data["as_of"])
            except Exception as exc:  # Individual sources must not break the morning run.
                failures.append(f"{key}({symbol}): {exc.__class__.__name__}")

        if not items:
            return ProviderResult.unavailable(
                self.name,
                reason="all public market quote requests failed",
                source_reference="Yahoo Finance chart endpoint",
            )

        data = {
            "phase": None,
            "indices": {k: v for k, v in items.items() if v.get("kind") in {"index", "etf_proxy"}},
            "macro": {k: v for k, v in items.items() if v.get("kind") in {"fx", "yield", "commodity"}},
            "breadth": None,
            "sentiment": None,
            "risk_state": None,
            "coverage": {
                "available": len(items),
                "requested": len(MARKET_SYMBOLS),
                "missing": failures,
            },
        }
        source_reference = "https://query1.finance.yahoo.com/v8/finance/chart/"
        stale = self._stale_series(items)
        if failures or stale:
            reasons = []
            if failures:
                reasons.append(f"{len(failures)} of {len(MARKET_SYMBOLS)} market series unavailable")
            if stale:
                reasons.append("series older than the expected latest session: " + ", ".join(stale))
            return ProviderResult.unavailable(
                self.name,
                status="PARTIAL",
                data=data,
                as_of=newest_as_of,
                source_reference=source_reference,
                reason="; ".join(reasons),
            )
        return ProviderResult.ok(
            self.name,
            data,
            as_of=newest_as_of,
            source_reference=source_reference,
        )

    def _stale_series(self, items: dict[str, Any]) -> list[str]:
        """``name (session date < expected date)`` for each series older than its market's
        expected latest session (#1233). OK must mean every series is current."""
        target = self.today or datetime.now(_JST).date()
        stale = []
        for key, quote_data in items.items():
            market = SERIES_MARKET.get(key)
            if market is None:
                stale.append(f"{key} (market unknown)")
                continue
            observed = session_date(market, quote_data["as_of"])
            expected = expected_latest_session(market, target)
            if observed < expected:
                stale.append(f"{key} ({observed.isoformat()} < expected {expected.isoformat()})")
        return stale
