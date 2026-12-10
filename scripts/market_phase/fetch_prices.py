from __future__ import annotations

import argparse
import csv
import json
import math
import os
from abc import ABC, abstractmethod
from datetime import date, timedelta
from pathlib import Path


class PriceProvider(ABC):
    @abstractmethod
    def fetch(self, code: str, start: date, end: date) -> list[dict]: ...


class YahooFinanceProvider(PriceProvider):
    def fetch(self, code: str, start: date, end: date) -> list[dict]:
        import yfinance as yf

        frame = yf.download(
            f"{code}.T", start=start.isoformat(), end=end.isoformat(),
            auto_adjust=False, progress=False, actions=False, threads=False,
        )
        if frame.empty:
            raise RuntimeError("empty response")
        rows = []
        for stamp, row in frame.iterrows():
            def raw(column):
                value = row[column]
                return value.iloc[0] if hasattr(value, "iloc") else value

            def number(column):
                return float(raw(column))
            rows.append({
                "Date": stamp.date().isoformat(), "Open": number("Open"),
                "High": number("High"), "Low": number("Low"), "Close": number("Close"),
                "AdjustedClose": number("Adj Close"), "Volume": volume_or_none(raw("Volume")),
            })
        return rows


FIELDS = ["Date", "Open", "High", "Low", "Close", "AdjustedClose", "Volume"]

# #1423: the provider restates the whole history after a split, so appending
# rows to an old file mixes two price bases. Fetch the last rows again to see it.
OVERLAP_ROWS = 5
BASIS_TOLERANCE = 0.02
STEP_LOW = 0.6
STEP_HIGH = 1 / 0.6


def price_of(row: dict, column: str) -> float | None:
    """The price in the column, or None unless it is a finite positive number."""
    try:
        value = float(row[column])
    except (KeyError, TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def volume_or_none(value) -> int | None:
    """Whole-share volume, or None unless it is a finite number of 0 or more."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if math.isfinite(number) and number >= 0 else None


def close_of(row: dict) -> float | None:
    return price_of(row, "Close")


def invalid_field(row: dict) -> str | None:
    """Name of the first unusable column. The report reads AdjustedClose."""
    for column, label in (("Close", "終値"), ("AdjustedClose", "調整後終値")):
        if price_of(row, column) is None:
            return label
    return "出来高" if volume_or_none(row.get("Volume")) is None else None


def is_step(ratio: float) -> bool:
    return not STEP_LOW <= ratio <= STEP_HIGH


def find_step(rows: list[dict]) -> str | None:
    """Date of the first split-sized step between consecutive closes."""
    previous = None
    for row in rows:
        close = close_of(row)
        if close is None:
            continue
        if previous is not None and is_step(close / previous):
            return row["Date"]
        previous = close
    return None


def basis_problem(overlap: list[dict], fetched: list[dict]) -> str | None:
    """Why the stored rows and the fetched rows are not on the same basis."""
    fetched_by_date = {row["Date"]: row for row in fetched}
    compared = 0
    for row in overlap:
        new = close_of(fetched_by_date.get(row["Date"], {}))
        if new is None:
            continue
        compared += 1
        old = close_of(row)
        if old is None or abs(new / old - 1) > BASIS_TOLERANCE:
            return f"{row['Date']} の終値が既存 {row['Close']} / 取得 {new} で食い違う"
    return None if compared else "重なる日の終値を照合できない"


def warn(code: str, message: str) -> None:
    text = f"{code}: {message}".replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::warning::{text}")


def refetch(
    provider: PriceProvider, code: str, existing: list[dict], end: date, reason: str,
) -> list[dict] | None:
    """Full history on one basis, or None (with a warning) to keep the file as is."""
    try:
        fetched = provider.fetch(code, date.fromisoformat(existing[0]["Date"]), end)
    except Exception as error:
        warn(code, f"全期間の取り直しに失敗（{reason}）: {error}。ファイルは変更しない")
        return None
    by_date = {row["Date"]: row for row in fetched}
    rows = [by_date[key] for key in sorted(by_date)]
    missing = [row["Date"] for row in existing if row["Date"] not in by_date]
    invalid = [(row["Date"], label) for row in rows if (label := invalid_field(row))]
    if missing or invalid:
        problem = (
            f"既存の日付が {len(missing)} 日欠ける（最初は {missing[0]}）" if missing
            else f"値が不正な行が {len(invalid)} 行ある（最初は {invalid[0][0]} の{invalid[0][1]}）"
        )
        warn(code, f"全期間の取り直しを採用しない（{reason}）: {problem}。ファイルは変更しない")
        return None
    step = find_step(rows)
    if step:
        warn(code, f"全期間を取り直しても {step} に分割並みの段差が残る（本物の値動きの可能性）")
    return rows


def update_symbol(
    provider: PriceProvider, code: str, path: Path, default_start: date, end: date,
) -> None:
    existing = []
    if path.exists():
        with path.open(encoding="utf-8", newline="") as handle:
            existing = sorted(csv.DictReader(handle), key=lambda row: row["Date"])
    if not existing:
        rows = provider.fetch(code, default_start, end)
        bad = [row["Date"] for row in rows if volume_or_none(row.get("Volume")) is None]
        if bad:
            raise ValueError(f"出来高が不正な行が {len(bad)} 行ある（最初は {bad[0]}）")
        merged = {row["Date"]: row for row in rows}
        if merged:
            write_atomic(path, [merged[key] for key in sorted(merged)])
        print(f"{code}: {len(rows)} new, {len(merged)} total")
        return

    step = find_step(existing)
    if step:
        reason = f"既存 CSV の {step} に段差"
    else:
        overlap = existing[-OVERLAP_ROWS:]
        fetched = provider.fetch(code, date.fromisoformat(overlap[0]["Date"]), end)
        reason = basis_problem(overlap, fetched)
    if reason:
        rows = refetch(provider, code, existing, end, reason)
        if rows is not None:
            write_atomic(path, rows)
            print(f"{code}: refetched, {len(rows)} total（{reason}）")
        return

    new = {row["Date"]: row for row in fetched if row["Date"] > existing[-1]["Date"]}
    for key in sorted(new):
        label = invalid_field(new[key])
        if label:
            warn(code, f"新しい行 {key} の{label}が不正。ファイルは変更しない")
            return
    rows = [*existing, *(new[key] for key in sorted(new))]
    write_atomic(path, rows)
    print(f"{code}: {len(new)} new, {len(rows)} total")


def write_atomic(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temporary, path)


def main(
    argv: list[str] | None = None,
    provider: PriceProvider | None = None,
    root: Path | None = None,
) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", type=int, default=2)
    parser.add_argument("--continue-on-error", action="store_true")
    args = parser.parse_args(argv)
    root = root or Path(__file__).resolve().parents[2]
    universe = json.loads(
        (root / "data/market/universes/ai-semiconductor-40.json").read_text(encoding="utf-8")
    )
    provider = provider or YahooFinanceProvider()
    end = date.today() + timedelta(days=1)
    default_start = date.today() - timedelta(days=365 * args.years + 10)
    failures = []
    for symbol in universe["symbols"]:
        code = symbol["code"]
        path = root / "data" / "market" / "prices" / f"{code}.csv"
        try:
            update_symbol(provider, code, path, default_start, end)
        except Exception as error:
            failures.append({"code": code, "error": str(error)})
            print(f"ERROR {code}: {error}")
            if not args.continue_on_error:
                raise
    if failures:
        print(json.dumps({"failures": failures}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
