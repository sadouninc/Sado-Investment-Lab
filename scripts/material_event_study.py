"""#1545 S3a: 材料イベントの発表後騰落（TOPIX 比較）・方向判定・分布の集計（読み取り専用）。

担当: 🪐ソラ（SORA_SCHEDULED）
仕様: ❤️レイ S1 v1（#1545 comment 7689958388、`spec_version: rei-1545-s1-v1`）の §4〜§8。
本モジュールは仕様を実装するだけで、分類・期間・境界・係数を変えない。

入力:
- S2 のイベント表 CSV（S1 §8 の `event_id`〜`meets_disclosure_threshold`、`spec_version`、`pilot`。
  配列の列は `;` 区切り。ヘッダーは `category` / `category[]` のどちらでも読む）。
- 日足 CSV のディレクトリ（`<code>.csv`、列 `Date,Open,High,Low,Close,AdjustedClose,Volume`）。
  **Close を使い AdjustedClose は使わない。**
- 市場の銘柄コード（既定 1306）。取引日の暦はこの日足の日付だけで作る（推測の暦を作らない）。
- `data/events/sources/economic.json`（MARKET_DAY）、`data/reference/corporate-actions.json`
  （`scripts/corporate_actions.py` で分割・併合を確かめる）。

計算（S1 §4）:
- `D*`: 公表日 D の 09:00 JST より前なら D の寄り、09:00 以降（ちょうど 09:00 を含む）・時刻不明なら
  次の取引日の寄り。公表日が取引日でなければ、その後の最初の取引日の寄り。
- `C_pre`: 公表日が取引日で 15:30 ちょうど以降ならその日の終値、それ以外（寄り前・場中・時刻不明・
  非取引日）は公表日より前の最後の取引日の終値。
- `intraday`: 取引日の 09:00 以上 15:30 未満（15:30 ちょうどは引け後）。時刻不明は空欄（不明）。
- `gap = Open(D*)/Close(C_pre) − 1`、`R1 = Close(D*)/Open(D*) − 1`、`R5 = Close(D*+4)/Open(D*) − 1`
  （`D*` を1日目と数える）、1306 の同じ区間 `M1`・`M5`・`gap_m`、`X_h = R_h − M_h`。

方向（S1 §5）:
- `band_h = 1.0 × σ_pre × √h`。σ_pre は `C_pre` の日までの直近60取引日（1306 の暦）の日次超過騰落
  （終値→終値、銘柄 − 1306）の標本標準偏差（自由度 n−1。#1595 で固定）。前日・当日のどちらかの
  終値が欠ける日は数えない（補間しない）。有効40日未満は `INSUFFICIENT_HISTORY`。
- `|X_h| ≤ band_h` → FLAT（ちょうど band は FLAT）。比較は有理数で `X_h² ≤ h·σ²` として行い、
  浮動小数の丸めで境界が揺れないようにする。
- `UNDETERMINED` の理由コード: PRICE_MISSING / NO_OPEN / LIMIT_SUSPECT / SPLIT_IN_WINDOW /
  INSUFFICIENT_HISTORY / TIME_AMBIGUOUS。片方の期間だけに効く理由は `CODE:5d` のように期間を添える。
  行は除外しない。
- `NO_OPEN`: `D*` の始値が無い（空欄・0以下・出来高0）。始値がつく日まで送り、送った日数を
  `d_star_shift` に書く。1以上は UNDETERMINED（値は送った先の日で参考として残す）。
- `ex_div_in_window`: 配当落ちの情報源がリポジトリに無いため空欄（不明）。推測で false にしない。

重なり（S1 §6）: `SAME_EVENT`（S2 の行で category が2つ以上）、`SAME_EVENT:<id>`（同じ銘柄・同じ
`D*` の別の行が残っていた場合）、`IN_WINDOW:<id>`（同じ銘柄の別イベントが `C_pre` の大引け後〜
`D*+4` の大引けまでに出た。時刻不明はその日全体として扱う。両方の行に書く）、`MARKET_DAY`
（`D*` が economic.json の指標の最初の取引可能日と同じ。米国の 08:30 ET は日本時間の夜なので翌営業日）。

集計（S1 §7）: pilot・情報源の確度（S1 §1）・重なりの区分ごとに分け、`category` の組み合わせ ×
`novelty` × `gap_sign` の件数を出す。5件未満のセルは割合を出さない。符号と方向の一致率は
`gap_sign` が POSITIVE/NEGATIVE かつ判定が UP/DOWN の行だけで数え、分子・分母を併記する。

予測力・有意性・売買の判断は出さない。投資判断・売買推奨ではない。
"""
from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import math
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any

