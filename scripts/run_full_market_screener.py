"""Manual entry point for the full-market screener prototype (#1319 M2).

担当: 🪐ソラ（SORA_SCHEDULED）

Manual run only (no workflow / schedule). Real J-Quants runs wait for 👑Owner decisions
O-1 / O-4 / O-5 (docs/design/full-market-rebound-screener.md 6-7章); until then this is
exercised with a fake client in tests.

    python3 -m scripts.run_full_market_screener --as-of 2026-12-08 \
        --out-dir <private directory> [--expected-data-date 2026-12-08] [--watch-file watch.json]

``--out-dir`` has no default. Paths inside this public repository are refused unless they
are under ``data/private/`` (git-ignored).
"""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sys
from typing import Any, Callable, Sequence

from scripts.boj_market_data import PROVIDER_CREDENTIAL_MISSING, PROVIDER_OK
from scripts.full_market_screener.fetch_jquants import JQuantsFullMarketFetcher
from scripts.full_market_screener.metrics import ScreenerParams, compute_all
from scripts.full_market_screener.report import (
    OutputPathRefused,
    build_candidates,
    build_run_record,
    validate_output_dir,
    write_outputs,
)
from scripts.full_market_screener.universe import build_universe

EXIT_OK = 0
EXIT_INPUT_INVALID = 1
EXIT_CREDENTIAL_MISSING = 2
EXIT_PROVIDER_UNAVAILABLE = 3
EXIT_OUTPUT_REFUSED = 4

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_watch_codes(path: str | None) -> list[str] | None:
    """JSON list of codes, or of objects with ``code``. 4-digit codes become 5-digit (+"0")."""
    if path is None:
        return None
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw.get("items", raw.get("watchlist")) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError("watch file must be a list (or an object with items / watchlist)")
    codes = []
    for item in items:
        code = str(item.get("code") if isinstance(item, dict) else item).strip()
        codes.append(code + "0" if len(code) == 4 else code)
    return codes


def run(
    argv: Sequence[str] | None = None,
    *,
    fetcher_factory: Callable[[], Any] = JQuantsFullMarketFetcher,
    repo_root: Path = REPO_ROOT,
    out: Callable[[str], None] = print,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--expected-data-date", default=None)
    parser.add_argument("--watch-file", default=None)
    args = parser.parse_args(argv)
    try:
        as_of = date.fromisoformat(args.as_of)
        if args.expected_data_date is not None:
            date.fromisoformat(args.expected_data_date)
        watch = load_watch_codes(args.watch_file)
    except (ValueError, OSError) as exc:
        out(json.dumps({"status": "INPUT_INVALID", "reason": str(exc)}, ensure_ascii=False))
        return EXIT_INPUT_INVALID
    try:  # refuse a public output path before touching the provider
        validate_output_dir(args.out_dir, repo_root)
    except OutputPathRefused as exc:
        out(json.dumps({"status": "OUTPUT_REFUSED", "reason": str(exc)}, ensure_ascii=False))
        return EXIT_OUTPUT_REFUSED

    fetched = fetcher_factory().fetch(as_of)
    if fetched.status == PROVIDER_CREDENTIAL_MISSING:
        out(json.dumps({"status": fetched.status, "reasons": list(fetched.reasons)}, ensure_ascii=False))
        return EXIT_CREDENTIAL_MISSING
    if fetched.status != PROVIDER_OK:
        out(json.dumps({"status": fetched.status, "reasons": list(fetched.reasons)}, ensure_ascii=False))
        return EXIT_PROVIDER_UNAVAILABLE

    params = ScreenerParams()
    universe = build_universe(fetched.master_rows)
    records, outside = compute_all(universe["members"], fetched.bar_rows, as_of=as_of,
                                   topix_closes=[r for r in fetched.topix_rows if r["close"] is not None],
                                   params=params)
    candidates = build_candidates(records, universe["members"], params=params, watch_codes=watch)
    record = build_run_record(
        as_of=as_of, universe=universe, records=records, candidates=candidates, params=params,
        watch_codes=watch, expected_data_as_of=args.expected_data_date, fetched_at=fetched.fetched_at,
        requested_range={"from": fetched.requested_from, "to": fetched.requested_to},
        field_mapping_status=fetched.field_mapping_status, bar_rows_outside_universe=outside,
    )
    paths = write_outputs(args.out_dir, repo_root=repo_root, run_record=record, records=records,
                          candidates=candidates)
    out(json.dumps({"status": record["status"], "counts": record["counts"], "paths": paths}, ensure_ascii=False))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(run())
