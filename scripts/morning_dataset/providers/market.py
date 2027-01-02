from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import math
import re
from typing import Any, Callable
import unicodedata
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
    "us_10y": {"symbol": "^TNX", "kind": "yield"},  # #1993: chart ^TNX close is already a percent (5.05 = 5.05%)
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
    l = (32 + 2 * e + 2 * i - h - k) % 7  # variable names follow the published algorithm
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


# #1280: the market of each requested symbol, so the latest bar and the chart meta can
# be dated with the same rule as ``session_date``. Derived; MARKET_SYMBOLS is unchanged.
_SYMBOL_MARKET: dict[str, str] = {
    str(spec["symbol"]): SERIES_MARKET[key] for key, spec in MARKET_SYMBOLS.items() if key in SERIES_MARKET
}


def _timestamp_session(market: str | None, ts: Any) -> date | None:
    """Session date of a UTC epoch timestamp in ``market``'s time zone, or None if it cannot be dated."""
    if market is None or not _is_finite_number(ts):
        return None
    try:
        as_of = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None
    return session_date(market, as_of)


def _meta_regular_market(chart: dict[str, Any], market: str | None) -> tuple[int | float | None, date | None]:
    """``(regularMarketPrice, session of regularMarketTime)`` from the chart meta.

    Either part is None when it is absent or not a finite number; a malformed meta never
    fails the symbol, it just cannot be used to fill the latest bar.
    """
    meta = chart.get("meta")
    if not isinstance(meta, dict):
        return None, None
    price = meta.get("regularMarketPrice")
    return (price if _is_finite_number(price) else None), _timestamp_session(market, meta.get("regularMarketTime"))


class NoCloseValuesError(ValueError):
    """#1976: a fetched series had no non-null close, with the shape of what was fetched.

    ``detail`` holds counts, a flag and dates only (no URL, no response body, no price),
    because it is published in ``coverage.failure_details`` under data/generated/public/.
    The message and the type name shown in ``coverage.missing`` stay as before ("ValueError").
    """

    def __init__(self, symbol: str, *, series_points: int, non_null_closes: int,
                 latest_bar: dict[str, Any] | None) -> None:
        super().__init__(f"no close values for {symbol}")
        self.detail: dict[str, Any] = {
            "series_points": series_points,
            "non_null_closes": non_null_closes,
            "latest_bar": dict(latest_bar) if latest_bar is not None else None,
        }


def _latest_quote(payload: dict[str, Any], symbol: str) -> dict[str, Any]:
    result = ((payload.get("chart") or {}).get("result") or [])
    if not result:
        error = (payload.get("chart") or {}).get("error")
        raise ValueError(f"no chart result for {symbol}: {error}")
    chart = result[0]
    if not isinstance(chart, dict):
        raise ValueError(f"chart result for {symbol} is not an object")
    series = _validated_series(chart, symbol)
    pairs = [(ts, close) for ts, close in series if close is not None]

    # #1280: record the shape of the latest bar (a timestamp whose close is null, with the
    # confirmed value only in meta.regularMarketPrice, is the suspected cause of ^N225 being
    # one session behind). Recorded only; the freshness check does not read it.
    market = _SYMBOL_MARKET.get(symbol)
    latest_bar: dict[str, Any] | None = None
    fill_value: int | float | None = None
    if series:
        latest_ts, latest_close = series[-1]
        bar_session = _timestamp_session(market, latest_ts)
        meta_price, meta_session = _meta_regular_market(chart, market)
        latest_bar = {
            "session_date": bar_session.isoformat() if bar_session else None,
            "close_missing": latest_close is None,
            "meta_session_date": meta_session.isoformat() if meta_session else None,
        }
        # Fill only the latest bar, only from the same session's meta price. Any other
        # mismatch keeps the previous behaviour (last non-null bar, then PARTIAL if stale).
        if latest_close is None and meta_price is not None and bar_session is not None and meta_session == bar_session:
            fill_value = meta_price

    if fill_value is not None:
        ts, close = series[-1][0], fill_value
        previous = pairs[-1][1] if pairs else None
        value_source = "meta.regularMarketPrice"
    else:
        if not pairs:
            raise NoCloseValuesError(
                symbol, series_points=len(series), non_null_closes=len(pairs), latest_bar=latest_bar
            )
        ts, close = pairs[-1]
        previous = pairs[-2][1] if len(pairs) > 1 else None
        value_source = "chart.close"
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
        "value_source": value_source,
        "latest_bar": latest_bar,
    }


