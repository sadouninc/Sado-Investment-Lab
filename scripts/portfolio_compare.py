"""#1250（#1243 A1）: 保有ユニバースの比較データ（日足ベース、表示専用）。

担当: 🪐ソラ（SORA_SCHEDULED）

公開許可済みの保有ユニバース（`data/portfolio/margin-positions.json` と
`data/portfolio/current.json` の公開投影）の銘柄について、同じ時点・同じ基準の
比較データを日足から作る。出力は銘柄コードと名前、騰落率と相対騰落率だけで、
金額・原価・損益・数量・建玉の種別は出さない。

各銘柄に出すもの:
- 当日騰落率（as_of の終値 ÷ 前営業日の終値 − 1）
- 直近完了 3 / 5 / 20 営業日の騰落率（終点 = 最後に終わった立会日）と、
  当日込み 3 営業日の騰落率（終点 = as_of）。窓の終点の種類は `end_basis` で明示する。
- 当日高値からの反落率（1 − as_of の終値 ÷ as_of の高値）
- 直近完了 20 営業日の終値高値からの位置（`swing_recovery_context` を再利用）
- 対市場（TOPIX・日経225）と対セクター（TOPIX-17）の相対騰落（銘柄 − 基準、%pt）

再利用（既存契約）:
- 窓の騰落と相対騰落は `scripts.swing_relative_returns.compute_relative_returns`（#1040）。
  銘柄自身の騰落は security / market / sector に同じ系列を渡して求め、相対騰落は
  market と sector に同じ基準系列を渡して ``vs_market_pct`` を読む。日付の同期・
  重複・未来日・不正値・履歴不足は同 module の判定（UNKNOWN と理由）をそのまま使う。
- 20 営業日高値からの位置は `scripts.swing_recovery_context`（#1041）。
- 株式分割は `scripts.corporate_actions`（#1175 S1）の企業行動表で確認する。本 module は
  価格を調整しない。窓の中に分割・併合（または判定できない企業行動）がある場合は、
  その窓を UNKNOWN にする（調整して出すことはしない）。企業行動表に載っていない
  分割は検出できないため、`price_basis` にその限界を書く。

fail-closed:
- as_of の行がない銘柄は STALE、価格ファイルがない銘柄は MISSING とし、値は全部 None。
  0 や最新値としては出さない。
- 基準の系列がない・日付がそろわない場合は、その基準との相対騰落だけ UNKNOWN。
- 判定ラベル（過熱・出遅れなど）・売買推奨・順位・閾値は出さない（#1243 §3C）。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts import corporate_actions as ca
from scripts.swing_recovery_context import build_swing_recovery_context
from scripts.swing_relative_returns import STATUS_OK, compute_relative_returns

SCHEMA = "portfolio_compare_v1"
JST = timezone(timedelta(hours=9))
# 東証の現物の大引け（2024-11-05 以降 15:30）。
SESSION_CLOSE_JST = time(15, 30)

STATUS_UNKNOWN = "UNKNOWN"
FRESH = "FRESH"
INTRADAY_PARTIAL = "INTRADAY_PARTIAL"
STALE = "STALE"
MISSING = "MISSING"

SESSION_CLOSED = "CLOSED"
SESSION_OPEN = "OPEN"
SESSION_STATES = (SESSION_CLOSED, SESSION_OPEN)

REASON_SECURITY_STALE = "SECURITY_STALE"
REASON_SECURITY_MISSING = "SECURITY_PRICES_MISSING"
REASON_BENCHMARK_MISSING = "BENCHMARK_SERIES_MISSING"
REASON_SECTOR_UNMAPPED = "SECTOR_UNMAPPED"
REASON_SPLIT_IN_WINDOW = "SPLIT_IN_WINDOW"
REASON_CORPORATE_ACTION_UNKNOWN = "CORPORATE_ACTION_UNKNOWN"
REASON_NO_COMPLETED_SESSION = "NO_COMPLETED_SESSION"
REASON_INVALID_DAY_RANGE = "INVALID_DAY_RANGE"

MARKET_BENCHMARKS: tuple[tuple[str, str, str], ...] = (
    # (key, symbol in the price directory, description)
    ("topix", "1306", "TOPIX の ETF 代替（NEXT FUNDS TOPIX連動型上場投信 1306）。指数そのものではない"),
    ("nikkei225", "1321", "日経225 の ETF 代替（NEXT FUNDS 日経225連動型上場投信 1321）。指数そのものではない"),
)

# 窓の定義（id, 立会日数, 終点の種類）。
WINDOWS: tuple[tuple[str, int, str], ...] = (
    ("day", 1, "AS_OF"),
    ("3d_completed", 3, "LAST_COMPLETED_SESSION"),
    ("3d_including_today", 3, "AS_OF"),
    ("5d_completed", 5, "LAST_COMPLETED_SESSION"),
    ("20d_completed", 20, "LAST_COMPLETED_SESSION"),
)
WINDOW_DEFINITIONS = {
    "day": "当日騰落率: as_of の終値 ÷ 前営業日の終値 − 1。場中（OPEN）なら as_of の行は途中の値",
    "3d_completed": "直近完了3営業日: 最後に終わった立会日を終点に、3立会日前の終値からの騰落",
    "3d_including_today": "当日込み3営業日: as_of を終点に、3立会日前の終値からの騰落",
    "5d_completed": "直近完了5営業日（終点は最後に終わった立会日）",
    "20d_completed": "直近完了20営業日（終点は最後に終わった立会日）",
    "end_basis": "AS_OF = as_of の行が終点 / LAST_COMPLETED_SESSION = 大引け後なら as_of、場中なら as_of より前の最後の行",
    "relative": "相対騰落 = 銘柄の騰落率 − 基準の騰落率（%pt）。同じ日付の行がそろう場合だけ計算",
}

# 東証33業種 → TOPIX-17 業種（JPX の TOPIX-17 シリーズの構成定義）。
# 値は data/config/money-flow-sector-v1.json の sectors[].id。
TSE33_TO_TOPIX17: dict[str, str] = {
    "水産・農林業": "sector:foods",
    "食料品": "sector:foods",
    "鉱業": "sector:energy-resources",
    "石油・石炭製品": "sector:energy-resources",
    "建設業": "sector:construction-materials",
    "ガラス・土石製品": "sector:construction-materials",
    "金属製品": "sector:construction-materials",
    "繊維製品": "sector:raw-materials-chemicals",
    "パルプ・紙": "sector:raw-materials-chemicals",
    "化学": "sector:raw-materials-chemicals",
    "医薬品": "sector:pharmaceutical",
    "ゴム製品": "sector:automobiles-transportation-equipment",
    "輸送用機器": "sector:automobiles-transportation-equipment",
    "鉄鋼": "sector:steel-nonferrous",
    "非鉄金属": "sector:steel-nonferrous",
    "機械": "sector:machinery",
    "電気機器": "sector:electric-appliances-precision",
    "精密機器": "sector:electric-appliances-precision",
    "その他製品": "sector:it-services",
    "情報・通信業": "sector:it-services",
    "サービス業": "sector:it-services",
    "電気・ガス業": "sector:electric-power-gas",
    "陸運業": "sector:transportation-logistics",
    "海運業": "sector:transportation-logistics",
    "空運業": "sector:transportation-logistics",
    "倉庫・運輸関連業": "sector:transportation-logistics",
    "卸売業": "sector:commercial-wholesale",
    "小売業": "sector:retail",
    "銀行業": "sector:banks",
    "証券、商品先物取引業": "sector:financial-ex-banks",
    "保険業": "sector:financial-ex-banks",
    "その他金融業": "sector:financial-ex-banks",
    "不動産業": "sector:real-estate",
}

DISPLAY_NOTE = (
    "比較のための観測値のみ。判定ラベル（過熱・出遅れ等）・売買推奨・順位・閾値は出さない。"
    "期間は表示用で、売買の基準ではない。"
)


class PortfolioCompareError(ValueError):
    """呼び出し側の誤り（引数の形式違反）。データ品質の問題は UNKNOWN で返す。"""


# ---------------------------------------------------------------------------
# 入力の読み込み
# ---------------------------------------------------------------------------

def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def universe_from_projections(
    sources: Sequence[tuple[str, Mapping[str, Any]]],
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """公開投影から銘柄コードと名前だけを取り出す（重複は1行、先に渡した source の名前を優先）。

    sources は ``[(label, document), ...]``。返す universe は ``[{security_code, security_name}]``
    をコード順に並べたもの。数量・建玉の種別・期日などは読まない。
    """
    names: dict[str, str] = {}
    meta: list[dict[str, Any]] = []
    for label, document in sources:
        positions = document.get("positions") if isinstance(document, Mapping) else None
        if not isinstance(positions, list):
            raise PortfolioCompareError(f"{label}: positions must be a list")
        as_of = None
        if isinstance(document, Mapping):
            as_of = document.get("observed_at") or document.get("as_of")
        meta.append({"source": label, "as_of": as_of if isinstance(as_of, str) else None})
        for row in positions:
            if not isinstance(row, Mapping):
                raise PortfolioCompareError(f"{label}: position must be an object")
            code = row.get("security_code")
            if not isinstance(code, str) or not code.strip():
                raise PortfolioCompareError(f"{label}: security_code must be a non-empty string")
            code = code.strip()
            name = row.get("security_name")
            if code not in names or not names[code]:
                names[code] = name.strip() if isinstance(name, str) else ""
    universe = [{"security_code": code, "security_name": names[code]} for code in sorted(names)]
    return universe, meta


def _number(text: Any) -> float | None:
    if text is None or (isinstance(text, str) and not text.strip()):
        return None
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def read_price_csv(path: Path) -> list[dict[str, Any]]:
    """`Date,Open,High,Low,Close,...` の CSV を ``[{date, high, close}]`` にする。

    数値でない値は None のまま返し、判定は計算側（INVALID_VALUE）に任せる。
    """
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", newline="") as handle:
        for record in csv.DictReader(handle):
            rows.append({
                "date": (record.get("Date") or "").strip(),
                "high": _number(record.get("High")),
                "close": _number(record.get("Close")),
            })
    return rows


def load_price_directory(directory: Path, symbols: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    series: dict[str, list[dict[str, Any]]] = {}
    for symbol in symbols:
        path = directory / f"{symbol}.csv"
        if path.is_file():
            series[symbol] = read_price_csv(path)
    return series


def sector_symbols(sector_config: Mapping[str, Any]) -> dict[str, str]:
    """TOPIX-17 の sector id → 価格ディレクトリ上の ETF コード（"1625.T" → "1625"）。"""
    out: dict[str, str] = {}
    for sector in sector_config.get("sectors") or []:
        if isinstance(sector, Mapping) and isinstance(sector.get("id"), str) and isinstance(sector.get("symbol"), str):
            out[sector["id"]] = sector["symbol"].split(".")[0]
    return out


def topix17_for(tse33: str | None) -> str | None:
    if not isinstance(tse33, str) or not tse33:
        return None
    # data/masters/stocks.json は「情報・通信」のように「業」を省く表記がある。
    return TSE33_TO_TOPIX17.get(tse33) or TSE33_TO_TOPIX17.get(tse33 + "業")


# ---------------------------------------------------------------------------
# 計算
# ---------------------------------------------------------------------------

def _rows_until(rows: Sequence[Mapping[str, Any]], end: date) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        day = _parse_iso_date(row.get("date"))
        # 日付が読めない行は残し、swing_relative_returns の INVALID_VALUE に任せる。
        if day is None or day <= end:
            out.append({"date": row.get("date"), "close": row.get("close")})
    return out


def _dated(rows: Sequence[Mapping[str, Any]]) -> list[date]:
    return sorted({d for d in (_parse_iso_date(r.get("date")) for r in rows) if d is not None})


def _series(symbol: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"symbol": symbol, "closes": rows}


def _corporate_action_reason(table: ca.CorporateActionTable, code: str, base: date, end: date) -> str | None:
    result = table.adjustment_factor(code, base, end)
    if result.status == ca.STATUS_NOT_REQUIRED:
        return None
    if result.status in (ca.STATUS_ADJUSTED, ca.STATUS_ESTIMATED):
        return REASON_SPLIT_IN_WINDOW
    return REASON_CORPORATE_ACTION_UNKNOWN


def _unknown_relative(reason: str, detail: str | None = None) -> dict[str, Any]:
    item = {"status": STATUS_UNKNOWN, "reason": reason, "vs_pct": None}
    if detail:
        item["detail"] = detail
    return item


def _window(
    *,
    window_id: str,
    period: int,
    end_basis: str,
    end: date | None,
    code: str,
    security_rows: Sequence[Mapping[str, Any]],
    benchmarks: Mapping[str, tuple[str | None, Sequence[Mapping[str, Any]] | None]],
    table: ca.CorporateActionTable,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "window": window_id,
        "period_sessions": period,
        "end_basis": end_basis,
        "status": STATUS_UNKNOWN,
        "reason": None,
        "base_date": None,
        "end_date": None,
        "return_pct": None,
        "relative": {key: _unknown_relative("NOT_COMPUTED") for key in benchmarks},
    }
    if end is None:
        item["reason"] = REASON_NO_COMPLETED_SESSION
        item["relative"] = {key: _unknown_relative(REASON_NO_COMPLETED_SESSION) for key in benchmarks}
        return item

    own = _rows_until(security_rows, end)
    own_series = _series(code, own)
    result = compute_relative_returns(
        as_of=end.isoformat(), security=own_series, market=own_series, sector=own_series, periods=(period,)
    )["periods"][0]
    if result["status"] != STATUS_OK:
        item["reason"] = result["reason"]
        item["relative"] = {key: _unknown_relative("SECURITY_WINDOW_UNKNOWN") for key in benchmarks}
        return item

    base = date.fromisoformat(result["base_date"])
    reason = _corporate_action_reason(table, code, base, end)
    if reason is not None:
        item.update({"reason": reason, "base_date": result["base_date"], "end_date": result["end_date"]})
        item["relative"] = {key: _unknown_relative("SECURITY_WINDOW_UNKNOWN") for key in benchmarks}
        return item

    item.update({
        "status": STATUS_OK,
        "base_date": result["base_date"],
        "end_date": result["end_date"],
        "return_pct": result["returns_pct"]["security"],
    })

    relative: dict[str, Any] = {}
    for key, (symbol, rows) in benchmarks.items():
        if symbol is None:
            relative[key] = _unknown_relative(REASON_SECTOR_UNMAPPED)
            continue
        if not rows:
            relative[key] = _unknown_relative(REASON_BENCHMARK_MISSING, symbol)
            continue
        bench = _series(symbol, _rows_until(rows, end))
        compared = compute_relative_returns(
            as_of=end.isoformat(), security=own_series, market=bench, sector=bench, periods=(period,)
        )["periods"][0]
        if compared["status"] != STATUS_OK:
            relative[key] = _unknown_relative(compared["reason"], f"{symbol}:{compared.get('detail')}")
            continue
        bench_reason = _corporate_action_reason(table, symbol, base, end)
        if bench_reason is not None:
            relative[key] = _unknown_relative(bench_reason, symbol)
            continue
        relative[key] = {
            "status": STATUS_OK,
            "reason": None,
            "symbol": symbol,
            "benchmark_return_pct": compared["returns_pct"]["market"],
            "vs_pct": compared["vs_market_pct"],
        }
    item["relative"] = relative
    return item


def _day_high_pullback(as_of_row: Mapping[str, Any] | None) -> dict[str, Any]:
    if as_of_row is None:
        return {"status": STATUS_UNKNOWN, "reason": "AS_OF_ROW_MISSING", "pullback_pct": None}
    high, close = as_of_row.get("high"), as_of_row.get("close")
    if (
        not isinstance(high, (int, float)) or isinstance(high, bool)
        or not isinstance(close, (int, float)) or isinstance(close, bool)
        or not math.isfinite(high) or not math.isfinite(close)
        or high <= 0 or close <= 0 or close > high
    ):
        return {"status": STATUS_UNKNOWN, "reason": REASON_INVALID_DAY_RANGE, "pullback_pct": None}
    return {"status": STATUS_OK, "reason": None, "pullback_pct": round((1 - close / high) * 100, 6)}


def _window_high_position(
    rows: Sequence[Mapping[str, Any]], end: date | None, period: int, code: str, table: ca.CorporateActionTable
) -> dict[str, Any]:
    empty = {"status": STATUS_UNKNOWN, "reason": None, "period_sessions": period,
             "high_date": None, "below_high_pct": None}
    if end is None:
        return {**empty, "reason": REASON_NO_COMPLETED_SESSION}
    days = [d for d in _dated(rows) if d <= end]
    # 騰落の窓と同じく、基準日（period 立会日前）から終点までの period + 1 行を見る。
    if len(days) < period + 1 or days[-1] != end:
        return {**empty, "reason": "INSUFFICIENT_HISTORY"}
    start = days[-(period + 1)]
    if _corporate_action_reason(table, code, start, end) is not None:
        return {**empty, "reason": REASON_SPLIT_IN_WINDOW}
    observations = [
        {"date": r.get("date"), "close": r.get("close"), "adjustment_basis": "close_as_stored"}
        for r in rows
        if (d := _parse_iso_date(r.get("date"))) is None or start <= d <= end
    ]
    context = build_swing_recovery_context(observations, as_of=end.isoformat(), window_start=start.isoformat())
    if context["status"] != STATUS_OK:
        return {**empty, "reason": "; ".join(context["unknown_reasons"]) or STATUS_UNKNOWN}
    below = context["ratios"]["below_high"]
    return {
        "status": STATUS_OK,
        "reason": None,
        "period_sessions": period,
        "window_start": start.isoformat(),
        "high_date": context["facts"]["period_high"]["date"],
        "below_high_pct": round(below * 100, 6),
    }


def _last_completed(rows_days: Sequence[date], as_of: date, session_state: str) -> date | None:
    if session_state == SESSION_CLOSED:
        return as_of if as_of in rows_days else None
    earlier = [d for d in rows_days if d < as_of]
    return earlier[-1] if earlier else None


def build_portfolio_compare(
    *,
    universe: Sequence[Mapping[str, str]],
    prices: Mapping[str, Sequence[Mapping[str, Any]]],
    benchmark_prices: Mapping[str, Sequence[Mapping[str, Any]]],
    sector_of: Mapping[str, str],
    sector_symbol: Mapping[str, str],
    corporate_actions: ca.CorporateActionTable,
    as_of: str,
    session_state: str,
    generated_at: str,
    sources: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """比較データを作る（純粋関数。読み込み・書き込みはしない）。

    - ``prices`` / ``benchmark_prices``: シンボル → ``[{date, high, close}]``
    - ``sector_of``: 銘柄コード → 東証33業種名
    - ``sector_symbol``: TOPIX-17 の sector id → ETF コード
    """
    as_of_date = _parse_iso_date(as_of)
    if as_of_date is None:
        raise PortfolioCompareError("as_of must be YYYY-MM-DD")
    if session_state not in SESSION_STATES:
        raise PortfolioCompareError(f"session_state must be one of {SESSION_STATES}")

    benchmark_status = {}
    for key, symbol, description in MARKET_BENCHMARKS:
        rows = benchmark_prices.get(symbol)
        days = [d for d in _dated(rows or []) if d <= as_of_date]
        benchmark_status[key] = {
            "symbol": symbol,
            "description": description,
            "last_observation_date": days[-1].isoformat() if days else None,
            "freshness": MISSING if not days else (FRESH if days[-1] == as_of_date else STALE),
        }

    securities = []
    counts = {FRESH: 0, INTRADAY_PARTIAL: 0, STALE: 0, MISSING: 0}
    for entry in universe:
        code = entry["security_code"]
        rows = list(prices.get(code) or [])
        # as_of より後の行は使わない（過去日を as_of にした再実行でも同じ結果にする）。
        days = [d for d in _dated(rows) if d <= as_of_date]
        tse33 = sector_of.get(code)
        sector_id = topix17_for(tse33)
        sector_sym = sector_symbol.get(sector_id) if sector_id else None
        benchmarks = {
            key: (symbol, benchmark_prices.get(symbol)) for key, symbol, _ in MARKET_BENCHMARKS
        }
        benchmarks["sector"] = (sector_sym, benchmark_prices.get(sector_sym) if sector_sym else None)

        if not days:
            freshness = MISSING
        elif days[-1] != as_of_date:
            freshness = STALE  # as_of の行がない
        else:
            freshness = INTRADAY_PARTIAL if session_state == SESSION_OPEN else FRESH
        counts[freshness] += 1

        record: dict[str, Any] = {
            "security_code": code,
            "security_name": entry.get("security_name") or "",
            "freshness": freshness,
            "last_observation_date": days[-1].isoformat() if days else None,
            "sector": {
                "tse33": tse33,
                "topix17": sector_id,
                "benchmark_symbol": sector_sym,
                "status": STATUS_OK if sector_sym else STATUS_UNKNOWN,
            },
        }
        if freshness in (STALE, MISSING):
            reason = REASON_SECURITY_STALE if freshness == STALE else REASON_SECURITY_MISSING
            record["last_completed_session"] = None
            record["windows"] = {
                window_id: {
                    "window": window_id, "period_sessions": period, "end_basis": basis,
                    "status": STATUS_UNKNOWN, "reason": reason, "base_date": None, "end_date": None,
                    "return_pct": None,
                    "relative": {key: _unknown_relative(reason) for key in benchmarks},
                }
                for window_id, period, basis in WINDOWS
            }
            record["day_high_pullback"] = {"status": STATUS_UNKNOWN, "reason": reason, "pullback_pct": None}
            record["window_high_20d"] = {"status": STATUS_UNKNOWN, "reason": reason, "period_sessions": 20,
                                         "high_date": None, "below_high_pct": None}
            securities.append(record)
            continue

        completed = _last_completed(days, as_of_date, session_state)
        record["last_completed_session"] = completed.isoformat() if completed else None
        windows = {}
        for window_id, period, basis in WINDOWS:
            end = as_of_date if basis == "AS_OF" else completed
            windows[window_id] = _window(
                window_id=window_id, period=period, end_basis=basis, end=end, code=code,
                security_rows=rows, benchmarks=benchmarks, table=corporate_actions,
            )
        record["windows"] = windows
        as_of_rows = [r for r in rows if _parse_iso_date(r.get("date")) == as_of_date]
        if len(as_of_rows) == 1:
            record["day_high_pullback"] = _day_high_pullback(as_of_rows[0])
        else:  # freshness が FRESH なら 1 行以上あるので、ここは日付の重複
            record["day_high_pullback"] = {"status": STATUS_UNKNOWN, "reason": "DUPLICATE_DATE",
                                           "pullback_pct": None}
        record["window_high_20d"] = _window_high_position(rows, completed, 20, code, corporate_actions)
        securities.append(record)

    observation_at = (
        datetime.combine(as_of_date, SESSION_CLOSE_JST, JST).isoformat()
        if session_state == SESSION_CLOSED else None
    )
    return {
        "schema": SCHEMA,
        "display_only": True,
        "note": DISPLAY_NOTE,
        "generated_at": generated_at,
        "as_of": as_of_date.isoformat(),
        "session_state": session_state,
        "observation_at": observation_at,
        "observation_note": (
            "大引け後の日足" if session_state == SESSION_CLOSED
            else "場中: as_of の行は途中の値で、取得時刻は日足ファイルに記録がないため UNKNOWN"
        ),
        "source": dict(sources or {}),
        "price_basis": {
            "field": "Close / High（価格ファイルの値をそのまま使用）",
            "split_adjustment": (
                "本 module は価格を調整しない。企業行動表（data/reference/corporate-actions.json）に"
                "分割・併合がある窓、または判定できない企業行動がある窓は UNKNOWN。"
                "企業行動表に載っていない分割は検出できない。"
            ),
        },
        "window_definitions": dict(WINDOW_DEFINITIONS),
        "benchmarks": benchmark_status,
        "freshness_counts": counts,
        "securities": securities,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _session_state_auto(as_of: date, now: datetime) -> str:
    local = now.astimezone(JST)
    if local.date() > as_of:
        return SESSION_CLOSED
    if local.date() == as_of:
        return SESSION_CLOSED if local.time() >= SESSION_CLOSE_JST else SESSION_OPEN
    raise PortfolioCompareError("as_of is in the future")


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--margin", type=Path, default=Path("data/portfolio/margin-positions.json"))
    parser.add_argument("--current", type=Path, default=Path("data/portfolio/current.json"))
    parser.add_argument("--prices-dir", type=Path, default=Path("data/market/prices"))
    parser.add_argument("--stocks-master", type=Path, default=Path("data/masters/stocks.json"))
    parser.add_argument("--sector-config", type=Path, default=Path("data/config/money-flow-sector-v1.json"))
    parser.add_argument("--corporate-actions", type=Path, default=ca.DEFAULT_PATH)
    parser.add_argument("--as-of", help="YYYY-MM-DD（省略時はユニバースの価格ファイルの最新日）")
    parser.add_argument("--session-state", choices=("AUTO",) + SESSION_STATES, default="AUTO")
    parser.add_argument("--generated-at", help="ISO 時刻（省略時は現在 UTC）")
    parser.add_argument("--output", type=Path, help="書き出し先（省略時は標準出力）")
    args = parser.parse_args(argv)

    universe, universe_meta = universe_from_projections([
        ("margin-positions", _load_json(args.margin)),
        ("current", _load_json(args.current)),
    ])
    stocks = _load_json(args.stocks_master).get("stocks") or []
    sector_of = {s["security_code"]: s.get("sector") for s in stocks if isinstance(s, dict) and "security_code" in s}
    sector_symbol = sector_symbols(_load_json(args.sector_config))
    table = ca.load_corporate_actions_file(args.corporate_actions)

    codes = [u["security_code"] for u in universe]
    prices = load_price_directory(args.prices_dir, codes)
    bench_symbols = {symbol for _, symbol, _ in MARKET_BENCHMARKS} | set(sector_symbol.values())
    benchmark_prices = load_price_directory(args.prices_dir, sorted(bench_symbols))

    if args.as_of:
        as_of = _parse_iso_date(args.as_of)
        if as_of is None:
            parser.error("--as-of must be YYYY-MM-DD")
    else:
        latest = [d for rows in prices.values() for d in _dated(rows)[-1:]]
        if not latest:
            parser.error("no price data for the universe; pass --as-of")
        as_of = max(latest)

    now = datetime.now(timezone.utc)
    generated_at = args.generated_at or now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    state = args.session_state if args.session_state != "AUTO" else _session_state_auto(as_of, now)

    result = build_portfolio_compare(
        universe=universe,
        prices=prices,
        benchmark_prices=benchmark_prices,
        sector_of=sector_of,
        sector_symbol=sector_symbol,
        corporate_actions=table,
        as_of=as_of.isoformat(),
        session_state=state,
        generated_at=generated_at,
        sources={
            "universe": universe_meta,
            "prices": f"{args.prices_dir.as_posix()}/<code>.csv（scripts/market_phase/fetch_prices.py の日足）",
            "sector_master": args.stocks_master.as_posix(),
            "sector_config": args.sector_config.as_posix(),
            "corporate_actions": args.corporate_actions.as_posix(),
        },
    )
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
