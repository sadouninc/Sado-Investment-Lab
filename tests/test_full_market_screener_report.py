"""#1319 M2: run record, candidates, private output and manual runner (synthetic only, no network).

担当: 🪐ソラ（SORA_SCHEDULED）
"""
from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path

import pytest

from scripts.full_market_screener.fetch_jquants import FetchResult
from scripts.full_market_screener.metrics import ScreenerParams, compute_all
from scripts.full_market_screener.report import (
    CATEGORY_DECLINE_WATCH,
    CATEGORY_REBOUND_SIGNAL,
    FORBIDDEN_TERMS,
    OutputPathRefused,
    assert_no_forbidden_terms,
    build_candidates,
    build_run_record,
    validate_output_dir,
    write_outputs,
)
from scripts.full_market_screener.universe import build_universe
from scripts.run_full_market_screener import (
    EXIT_CREDENTIAL_MISSING,
    EXIT_OK,
    EXIT_OUTPUT_REFUSED,
    run,
)
from scripts.boj_market_data import PROVIDER_CREDENTIAL_MISSING, PROVIDER_OK

AS_OF = date(2026, 12, 8)
N = 260
FIXTURE = Path(__file__).parent / "fixtures" / "full_market_screener" / "master_synthetic.json"
REPO_ROOT = Path(__file__).resolve().parents[1]


def weekdays(n: int, end: date = AS_OF) -> list[str]:
    days, day = [], end
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day -= timedelta(days=1)
    return days[::-1]


def bars(code: str, closes: list[float], *, last_open: float | None = None, last_volume: float = 1000.0,
         turnover: float = 1e9) -> list[dict]:
    out = []
    for i, (d, c) in enumerate(zip(weekdays(len(closes)), closes)):
        last = i == len(closes) - 1
        o = last_open if last and last_open is not None else c
        out.append({"code": code, "date": d, "open": o, "high": max(o, c), "low": min(o, c), "close": c,
                    "volume": last_volume if last else 1000.0, "turnover": turnover,
                    "adjustment_basis": "split_adjusted"})
    return out


def topix() -> list[dict]:
    return [{"date": d, "close": 2000.0 + i} for i, d in enumerate(weekdays(N))]


def rising(step: float = 0.1) -> list[float]:
    return [100.0 + step * i for i in range(N)]


def falling_still() -> list[float]:  # 52w high 200 -> -40%, still accelerating down
    return [100.0 + 0.5 * i for i in range(201)] + [200.0 - 0.02 * i * i for i in range(1, 60)]


def falling_then_rebound() -> list[float]:  # -30% from high, then +8% from the 20-day low
    head = [100.0 + 0.5 * i for i in range(201)]
    fall = [200.0 - 2.0 * i for i in range(1, 36)]   # down to 130
    up = [130.0 + 0.5 * i for i in range(1, 25)]       # back to 142
    return head + fall + up


def _master() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["rows"]


def _bar_rows() -> list[dict]:
    return (bars("Z0010", falling_then_rebound(), last_open=141.0, last_volume=3000.0)
            + bars("Z0020", falling_still())
            + bars("Z0030", rising())
            + bars("Z0110", rising(0.2))
            + bars("Z0040", rising())          # sector Y has only 2 peers -> METRIC_UNKNOWN
            + bars("Z0050", rising()[:120]))   # short history


def _pipeline(watch=None, expected="2026-12-08"):
    params = ScreenerParams()
    universe = build_universe(_master())
    records, outside = compute_all(universe["members"], _bar_rows(), as_of=AS_OF, topix_closes=topix(),
                                   params=params)
    candidates = build_candidates(records, universe["members"], params=params, watch_codes=watch)
    record = build_run_record(as_of=AS_OF, universe=universe, records=records, candidates=candidates,
                              params=params, watch_codes=watch, expected_data_as_of=expected,
                              fetched_at="2026-12-08T09:00:00+00:00", bar_rows_outside_universe=outside)
    return universe, records, candidates, record


