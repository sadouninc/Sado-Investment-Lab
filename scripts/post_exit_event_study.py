"""#1421（#568 R1）: 売却後の値動きを、同じ銘柄の任意の日と比べて記述する計算（読み取り専用）。

担当: 🪐ソラ（SORA_SCHEDULED）

売却日の終値を起点に、その後 5・10・20・60 立会日の値動き（期末の騰落・最大下落・
底までの日数・起点への回復・最大上昇）を全イベントに同じ物差しで当てる。さらに、
同じ銘柄の「期間が完了している全ての日」を起点にした同じ指標の分布と並べ、売却後の
値動きがその銘柄のいつもの値動きとどう違うかを記述する。

数え方:
- 起点は売却日の終値（約定価格ではない）。立会日は価格 CSV にある行で数える。
- 期間は起点の翌立会日から h 立会日目まで。h 行そろわなければ INCOMPLETE とし、
  途中の値は出さない。
- 底は期間内の最安の終値。同じ値が複数日あれば最初の日。回復は底の日より後で、
  終値が起点以上になる最初の日までを底から数える。
- 期間の重なりは起点の間隔が h 立会日未満のとき。ちょうど h なら端の終値を共有する
  だけなので重ならないとする。
- 「何%点か」= (分布のうち小さい件数 + 同じ値の件数の半分) ÷ 件数 × 100。
- 25/75%点は線形補間。

底や回復は後から見て初めて分かる値なので、すべて `hindsight: true` を付ける。
売買の推奨・判定ラベル・点数は出さない。

fail-closed:
- イベントに許可した3項目以外があれば全体をエラーで止める（個人の取引内容を渡さない）。
  エラー文には項目名だけを出し、値は出さない。
- 価格・企業行動に問題があれば UNKNOWN と理由を返し、0 や推測値で埋めない。
- 出力には売却日が入るため、`--output` が repo の作業ツリーの中ならエラーにする。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from statistics import median
from typing import Any

from scripts import corporate_actions as ca

SCHEMA = "post_exit_event_study_v1"
REPO_ROOT = Path(__file__).resolve().parents[1]

HORIZONS = (5, 10, 20, 60)
# 表示の目安。統計的な基準ではない（#1421 仕様8）。
SMALL_SAMPLE_BELOW = 20
# 企業行動表に載っていない分割・併合を、完了した値として出さないための安全側の確認。
# 東証の値幅制限では1日に4割を超える下落・約1.67倍を超える上昇はほぼ起きない。
# 1→1.5 のような小さな分割はこれでは見つからない。
MIN_DAILY_CLOSE_RATIO = 0.6
SMALL_SAMPLE_NOTE = "件数が少なく結論に使えない"

EVENT_FIELDS = frozenset({"event_id", "security_code", "exit_date"})

COMPLETE = "COMPLETE"
INCOMPLETE = "INCOMPLETE"
UNKNOWN = "UNKNOWN"
OK = "OK"

REASON_PRICES_MISSING = "PRICE_FILE_MISSING"
REASON_PRICES_INVALID = "PRICE_FILE_INVALID"
REASON_INVALID_DATE = "INVALID_DATE"
REASON_INVALID_CLOSE = "INVALID_CLOSE"
REASON_CONFLICTING_CLOSE = "CONFLICTING_CLOSE"
REASON_EXIT_ROW_MISSING = "EXIT_DATE_ROW_MISSING"
REASON_NOT_ENOUGH_SESSIONS = "NOT_ENOUGH_SESSIONS"
REASON_SPLIT_IN_WINDOW = "SPLIT_IN_WINDOW"
REASON_CORPORATE_ACTION_UNKNOWN = "CORPORATE_ACTION_UNKNOWN"
REASON_PRICE_DISCONTINUITY = "SUSPECTED_PRICE_DISCONTINUITY"
REASON_BENCHMARK_MISSING = "BENCHMARK_SERIES_MISSING"
REASON_BENCHMARK_DATE_MISSING = "BENCHMARK_DATE_MISSING"

RECOVERED = "RECOVERED"
NOT_RECOVERED = "NOT_RECOVERED_IN_WINDOW"
NEVER_BELOW = "NEVER_BELOW_BASE"
RECOVERY_LABELS = {
    RECOVERED: "起点の終値以上に回復",
    NOT_RECOVERED: "期間内に未回復",
    NEVER_BELOW: "下回らず",
}

METRICS = (
    "end_return_pct",
    "max_decline_pct",
    "sessions_to_bottom",
    "sessions_bottom_to_recovery",
    "max_gain_pct",
)

NOTES = (
    "起点は売却日の終値で、約定価格ではない。手数料・税・約定のしやすさは含まない。",
    "底・回復・最大上昇は後から見て分かる値（hindsight）で、当時使えた情報ではない。",
    "任意の日の分布は売却日より後の日も含む全ての対象日で作る。",
    "任意の日の起点どうしは期間が重なっていて独立ではない。",
    "sessions_bottom_to_recovery の分布は、期間内に回復した日だけで作る。",
    "銘柄が違っても同じ時期のイベントは同じ相場の影響を受けるため、独立とは限らない。",
    "立会日は価格 CSV の行で数える。行の欠けた立会日は検出できない。",
    ("株式分割などは企業行動表（corporate-actions.json）と、終値の1日の大きな段差"
     "（前日の 0.6 倍未満または約 1.67 倍超）で見つける。それより小さい未登録の分割は"
     "検出できない。"),
)

_CODE_RE = re.compile(r"[0-9][0-9A-Z]{3}")
_NUMBER_RE = re.compile(r"[0-9]+(\.[0-9]*)?([eE][+-]?[0-9]+)?")


class PostExitStudyError(ValueError):
    """入力の誤り。計算を止める（価格データの問題は UNKNOWN で返す）。"""


@dataclass(frozen=True)
class Event:
    event_id: str
    security_code: str
    exit_date: date


@dataclass(frozen=True)
class PriceSeries:
    """日付順の終値。`reason` があれば使えない系列。"""

    dates: tuple[date, ...] = ()
    closes: tuple[float, ...] = ()
    reason: str | None = None

    def index_of(self, day: date) -> int | None:
        try:
            return self.dates.index(day)
        except ValueError:
            return None

    def has_discontinuity(self, first: int, last: int) -> bool:
        """`first` の翌立会日から `last` までに、分割とみられる終値の段差があるか。"""
        return any(
            after < before * MIN_DAILY_CLOSE_RATIO or before < after * MIN_DAILY_CLOSE_RATIO
            for before, after in zip(self.closes[first:last], self.closes[first + 1:last + 1])
        )


# ---------------------------------------------------------------------------
# 入力
# ---------------------------------------------------------------------------

def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def parse_events(document: Any) -> list[Event]:
    """イベントの配列を検証する。1件でも不正なら全体をエラーにする。"""
    if not isinstance(document, list):
        raise PostExitStudyError("events: JSON の配列が必要です")
    events: list[Event] = []
    seen: set[str] = set()
    for index, row in enumerate(document):
        where = f"events[{index}]"
        if not isinstance(row, Mapping):
            raise PostExitStudyError(f"{where}: オブジェクトが必要です")
        extra = sorted(str(key) for key in row if key not in EVENT_FIELDS)
        if extra:
            raise PostExitStudyError(f"{where}: 許可していない項目があります: {', '.join(extra)}")
        missing = sorted(EVENT_FIELDS - set(row))
        if missing:
            raise PostExitStudyError(f"{where}: 必須項目がありません: {', '.join(missing)}")
        event_id = row["event_id"]
        if not isinstance(event_id, str) or not event_id.strip():
            raise PostExitStudyError(f"{where}: event_id は空でない文字列が必要です")
        code = row["security_code"]
        # ファイル名に使うため、形式を確かめてから受け取る。
        if not isinstance(code, str) or not _CODE_RE.fullmatch(code):
            raise PostExitStudyError(f"{where}: security_code の形式が不正です")
        exit_date = _parse_date(row["exit_date"])
        if exit_date is None:
            raise PostExitStudyError(f"{where}: exit_date は YYYY-MM-DD が必要です")
        if event_id in seen:
            raise PostExitStudyError(f"{where}: event_id が重複しています")
        seen.add(event_id)
        events.append(Event(event_id, code, exit_date))
    return events


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise PostExitStudyError("events: 同じ項目名が1つのオブジェクトに複数あります")
    return out


def load_events(path: Path) -> list[Event]:
    try:
        document = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=_reject_duplicate_keys
        )
    except OSError:
        raise PostExitStudyError("events: ファイルを読めません") from None
    except PostExitStudyError:
        raise
    except ValueError:
        raise PostExitStudyError("events: JSON として読めません") from None
    return parse_events(document)


def _close(text: Any) -> float | None:
    if not isinstance(text, str) or not _NUMBER_RE.fullmatch(text.strip()):
        return None
    value = float(text)
    return value if math.isfinite(value) and value > 0 else None


def build_series(rows: Sequence[tuple[Any, Any]]) -> PriceSeries:
    """(日付, 終値) の文字列の列から系列を作る。1行でも不正なら銘柄ごと使わない。"""
    by_date: dict[date, float] = {}
    for raw_day, raw_close in rows:
        day = _parse_date(raw_day.strip() if isinstance(raw_day, str) else raw_day)
        if day is None:
            return PriceSeries(reason=REASON_INVALID_DATE)
        value = _close(raw_close)
        if value is None:
            return PriceSeries(reason=REASON_INVALID_CLOSE)
        if by_date.setdefault(day, value) != value:
            return PriceSeries(reason=REASON_CONFLICTING_CLOSE)
    if not by_date:
        return PriceSeries(reason=REASON_PRICES_INVALID)
    dates = tuple(sorted(by_date))
    return PriceSeries(dates, tuple(by_date[day] for day in dates))


def read_price_csv(path: Path) -> PriceSeries:
    if not path.is_file():
        return PriceSeries(reason=REASON_PRICES_MISSING)
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not {"Date", "Close"} <= set(reader.fieldnames or ()):
                return PriceSeries(reason=REASON_PRICES_INVALID)
            return build_series([(row["Date"], row["Close"]) for row in reader])
    except (OSError, UnicodeDecodeError, csv.Error):
        return PriceSeries(reason=REASON_PRICES_INVALID)


# ---------------------------------------------------------------------------
# 計算
# ---------------------------------------------------------------------------

def _pct(value: float, base: float) -> float:
    return round((value / base - 1) * 100, 6)


def window_metrics(base: float, closes: Sequence[float]) -> dict[str, Any]:
    """起点の終値と、その後の完了した期間の終値から指標を計算する。"""
    bottom = min(closes)
    bottom_at = closes.index(bottom)
    recovery: int | None = None
    if bottom >= base:
        recovery_status = NEVER_BELOW
    else:
        recovery = next(
            (n for n, value in enumerate(closes[bottom_at + 1:], start=1) if value >= base), None
        )
        recovery_status = NOT_RECOVERED if recovery is None else RECOVERED
    return {
        "end_return_pct": _pct(closes[-1], base),
        "max_decline_pct": _pct(bottom, base),
        "sessions_to_bottom": bottom_at + 1,
        "sessions_bottom_to_recovery": recovery,
        "recovery_status": recovery_status,
        "max_gain_pct": _pct(max(closes), base),
    }


def _corporate_action_reason(
    table: ca.CorporateActionTable, code: str, start: date, end: date
) -> str | None:
    status = table.adjustment_factor(code, start, end).status
    if status == ca.STATUS_NOT_REQUIRED:
        return None
    if status in (ca.STATUS_ADJUSTED, ca.STATUS_ESTIMATED):
        return REASON_SPLIT_IN_WINDOW
    return REASON_CORPORATE_ACTION_UNKNOWN


def _price_basis_reason(
    series: PriceSeries, code: str, first: int, last: int, table: ca.CorporateActionTable
) -> str | None:
    """期間の前後で価格の単位が同じと言えない理由。なければ None。"""
    reason = _corporate_action_reason(table, code, series.dates[first], series.dates[last])
    if reason is None and series.has_discontinuity(first, last):
        return REASON_PRICE_DISCONTINUITY
    return reason


def quantile(values: Sequence[float], q: float) -> float:
    """線形補間の分位点。"""
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def percentile_rank(value: float, values: Sequence[float]) -> float:
    below = sum(1 for other in values if other < value)
    equal = sum(1 for other in values if other == value)
    return round((below + equal / 2) / len(values) * 100, 6)


def _values(items: Sequence[Mapping[str, Any]], metric: str) -> list[float]:
    return [item[metric] for item in items if item[metric] is not None]


def _recovery_counts(items: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts = Counter(item["recovery_status"] for item in items)
    return {status: counts[status] for status in RECOVERY_LABELS}


def baseline_windows(
    series: PriceSeries, code: str, horizon: int, table: ca.CorporateActionTable
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """期間が完了している全ての日を起点にした指標と、除いた件数（理由別）。

    イベントを引数に取らない。売却日や結果を見て起点を選ぶことができないようにするため。
    """
    out: list[dict[str, Any]] = []
    excluded: Counter[str] = Counter()
    for start in range(len(series.dates) - horizon):
        end = start + horizon
        reason = _price_basis_reason(series, code, start, end, table)
        if reason is not None:
            excluded[reason] += 1
            continue
        out.append({
            "start_date": series.dates[start].isoformat(),
            **window_metrics(series.closes[start], series.closes[start + 1:end + 1]),
        })
    return out, dict(sorted(excluded.items()))


def _baseline_summary(
    windows: Sequence[Mapping[str, Any]], excluded: Mapping[str, int]
) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    for metric in METRICS:
        values = _values(windows, metric)
        metrics[metric] = {
            "count": len(values),
            "p25": round(quantile(values, 0.25), 6) if values else None,
            "median": round(median(values), 6) if values else None,
            "p75": round(quantile(values, 0.75), 6) if values else None,
        }
    return {
        "hindsight": True,
        "starts": len(windows),
        "first_start_date": windows[0]["start_date"] if windows else None,
        "last_start_date": windows[-1]["start_date"] if windows else None,
        "excluded": dict(excluded),
        "recovery": _recovery_counts(windows),
        "metrics": metrics,
        "independent": False,
    }


def _benchmark_diff(
    benchmark: PriceSeries | None,
    benchmark_code: str | None,
    table: ca.CorporateActionTable,
    start: date,
    end: date,
    own_return_pct: float,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": UNKNOWN, "reason": None, "benchmark_return_pct": None, "diff_pct_points": None
    }
    if benchmark is None:
        return {**result, "reason": REASON_BENCHMARK_MISSING}
    if benchmark.reason is not None:
        return {**result, "reason": f"BENCHMARK_{benchmark.reason}"}
    first, last = benchmark.index_of(start), benchmark.index_of(end)
    if first is None or last is None:
        return {**result, "reason": REASON_BENCHMARK_DATE_MISSING}
    # ファイル名がコードの形でなければ照合できない（`benchmark.corporate_actions_checked` に出す）。
    reason = _price_basis_reason(benchmark, benchmark_code or "", first, last, table)
    if reason is not None:
        return {**result, "reason": f"BENCHMARK_{reason}"}
    value = _pct(benchmark.closes[last], benchmark.closes[first])
    return {
        "status": OK,
        "reason": None,
        "benchmark_return_pct": value,
        "diff_pct_points": round(own_return_pct - value, 6),
    }


def _median_block(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    medians: dict[str, Any] = {}
    for metric in METRICS:
        values = _values([item["metrics"] for item in items], metric)
        medians[metric] = round(median(values), 6) if values else None
    diffs = [
        item["benchmark"]["diff_pct_points"] for item in items if item["benchmark"]["status"] == OK
    ]
    return {
        "complete": len(items),
        "medians": medians,
        "recovery": _recovery_counts([item["metrics"] for item in items]),
        "benchmark_diff": {
            "count": len(diffs),
            "median_pct_points": round(median(diffs), 6) if diffs else None,
        },
        "sample_note": SMALL_SAMPLE_NOTE if len(items) < SMALL_SAMPLE_BELOW else None,
    }


def build_study(
    *,
    events: Sequence[Event],
    prices: Mapping[str, PriceSeries],
    corporate_actions: ca.CorporateActionTable,
    benchmark: PriceSeries | None = None,
    benchmark_code: str | None = None,
    horizons: Sequence[int] = HORIZONS,
) -> dict[str, Any]:
    if not horizons or any(isinstance(h, bool) or not isinstance(h, int) or h < 1 for h in horizons):
        raise PostExitStudyError("horizons は1以上の整数が必要です")

    ordered = sorted(events, key=lambda e: (e.exit_date, e.security_code, e.event_id))
    position: dict[str, int] = {}
    event_reason: dict[str, str] = {}
    for event in ordered:
        series = prices.get(event.security_code) or PriceSeries(reason=REASON_PRICES_MISSING)
        if series.reason is not None:
            event_reason[event.event_id] = series.reason
            continue
        index = series.index_of(event.exit_date)
        if index is None:
            event_reason[event.event_id] = REASON_EXIT_ROW_MISSING
        else:
            position[event.event_id] = index

    def overlaps(a: Event, b: Event, horizon: int) -> bool:
        return (
            a.security_code == b.security_code
            and abs(position[a.event_id] - position[b.event_id]) < horizon
        )

    located = [event for event in ordered if event.event_id in position]
    codes = sorted({event.security_code for event in ordered})
    baselines: dict[str, dict[str, Any]] = {}
    windows_of: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for code in codes:
        series = prices.get(code)
        if series is None or series.reason is not None:
            continue
        baselines[code] = {}
        for horizon in horizons:
            windows, excluded = baseline_windows(series, code, horizon, corporate_actions)
            windows_of[code, horizon] = windows
            baselines[code][str(horizon)] = _baseline_summary(windows, excluded)

    records: list[dict[str, Any]] = []
    per_horizon: dict[int, list[tuple[Event, dict[str, Any]]]] = {h: [] for h in horizons}
    for event in ordered:
        reason = event_reason.get(event.event_id)
        record: dict[str, Any] = {
            "event_id": event.event_id,
            "security_code": event.security_code,
            "exit_date": event.exit_date.isoformat(),
            "status": OK if reason is None else UNKNOWN,
            "reason": reason,
            "base_close": None,
            "horizons": [],
        }
        for horizon in horizons:
            item: dict[str, Any] = {
                "sessions": horizon,
                "status": UNKNOWN,
                "reason": reason,
                "end_date": None,
                "hindsight": True,
                "metrics": None,
                "baseline_percentile": None,
                "benchmark": None,
                "overlaps_with": [],
            }
            if reason is None:
                series = prices[event.security_code]
                start = position[event.event_id]
                record["base_close"] = series.closes[start]
                item["overlaps_with"] = [
                    other.event_id for other in located
                    if other.event_id != event.event_id and overlaps(event, other, horizon)
                ]
                end = start + horizon
                if end >= len(series.dates):
                    item.update({
                        "status": INCOMPLETE,
                        "reason": REASON_NOT_ENOUGH_SESSIONS,
                        "available_sessions": len(series.dates) - 1 - start,
                    })
                else:
                    item["end_date"] = series.dates[end].isoformat()
                    item["reason"] = _price_basis_reason(
                        series, event.security_code, start, end, corporate_actions
                    )
                    if item["reason"] is None:
                        metrics = window_metrics(
                            series.closes[start], series.closes[start + 1:end + 1]
                        )
                        metrics["recovery_label"] = RECOVERY_LABELS[metrics["recovery_status"]]
                        windows = windows_of[event.security_code, horizon]
                        item.update({
                            "status": COMPLETE,
                            "metrics": metrics,
                            "baseline_percentile": {
                                metric: (
                                    None if metrics[metric] is None
                                    else percentile_rank(metrics[metric], _values(windows, metric))
                                )
                                for metric in METRICS
                            },
                            "benchmark": _benchmark_diff(
                                benchmark, benchmark_code, corporate_actions,
                                event.exit_date, series.dates[end], metrics["end_return_pct"],
                            ),
                        })
            record["horizons"].append(item)
            per_horizon[horizon].append((event, item))
        records.append(record)

    summary: dict[str, Any] = {}
    for horizon, pairs in per_horizon.items():
        complete = [(event, item) for event, item in pairs if item["status"] == COMPLETE]
        taken: list[tuple[Event, dict[str, Any]]] = []
        # `ordered` の順（日付の早い順）に、採用済みと重ならないものだけ採る。
        for event, item in complete:
            if not any(overlaps(event, other, horizon) for other, _ in taken):
                taken.append((event, item))
        status = Counter(item["status"] for _, item in pairs)
        unknown = Counter(item["reason"] for _, item in pairs if item["status"] == UNKNOWN)
        summary[str(horizon)] = {
            "events": len(pairs),
            "incomplete": status[INCOMPLETE],
            "unknown": status[UNKNOWN],
            "unknown_by_reason": dict(sorted(unknown.items())),
            "all_events": _median_block([item for _, item in complete]),
            "non_overlapping": _median_block([item for _, item in taken]),
        }

    return {
        "schema": SCHEMA,
        "horizons_sessions": list(horizons),
        "base_price": "EXIT_DATE_CLOSE",
        "notes": list(NOTES),
        "corporate_actions": {
            "usable": corporate_actions.usable,
            "valid_rows": len(corporate_actions.actions),
            "invalid_rows": len(corporate_actions.invalid),
        },
        "benchmark": {
            "provided": benchmark is not None,
            "corporate_actions_checked": benchmark is not None and benchmark_code is not None,
        },
        "summary": summary,
        "baselines": baselines,
        "events": records,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def check_output_path(path: Path, *, repo_root: Path = REPO_ROOT) -> Path:
    """出力先を解決し、repo の作業ツリー（この repo の別の clone を含む）の中なら拒否する。"""
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        raise PostExitStudyError("--output: 出力先を解決できません") from None
    in_clone = any(
        (parent / ".git").exists() and (parent / "scripts" / "post_exit_event_study.py").exists()
        for parent in resolved.parents
    )
    if resolved.is_relative_to(repo_root.resolve()) or in_clone:
        raise PostExitStudyError(
            "--output: 出力には売却日が入るため、repo の作業ツリーの中には書けません"
        )
    return resolved


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="売却後の値動きを同じ銘柄の任意の日と比べて記述する（#1421、読み取り専用）。"
    )
    parser.add_argument("--events", type=Path, required=True,
                        help="event_id / security_code / exit_date だけを持つ JSON 配列")
    parser.add_argument("--prices-dir", type=Path, required=True, help="<code>.csv を置いたフォルダ")
    parser.add_argument("--benchmark", type=Path, help="比較する系列の CSV（Date,Close）")
    parser.add_argument("--output", type=Path, help="repo の外の出力先。省略時は stdout")
    args = parser.parse_args(argv)

    try:
        output = check_output_path(args.output) if args.output is not None else None
        inputs = [args.events] + ([args.benchmark] if args.benchmark is not None else [])
        if output is not None and output in [path.resolve() for path in inputs]:
            raise PostExitStudyError("--output: 入力ファイルと同じ場所には書けません")
        events = load_events(args.events)
        if not args.prices_dir.is_dir():
            raise PostExitStudyError("--prices-dir: フォルダがありません")
        benchmark = benchmark_code = None
        if args.benchmark is not None:
            if not args.benchmark.is_file():
                raise PostExitStudyError("--benchmark: ファイルがありません")
            benchmark = read_price_csv(args.benchmark)
            if _CODE_RE.fullmatch(args.benchmark.stem):
                benchmark_code = args.benchmark.stem
        codes = sorted({event.security_code for event in events})
        study = build_study(
            events=events,
            prices={code: read_price_csv(args.prices_dir / f"{code}.csv") for code in codes},
            corporate_actions=ca.load_corporate_actions_file(REPO_ROOT / ca.DEFAULT_PATH),
            benchmark=benchmark,
            benchmark_code=benchmark_code,
        )
        text = json.dumps(study, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        if output is None:
            sys.stdout.write(text)
        else:
            try:
                output.write_text(text, encoding="utf-8")
            except OSError:
                raise PostExitStudyError("--output: 書き込めません") from None
    except PostExitStudyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