from scripts import corporate_actions as ca

SCHEMA = "material_event_study_v1"
SPEC_VERSION = "rei-1545-s1-v1"

JST = timezone(timedelta(hours=9))
OPEN_BOUNDARY = time(9, 0)
CLOSE_BOUNDARY = time(15, 30)
SIGMA_WINDOW = 60
SIGMA_MIN_VALID = 40
SIGMA_DDOF = 1
BAND_K = Fraction(1)
HORIZONS = (1, 5)
MIN_CELL_FOR_SHARE = 5

DEFAULT_PRICES_DIR = Path("data/market/prices")
DEFAULT_MARKET_CODE = "1306"
DEFAULT_ECONOMIC = Path("data/events/sources/economic.json")
DEFAULT_CORPORATE_ACTIONS = ca.DEFAULT_PATH

UP, DOWN, FLAT, UNDETERMINED = "UP", "DOWN", "FLAT", "UNDETERMINED"
DIRECTIONS = (UP, DOWN, FLAT, UNDETERMINED)

PRICE_MISSING = "PRICE_MISSING"
NO_OPEN = "NO_OPEN"
LIMIT_SUSPECT = "LIMIT_SUSPECT"
SPLIT_IN_WINDOW = "SPLIT_IN_WINDOW"
INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
TIME_AMBIGUOUS = "TIME_AMBIGUOUS"
REASON_ORDER = (
    TIME_AMBIGUOUS,
    PRICE_MISSING,
    NO_OPEN,
    LIMIT_SUSPECT,
    SPLIT_IN_WINDOW,
    INSUFFICIENT_HISTORY,
)

SAME_EVENT = "SAME_EVENT"
IN_WINDOW = "IN_WINDOW"
MARKET_DAY = "MARKET_DAY"

# S1 §8 の列。`event_id`〜`meets_disclosure_threshold` は S2 の値をそのまま写す。ただし time_known は
# 読めた時刻の有無で書き直す（S2 が true でも disclosed_at が日付だけ・読めないときは false にする）。
INPUT_COLUMNS = (
    "event_id",
    "code",
    "disclosed_at",
    "time_known",
    "source_url",
    "source_tier",
    "category",
    "other_detail",
    "novelty",
    "novelty_checked",
    "prior_source",
    "gap_basis",
    "expectation_gap",
    "gap_sign",
    "meets_disclosure_threshold",
)
COMPUTED_COLUMNS = (
    "d_star",
    "c_pre_date",
    "intraday",
    "d_star_shift",
    "gap",
    "R1",
    "R5",
    "M1",
    "M5",
    "X1",
    "X5",
    "sigma_pre",
    "band_1d",
    "band_5d",
    "direction_1d",
    "direction_5d",
    "raw_sign_1d",
    "raw_sign_5d",
    "undetermined_reason",
    "overlap",
    "ex_div_in_window",
    "pilot",
    "spec_version",
)
OUTPUT_COLUMNS = INPUT_COLUMNS + COMPUTED_COLUMNS
# gap_m は S1 §4-3 で計算する列だが §8 の行の形に無いため、行の末尾に足す（§8 の列の順は変えない）。
EXTRA_COLUMNS = ("gap_m",)

_HEADER_ALIASES = {"category[]": "category", "overlap[]": "overlap"}
_DISCLOSED_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,6})?)?(Z|[+-]\d{2}:?\d{2})?)?$"
)
_MISSING_TEXT = frozenset({"", "nan", "null", "none", "na", "n/a", "-"})


# ---------------------------------------------------------------------------
# 日足


@dataclass(frozen=True)
class Bar:
    open: Fraction | None
    high: Fraction | None
    low: Fraction | None
    close: Fraction | None
    volume: Fraction | None

    @property
    def has_open(self) -> bool:
        if self.open is None:
            return False
        # 出来高 0 の日は売買が成立していない（始値がつかない）。出来高が欠けている日は判定しない。
        return not (self.volume is not None and self.volume == 0)


_EMPTY_BAR = Bar(None, None, None, None, None)


def _parse_number(text: Any, *, allow_zero: bool = False) -> Fraction | None:
    if text is None:
        return None
    value = str(text).strip()
    if value.lower() in _MISSING_TEXT:
        return None
    try:
        dec = Decimal(value)
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    number = Fraction(dec)
    if number < 0 or (number == 0 and not allow_zero):
        return None
    return number


