"""#1254（#1243 B2）: 毎時の場中表（保有銘柄の当日騰落・対市場）。表示専用。

担当: 🪐ソラ（SORA_SCHEDULED）

👑Owner が場中の休憩（10〜11時ごろ、以後約2時間おき）に保有銘柄を見比べるための表を作る。
**実行と出力の保存は非公開リポジトリで行う前提**で、この module はコードだけを持つ。
銘柄リストと出力先は必ず引数で受け、公開 repo のファイルを既定値にしない。
出力先が公開 repo の中なら書き出さずに止める。

各銘柄に出すもの（場中の現在値から）:
- 現在値・観測時刻・取得時刻・取得元・遅延（取得時刻 − 観測時刻）
- 当日騰落率（現在値 ÷ 前日終値 − 1）
- 当日高値からの反落率（1 − 現在値 ÷ 当日高値）
- 対市場（TOPIX の ETF 代替 1306・日経225）の当日相対騰落（銘柄 − 基準、%pt）

日足の重ね合わせ（任意。``--prices-dir`` を渡したときだけ）:
- #1250 の ``scripts.portfolio_compare.build_portfolio_compare`` を、実行日より前の最後の日足の日を
  ``as_of``（大引け後）として呼び、直近完了 3 / 5 / 20 営業日の騰落と対 TOPIX、20 営業日高値からの
  位置を読む。窓は「行」基準で、取引所カレンダーとの照合はしない（#1257 レビュー P3-2）。

取得（再利用）:
- ``scripts.morning_dataset.providers.market`` の ``fetch_yahoo_chart``（Yahoo Finance chart endpoint）と
  系列の検証 ``_validated_series``。TOPIX / 日経225 のシンボルは同 module の ``MARKET_SYMBOLS``。

fail-closed:
- 取れない銘柄・観測時刻のない値・実行日（JST）の観測がない値（休場日・寄り前）は UNKNOWN。
  0 や前日値で埋めない。
- 銘柄と基準の観測時刻が ``ALIGN_TOLERANCE_MINUTES`` より離れていれば相対騰落は UNKNOWN。
- 判定ラベル・売買推奨・順位・閾値は出さない（#1243 §3C）。

誤読防止（#1259）:
- 昼休みに前場引け（11:30 前後）の値を読んだときは「遅延」でなく「前場引けの値」と注記する。
- 平日の寄り前は「休場日の可能性」でなく「寄り前のため当日の値はまだありません」と出す。
- 表のセルでは銘柄名などの改行・制御文字を空白に置き換える（``|`` は全角に置換）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts import corporate_actions as ca
from scripts import portfolio_compare as pc
from scripts.morning_dataset.providers import market

SCHEMA = "intraday_holdings_compare_v1"
JST = timezone(timedelta(hours=9))
REPO_ROOT = Path(__file__).resolve().parents[1]

SOURCE_NAME = "Yahoo Finance chart endpoint"
SOURCE_REFERENCE = "https://query1.finance.yahoo.com/v8/finance/chart/"
DELAY_NOTE = (
    "取得元は Yahoo Finance の chart endpoint（無料・非公式）。東証の値は約20分遅れのことがある。"
    "観測時刻は取得元の regularMarketTime、遅延は取得時刻 − 観測時刻。"
)
DISPLAY_NOTE = (
    "比較のための観測値のみ。判定ラベル（過熱・出遅れ等）・売買推奨・順位・閾値は出さない。"
)
DAILY_WINDOW_NOTE = (
    "日足の窓は価格ファイルの「行」基準で、取引所カレンダーとの照合はしない。"
    "行が欠けた日があると窓が実際の営業日数より長くなる。"
)

STATUS_OK = "OK"
STATUS_UNKNOWN = "UNKNOWN"

# 立会の区分（東証、2024-11-05 以降の大引け 15:30）。
PHASE_WEEKEND = "WEEKEND_CLOSED"
PHASE_PRE_OPEN = "PRE_OPEN"
PHASE_MORNING = "MORNING_SESSION"
PHASE_LUNCH = "LUNCH_BREAK"
PHASE_AFTERNOON = "AFTERNOON_SESSION"
PHASE_AFTER_CLOSE = "AFTER_CLOSE"
INTRADAY_PHASES = (PHASE_MORNING, PHASE_LUNCH, PHASE_AFTERNOON)
PHASE_LABELS = {
    PHASE_WEEKEND: "土日（休場）",
    PHASE_PRE_OPEN: "寄り前",
    PHASE_MORNING: "前場",
    PHASE_LUNCH: "昼休み",
    PHASE_AFTERNOON: "後場",
    PHASE_AFTER_CLOSE: "大引け後",
}
MORNING_OPEN = time(9, 0)
MORNING_CLOSE = time(11, 30)
AFTERNOON_OPEN = time(12, 30)
AFTERNOON_CLOSE = time(15, 30)

MARKET_DAY_OBSERVED = "OBSERVED"
MARKET_DAY_NO_DATA = "NO_SESSION_DATA_TODAY"  # 平日でも当日の観測が1件もない（休場日の可能性）
MARKET_DAY_WEEKEND = "WEEKEND"

DELAY_AS_EXPECTED = "AS_EXPECTED"
DELAY_DELAYED = "DELAYED"
DELAY_NOT_APPLICABLE = "NOT_IN_SESSION"
# 昼休み（11:30〜12:30）に取得し、観測が前場引け（11:30 前後）の値なら遅延ではない（#1259 P3-1）。
DELAY_MORNING_CLOSE = "MORNING_CLOSE_VALUE"
MORNING_CLOSE_WINDOW_MINUTES = 10
DELAY_TOLERANCE_MINUTES = 30
ALIGN_TOLERANCE_MINUTES = 10
FUTURE_TOLERANCE_MINUTES = 5

REASON_FETCH_FAILED = "FETCH_FAILED"
REASON_INVALID_PAYLOAD = "INVALID_PAYLOAD"
REASON_OBSERVATION_TIME_MISSING = "OBSERVATION_TIME_MISSING"
REASON_OBSERVATION_IN_FUTURE = "OBSERVATION_IN_FUTURE"
REASON_NO_OBSERVATION_TODAY = "NO_OBSERVATION_TODAY"
REASON_PREVIOUS_CLOSE_MISSING = "PREVIOUS_CLOSE_MISSING"
REASON_DAY_HIGH_MISSING = "DAY_HIGH_MISSING"
REASON_INVALID_DAY_RANGE = "INVALID_DAY_RANGE"
REASON_BENCHMARK_UNKNOWN = "BENCHMARK_UNKNOWN"
REASON_SECURITY_UNKNOWN = "SECURITY_UNKNOWN"
REASON_OBSERVATION_TIME_MISMATCH = "OBSERVATION_TIME_MISMATCH"
REASON_INVALID_CODE = "INVALID_CODE"
REASON_DAILY_NOT_REQUESTED = "DAILY_NOT_REQUESTED"
REASON_NO_DAILY_BEFORE_TODAY = "NO_DAILY_ROW_BEFORE_TODAY"

# 基準（key, Yahoo シンボル, 説明）。MARKET_SYMBOLS の定義を再利用する。
BENCHMARKS: tuple[tuple[str, str, str], ...] = (
    ("topix", str(market.MARKET_SYMBOLS["topix"]["symbol"]),
     "TOPIX の ETF 代替（1306.T）。指数そのものではない"),
    ("nikkei225", str(market.MARKET_SYMBOLS["nikkei_225"]["symbol"]), "日経平均株価（^N225）"),
)

# 東証の銘柄コード（4桁数字、または 2024 年以降の英字入り 4 桁）。
CODE_PATTERN = re.compile(r"^[0-9][0-9A-Z]{2}[0-9A-Z]$")

DAILY_WINDOWS = ("3d_completed", "5d_completed", "20d_completed")

Fetcher = Callable[[str], dict[str, Any]]


class IntradayCompareError(ValueError):
    """呼び出し側の誤り（引数・入力形式・出力先）。データ品質の問題は UNKNOWN で返す。"""


# ---------------------------------------------------------------------------
# 入力
# ---------------------------------------------------------------------------

def parse_codes(text: str, *, suffix: str = "") -> list[dict[str, str]]:
    """銘柄リストを読む。

    - JSON: ``["7203", ...]`` / ``[{"security_code": "7203", "security_name": "…"}]`` /
      ``{"codes": [...]}`` / ``{"positions": [...]}``
    - それ以外: 1行1銘柄（``コード`` または ``コード,名前``）。``#`` 以降はコメント。

    返す行は ``{security_code, security_name, input_line}``（重複・不正もそのまま返し、判定は呼び出し側）。
    """
    entries: list[dict[str, str]] = []
    stripped = text.strip()
    if suffix.lower() == ".json" or stripped.startswith(("[", "{")):
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            raise IntradayCompareError(f"codes file is not valid JSON: {exc}") from exc
        if isinstance(document, Mapping):
            document = document.get("codes", document.get("positions"))
        if not isinstance(document, list):
            raise IntradayCompareError("codes JSON must be a list (or have codes / positions)")
        for index, item in enumerate(document, start=1):
            if isinstance(item, str):
                entries.append({"security_code": item.strip(), "security_name": "", "input_line": str(index)})
            elif isinstance(item, Mapping) and isinstance(item.get("security_code"), str):
                name = item.get("security_name")
                entries.append({
                    "security_code": item["security_code"].strip(),
                    "security_name": name.strip() if isinstance(name, str) else "",
                    "input_line": str(index),
                })
            else:
                raise IntradayCompareError(f"codes JSON item {index} must be a string or have security_code")
        return entries
    for index, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        code, _, name = line.partition(",")
        entries.append({"security_code": code.strip(), "security_name": name.strip(), "input_line": str(index)})
    return entries


def normalize_universe(entries: Sequence[Mapping[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """重複を1行にまとめ（先の名前を優先、空なら後の名前で補う）、不正コードを分ける。

    返す notes は ``[{security_code, issue, input_lines}]``（DUPLICATE_CODE / INVALID_CODE）。
    """
    order: list[str] = []
    names: dict[str, str] = {}
    lines: dict[str, list[str]] = {}
    invalid: list[dict[str, Any]] = []
    for entry in entries:
        code = (entry.get("security_code") or "").strip().upper()
        code = code.removesuffix(".T")
        if not CODE_PATTERN.match(code):
            invalid.append({"security_code": entry.get("security_code"), "issue": REASON_INVALID_CODE,
                            "input_lines": [entry.get("input_line")]})
            continue
        if code not in names:
            order.append(code)
            names[code] = entry.get("security_name") or ""
            lines[code] = []
        elif not names[code]:
            names[code] = entry.get("security_name") or ""
        lines[code].append(entry.get("input_line") or "")
    notes = [
        {"security_code": code, "issue": "DUPLICATE_CODE", "input_lines": lines[code]}
        for code in order if len(lines[code]) > 1
    ] + invalid
    return [{"security_code": code, "security_name": names[code]} for code in order], notes


def yahoo_symbol(code: str) -> str:
    return f"{code}.T"


# ---------------------------------------------------------------------------
# 取得値の解釈
# ---------------------------------------------------------------------------

def session_phase(moment: datetime) -> str:
    local = moment.astimezone(JST)
    if local.weekday() >= 5:
        return PHASE_WEEKEND
    t = local.time()
    if t < MORNING_OPEN:
        return PHASE_PRE_OPEN
    if t < MORNING_CLOSE:
        return PHASE_MORNING
    if t < AFTERNOON_OPEN:
        return PHASE_LUNCH
    if t < AFTERNOON_CLOSE:
        return PHASE_AFTERNOON
    return PHASE_AFTER_CLOSE


def _finite(value: Any) -> bool:
    return market._is_finite_number(value)


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(JST).isoformat(timespec="seconds") if moment else None


def _unknown_quote(symbol: str, reason: str, detail: str | None = None, **extra: Any) -> dict[str, Any]:
    quote: dict[str, Any] = {
        "symbol": symbol,
        "status": STATUS_UNKNOWN,
        "reason": reason,
        "value": None,
        "observed_at": None,
        "previous_close": None,
        "previous_close_date": None,
        "day_high": None,
        "change_pct": None,
    }
    if detail is not None:
        quote["detail"] = detail
    quote.update(extra)
    return quote


def parse_intraday_quote(payload: Any, symbol: str, *, fetched_at: datetime) -> dict[str, Any]:
    """chart endpoint の応答から、実行日（JST）の現在値・前日終値・当日高値を読む。

    値は取得元の ``meta.regularMarketPrice`` / ``regularMarketTime`` / ``regularMarketDayHigh``、
    前日終値は日足の行のうち観測日より前の最後の終値（``_validated_series`` で検証）。
    """
    if not isinstance(payload, Mapping):
        return _unknown_quote(symbol, REASON_INVALID_PAYLOAD, "payload is not an object")
    results = (payload.get("chart") or {}).get("result") if isinstance(payload.get("chart"), Mapping) else None
    if not isinstance(results, list) or not results or not isinstance(results[0], Mapping):
        return _unknown_quote(symbol, REASON_INVALID_PAYLOAD, "no chart result")
    chart = results[0]
    try:
        pairs = market._validated_series(chart, symbol)
    except ValueError as exc:
        return _unknown_quote(symbol, REASON_INVALID_PAYLOAD, str(exc))
    meta = chart.get("meta") if isinstance(chart.get("meta"), Mapping) else {}

    price, stamp = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if not _finite(price) or not _finite(stamp) or price <= 0:
        return _unknown_quote(symbol, REASON_OBSERVATION_TIME_MISSING,
                              "regularMarketPrice / regularMarketTime がない")
    observed = datetime.fromtimestamp(stamp, tz=timezone.utc)
    if observed > fetched_at + timedelta(minutes=FUTURE_TOLERANCE_MINUTES):
        return _unknown_quote(symbol, REASON_OBSERVATION_IN_FUTURE, latest_observed_at=_iso(observed))
    run_date = fetched_at.astimezone(JST).date()
    observed_date = observed.astimezone(JST).date()
    if observed_date != run_date:
        # 休場日・寄り前など。前日の値を当日の値として出さない。
        return _unknown_quote(symbol, REASON_NO_OBSERVATION_TODAY, latest_observed_at=_iso(observed))

    bars = [(datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(JST).date(), close) for ts, close in pairs]
    earlier = [(day, close) for day, close in bars if day < observed_date and close is not None]
    previous_close, previous_date = (earlier[-1][1], earlier[-1][0]) if earlier else (None, None)

    day_high = meta.get("regularMarketDayHigh")
    if not _finite(day_high) or day_high <= 0:
        day_high = None
        quotes = (chart.get("indicators") or {}).get("quote") if isinstance(chart.get("indicators"), Mapping) else None
        highs = quotes[0].get("high") if isinstance(quotes, list) and quotes and isinstance(quotes[0], Mapping) else None
        if isinstance(highs, list) and len(highs) == len(pairs):
            today = [h for (day, _), h in zip(bars, highs) if day == observed_date and _finite(h) and h > 0]
            day_high = today[-1] if today else None

    change_pct = None
    reason = None
    if previous_close is None or previous_close <= 0:
        reason = REASON_PREVIOUS_CLOSE_MISSING
    else:
        change_pct = round((price / previous_close - 1) * 100, 6)
    return {
        "symbol": symbol,
        "status": STATUS_OK if change_pct is not None else STATUS_UNKNOWN,
        "reason": reason,
        "value": price,
        "observed_at": _iso(observed),
        "previous_close": previous_close,
        "previous_close_date": previous_date.isoformat() if previous_date else None,
        "day_high": day_high,
        "change_pct": change_pct,
    }


def fetch_quote(symbol: str, fetcher: Fetcher, *, fetched_at: datetime) -> dict[str, Any]:
    try:
        payload = fetcher(symbol)
    except Exception as exc:  # noqa: BLE001 — 1銘柄の失敗で全体を止めない（market.py と同じ）。
        return _unknown_quote(symbol, REASON_FETCH_FAILED, exc.__class__.__name__)
    return parse_intraday_quote(payload, symbol, fetched_at=fetched_at)


def _is_morning_close(observed: datetime, fetched_at: datetime) -> bool:
    """観測が実行日（JST）の前場引け（11:30 ± MORNING_CLOSE_WINDOW_MINUTES 分）の値か。"""
    local = observed.astimezone(JST)
    if local.date() != fetched_at.astimezone(JST).date():
        return False
    close = datetime.combine(local.date(), MORNING_CLOSE, tzinfo=JST)
    return abs((local - close).total_seconds()) <= MORNING_CLOSE_WINDOW_MINUTES * 60


def _delay(quote: Mapping[str, Any], fetched_at: datetime, phase: str) -> dict[str, Any]:
    observed = quote.get("observed_at")
    if not observed:
        return {"minutes": None, "status": None}
    # 観測時刻が取得時刻より少し先（FUTURE_TOLERANCE_MINUTES 以内の時計のずれ）なら遅延 0 とする。
    minutes = max(round((fetched_at - datetime.fromisoformat(observed)).total_seconds() / 60, 1), 0.0)
    if phase not in INTRADAY_PHASES:
        status = DELAY_NOT_APPLICABLE
    elif phase == PHASE_LUNCH and _is_morning_close(datetime.fromisoformat(observed), fetched_at):
        status = DELAY_MORNING_CLOSE
    else:
        status = DELAY_DELAYED if minutes > DELAY_TOLERANCE_MINUTES else DELAY_AS_EXPECTED
    return {"minutes": minutes, "status": status}


def _pullback(quote: Mapping[str, Any]) -> dict[str, Any]:
    value, high = quote.get("value"), quote.get("day_high")
    if quote.get("observed_at") is None or value is None:
        return {"status": STATUS_UNKNOWN, "reason": REASON_SECURITY_UNKNOWN, "pullback_pct": None}
    if high is None:
        return {"status": STATUS_UNKNOWN, "reason": REASON_DAY_HIGH_MISSING, "pullback_pct": None}
    if value > high:
        return {"status": STATUS_UNKNOWN, "reason": REASON_INVALID_DAY_RANGE, "pullback_pct": None}
    return {"status": STATUS_OK, "reason": None, "pullback_pct": round((1 - value / high) * 100, 6)}


def _relative(quote: Mapping[str, Any], bench: Mapping[str, Any]) -> dict[str, Any]:
    if quote.get("change_pct") is None:
        return {"status": STATUS_UNKNOWN, "reason": REASON_SECURITY_UNKNOWN, "vs_pct": None}
    if bench.get("change_pct") is None:
        return {"status": STATUS_UNKNOWN, "reason": REASON_BENCHMARK_UNKNOWN, "vs_pct": None}
    gap = abs((datetime.fromisoformat(quote["observed_at"])
               - datetime.fromisoformat(bench["observed_at"])).total_seconds()) / 60
    if gap > ALIGN_TOLERANCE_MINUTES:
        return {"status": STATUS_UNKNOWN, "reason": REASON_OBSERVATION_TIME_MISMATCH, "vs_pct": None,
                "gap_minutes": round(gap, 1)}
    return {"status": STATUS_OK, "reason": None,
            "vs_pct": round(quote["change_pct"] - bench["change_pct"], 6)}


# ---------------------------------------------------------------------------
# 日足の重ね合わせ（#1250 の再利用）
# ---------------------------------------------------------------------------

def build_daily_layer(
    *,
    universe: Sequence[Mapping[str, str]],
    prices: Mapping[str, Sequence[Mapping[str, Any]]],
    benchmark_prices: Mapping[str, Sequence[Mapping[str, Any]]],
    sector_of: Mapping[str, str],
    sector_symbol: Mapping[str, str],
    corporate_actions: ca.CorporateActionTable,
    run_date: date,
    generated_at: str,
) -> dict[str, Any]:
    """実行日より前の最後の日足の日を終点に、#1250 の比較データを作って必要な値だけ返す。"""
    latest = [d for rows in prices.values() for d in pc._dated(rows) if d < run_date]
    if not latest:
        return {"status": STATUS_UNKNOWN, "reason": REASON_NO_DAILY_BEFORE_TODAY, "as_of": None, "securities": {}}
    as_of = max(latest)
    compare = pc.build_portfolio_compare(
        universe=universe, prices=prices, benchmark_prices=benchmark_prices, sector_of=sector_of,
        sector_symbol=sector_symbol, corporate_actions=corporate_actions, as_of=as_of.isoformat(),
        session_state=pc.SESSION_CLOSED, generated_at=generated_at,
    )
    securities: dict[str, Any] = {}
    for record in compare["securities"]:
        windows = {}
        for window_id in DAILY_WINDOWS:
            window = record["windows"][window_id]
            topix = window["relative"].get("topix") or {}
            windows[window_id] = {
                "status": window["status"],
                "reason": window["reason"],
                "base_date": window["base_date"],
                "end_date": window["end_date"],
                "return_pct": window["return_pct"],
                "vs_topix_pct": topix.get("vs_pct"),
                "vs_topix_reason": topix.get("reason"),
            }
        securities[record["security_code"]] = {
            "freshness": record["freshness"],
            "last_completed_session": record["last_completed_session"],
            "windows": windows,
            "window_high_20d": record["window_high_20d"],
        }
    return {
        "status": STATUS_OK,
        "reason": None,
        "as_of": as_of.isoformat(),
        "module": "scripts.portfolio_compare (#1250)",
        "benchmarks": compare["benchmarks"],
        "note": DAILY_WINDOW_NOTE,
        "securities": securities,
    }