def test_counts_reconcile_and_every_exclusion_has_a_reason():
    _, _, _, rec = _pipeline()
    c = rec["counts"]
    assert (c["universe_count"], c["target_count"], c["fetched_count"], c["computed_count"]) == (11, 6, 6, 4)
    assert sum(v["count"] for v in rec["excluded"].values()) == c["universe_count"] - c["computed_count"]
    assert rec["excluded"]["NOT_COMMON_STOCK"]["codes"] == ["Z0060", "Z0070", "Z0085"]
    assert rec["excluded"]["METRIC_UNKNOWN"]["codes"] == ["Z0040"]
    assert rec["excluded"]["INSUFFICIENT_HISTORY"]["codes"] == ["Z0050"]
    assert rec["by_sector33"]["3200"] == {"target": 4, "computed": 4, "candidates": 2}
    assert rec["metric_unknown_fields"] == {"vs_sector_20d_pct": 1, "vs_sector_60d_pct": 1}
    assert rec["by_sector33"]["3600"] == {"target": 2, "computed": 0, "candidates": 0}
    assert rec["sector_relative_basis"] == ["UNIVERSE_SECTOR33_MEDIAN"]


def test_candidates_split_decline_watch_and_rebound_signal_ordered_by_code():
    _, _, cands, rec = _pipeline()
    assert [(c["code"], c["category"]) for c in cands] == [
        ("Z0010", CATEGORY_REBOUND_SIGNAL), ("Z0020", CATEGORY_DECLINE_WATCH)]
    # Z0020 fell further but is not ranked first: ordering is by code, no composite score
    assert cands[1]["groups"]["drawdown"]["below_52w_high_pct"] > cands[0]["groups"]["drawdown"]["below_52w_high_pct"]
    assert rec["composite_score"] is None and "合成スコアなし" in rec["ordering"]
    assert rec["candidate_categories"] == {CATEGORY_DECLINE_WATCH: 1, CATEGORY_REBOUND_SIGNAL: 1}
    assert {c["label_ja"] for c in cands} == {"急落観察（反転未確認）", "反発兆候あり（候補）"}
    assert any("出来高を伴う陽線" in r for r in cands[0]["reasons_ja"])
    assert rec["parameters"]["status"] == "HYPOTHESIS_UNVALIDATED"


def test_watch_split_and_unknown_when_not_supplied():
    _, _, cands, rec = _pipeline(watch=["Z0020", "Z9990"])
    assert rec["watch_split"] == {"status": "OK", "candidates_in_watch": 1, "candidates_outside_watch": 1,
                                  "watch_codes_outside_target": 1}
    assert {c["code"]: c["in_watch"] for c in cands} == {"Z0010": False, "Z0020": True}
    _, _, cands, rec = _pipeline(watch=None)
    assert rec["watch_split"]["status"] == "UNKNOWN"
    assert all(c["in_watch"] is None for c in cands)


@pytest.mark.parametrize("expected, freshness, status", [
    ("2026-12-08", "FRESH", "OK"),
    ("2026-12-09", "STALE", "STALE"),
    (None, "UNKNOWN", "UNKNOWN"),
])
def test_freshness_is_never_assumed(expected, freshness, status):
    _, _, _, rec = _pipeline(expected=expected)
    assert rec["freshness"]["status"] == freshness and rec["status"] == status
    assert rec["data_as_of"] == "2026-12-08" and rec["fetched_at"] == "2026-12-08T09:00:00+00:00"


def test_generated_wording_has_no_buy_or_recommendation_terms():
    _, records, cands, rec = _pipeline()
    assert_no_forbidden_terms(rec, cands)
    blob = json.dumps({"run": rec, "candidates": cands, "records": records}, ensure_ascii=False)
    for term in FORBIDDEN_TERMS:
        assert term not in blob
    bad = [dict(cands[0], reasons_ja=["押し目買いの好機"])]
    with pytest.raises(ValueError):
        assert_no_forbidden_terms(rec, bad)