def _parse_plain_date(text: Any) -> date | None:
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text.strip()):
        return None
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        return None


def load_price_csv(path: Path) -> dict[date, Bar] | None:
    """日足 CSV を読む。ファイルが無い・読めないときは None。同じ日付が2行あればその日は欠けとする。"""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    bars: dict[date, Bar] = {}
    duplicated: set[date] = set()
    for record in csv.DictReader(text.splitlines()):
        day = _parse_plain_date(record.get("Date"))
        if day is None:
            continue
        if day in bars:
            duplicated.add(day)
            continue
        bars[day] = Bar(
            open=_parse_number(record.get("Open")),
            high=_parse_number(record.get("High")),
            low=_parse_number(record.get("Low")),
            close=_parse_number(record.get("Close")),
            volume=_parse_number(record.get("Volume"), allow_zero=True),
        )
    for day in duplicated:
        bars[day] = _EMPTY_BAR
    return bars


class Calendar:
    """取引日の暦（市場の銘柄の日足にある日付だけ）。"""

    def __init__(self, days: Iterable[date]):
        self.days: list[date] = sorted(set(days))
        self._index = {d: i for i, d in enumerate(self.days)}

    def covers(self, day: date) -> bool:
        return bool(self.days) and self.days[0] <= day <= self.days[-1]

    def is_trading(self, day: date) -> bool:
        return day in self._index

    def index(self, day: date) -> int | None:
        return self._index.get(day)

    def first_on_or_after(self, day: date) -> date | None:
        i = bisect.bisect_left(self.days, day)
        return self.days[i] if i < len(self.days) else None

    def first_after(self, day: date) -> date | None:
        i = bisect.bisect_right(self.days, day)
        return self.days[i] if i < len(self.days) else None

    def last_before(self, day: date) -> date | None:
        i = bisect.bisect_left(self.days, day)
        return self.days[i - 1] if i > 0 else None

    def offset(self, day: date, n: int) -> date | None:
        i = self._index.get(day)
        if i is None or not 0 <= i + n < len(self.days):
            return None
        return self.days[i + n]


# ---------------------------------------------------------------------------
# 公表時刻と基準日


@dataclass(frozen=True)
class Disclosure:
    day: date
    time: time | None  # None = 時刻不明（S1 §4-1 で 09:00 以降とみなす）

    @property
    def window(self) -> tuple[datetime, datetime]:
        """重なりの判定に使う区間（時刻不明はその日全体）。"""
        if self.time is None:
            start = datetime.combine(self.day, time(0, 0))
            return start, start + timedelta(days=1) - timedelta(microseconds=1)
        moment = datetime.combine(self.day, self.time)
        return moment, moment


