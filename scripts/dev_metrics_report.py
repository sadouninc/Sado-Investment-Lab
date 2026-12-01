"""Render dev_metrics_v1 JSON (M2 + M3) as the daily-report metrics table (#1207 M4, #1221).

Read-only: reads JSON files given on the command line and writes Markdown to
stdout or ``--output``.  No network access, no GitHub posting, no decision on
where files are stored.

Rules (contract: ``docs/process/dev-metrics.md``):

* Rows follow the layer order 1A (U1-U5) -> 2 (R1, R2) -> 3 (Q1-Q4) ->
  4 (F1, F2) -> 5 (V1).  V1 (volume) is always the last row and is never used
  in the header.  No combined score is produced.
* ``UNKNOWN`` / ``PENDING`` / ``NOT_APPLICABLE`` are shown as words and never
  turned into 0, an empty cell or a day-over-day difference.  A metric ID with
  no input is shown as "未計測（入力なし）"; the row is kept.
* Rates (``numerator`` and ``denominator`` present) are shown as
  "分子 / 分母（率）"; the 7-day figure is Σ分子 / Σ分母, not a mean of daily
  rates.  Other metrics show the mean of MEASURED days with ``n/7``; median
  metrics (F1, ``breakdown.median``) show the range of the daily medians
  instead, because a mean of medians is not a median.
* Only metric values and counts are printed.  ``breakdown`` / ``evidence`` /
  per-event detail (security codes etc.) are never copied into the table.

Fail-closed (exit 2): schema / schema_version mismatch, unknown ``status``,
target-day inputs with different ``date``, the same metric ID twice in the
target-day inputs, or two history files for the same day and the same status
that both carry a metric.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping

SCHEMA = "dev_metrics_v1"
SCHEMA_VERSION = 1
WINDOW_DAYS = 7

MEASURED = "MEASURED"
UNKNOWN = "UNKNOWN"
PENDING = "PENDING"
NOT_APPLICABLE = "NOT_APPLICABLE"
METRIC_STATUSES = (MEASURED, UNKNOWN, PENDING, NOT_APPLICABLE)
REPORT_STATUSES = ("provisional", "final")
STATUS_LABEL = {"provisional": "暫定", "final": "確定"}

# (ID, layer, name) in display order; V1 must stay last.
METRICS: tuple[tuple[str, str, str], ...] = (
    ("U1", "1A 投資実用", "朝の8ソースの状態"),
    ("U2", "1A 投資実用", "保有銘柄の情報カバー率"),
    ("U3", "1A 投資実用", "古さを示さずに古いデータを出しているページ"),
    ("U4", "1A 投資実用", "朝の候補の根拠状態"),
    ("U5", "1A 投資実用", "期日・重要イベントの事前検知"),
    ("R1", "2 到達", "DoD 到達"),
    ("R2", "2 到達", "画面に届いていない部品"),
    ("Q1", "3 品質・信頼性", "7日以内の回帰修正率"),
    ("Q2", "3 品質・信頼性", "レビュー差し戻し"),
    ("Q3", "3 品質・信頼性", "CI 失敗"),
    ("Q4", "3 品質・信頼性", "本番異常"),
    ("F1", "4 流れ", "リードタイム"),
    ("F2", "4 流れ", "キューの空き"),
    ("V1", "5 量（参考）", "マージ数"),
)
METRIC_IDS = tuple(m[0] for m in METRICS)

UNIT_LABEL = {"hours": "時間", "worker_minutes": "worker分"}


class ReportError(ValueError):
    """Input that must stop the report (fail-closed)."""


@dataclass
class Snapshot:
    path: str
    day: date
    status: str
    sources: list[Mapping[str, Any]]
    metrics: dict[str, Mapping[str, Any]]
    source_label: str = ""


@dataclass
class DayView:
    """Merged metrics of one day (target day or one history day)."""

    day: date
    metrics: dict[str, Mapping[str, Any]] = field(default_factory=dict)


# --------------------------------------------------------------------------
# Loading / validation
# --------------------------------------------------------------------------


def load_snapshot(path: str | Path) -> Snapshot:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReportError(f"{path}: JSON を読めない（{exc}）") from exc
    return parse_snapshot(data, str(path))


def parse_snapshot(data: Any, path: str) -> Snapshot:
    if not isinstance(data, Mapping):
        raise ReportError(f"{path}: JSON の最上位がオブジェクトではない")
    if data.get("schema") != SCHEMA or data.get("schema_version") != SCHEMA_VERSION:
        raise ReportError(
            f"{path}: schema が {SCHEMA} v{SCHEMA_VERSION} ではない"
            f"（schema={data.get('schema')!r}, schema_version={data.get('schema_version')!r}）"
        )
    try:
        day = date.fromisoformat(str(data.get("date")))
    except ValueError as exc:
        raise ReportError(f"{path}: date が YYYY-MM-DD ではない（{data.get('date')!r}）") from exc
    status = data.get("status")
    if status not in REPORT_STATUSES:
        raise ReportError(f"{path}: status が provisional / final ではない（{status!r}）")
    metrics = data.get("metrics")
    if not isinstance(metrics, Mapping):
        raise ReportError(f"{path}: metrics がオブジェクトではない")
    for key, value in metrics.items():
        if not isinstance(value, Mapping) or value.get("status") not in METRIC_STATUSES:
            got = value.get("status") if isinstance(value, Mapping) else type(value).__name__
            raise ReportError(f"{path}: 指標 {key} の status が不正（{got!r}）")
    sources = [s for s in data.get("sources") or [] if isinstance(s, Mapping)]
    ids = [str(s.get("id")) for s in sources if s.get("id")]
    if not ids:
        label = Path(path).name
    elif len(ids) == 1:
        label = ids[0]
    else:
        label = f"{ids[0]} ほか{len(ids) - 1}"
    return Snapshot(path, day, status, sources, dict(metrics), label)


def merge_target(snapshots: list[Snapshot]) -> tuple[DayView, dict[str, str]]:
    if not snapshots:
        raise ReportError("--input が1つもない")
    days = {s.day for s in snapshots}
    if len(days) != 1:
        detail = ", ".join(f"{s.path}={s.day.isoformat()}" for s in snapshots)
        raise ReportError(f"対象日の入力で date が一致しない（{detail}）")
    view = DayView(snapshots[0].day)
    origin: dict[str, str] = {}
    owner: dict[str, str] = {}
    for snap in snapshots:
        for key, value in snap.metrics.items():
            if key in view.metrics:
                raise ReportError(f"指標 {key} が対象日の入力に2回ある（{owner[key]} と {snap.path}）")
            view.metrics[key] = value
            owner[key] = snap.path
            origin[key] = snap.source_label
    return view, origin


def expand_history(paths: Iterable[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(sorted(p for p in path.glob("*.json") if p.is_file()))
        else:
            files.append(path)
    return list(dict.fromkeys(files))


def merge_history(snapshots: list[Snapshot], target: date) -> tuple[dict[date, DayView], list[str]]:
    """Group history by day.  Per (day, metric) final beats provisional.

    Days outside [target-6, target-1] are ignored (noted).  Two snapshots of the
    same day and same status that both carry a metric are ambiguous -> error.
    """

    notes: list[str] = []
    first = target - timedelta(days=WINDOW_DAYS - 1)
    chosen: dict[date, dict[str, tuple[str, str, Mapping[str, Any]]]] = {}
    skipped = 0
    for snap in snapshots:
        if not (first <= snap.day < target):
            skipped += 1
            continue
        day_rows = chosen.setdefault(snap.day, {})
        for key, value in snap.metrics.items():
            current = day_rows.get(key)
            if current is None:
                day_rows[key] = (snap.status, snap.path, value)
            elif current[0] == snap.status:
                raise ReportError(
                    f"履歴の {snap.day.isoformat()} 指標 {key} が同じ status（{snap.status}）で2回ある"
                    f"（{current[1]} と {snap.path}）"
                )
            elif snap.status == "final":
                day_rows[key] = (snap.status, snap.path, value)
    if skipped:
        notes.append(f"7日の範囲外（対象日以降を含む）の履歴 {skipped} 件は使わない")
    views = {
        day: DayView(day, {key: row[2] for key, row in rows.items()}) for day, rows in chosen.items()
    }
    return views, notes


# --------------------------------------------------------------------------
# Value helpers
# --------------------------------------------------------------------------


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return float(value)


def _count(value: Any) -> int | None:
    number = _number(value)
    if number is None or number < 0 or number != int(number):
        return None
    return int(number)


def is_rate(metric: Mapping[str, Any]) -> bool:
    return _count(metric.get("numerator")) is not None and _count(metric.get("denominator")) is not None


def usable(metric: Mapping[str, Any] | None) -> bool:
    """MEASURED with a value we can show and aggregate."""

    if not metric or metric.get("status") != MEASURED:
        return False
    if is_rate(metric):
        return True
    return _number(metric.get("value")) is not None


def _breakdown(metric: Mapping[str, Any]) -> Mapping[str, Any]:
    value = metric.get("breakdown")
    return value if isinstance(value, Mapping) else {}


def unit_of(metric: Mapping[str, Any]) -> str:
    unit = _breakdown(metric).get("unit")
    if not isinstance(unit, str) or not unit:
        return ""
    return UNIT_LABEL.get(unit, unit)


def is_median(metric: Mapping[str, Any]) -> bool:
    return _number(_breakdown(metric).get("median")) is not None


def fmt_num(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def fmt_pct(num: int, den: int) -> str:
    return "—" if den == 0 else f"{num / den * 100:.1f}%"


def fmt_signed(value: float, suffix: str = "") -> str:
    if value == 0:
        return f"±0{suffix}"
    sign = "+" if value > 0 else "−"
    return f"{sign}{fmt_num(abs(value))}{suffix}"


def _with_unit(text: str, unit: str) -> str:
    return f"{text} {unit}" if unit else text


def cell(text: Any) -> str:
    """Make arbitrary text safe for one Markdown table cell."""

    return " ".join(str(text).split()).replace("|", "\\|")


def not_measured_label(metric: Mapping[str, Any] | None) -> str | None:
    if metric is None:
        return "未計測（入力なし）"
    status = metric.get("status")
    reason = metric.get("reason")
    if status == UNKNOWN:
        return f"未計測（{reason}）" if reason else "未計測（理由の記載なし）"
    if status == PENDING:
        return f"観測中（{reason}）" if reason else "観測中"
    if status == NOT_APPLICABLE:
        return f"対象外（{reason}）" if reason else "対象外"
    if not usable(metric):
        return "未計測（MEASURED だが値が数値でない）"
    return None


def value_text(metric: Mapping[str, Any]) -> str:
    unit = unit_of(metric)
    if is_rate(metric):
        num, den = _count(metric["numerator"]), _count(metric["denominator"])
        text = f"{num} / {den}（{fmt_pct(num, den)}）"
        value = _number(metric.get("value"))
        rate = num / den if den else None
        if (
            value is not None
            and value not in (num, den)
            and not (rate is not None and math.isclose(value, rate, abs_tol=5e-4))
        ):
            text += f"・値 {_with_unit(fmt_num(value), unit)}"
        return text
    number = _number(metric.get("value"))
    if number is None:
        return "未計測（MEASURED だが値が数値でない）"
    text = _with_unit(fmt_num(number), unit)
    if is_median(metric):
        text = f"中央値 {text}"
    return text


def diff_text(today: Mapping[str, Any] | None, yesterday: Mapping[str, Any] | None) -> str:
    if not (usable(today) and usable(yesterday)):
        return "—"
    if is_rate(today) and is_rate(yesterday):
        t_den, y_den = _count(today["denominator"]), _count(yesterday["denominator"])
        if not t_den or not y_den:
            return "—"
        t_rate = _count(today["numerator"]) / t_den * 100
        y_rate = _count(yesterday["numerator"]) / y_den * 100
        return fmt_signed(round(t_rate - y_rate, 1), "pt")
    if is_rate(today) != is_rate(yesterday):
        return "—"
    t_val, y_val = _number(today.get("value")), _number(yesterday.get("value"))
    if t_val is None or y_val is None:
        return "—"
    return _with_unit(fmt_signed(round(t_val - y_val, 2)), unit_of(today))


def window_text(series: list[Mapping[str, Any] | None]) -> str:
    """7-day aggregate over ``series`` (one entry per day, None = no input)."""

    measured = [m for m in series if usable(m)]
    n = len(measured)
    tag = f"{n}/{WINDOW_DAYS}"
    if n == 0:
        return f"—（{tag}）"
    if all(is_rate(m) for m in measured):
        num = sum(_count(m["numerator"]) for m in measured)
        den = sum(_count(m["denominator"]) for m in measured)
        return f"Σ {num} / {den}（{fmt_pct(num, den)}、{tag}）"
    if any(is_rate(m) for m in measured):
        return f"—（率と非率が混在、{tag}）"
    values = [v for v in (_number(m.get("value")) for m in measured) if v is not None]
    if len(values) != n:
        return f"—（値が数値でない日がある、{tag}）"
    unit = unit_of(measured[-1])
    if all(is_median(m) for m in measured):
        low, high = min(values), max(values)
        span = fmt_num(low) if low == high else f"{fmt_num(low)}〜{fmt_num(high)}"
        return f"日別中央値 {_with_unit(span, unit)}（{tag}）"
    return f"平均 {_with_unit(fmt_num(round(sum(values) / n, 2)), unit)}（{tag}）"


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def _source_line(snapshots: list[Snapshot]) -> str:
    parts = []
    for snap in snapshots:
        for source in snap.sources:
            sid = source.get("id") or "?"
            coverage = source.get("coverage") or "unknown"
            as_of = source.get("as_of") or "不明"
            parts.append(f"{sid}（coverage {coverage}、as_of {as_of}）")
    return "出所: " + (" / ".join(parts) if parts else "sources の記載なし")


def render(
    inputs: list[Snapshot],
    history: list[Snapshot] | None = None,
) -> str:
    target, origin = merge_target(inputs)
    days, notes = merge_history(history or [], target.day)
    statuses = {s.status for s in inputs}
    status = "provisional" if "provisional" in statuses else "final"
    status_note = "（入力間で status が食い違うため暫定側に倒した）" if len(statuses) > 1 else ""

    first = target.day - timedelta(days=WINDOW_DAYS - 1)
    window_days = [first + timedelta(days=i) for i in range(WINDOW_DAYS)]
    history_days = sum(1 for d in window_days[:-1] if d in days)
    yesterday = days.get(target.day - timedelta(days=1))

    header = [
        f"**対象日 {target.day.isoformat()}（{STATUS_LABEL[status]}）**{status_note}",
        cell(_source_line(inputs)),
        f"7日集計: {first.isoformat()}〜{target.day.isoformat()}（履歴 {history_days}/{WINDOW_DAYS - 1} 日分）。"
        "未計測・観測中・対象外は 0 にせず集計から除く。合算スコアは出さない。",
    ]
    extra = sorted(k for k in target.metrics if k not in METRIC_IDS)
    if extra:
        notes.append(f"表に定義のない指標 ID は表示しない: {', '.join(extra)}")
    if notes:
        header[-1] += " " + " ".join(notes)

    lines = header + [
        "",
        "| 層 | 指標 | 値 | 前日比 | 7日（n/7） | 出所 |",
        "|---|---|---|---|---|---|",
    ]
    for key, layer, name in METRICS:
        today = target.metrics.get(key)
        label = not_measured_label(today)
        value = label if label is not None else value_text(today)
        prev = yesterday.metrics.get(key) if yesterday else None
        series = [days[d].metrics.get(key) if d in days else None for d in window_days[:-1]] + [today]
        lines.append(
            "| "
            + " | ".join(
                cell(c)
                for c in (
                    layer,
                    f"{key} {name}",
                    value,
                    diff_text(today, prev),
                    window_text(series),
                    origin.get(key, "—"),
                )
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render dev_metrics_v1 JSON (M2/M3) as the daily-report metrics table (read-only)"
    )
    parser.add_argument(
        "--input", action="append", required=True, help="target-day dev_metrics_v1 JSON (repeatable)"
    )
    parser.add_argument(
        "--history", action="append", default=[], help="past-day JSON file or directory of *.json (repeatable)"
    )
    parser.add_argument("--output", help="write Markdown here instead of stdout")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        inputs = [load_snapshot(p) for p in args.input]
        history = [load_snapshot(p) for p in expand_history(args.history)]
        text = render(inputs, history)
    except ReportError as exc:
        print(f"dev_metrics_report: {exc}", file=sys.stderr)
        return 2
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
