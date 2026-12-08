"""Per-security metric groups for the full-market screener (#1319 M2, design 4.2).

担当: 🪐ソラ（SORA_SCHEDULED）

Pure functions over normalized bars (see ``fetch_jquants.normalize_bar_row``). Groups are
kept in separate columns; there is no composite score (weights are not set in M2).

Reuse (import only, unchanged):

* ``swing_recovery_context.build_swing_recovery_context`` — 52-week ``below_high`` and
  20-observation ``rebound_from_low``. Both are **close-based** (the helper's contract), so
  the output states ``high_low_basis: close``.
* ``swing_relative_returns.compute_relative_returns`` — 1/5/20/60 returns, vs TOPIX and
  (when an index series is supplied) vs sector. Windows that are not date-synchronised
  come back ``UNKNOWN`` and are never filled.

Each record ends ``COMPUTED`` or ``EXCLUDED`` with exactly one reason. Missing values are
``None`` plus a reason, never 0.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from math import isfinite
from statistics import mean, median, pstdev
from typing import Any, Iterable, Mapping, Sequence

from scripts.swing_recovery_context import STATUS_OK as RECOVERY_OK
from scripts.swing_recovery_context import build_swing_recovery_context
from scripts.swing_relative_returns import STATUS_OK as RELATIVE_OK
from scripts.swing_relative_returns import compute_relative_returns

from .fetch_jquants import BASIS_SPLIT_ADJUSTED

STATUS_PENDING = "PENDING"
STATUS_COMPUTED = "COMPUTED"
STATUS_EXCLUDED = "EXCLUDED"

REASON_NO_DATA = "NO_DATA"
REASON_FUTURE_DATED = "FUTURE_DATED"
REASON_MALFORMED = "MALFORMED"
REASON_ADJUSTMENT_MISMATCH = "ADJUSTMENT_MISMATCH"
REASON_NO_TRADE = "NO_TRADE"
REASON_INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
REASON_LOW_LIQUIDITY = "LOW_LIQUIDITY"
REASON_METRIC_UNKNOWN = "METRIC_UNKNOWN"

SECTOR_BASIS_INDEX = "SECTOR_INDEX"
SECTOR_BASIS_MEDIAN = "UNIVERSE_SECTOR33_MEDIAN"

RETURN_PERIODS = (1, 5, 20, 60)
RELATIVE_PERIODS = (20, 60)


@dataclass(frozen=True)
class ScreenerParams:
    """Thresholds are unvalidated hypotheses (M2 handoff); they are written to every output."""

    min_history_obs: int = 250
    high_window_obs: int = 250
    rebound_window_obs: int = 20
    drawdown_threshold_pct: float = 20.0
    rebound_threshold_pct: float = 5.0
    volume_reversal_ratio: float = 1.5
    min_turnover_median_20d: float = 50_000_000.0
    sector_min_peers: int = 3

    def describe(self) -> dict[str, Any]:
        return {**asdict(self), "status": "HYPOTHESIS_UNVALIDATED", "high_low_basis": "close",
                "sector_median_peers": "same sector33, excluding the security itself"}


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None or not isfinite(value):
        return None
    return round(value, digits)


def _date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def group_bars(bar_rows: Iterable[Mapping[str, Any]], codes: Iterable[str]) -> tuple[dict[str, list[dict[str, Any]]], int]:
    """Bars per target code, plus the number of rows whose code is outside the universe."""
    wanted = {code: [] for code in codes}  # type: dict[str, list[dict[str, Any]]]
    outside = 0
    for row in bar_rows:
        code = row.get("code")
        if code in wanted:
            wanted[code].append(dict(row))
        else:
            outside += 1
    return wanted, outside


def _empty_groups() -> dict[str, dict[str, Any]]:
    return {
        "drawdown": {"return_1d_pct": None, "return_5d_pct": None, "return_20d_pct": None,
                     "return_60d_pct": None, "below_52w_high_pct": None, "high_52w_date": None},
        "rebound": {"rebound_from_20d_low_pct": None, "decline_speed_pct_pt": None,
                    "decline_accel_pct_pt": None, "volume_reversal": None},
        "relative": {"vs_topix_20d_pct": None, "vs_topix_60d_pct": None,
                     "vs_sector_20d_pct": None, "vs_sector_60d_pct": None, "sector_basis": None},
        "volume": {"volume_ratio_5d_60d": None},
        "liquidity": {"turnover_median_20d": None},
        "risk": {"volatility_20d_pct": None},
    }


def _excluded(code: str, reason: str, detail: str, as_of: date) -> dict[str, Any]:
    return {"code": code, "status": STATUS_EXCLUDED, "exclusion_reason": reason, "detail": detail,
            "data_as_of": None, "as_of": as_of.isoformat(), "unknown_fields": [], "unknown_reasons": {},
            "groups": _empty_groups()}


def _validate(code: str, bars: Sequence[Mapping[str, Any]], as_of: date) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
    """Return traded bars sorted by date, or an EXCLUDED record."""
    if not bars:
        return None, _excluded(code, REASON_NO_DATA, "no daily bar returned", as_of)
    by_date: dict[date, dict[str, Any]] = {}
    for row in bars:
        day = _date(row.get("date"))
        if day is None:
            return None, _excluded(code, REASON_MALFORMED, "bar without a valid date", as_of)
        if day > as_of:
            return None, _excluded(code, REASON_FUTURE_DATED, f"bar dated {day.isoformat()} after as_of", as_of)
        close = row.get("close")
        if close is not None and (isinstance(close, bool) or not isinstance(close, (int, float)) or not isfinite(close) or close <= 0):
            return None, _excluded(code, REASON_MALFORMED, f"invalid close on {day.isoformat()}", as_of)
        if day in by_date and by_date[day] != dict(row):
            return None, _excluded(code, REASON_MALFORMED, f"conflicting bars on {day.isoformat()}", as_of)
        by_date[day] = dict(row)
    # basis is judged on traded rows only; a no-trade row carries no price to compare
    bases = {row.get("adjustment_basis") for row in by_date.values() if row.get("close") is not None}
    if bases - {BASIS_SPLIT_ADJUSTED}:
        return None, _excluded(code, REASON_ADJUSTMENT_MISMATCH,
                               "adjustment basis: " + ",".join(sorted(str(b) for b in bases)), as_of)
    last = by_date.get(as_of)
    if last is None or last.get("close") is None:
        return None, _excluded(code, REASON_NO_TRADE, "no traded close on as_of", as_of)
    traded = [by_date[d] for d in sorted(by_date) if by_date[d].get("close") is not None]
    return traded, None


def _closes(bars: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{"date": b["date"], "close": float(b["close"]), "adjustment_basis": b["adjustment_basis"]} for b in bars]


def _return_series(closes: Sequence[float], lag: int, offset: int) -> float | None:
    end = len(closes) - 1 - offset
    start = end - lag
    if start < 0:
        return None
    return closes[end] / closes[start] - 1


def _decline_speed_accel(closes: Sequence[float]) -> tuple[float | None, float | None]:
    r0, r5, r10 = (_return_series(closes, 5, k) for k in (0, 5, 10))
    speed = None if r0 is None or r5 is None else (r0 - r5) * 100
    accel = None if speed is None or r10 is None else (r0 - 2 * r5 + r10) * 100
    return _round(speed), _round(accel)


def _volume_values(bars: Sequence[Mapping[str, Any]]) -> list[float | None]:
    out: list[float | None] = []
    for b in bars:
        v = b.get("volume")
        out.append(float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(v) and v >= 0 else None)
    return out


def compute_security_metrics(
    code: str,
    bars: Sequence[Mapping[str, Any]],
    *,
    as_of: date,
    topix_closes: Sequence[Mapping[str, Any]] | None,
    sector_index_closes: Sequence[Mapping[str, Any]] | None = None,
    params: ScreenerParams = ScreenerParams(),
) -> dict[str, Any]:
    traded, excluded = _validate(code, bars, as_of)
    if excluded is not None:
        return excluded
    assert traded is not None
    if len(traded) < params.min_history_obs:
        return _excluded(code, REASON_INSUFFICIENT_HISTORY,
                         f"{len(traded)} traded observations < {params.min_history_obs}", as_of)

    groups = _empty_groups()
    unknown: dict[str, str] = {}
    as_of_text = as_of.isoformat()
    closes_rows = _closes(traded)
    closes = [r["close"] for r in closes_rows]
    series = {"symbol": code, "closes": [{"date": r["date"], "close": r["close"]} for r in closes_rows]}

    # drawdown: returns over 1/5/20/60 observations (security only)
    own = compute_relative_returns(as_of=as_of_text, security=series, market=series, sector=series,
                                   periods=RETURN_PERIODS)
    for item in own["periods"]:
        key = f"return_{item['period_observations']}d_pct"
        if item["status"] == RELATIVE_OK:
            groups["drawdown"][key] = item["returns_pct"]["security"]
        else:
            unknown[key] = str(item["reason"])

    high_rows = closes_rows[-params.high_window_obs:]
    high_ctx = build_swing_recovery_context(high_rows, as_of=as_of_text, window_start=high_rows[0]["date"],
                                            expected_adjustment_basis=BASIS_SPLIT_ADJUSTED)
    if high_ctx["status"] == RECOVERY_OK:
        groups["drawdown"]["below_52w_high_pct"] = _round(high_ctx["ratios"]["below_high"] * 100)
        groups["drawdown"]["high_52w_date"] = high_ctx["facts"]["period_high"]["date"]
    else:
        unknown["below_52w_high_pct"] = "; ".join(high_ctx["unknown_reasons"])

    # rebound
    low_rows = closes_rows[-params.rebound_window_obs:]
    low_ctx = build_swing_recovery_context(low_rows, as_of=as_of_text, window_start=low_rows[0]["date"],
                                           expected_adjustment_basis=BASIS_SPLIT_ADJUSTED)
    if low_ctx["status"] == RECOVERY_OK:
        groups["rebound"]["rebound_from_20d_low_pct"] = _round(low_ctx["ratios"]["rebound_from_low"] * 100)
    else:
        unknown["rebound_from_20d_low_pct"] = "; ".join(low_ctx["unknown_reasons"])
    speed, accel = _decline_speed_accel(closes)
    groups["rebound"]["decline_speed_pct_pt"] = speed
    groups["rebound"]["decline_accel_pct_pt"] = accel
    if speed is None:
        unknown["decline_speed_pct_pt"] = "INSUFFICIENT_HISTORY"
    if accel is None:
        unknown["decline_accel_pct_pt"] = "INSUFFICIENT_HISTORY"

    volumes = _volume_values(traded)
    last = traded[-1]
    prior20 = volumes[-21:-1]
    if (isinstance(last.get("open"), (int, float)) and volumes[-1] is not None
            and len(prior20) == 20 and None not in prior20 and mean(prior20) > 0):
        ratio = volumes[-1] / mean(prior20)  # type: ignore[arg-type]
        groups["rebound"]["volume_reversal"] = bool(last["close"] > last["open"] and ratio >= params.volume_reversal_ratio)
    else:
        unknown["volume_reversal"] = "open or volume missing"

    # relative to TOPIX
    if topix_closes:
        market = {"symbol": "TOPIX", "closes": [dict(r) for r in topix_closes]}
        rel = compute_relative_returns(as_of=as_of_text, security=series, market=market, sector=market,
                                       periods=RELATIVE_PERIODS)
        for item in rel["periods"]:
            key = f"vs_topix_{item['period_observations']}d_pct"
            if item["status"] == RELATIVE_OK:
                groups["relative"][key] = item["vs_market_pct"]
            else:
                unknown[key] = f"{item['reason']}:{item.get('detail')}"
    else:
        for p in RELATIVE_PERIODS:
            unknown[f"vs_topix_{p}d_pct"] = "TOPIX_UNAVAILABLE"

    # relative to sector: index when supplied, else filled cross-sectionally later
    if sector_index_closes:
        sector = {"symbol": "SECTOR_INDEX", "closes": [dict(r) for r in sector_index_closes]}
        rel = compute_relative_returns(as_of=as_of_text, security=series, market=sector, sector=sector,
                                       periods=RELATIVE_PERIODS)
        groups["relative"]["sector_basis"] = SECTOR_BASIS_INDEX
        for item in rel["periods"]:
            key = f"vs_sector_{item['period_observations']}d_pct"
            if item["status"] == RELATIVE_OK:
                groups["relative"][key] = item["vs_market_pct"]
            else:
                unknown[key] = f"{item['reason']}:{item.get('detail')}"
    else:
        for p in RELATIVE_PERIODS:
            unknown[f"vs_sector_{p}d_pct"] = "SECTOR_MEDIAN_PENDING"

    # volume / liquidity / risk
    last60, last5 = volumes[-60:], volumes[-5:]
    if len(last60) == 60 and None not in last60 and mean(last60) > 0:  # type: ignore[arg-type]
        groups["volume"]["volume_ratio_5d_60d"] = _round(mean(last5) / mean(last60))  # type: ignore[arg-type]
    else:
        unknown["volume_ratio_5d_60d"] = "volume missing or zero"
    turnovers = [b.get("turnover") for b in traded[-20:]]
    if len(turnovers) == 20 and all(isinstance(t, (int, float)) and not isinstance(t, bool) and t >= 0 for t in turnovers):
        groups["liquidity"]["turnover_median_20d"] = float(median(turnovers))  # type: ignore[arg-type]
    else:
        unknown["turnover_median_20d"] = "turnover missing"
    daily = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - 20, len(closes))]
    groups["risk"]["volatility_20d_pct"] = _round(pstdev(daily) * 100)

    return {"code": code, "status": STATUS_PENDING, "exclusion_reason": None, "detail": None,
            "data_as_of": traded[-1]["date"], "as_of": as_of_text,
            "unknown_fields": sorted(unknown), "unknown_reasons": dict(sorted(unknown.items())),
            "groups": groups}


def apply_sector_median_relative(records: list[dict[str, Any]], sector_of: Mapping[str, str | None],
                                 params: ScreenerParams = ScreenerParams()) -> None:
    """Fill vs-sector columns from the median return of same-sector33 peers (Light-plan stand-in).

    Peers are other records of the same sector33 that reached the metric step with that
    period's return known; the security itself is **excluded** from the median (review
    P3-1). Fewer than ``sector_min_peers`` other securities -> UNKNOWN.
    """
    for period in RELATIVE_PERIODS:
        ret_key, out_key = f"return_{period}d_pct", f"vs_sector_{period}d_pct"
        peers: dict[str, dict[str, float]] = {}
        for rec in records:
            value = rec["groups"]["drawdown"][ret_key]
            sector = sector_of.get(rec["code"])
            if rec["status"] == STATUS_PENDING and value is not None and sector:
                peers.setdefault(sector, {})[rec["code"]] = value
        for rec in records:
            if rec["status"] != STATUS_PENDING or rec.get("unknown_reasons", {}).get(out_key) != "SECTOR_MEDIAN_PENDING":
                continue
            reasons = rec["unknown_reasons"]
            value = rec["groups"]["drawdown"][ret_key]
            group = [v for code, v in peers.get(sector_of.get(rec["code"]) or "", {}).items() if code != rec["code"]]
            rec["groups"]["relative"]["sector_basis"] = SECTOR_BASIS_MEDIAN
            if value is None:
                reasons[out_key] = "OWN_RETURN_UNKNOWN"
            elif len(group) < params.sector_min_peers:
                reasons[out_key] = f"SECTOR_PEERS_INSUFFICIENT:{len(group)}<{params.sector_min_peers}"
            else:
                rec["groups"]["relative"][out_key] = _round(value - median(group), 6)
                del reasons[out_key]
            rec["unknown_fields"] = sorted(reasons)


def finalize(records: list[dict[str, Any]], params: ScreenerParams = ScreenerParams()) -> None:
    """PENDING -> COMPUTED, or EXCLUDED with METRIC_UNKNOWN / LOW_LIQUIDITY."""
    for rec in records:
        if rec["status"] != STATUS_PENDING:
            continue
        if rec["unknown_fields"]:
            rec.update(status=STATUS_EXCLUDED, exclusion_reason=REASON_METRIC_UNKNOWN,
                       detail="unknown: " + ",".join(rec["unknown_fields"]))
        elif rec["groups"]["liquidity"]["turnover_median_20d"] < params.min_turnover_median_20d:
            rec.update(status=STATUS_EXCLUDED, exclusion_reason=REASON_LOW_LIQUIDITY,
                       detail=f"turnover_median_20d < {params.min_turnover_median_20d:g}")
        else:
            rec["status"] = STATUS_COMPUTED


def compute_all(
    members: Sequence[Mapping[str, Any]],
    bar_rows: Iterable[Mapping[str, Any]],
    *,
    as_of: date,
    topix_closes: Sequence[Mapping[str, Any]] | None,
    sector_index_closes: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    params: ScreenerParams = ScreenerParams(),
) -> tuple[list[dict[str, Any]], int]:
    """Metrics for every target member. Returns ``(records, bar_rows_outside_universe)``."""
    by_code, outside = group_bars(bar_rows, (m["code"] for m in members))
    sector_of = {m["code"]: m.get("sector33") for m in members}
    records = []
    for member in members:
        code = member["code"]
        index = (sector_index_closes or {}).get(sector_of.get(code) or "")
        records.append(compute_security_metrics(code, by_code[code], as_of=as_of, topix_closes=topix_closes,
                                                sector_index_closes=index, params=params))
    apply_sector_median_relative(records, sector_of, params)
    finalize(records, params)
    return records, outside