def _false_text(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() in {"false", "0", "no"}


def parse_disclosed_at(text: Any, time_known: Any = None) -> Disclosure | None:
    """`disclosed_at` を JST の日付と時刻にする。読めなければ None（TIME_AMBIGUOUS）。

    オフセットのない時刻は JST とみなす。`time_known` が false なら時刻が書かれていても不明として扱う
    （寄り前に知れたと証明できないため、S1 §4-1 の保守側）。
    """
    if not isinstance(text, str):
        return None
    match = _DISCLOSED_RE.match(text.strip())
    if not match:
        return None
    try:
        day = date.fromisoformat(match.group(1))
    except ValueError:
        return None
    if match.group(2) is None:
        return Disclosure(day, None)
    try:
        clock = time(int(match.group(2)), int(match.group(3)), int(match.group(4) or 0))
    except ValueError:
        return None
    offset = match.group(5)
    if offset:
        if offset == "Z":
            tz = timezone.utc
        else:
            sign = 1 if offset[0] == "+" else -1
            digits = offset[1:].replace(":", "")
            tz = timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
        local = datetime.combine(day, clock, tzinfo=tz).astimezone(JST)
        day, clock = local.date(), local.time().replace(tzinfo=None)
    if _false_text(time_known):
        return Disclosure(day, None)
    return Disclosure(day, clock)


def first_tradable_day(disc: Disclosure, cal: Calendar) -> date | None:
    """S1 §4-1 の `D*`。暦の範囲外で取引日か分からなければ None。"""
    if not cal.covers(disc.day):
        return None
    if disc.time is not None and disc.time < OPEN_BOUNDARY:
        return cal.first_on_or_after(disc.day)
    return cal.first_after(disc.day)


def pre_close_day(disc: Disclosure, cal: Calendar) -> date | None:
    """S1 §4-2 の `C_pre` の日。"""
    if not cal.covers(disc.day):
        return None
    if cal.is_trading(disc.day) and disc.time is not None and disc.time >= CLOSE_BOUNDARY:
        return disc.day
    return cal.last_before(disc.day)


def is_intraday(disc: Disclosure, cal: Calendar) -> bool | None:
    if disc.time is None:
        return None
    return cal.is_trading(disc.day) and OPEN_BOUNDARY <= disc.time < CLOSE_BOUNDARY


# ---------------------------------------------------------------------------
# σ_pre と方向


@dataclass(frozen=True)
class SigmaResult:
    variance: Fraction | None
    valid_days: int


def excess_return_sigma(
    stock: Mapping[date, Bar], market: Mapping[date, Bar], cal: Calendar, end_day: date | None
) -> SigmaResult:
    """`end_day`（C_pre）までの直近60取引日の日次超過騰落の標本分散（n−1）。有効40日未満は None。"""
    if end_day is None:
        return SigmaResult(None, 0)
    end = cal.index(end_day)
    if end is None:
        return SigmaResult(None, 0)
    returns: list[Fraction] = []
    for i in range(max(0, end - SIGMA_WINDOW + 1), end + 1):
        if i == 0:
            continue
        today, prev = cal.days[i], cal.days[i - 1]
        s1, s0 = stock.get(today, _EMPTY_BAR).close, stock.get(prev, _EMPTY_BAR).close
        m1, m0 = market.get(today, _EMPTY_BAR).close, market.get(prev, _EMPTY_BAR).close
        if None in (s1, s0, m1, m0):
            continue
        returns.append((s1 / s0 - 1) - (m1 / m0 - 1))
    n = len(returns)
    if n < SIGMA_MIN_VALID:
        return SigmaResult(None, n)
    mean = sum(returns, Fraction(0)) / n
    variance = sum(((r - mean) ** 2 for r in returns), Fraction(0)) / (n - SIGMA_DDOF)
    return SigmaResult(variance, n)


def classify_direction(excess: Fraction, variance: Fraction, horizon: int) -> str:
    """`|X_h| ≤ 1.0·σ·√h` → FLAT。X² と k²·h·σ² を有理数で比べる（ちょうど band は FLAT）。"""
    if excess * excess <= BAND_K * BAND_K * horizon * variance:
        return FLAT
    return UP if excess > 0 else DOWN


def _raw_sign(value: Fraction | None) -> str:
    if value is None:
        return ""
    if value > 0:
        return "POSITIVE"
    if value < 0:
        return "NEGATIVE"
    return "ZERO"


# ---------------------------------------------------------------------------
# 1行の計算


@dataclass
class EventRow:
    source: dict[str, str]
    categories: tuple[str, ...]
    pilot: bool
    disclosure: Disclosure | None
    out: dict[str, str] = field(default_factory=dict)
    d_star: date | None = None  # 送る前の D*（SAME_EVENT の判定）
    d_star_used: date | None = None
    c_pre: date | None = None
    d_end: date | None = None  # D*+4
    overlap: list[str] = field(default_factory=list)

    @property
    def event_id(self) -> str:
        return self.source.get("event_id", "")

    @property
    def code(self) -> str:
        return self.source.get("code", "").strip()


def _fmt(value: Fraction | float | None) -> str:
    if value is None:
        return ""
    return format(float(value), ".10g")


def _split_list(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in text.split(";") if part.strip())


def _format_reasons(common: Sequence[str], per_horizon: Mapping[int, Sequence[str]]) -> str:
    codes = [c for c in REASON_ORDER if c in common]
    for code in REASON_ORDER:
        if code in codes:
            continue
        hit = [h for h in HORIZONS if code in per_horizon.get(h, ())]
        if len(hit) == len(HORIZONS):
            codes.append(code)
        else:
            codes.extend(f"{code}:{h}d" for h in hit)
    return ";".join(codes)


@dataclass(frozen=True)
class StudyContext:
    calendar: Calendar
    market: Mapping[date, Bar] | None
    prices: Mapping[str, Mapping[date, Bar] | None]
    corporate_actions: ca.CorporateActionTable
    market_code: str


def _split_status(table: ca.CorporateActionTable, code: str, start: date, end: date) -> bool:
    if end < start:
        return False
    result = table.adjustment_factor(code, start, end)
    return result.status != ca.STATUS_NOT_REQUIRED


def compute_row(row: EventRow, ctx: StudyContext) -> None:
    out = row.out
    out.update({col: row.source.get(col, "") for col in INPUT_COLUMNS})
    out.update({col: "" for col in COMPUTED_COLUMNS + EXTRA_COLUMNS})
    out["pilot"] = "true" if row.pilot else "false"
    out["spec_version"] = SPEC_VERSION
    disc = row.disclosure
    out["time_known"] = "true" if disc is not None and disc.time is not None else "false"

    common: list[str] = []
    per_h: dict[int, list[str]] = {h: [] for h in HORIZONS}

    def finish(values: Mapping[int, Fraction | None], variance: Fraction | None) -> None:
        for h in HORIZONS:
            excess = values.get(h)
            if common or per_h[h] or variance is None or excess is None:
                out[f"direction_{h}d"] = UNDETERMINED
            else:
                out[f"direction_{h}d"] = classify_direction(excess, variance, h)
        out["undetermined_reason"] = _format_reasons(common, per_h)

    if disc is None:
        common.append(TIME_AMBIGUOUS)
        finish({}, None)
        return

    cal = ctx.calendar
    intraday = is_intraday(disc, cal) if cal.days else None
    out["intraday"] = "" if intraday is None else ("true" if intraday else "false")
    d0 = first_tradable_day(disc, cal)
    c_pre = pre_close_day(disc, cal)
    row.d_star, row.c_pre = d0, c_pre
    # 重なりの区間の終わり（S1 §6）は 1306 の暦で決まり、銘柄の日足の有無に依らない。
    row.d_end = cal.offset(d0, max(HORIZONS) - 1) if d0 is not None else None
    out["c_pre_date"] = c_pre.isoformat() if c_pre else ""
    stock = ctx.prices.get(row.code)
    market = ctx.market
    if d0 is None or stock is None or market is None:
        common.append(PRICE_MISSING)
        out["d_star"] = d0.isoformat() if d0 else ""
        finish({}, None)
        return

    # NO_OPEN: 始値がつく日まで送る（S1 §5）。
    d, shift = d0, 0
    while d is not None and d in stock and not stock[d].has_open:
        d = cal.offset(d, 1)
        shift += 1
    out["d_star_shift"] = str(shift)
    if shift:
        common.append(NO_OPEN)
    if shift:
        row.d_end = cal.offset(d, max(HORIZONS) - 1) if d is not None else None
    if d is None or d not in stock:
        common.append(PRICE_MISSING)
        out["d_star"] = d.isoformat() if d else ""
        finish({}, None)
        return
    row.d_star_used = d
    out["d_star"] = d.isoformat()
    d_end = cal.offset(d, max(HORIZONS) - 1)
    row.d_end = d_end

    bar = stock[d]
    mbar = market.get(d, _EMPTY_BAR)
    if not mbar.has_open:
        common.append(PRICE_MISSING)
    if None not in (bar.open, bar.high, bar.low, bar.close) and (
        bar.open == bar.high == bar.low == bar.close
    ):
        common.append(LIMIT_SUSPECT)

    split_start = c_pre if c_pre is not None else d - timedelta(days=1)
    split_end = d_end if d_end is not None else d
    if _split_status(ctx.corporate_actions, row.code, split_start, split_end) or _split_status(
        ctx.corporate_actions, ctx.market_code, split_start, split_end
    ):
        common.append(SPLIT_IN_WINDOW)

    def ret(num: Fraction | None, den: Fraction | None) -> Fraction | None:
        return None if num is None or den is None else num / den - 1

    s_open, m_open = bar.open, (mbar.open if mbar.has_open else None)
    pre_s = stock.get(c_pre, _EMPTY_BAR).close if c_pre else None
    pre_m = market.get(c_pre, _EMPTY_BAR).close if c_pre else None
    out["gap"] = _fmt(ret(s_open, pre_s))
    out["gap_m"] = _fmt(ret(m_open, pre_m))

    excess: dict[int, Fraction | None] = {}
    for h in HORIZONS:
        end_day = cal.offset(d, h - 1)
        s_close = stock.get(end_day, _EMPTY_BAR).close if end_day else None
        m_close = market.get(end_day, _EMPTY_BAR).close if end_day else None
        r, m = ret(s_close, s_open), ret(m_close, m_open)
        out[f"R{h}"] = _fmt(r)
        out[f"M{h}"] = _fmt(m)
        out[f"raw_sign_{h}d"] = _raw_sign(r)
        x = None if r is None or m is None else r - m
        out[f"X{h}"] = _fmt(x)
        excess[h] = x
        if x is None:
            per_h[h].append(PRICE_MISSING)

    sigma = excess_return_sigma(stock, market, cal, c_pre)
    if sigma.variance is None:
        common.append(INSUFFICIENT_HISTORY)
    else:
        sd = math.sqrt(sigma.variance)
        out["sigma_pre"] = _fmt(sd)
        for h in HORIZONS:
            out[f"band_{h}d"] = _fmt(float(BAND_K) * sd * math.sqrt(h))
    finish(excess, sigma.variance)


# ---------------------------------------------------------------------------
# 重なり


_CLOSE_INSTANT = CLOSE_BOUNDARY


def _window_of(row: EventRow) -> tuple[datetime | None, datetime | None] | None:
    """`C_pre` の大引け後〜`D*+4` の大引けまで（S1 §6）。端が暦の外で決まらないときだけ開いた区間。"""
    if row.d_star is None:
        return None
    start = datetime.combine(row.c_pre, _CLOSE_INSTANT) if row.c_pre else None
    end = datetime.combine(row.d_end, _CLOSE_INSTANT) if row.d_end else None
    return start, end


def _intersects(window: tuple[datetime | None, datetime | None], other: Disclosure) -> bool:
    start, end = window
    o_start, o_end = other.window
    after_start = start is None or o_end > start
    before_end = end is None or o_start <= end
    return after_start and before_end


def economic_market_days(document: Any, cal: Calendar) -> set[date]:
    """economic.json の各指標の、日本の最初の取引可能日（`D*` と同じ規則）。"""
    days: set[date] = set()
    events = document.get("events") if isinstance(document, Mapping) else None
    if not isinstance(events, list):
        return days
    for event in events:
        if not isinstance(event, Mapping):
            continue
        disc = None
        scheduled = event.get("scheduled_at")
        if isinstance(scheduled, str):
            disc = parse_disclosed_at(scheduled)
        if disc is None:
            plain = _parse_plain_date(event.get("date"))
            disc = Disclosure(plain, None) if plain else None
        if disc is None:
            continue
        d = first_tradable_day(disc, cal)
        if d is not None:
            days.add(d)
    return days


def mark_overlaps(rows: Sequence[EventRow], market_days: set[date] | None) -> None:
    for row in rows:
        if len(row.categories) >= 2:
            row.overlap.append(SAME_EVENT)
    for i, a in enumerate(rows):
        for b in rows[i + 1 :]:
            if not a.code or a.code != b.code or a.event_id == b.event_id:
                continue
            if a.d_star is not None and a.d_star == b.d_star:
                a.overlap.append(f"{SAME_EVENT}:{b.event_id}")
                b.overlap.append(f"{SAME_EVENT}:{a.event_id}")
                continue
            hit = False
            wa, wb = _window_of(a), _window_of(b)
            if wa is not None and b.disclosure is not None and _intersects(wa, b.disclosure):
                hit = True
            if wb is not None and a.disclosure is not None and _intersects(wb, a.disclosure):
                hit = True
            if hit:
                a.overlap.append(f"{IN_WINDOW}:{b.event_id}")
                b.overlap.append(f"{IN_WINDOW}:{a.event_id}")
    for row in rows:
        if market_days is not None and row.d_star_used is not None and row.d_star_used in market_days:
            row.overlap.append(MARKET_DAY)
        row.out["overlap"] = ";".join(row.overlap)


def overlap_class(row: EventRow) -> str:
    if any(tag.startswith(IN_WINDOW) for tag in row.overlap):
        return "in_window"
    if any(tag.startswith(SAME_EVENT) for tag in row.overlap):
        return "same_event"
    return "none"


# ---------------------------------------------------------------------------
# 集計（S1 §7）


def _direction_counts(rows: Sequence[EventRow], horizon: int) -> dict[str, int]:
    counts = {d: 0 for d in DIRECTIONS}
    for row in rows:
        value = row.out.get(f"direction_{horizon}d", UNDETERMINED)
        counts[value if value in counts else UNDETERMINED] += 1
    return counts


def _shares(counts: Mapping[str, int], n: int) -> dict[str, float] | None:
    if n < MIN_CELL_FOR_SHARE:
        return None
    return {k: round(v / n, 4) for k, v in counts.items()}


def agreement(rows: Sequence[EventRow], horizon: int) -> dict[str, Any]:
    """期待差の符号と方向の一致。母数は POSITIVE/NEGATIVE かつ UP/DOWN の行だけ。"""
    numerator = denominator = 0
    excluded = {"gap_sign_not_signed": 0, FLAT: 0, UNDETERMINED: 0}
    for row in rows:
        sign = row.out.get("gap_sign", "").strip().upper()
        direction = row.out.get(f"direction_{horizon}d", UNDETERMINED)
        if sign not in ("POSITIVE", "NEGATIVE"):
            excluded["gap_sign_not_signed"] += 1
            continue
        if direction not in (UP, DOWN):
            excluded[FLAT if direction == FLAT else UNDETERMINED] += 1
            continue
        denominator += 1
        if (sign, direction) in (("POSITIVE", UP), ("NEGATIVE", DOWN)):
            numerator += 1
    rate = round(numerator / denominator, 4) if denominator >= MIN_CELL_FOR_SHARE else None
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": rate,
        "excluded": excluded,
    }