@pytest.mark.parametrize("path", [
    None, "", ".", "data/generated/public", "data/generated/public/full-market", "docs", "site-src",
])
def test_public_or_missing_output_dir_is_refused(path):
    target = None if path is None else (path if path == "" else str(REPO_ROOT / path))
    with pytest.raises(OutputPathRefused):
        validate_output_dir(target, REPO_ROOT)


def test_private_output_dirs_are_allowed(tmp_path):
    assert validate_output_dir(tmp_path, REPO_ROOT) == tmp_path.resolve()
    private = REPO_ROOT / "data" / "private" / "full-market-screener"
    assert validate_output_dir(private, REPO_ROOT) == private.resolve()
    # a sibling that only shares the prefix is not the private directory
    with pytest.raises(OutputPathRefused):
        validate_output_dir(REPO_ROOT / "data" / "private-public", REPO_ROOT)


def test_write_outputs_to_private_dir(tmp_path):
    _, records, cands, rec = _pipeline()
    paths = write_outputs(tmp_path, repo_root=REPO_ROOT, run_record=rec, records=records, candidates=cands)
    lines = Path(paths["metrics"]).read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(records) == 6
    doc = json.loads(Path(paths["candidates"]).read_text(encoding="utf-8"))
    assert doc["run"]["counts"]["computed_count"] == 4 and len(doc["candidates"]) == 2
    assert Path(paths["candidates"]).parent == tmp_path / "full-market-screener" / "2026-12-08"


class FakeFetcher:
    def __init__(self, result: FetchResult):
        self.result = result
        self.calls = 0

    def fetch(self, as_of):
        self.calls += 1
        return self.result


def test_runner_credential_missing_writes_nothing(tmp_path):
    fetcher = FakeFetcher(FetchResult(PROVIDER_CREDENTIAL_MISSING, reasons=("JQUANTS_API_KEY",)))
    lines: list[str] = []
    code = run(["--as-of", "2026-12-08", "--out-dir", str(tmp_path)], fetcher_factory=lambda: fetcher,
               repo_root=REPO_ROOT, out=lines.append)
    assert code == EXIT_CREDENTIAL_MISSING
    assert json.loads(lines[0])["status"] == "CREDENTIAL_MISSING"
    assert list(tmp_path.iterdir()) == []


def test_runner_refuses_public_dir_before_fetching():
    fetcher = FakeFetcher(FetchResult(PROVIDER_OK))
    code = run(["--as-of", "2026-12-08", "--out-dir", str(REPO_ROOT / "data" / "generated" / "public")],
               fetcher_factory=lambda: fetcher, repo_root=REPO_ROOT, out=lambda s: None)
    assert code == EXIT_OUTPUT_REFUSED and fetcher.calls == 0


def test_runner_end_to_end_with_fake_fetcher(tmp_path):
    watch = tmp_path / "watch.json"
    watch.write_text(json.dumps([{"code": "Z002"}]), encoding="utf-8")
    result = FetchResult(PROVIDER_OK, master_rows=_master(), bar_rows=_bar_rows(), topix_rows=topix(),
                         requested_from="2025-11-23", requested_to="2026-12-08",
                         fetched_at="2026-12-08T09:00:00+00:00")
    out_dir = tmp_path / "out"
    lines: list[str] = []
    code = run(["--as-of", "2026-12-08", "--out-dir", str(out_dir), "--expected-data-date", "2026-12-08",
                "--watch-file", str(watch)], fetcher_factory=lambda: FakeFetcher(result),
               repo_root=REPO_ROOT, out=lines.append)
    assert code == EXIT_OK
    summary = json.loads(lines[0])
    assert summary["status"] == "OK" and summary["counts"]["candidate_count"] == 2
    doc = json.loads(Path(summary["paths"]["candidates"]).read_text(encoding="utf-8"))
    assert doc["run"]["watch_split"]["candidates_in_watch"] == 1
    assert doc["run"]["requested_range"] == {"from": "2025-11-23", "to": "2026-12-08"}