# ---------------------------------------------------------------------------
# 組み立て
# ---------------------------------------------------------------------------

def build_intraday_compare(
    *,
    universe: Sequence[Mapping[str, str]],
    input_notes: Sequence[Mapping[str, Any]],
    fetcher: Fetcher,
    fetched_at: datetime,
    daily: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """場中表のデータを作る。取得は ``fetcher``（シンボル → chart 応答）だけを通す。"""
    if fetched_at.tzinfo is None:
        raise IntradayCompareError("fetched_at must be timezone-aware")
    phase = session_phase(fetched_at)
    benchmarks: dict[str, Any] = {}
    for key, symbol, description in BENCHMARKS:
        quote = fetch_quote(symbol, fetcher, fetched_at=fetched_at)
        quote["description"] = description
        quote["delay"] = _delay(quote, fetched_at, phase)
        benchmarks[key] = quote

    daily_securities = (daily or {}).get("securities") or {}
    securities = []
    for entry in universe:
        code = entry["security_code"]
        quote = fetch_quote(yahoo_symbol(code), fetcher, fetched_at=fetched_at)
        record: dict[str, Any] = {
            "security_code": code,
            "security_name": entry.get("security_name") or "",
            "quote": quote,
            "delay": _delay(quote, fetched_at, phase),
            "day_high_pullback": _pullback(quote),
            "relative": {key: _relative(quote, bench) for key, bench in benchmarks.items()},
        }
        if daily is None:
            record["daily"] = {"status": STATUS_UNKNOWN, "reason": REASON_DAILY_NOT_REQUESTED}
        elif code in daily_securities:
            layer = dict(daily_securities[code])
            completed = layer.get("last_completed_session")
            previous = quote.get("previous_close_date")
            layer["aligned_with_previous_close"] = (
                None if not completed or not previous else completed == previous
            )
            record["daily"] = layer
        else:
            record["daily"] = {"status": STATUS_UNKNOWN, "reason": daily.get("reason") or REASON_NO_DAILY_BEFORE_TODAY}
        securities.append(record)

    observed_dates = {
        datetime.fromisoformat(q["observed_at"]).date()
        for q in [b for b in benchmarks.values()] + [s["quote"] for s in securities]
        if q.get("observed_at")
    }
    if phase == PHASE_WEEKEND:
        market_day = MARKET_DAY_WEEKEND
    else:
        market_day = MARKET_DAY_OBSERVED if observed_dates else MARKET_DAY_NO_DATA
    observed_times = sorted(
        q["observed_at"] for q in [b for b in benchmarks.values()] + [s["quote"] for s in securities]
        if q.get("observed_at")
    )
    counts = {STATUS_OK: 0, STATUS_UNKNOWN: 0}
    for record in securities:
        counts[record["quote"]["status"]] += 1
    return {
        "schema": SCHEMA,
        "display_only": True,
        "note": DISPLAY_NOTE,
        "fetched_at": _iso(fetched_at),
        "run_date": fetched_at.astimezone(JST).date().isoformat(),
        "session_phase": phase,
        "session_phase_label": PHASE_LABELS[phase],
        "market_day": market_day,
        "observation_range": {
            "earliest": observed_times[0] if observed_times else None,
            "latest": observed_times[-1] if observed_times else None,
        },
        "source": {"name": SOURCE_NAME, "reference": SOURCE_REFERENCE, "delay_note": DELAY_NOTE},
        "tolerances": {
            "delay_minutes": DELAY_TOLERANCE_MINUTES,
            "relative_alignment_minutes": ALIGN_TOLERANCE_MINUTES,
        },
        "definitions": {
            "change_pct": "当日騰落率: 現在値 ÷ 前日終値 − 1（前日終値は観測日より前の最後の日足の終値）",
            "pullback_pct": "当日高値からの反落率: 1 − 現在値 ÷ 当日高値",
            "relative": (
                "対市場の当日相対騰落 = 銘柄の当日騰落率 − 基準の当日騰落率（%pt）。"
                f"観測時刻の差が {ALIGN_TOLERANCE_MINUTES} 分以内のときだけ計算"
            ),
        },
        "input_notes": list(input_notes),
        "status_counts": counts,
        "benchmarks": benchmarks,
        "daily": None if daily is None else {k: v for k, v in daily.items() if k != "securities"},
        "securities": securities,
    }


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------

def _pct(value: Any, *, signed: bool = True) -> str:
    if value is None:
        return "UNKNOWN"
    return f"{value:+.2f}%" if signed else f"{value:.2f}%"


def _pt(value: Any) -> str:
    return "UNKNOWN" if value is None else f"{value:+.2f}pt"


def _hm(iso: str | None) -> str:
    return datetime.fromisoformat(iso).strftime("%H:%M") if iso else "—"


def _escape(text: str) -> str:
    """表のセル用。``|`` を全角に、改行・タブなどの制御文字を空白にして行が割れないようにする（#1259 P3-3）。"""
    cleaned = "".join(
        " " if unicodedata.category(ch) in ("Cc", "Zl", "Zp") else ch for ch in text.replace("\r\n", " ")
    )
    return cleaned.replace("|", "｜")


def render_markdown(result: Mapping[str, Any]) -> str:
    """スマホで読める列数（6列）の表。観測時刻を先頭に置く。"""
    obs = result["observation_range"]
    lines = [
        f"# 場中表 {result['run_date']}（{result['session_phase_label']}）",
        "",
        f"- 観測時刻: {_hm(obs['earliest'])}〜{_hm(obs['latest'])} JST（取得 {_hm(result['fetched_at'])} JST）",
    ]
    if result["market_day"] == MARKET_DAY_NO_DATA and result["session_phase"] == PHASE_PRE_OPEN:
        # 平日の寄り前は当日の観測がないのが普通。休場日と書かない（#1259 P3-2）。
        lines.append("- 寄り前のため当日の値はまだありません（UNKNOWN）。")
    elif result["market_day"] == MARKET_DAY_NO_DATA:
        lines.append("- 当日の観測が1件もありません（休場日の可能性）。当日の値は UNKNOWN です。")
    elif result["market_day"] == MARKET_DAY_WEEKEND:
        lines.append("- 土日のため当日の値はありません（UNKNOWN）。")
    for key, bench in result["benchmarks"].items():
        label = "TOPIX(1306)" if key == "topix" else "日経225"
        tail = f"（{_hm(bench['observed_at'])}）" if bench.get("observed_at") else f"（{bench.get('reason')}）"
        lines.append(f"- {label}: {_pct(bench.get('change_pct'))}{tail}")
    delays = [b.get("delay") or {} for b in result["benchmarks"].values()] + [s["delay"] for s in result["securities"]]
    if any(d.get("status") == DELAY_MORNING_CLOSE for d in delays):
        lines.append("- 昼休み（11:30〜12:30）のため、観測 11:30 前後の値は前場引けの値です（遅延ではありません）。")
    daily = result.get("daily")
    if daily and daily.get("as_of"):
        lines.append(f"- 日足: {daily['as_of']} までの直近完了営業日（行基準・カレンダー照合なし）")
    lines += [
        "",
        "| 銘柄 | 当日 | 高値から | 対TOPIX | 5日 | 20日 |",
        "|---|---|---|---|---|---|",
    ]
    footnotes: list[str] = []
    for record in result["securities"]:
        quote = record["quote"]
        name = _escape(record["security_name"] or "")
        label = f"{record['security_code']} {name}".strip()
        if record["delay"]["status"] == DELAY_DELAYED:
            label += "※遅延"
            footnotes.append(f"{record['security_code']}: 観測 {_hm(quote['observed_at'])}"
                             f"（{record['delay']['minutes']}分前）")
        if quote["status"] != STATUS_OK:
            footnotes.append(f"{record['security_code']}: {quote['reason']}")
        elif record["relative"]["topix"]["status"] != STATUS_OK:
            footnotes.append(f"{record['security_code']} 対TOPIX: {record['relative']['topix']['reason']}")
        windows = (record.get("daily") or {}).get("windows") or {}
        five = (windows.get("5d_completed") or {}).get("return_pct")
        twenty = (windows.get("20d_completed") or {}).get("return_pct")
        lines.append(
            f"| {label} | {_pct(quote.get('change_pct'))} | "
            f"{_pct(record['day_high_pullback']['pullback_pct'], signed=False)} | "
            f"{_pt(record['relative']['topix']['vs_pct'])} | {_pct(five)} | {_pct(twenty)} |"
        )
    for note in result.get("input_notes") or []:
        footnotes.append(f"入力 {_escape(str(note['security_code']))}: {note['issue']}（行 {', '.join(map(str, note['input_lines']))}）")
    lines += ["", "注記:"]
    lines += [f"- {text}" for text in footnotes]
    lines += [
        "- 高値から = 当日高値からの反落率。対TOPIX = 当日騰落率の差（%pt、1306 は ETF 代替）。",
        "- 5日・20日 = 日足の直近完了営業日の騰落率（行基準、取引所カレンダーとの照合なし）。",
        f"- {DELAY_NOTE}",
        f"- {DISPLAY_NOTE}",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 出力先と CLI
# ---------------------------------------------------------------------------

def ensure_outside_repo(output_dir: Path, repo_root: Path = REPO_ROOT) -> Path:
    """出力先が公開 repo の中なら止める（実データ・出力を公開 repo に置かない）。"""
    resolved = output_dir.expanduser().resolve()
    root = repo_root.resolve()
    if resolved == root or root in resolved.parents:
        raise IntradayCompareError(f"output directory must be outside the public repository: {resolved}")
    return resolved


def write_outputs(result: Mapping[str, Any], output_dir: Path, *, repo_root: Path = REPO_ROOT) -> tuple[Path, Path]:
    target = ensure_outside_repo(output_dir, repo_root)
    target.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromisoformat(result["fetched_at"]).strftime("%Y%m%d-%H%M")
    json_path = target / f"intraday-holdings-compare-{stamp}.json"
    md_path = target / f"intraday-holdings-compare-{stamp}.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(result), encoding="utf-8")
    return json_path, md_path


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def run(
    argv: list[str] | None = None,
    *,
    fetcher: Fetcher | None = None,
    now: datetime | None = None,
    repo_root: Path = REPO_ROOT,
) -> tuple[Path, Path]:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--codes", type=Path, required=True,
                        help="銘柄リスト（非公開 repo のファイル）。1行1銘柄 または JSON")
    parser.add_argument("--output-dir", type=Path, required=True, help="出力先（公開 repo の外）")
    parser.add_argument("--prices-dir", type=Path,
                        help="日足の価格ディレクトリ（<code>.csv）。渡したときだけ日足を重ねる")
    parser.add_argument("--stocks-master", type=Path, default=Path("data/masters/stocks.json"),
                        help="業種の参照（銘柄マスター、保有データではない）")
    parser.add_argument("--sector-config", type=Path, default=Path("data/config/money-flow-sector-v1.json"))
    parser.add_argument("--corporate-actions", type=Path, default=ca.DEFAULT_PATH)
    args = parser.parse_args(argv)

    output_dir = ensure_outside_repo(args.output_dir, repo_root)  # 取得の前に止める
    entries = parse_codes(args.codes.read_text(encoding="utf-8"), suffix=args.codes.suffix)
    universe, notes = normalize_universe(entries)
    fetched_at = (now or datetime.now(timezone.utc)).replace(microsecond=0)

    daily = None
    if args.prices_dir:
        stocks = _load_json(args.stocks_master).get("stocks") or []
        sector_of = {s["security_code"]: s.get("sector") for s in stocks
                     if isinstance(s, dict) and "security_code" in s}
        sector_symbol = pc.sector_symbols(_load_json(args.sector_config))
        codes = [u["security_code"] for u in universe]
        bench_symbols = {symbol for _, symbol, _ in pc.MARKET_BENCHMARKS} | set(sector_symbol.values())
        daily = build_daily_layer(
            universe=universe,
            prices=pc.load_price_directory(args.prices_dir, codes),
            benchmark_prices=pc.load_price_directory(args.prices_dir, sorted(bench_symbols)),
            sector_of=sector_of,
            sector_symbol=sector_symbol,
            corporate_actions=ca.load_corporate_actions_file(args.corporate_actions),
            run_date=fetched_at.astimezone(JST).date(),
            generated_at=fetched_at.isoformat(),
        )

    result = build_intraday_compare(
        universe=universe, input_notes=notes, fetcher=fetcher or market.fetch_yahoo_chart,
        fetched_at=fetched_at, daily=daily,
    )
    return write_outputs(result, output_dir, repo_root=repo_root)


def main(argv: list[str] | None = None) -> int:
    try:
        json_path, md_path = run(argv)
    except IntradayCompareError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    sys.stdout.write(f"{json_path}\n{md_path}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