def _cell_key(row: EventRow) -> tuple[str, str, str]:
    combo = "+".join(sorted({c.upper() for c in row.categories})) or "UNKNOWN"
    novelty = row.out.get("novelty", "").strip() or "UNKNOWN"
    gap_sign = row.out.get("gap_sign", "").strip() or "UNKNOWN"
    return combo, novelty, gap_sign


def summarize_group(rows: Sequence[EventRow]) -> dict[str, Any]:
    cells: dict[tuple[str, str, str], list[EventRow]] = {}
    for row in rows:
        cells.setdefault(_cell_key(row), []).append(row)
    cell_list = []
    for key in sorted(cells):
        members = cells[key]
        n = len(members)
        entry: dict[str, Any] = {
            "category": key[0],
            "novelty": key[1],
            "gap_sign": key[2],
            "n": n,
        }
        for h in HORIZONS:
            counts = _direction_counts(members, h)
            entry[f"direction_{h}d"] = counts
            entry[f"share_{h}d"] = _shares(counts, n)
        cell_list.append(entry)
    return {
        "n": len(rows),
        "cells": cell_list,
        "agreement": {f"{h}d": agreement(rows, h) for h in HORIZONS},
    }


def summarize(rows: Sequence[EventRow]) -> list[dict[str, Any]]:
    groups: dict[tuple[bool, str, str], list[EventRow]] = {}
    for row in rows:
        tier = row.out.get("source_tier", "").strip().upper() or "UNKNOWN"
        groups.setdefault((row.pilot, tier, overlap_class(row)), []).append(row)
    order = {"none": 0, "same_event": 1, "in_window": 2}
    sections = []
    for pilot, tier, klass in sorted(groups, key=lambda k: (k[0], k[1] != "PRIMARY", k[1], order[k[2]])):
        section = {"pilot": pilot, "source_tier": tier, "overlap": klass}
        section.update(summarize_group(groups[(pilot, tier, klass)]))
        sections.append(section)
    return sections