def fetch_yahoo_chart(symbol: str, *, timeout: int = 15) -> dict[str, Any]:
    url = YAHOO_CHART.format(symbol=quote(symbol, safe=""))
    request = Request(url, headers={"User-Agent": "Sado-Investment-Lab/1.0"})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


# #1933: ``coverage.missing`` is published under data/generated/public/, so the exception
# message kept next to its type is trimmed first: URLs (with their queries) become
# ``<url>`` (trailing punctuation stays), Unicode format characters (Cf) are removed
# before that, control characters and runs of whitespace become one space, and the message
# is cut at FAILURE_MESSAGE_LIMIT characters with a trailing "…". Nothing is filled in.
FAILURE_MESSAGE_LIMIT = 120
# #1941: ``str(exc)`` is cut to this many characters before any regex sees it, so the work
# per failure has a fixed upper bound however long the message is (the former URL pattern was
# quadratic on "https://" followed by a long run of punctuation, #1939 review P3-1; the word
# check below is linear, and the cut stays as a second bound).
FAILURE_MESSAGE_INPUT_LIMIT = 4096
# #1946 (#1945 review P3-1): URLs are found without relying on the scheme. The text is split
# at whitespace and each word is checked on its own, so the work is linear in the input (no
# regex scans past a word, #1939 review P3-1). In a word, the opening brackets/quotes before it
# and the closing punctuation after it stay outside; the rest of the word becomes
#   "<url>"   when it contains "://" (any scheme, even one split by whitespace or a control
#             character: "ht tps://e.com/?token=x" -> "ht <url>"), or
#   "<query>" from the first "?key=" / "&key=" to the end of the word, when there is no "://".
# A comma or quote inside a query never ends the word, so it never lets the rest through.
_URL_LEAD = "([{<\"'"
_URL_TRAIL = ".,;:!?)]}>\"'"
_WORD_SPLIT_RE = re.compile(r"(\s+)")
_QUERY_RE = re.compile(r"[?&][^\s?&=]*=")


def _redact_word(word: str) -> str:
    core = word.lstrip(_URL_LEAD)
    lead = word[: len(word) - len(core)]
    stripped = core.rstrip(_URL_TRAIL)
    trail = core[len(stripped):]
    if "://" in stripped:
        return f"{lead}<url>{trail}"
    match = _QUERY_RE.search(stripped)
    if match:
        return f"{lead}{stripped[: match.start()]}<query>{trail}"
    return word


def _redact_urls(text: str) -> str:
    return "".join(
        part if index % 2 else _redact_word(part) for index, part in enumerate(_WORD_SPLIT_RE.split(text))
    )


_SPACE_RE = re.compile(r"[\s\x00-\x1f\x7f]+")


def _failure_message(exc: BaseException) -> str:
    """Trimmed, single-line exception message for the public failure record ("" if none)."""
    try:
        text = str(exc)
    except Exception:  # An exception that cannot render itself keeps the type only.
        return ""
    text = text[:FAILURE_MESSAGE_INPUT_LIMIT]
    # #1943 (#1942 review P3-1): Unicode format characters (category Cf: U+202E, U+200B,
    # U+FEFF, ...) are removed before URLs are replaced, so none reaches the public record
    # and none can hide a URL: one inside the scheme ("ht\u200btps://") no longer keeps the
    # pattern from matching, and one inside a query no longer ends the URL early.
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = _redact_urls(text)
    text = _SPACE_RE.sub(" ", text).strip()
    if len(text) > FAILURE_MESSAGE_LIMIT:
        text = text[:FAILURE_MESSAGE_LIMIT].rstrip() + "…"
    return text


def failure_reason(key: str, symbol: str, exc: BaseException) -> str:
    """``key(symbol): Type[: trimmed message]`` for ``coverage.missing``."""
    # #1976: NoCloseValuesError keeps the name it had before it existed, so the record of the
    # same input does not change by one character.
    type_name = "ValueError" if isinstance(exc, NoCloseValuesError) else exc.__class__.__name__
    reason = f"{key}({symbol}): {type_name}"
    message = _failure_message(exc)
    return f"{reason}: {message}" if message else reason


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
        # #1976: the shape of what was fetched, for failures that carry one (same order as missing).
        failure_details: list[dict[str, Any]] = []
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
                failures.append(failure_reason(key, symbol, exc))
                if isinstance(exc, NoCloseValuesError):
                    failure_details.append({"key": key, "symbol": symbol, **exc.detail})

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
                "failure_details": failure_details,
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