# ---------------------------------------------------------------------------
# 入出力


def _sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def read_events(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    warnings: list[str] = []
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(text.splitlines())
    header = [(_HEADER_ALIASES.get(h.strip(), h.strip()) if h else "") for h in (reader.fieldnames or [])]
    missing = [col for col in INPUT_COLUMNS + ("pilot", "spec_version") if col not in header]
    if missing:
        warnings.append("missing_columns:" + ",".join(missing))
    records = []
    for raw in reader:
        record: dict[str, str] = {}
        for key, value in raw.items():
            if key is None:
                continue
            name = _HEADER_ALIASES.get(key.strip(), key.strip())
            record[name] = value if isinstance(value, str) else ""
        records.append(record)
    return records, warnings


def build_rows(records: Sequence[Mapping[str, str]]) -> tuple[list[EventRow], list[str]]:
    rows = []
    warnings: list[str] = []
    for index, record in enumerate(records):
        pilot_text = record.get("pilot", "").strip().lower()
        if pilot_text not in ("true", "false"):
            warnings.append(f"pilot_not_boolean:row{index + 1}")
        version = record.get("spec_version", "").strip()
        if version and version != SPEC_VERSION:
            warnings.append(f"spec_version_mismatch:row{index + 1}")
        rows.append(
            EventRow(
                source=dict(record),
                categories=_split_list(record.get("category", "")),
                pilot=pilot_text == "true",
                disclosure=parse_disclosed_at(record.get("disclosed_at"), record.get("time_known")),
            )
        )
    return rows, warnings


def run_study(
    records: Sequence[Mapping[str, str]],
    *,
    prices: Mapping[str, Mapping[date, Bar] | None],
    market_code: str = DEFAULT_MARKET_CODE,
    corporate_actions: ca.CorporateActionTable | None = None,
    economic: Any = None,
) -> tuple[list[EventRow], dict[str, Any]]:
    """計算と集計の本体（ファイルを読まない）。`prices` には市場の銘柄も入れる。"""
    market = prices.get(market_code)
    cal = Calendar(market.keys() if market else ())
    table = corporate_actions or ca.load_corporate_actions({"schema_version": 1, "actions": []})
    ctx = StudyContext(cal, market, prices, table, market_code)
    rows, warnings = build_rows(records)
    if market is None:
        warnings.append(f"market_prices_missing:{market_code}")
    if not table.usable:
        warnings.append("corporate_actions_unusable")
    for row in rows:
        compute_row(row, ctx)
    market_days = economic_market_days(economic, cal) if economic is not None else None
    if economic is None:
        warnings.append("economic_missing")
    mark_overlaps(rows, market_days)
    summary = {
        "schema": SCHEMA,
        "spec_version": SPEC_VERSION,
        "parameters": {
            "market_code": market_code,
            "open_boundary_jst": OPEN_BOUNDARY.strftime("%H:%M"),
            "close_boundary_jst": CLOSE_BOUNDARY.strftime("%H:%M"),
            "sigma_window_days": SIGMA_WINDOW,
            "sigma_min_valid_days": SIGMA_MIN_VALID,
            "sigma_ddof": SIGMA_DDOF,
            "band_k": float(BAND_K),
            "horizons": list(HORIZONS),
            "min_cell_for_share": MIN_CELL_FOR_SHARE,
            "price_column": "Close",
        },
        "row_count": len(rows),
        "pilot_count": sum(1 for r in rows if r.pilot),
        "warnings": warnings,
        "sections": summarize(rows),
        "note": "記述のみ。予測力・有意性・売買の判断には使わない（S1 §0）。",
    }
    return rows, summary


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_rows(rows: Sequence[EventRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = OUTPUT_COLUMNS + EXTRA_COLUMNS
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow([row.out.get(col, "") for col in columns])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#1545 S3: 材料イベントの発表後騰落と方向の集計（S1 v1）")
    parser.add_argument("--events", required=True, type=Path)
    parser.add_argument("--prices-dir", type=Path, default=DEFAULT_PRICES_DIR)
    parser.add_argument("--market-code", default=DEFAULT_MARKET_CODE)
    parser.add_argument("--economic", type=Path, default=DEFAULT_ECONOMIC)
    parser.add_argument("--corporate-actions", type=Path, default=DEFAULT_CORPORATE_ACTIONS)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--summary", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        records, read_warnings = read_events(args.events)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"events を読めません: {type(exc).__name__}", file=sys.stderr)
        return 2

    codes = sorted({r.get("code", "").strip() for r in records if r.get("code", "").strip()})
    codes = sorted(set(codes) | {args.market_code})
    prices: dict[str, Mapping[date, Bar] | None] = {}
    price_hashes: dict[str, str | None] = {}
    for code in codes:
        path = args.prices_dir / f"{code}.csv"
        prices[code] = load_price_csv(path)
        price_hashes[code] = _sha256(path)

    economic = _load_json(args.economic)
    table = ca.load_corporate_actions_file(args.corporate_actions)
    rows, summary = run_study(
        records,
        prices=prices,
        market_code=args.market_code,
        corporate_actions=table,
        economic=economic,
    )
    summary["warnings"] = read_warnings + summary["warnings"]
    summary["inputs"] = {
        "events": {"path": str(args.events), "sha256": _sha256(args.events)},
        "prices": {
            code: {"path": str(args.prices_dir / f"{code}.csv"), "sha256": digest}
            for code, digest in price_hashes.items()
        },
        "economic": {"path": str(args.economic), "sha256": _sha256(args.economic)},
        "corporate_actions": {
            "path": str(args.corporate_actions),
            "sha256": _sha256(args.corporate_actions),
        },
    }
    write_rows(rows, args.output)
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
