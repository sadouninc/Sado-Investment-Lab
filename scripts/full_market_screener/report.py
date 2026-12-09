"""Run record, candidate split and private output for the full-market screener (#1319 M2, design 4.1 / 4.3).

担当: 🪐ソラ（SORA_SCHEDULED）

* Every run records universe / fetched / computed counts, exclusions per reason (which
  reconcile: ``sum(excluded) == universe_count - computed_count``), per-sector33 counts,
  the existing-Watch split and data freshness. A run never looks complete when it is not.
* Candidates are split into 「急落観察（反転未確認）」 and 「反発兆候あり（候補）」. They are
  ordered by code, not by drawdown; there is no composite score in M2.
* Output has **no default location**. A directory inside the public repository is refused
  unless it is under ``data/private/`` (git-ignored). Nothing here publishes anything.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from . import DISCLAIMER_JA
from .metrics import STATUS_COMPUTED, STATUS_EXCLUDED, ScreenerParams

SCHEMA = "full_market_screener_run_v1"

CATEGORY_DECLINE_WATCH = "DECLINE_WATCH_UNCONFIRMED"
CATEGORY_REBOUND_SIGNAL = "REBOUND_SIGNAL_CANDIDATE"
CATEGORY_LABELS_JA = {
    CATEGORY_DECLINE_WATCH: "急落観察（反転未確認）",
    CATEGORY_REBOUND_SIGNAL: "反発兆候あり（候補）",
}

FRESHNESS_FRESH = "FRESH"
FRESHNESS_STALE = "STALE"
FRESHNESS_UNKNOWN = "UNKNOWN"

RUN_OK = "OK"
RUN_STALE = "STALE"
RUN_UNKNOWN = "UNKNOWN"
RUN_EMPTY = "EMPTY"

FORBIDDEN_TERMS = ("買い", "推奨", "BUY", "SELL", "HOLD")
PRIVATE_SUBDIR = Path("data") / "private"

ORDERING_NOTE = "銘柄コード順。下落率の大きさでは並べない（合成スコアなし）。"
COMPOSITE_NOTE = "M2 では合成スコアを作らない。重みは未設定（検証前）。"


class OutputPathRefused(ValueError):
    """Raised when the output directory is missing or would land on the public side."""


def _candidate_reasons(groups: Mapping[str, Any], params: ScreenerParams) -> list[str]:
    reasons = [f"52週高値（終値ベース）から -{groups['drawdown']['below_52w_high_pct']:.1f}%"]
    rebound = groups["rebound"]["rebound_from_20d_low_pct"]
    if rebound is not None and rebound >= params.rebound_threshold_pct:
        reasons.append(f"20日安値から +{rebound:.1f}% 戻り")
    if groups["rebound"]["volume_reversal"]:
        reasons.append(f"出来高を伴う陽線（20日平均の {params.volume_reversal_ratio:g} 倍以上）")
    speed = groups["rebound"]["decline_speed_pct_pt"]
    if speed is not None and speed < 0:
        reasons.append("5日騰落率が5日前より悪化（下落の勢いは継続）")
    return reasons


def build_candidates(
    records: Sequence[Mapping[str, Any]],
    members: Sequence[Mapping[str, Any]],
    *,
    params: ScreenerParams = ScreenerParams(),
    watch_codes: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    member_of = {m["code"]: m for m in members}
    watch = set(watch_codes) if watch_codes is not None else None
    out = []
    for rec in records:
        if rec["status"] != STATUS_COMPUTED:
            continue
        g = rec["groups"]
        if g["drawdown"]["below_52w_high_pct"] < params.drawdown_threshold_pct:
            continue
        rebound = g["rebound"]["rebound_from_20d_low_pct"] >= params.rebound_threshold_pct or g["rebound"]["volume_reversal"]
        category = CATEGORY_REBOUND_SIGNAL if rebound else CATEGORY_DECLINE_WATCH
        member = member_of.get(rec["code"], {})
        out.append({
            "code": rec["code"],
            "name": member.get("name"),
            "market": member.get("market"),
            "sector33": member.get("sector33"),
            "category": category,
            "label_ja": CATEGORY_LABELS_JA[category],
            "in_watch": None if watch is None else rec["code"] in watch,
            "reasons_ja": _candidate_reasons(g, params),
            "groups": g,
            "data_as_of": rec["data_as_of"],
        })
    return sorted(out, key=lambda c: c["code"])


def _freshness(data_as_of: str | None, expected: str | None) -> dict[str, Any]:
    if expected is None:
        return {"status": FRESHNESS_UNKNOWN, "reason": "expected data date not supplied"}
    if data_as_of is None:
        return {"status": FRESHNESS_UNKNOWN, "reason": "no computed security"}
    if data_as_of == expected:
        return {"status": FRESHNESS_FRESH, "reason": None}
    return {"status": FRESHNESS_STALE, "reason": f"data_as_of {data_as_of} != expected {expected}"}


def build_run_record(
    *,
    as_of: date,
    universe: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
    candidates: Sequence[Mapping[str, Any]],
    params: ScreenerParams = ScreenerParams(),
    watch_codes: Iterable[str] | None = None,
    expected_data_as_of: str | None = None,
    fetched_at: str | None = None,
    requested_range: Mapping[str, Any] | None = None,
    field_mapping_status: str = "UNCONFIRMED",
    bar_rows_outside_universe: int = 0,
) -> dict[str, Any]:
    excluded: dict[str, list[str]] = {k: list(v) for k, v in universe["excluded"].items()}
    for rec in records:
        if rec["status"] == STATUS_EXCLUDED:
            excluded.setdefault(rec["exclusion_reason"], []).append(rec["code"])
    computed = [r for r in records if r["status"] == STATUS_COMPUTED]
    universe_count = universe["universe_count"]
    excluded_total = sum(len(v) for v in excluded.values())
    if excluded_total != universe_count - len(computed):
        raise AssertionError(f"exclusions {excluded_total} do not reconcile with "
                             f"universe {universe_count} - computed {len(computed)}")

    sector_of = {m["code"]: m.get("sector33") or "UNKNOWN" for m in universe["members"]}
    target_by, computed_by, cand_by = Counter(sector_of.values()), Counter(), Counter()
    for rec in computed:
        computed_by[sector_of[rec["code"]]] += 1
    for cand in candidates:
        cand_by[sector_of.get(cand["code"], "UNKNOWN")] += 1
    by_sector = {s: {"target": target_by[s], "computed": computed_by[s], "candidates": cand_by[s]}
                 for s in sorted(target_by)}

    if watch_codes is None:
        watch_split: dict[str, Any] = {"status": "UNKNOWN", "reason": "watch list not supplied"}
    else:
        watch = set(watch_codes)
        watch_split = {
            "status": "OK",
            "candidates_in_watch": sum(1 for c in candidates if c["code"] in watch),
            "candidates_outside_watch": sum(1 for c in candidates if c["code"] not in watch),
            "watch_codes_outside_target": len(watch - set(sector_of)),
        }

    data_dates = sorted({r["data_as_of"] for r in computed})
    data_as_of = data_dates[-1] if data_dates else None
    freshness = _freshness(data_as_of, expected_data_as_of)
    if not computed:
        run_status = RUN_EMPTY
    elif freshness["status"] == FRESHNESS_STALE:
        run_status = RUN_STALE
    elif freshness["status"] == FRESHNESS_UNKNOWN:
        run_status = RUN_UNKNOWN
    else:
        run_status = RUN_OK

    sector_bases = sorted({r["groups"]["relative"]["sector_basis"] for r in computed
                           if r["groups"]["relative"]["sector_basis"]})
    record = {
        "schema": SCHEMA,
        "status": run_status,
        "as_of": as_of.isoformat(),
        "data_as_of": data_as_of,
        "fetched_at": fetched_at,
        "requested_range": dict(requested_range) if requested_range else None,
        "freshness": freshness,
        "field_mapping_status": field_mapping_status,
        "counts": {
            "universe_count": universe_count,
            "target_count": universe["target_count"],
            "fetched_count": sum(1 for r in records if r.get("exclusion_reason") != "NO_DATA"),
            "computed_count": len(computed),
            "candidate_count": len(candidates),
            "bar_rows_outside_universe": bar_rows_outside_universe,
        },
        "excluded": {k: {"count": len(v), "codes": sorted(v)} for k, v in sorted(excluded.items())},
        "metric_unknown_fields": dict(sorted(Counter(
            field for r in records if r.get("exclusion_reason") == "METRIC_UNKNOWN"
            for field in r["unknown_fields"]).items())),
        "by_sector33": by_sector,
        "watch_split": watch_split,
        "candidate_categories": {cat: sum(1 for c in candidates if c["category"] == cat)
                                 for cat in CATEGORY_LABELS_JA},
        "sector_relative_basis": sector_bases,
        "parameters": params.describe(),
        "ordering": ORDERING_NOTE,
        "composite_score": None,
        "composite_note": COMPOSITE_NOTE,
        "disclaimer": DISCLAIMER_JA,
    }
    return record


def assert_no_forbidden_terms(run_record: Mapping[str, Any], candidates: Sequence[Mapping[str, Any]]) -> None:
    """Generated wording must stay at 候補 / 観察 (company names are not checked)."""
    texts = [run_record.get("ordering", ""), run_record.get("composite_note", ""), run_record.get("disclaimer", "")]
    texts += list(CATEGORY_LABELS_JA.values())
    for cand in candidates:
        texts += [cand["category"], cand["label_ja"], *cand["reasons_ja"]]
    for text in texts:
        for term in FORBIDDEN_TERMS:
            if term in str(text):
                raise ValueError(f"forbidden term {term!r} in generated text")


def validate_output_dir(out_dir: str | Path | None, repo_root: str | Path) -> Path:
    if out_dir is None or str(out_dir).strip() == "":
        raise OutputPathRefused("output directory is required (no default)")
    target = Path(out_dir).expanduser().resolve()
    root = Path(repo_root).resolve()
    if target == root or root in target.parents:
        private = (root / PRIVATE_SUBDIR).resolve()
        if not (target == private or private in target.parents):
            raise OutputPathRefused(f"{target} is inside the public repository; use a private location "
                                    f"(outside the repo, or under {PRIVATE_SUBDIR}/)")
    return target


def write_outputs(
    out_dir: str | Path | None,
    *,
    repo_root: str | Path,
    run_record: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
    candidates: Sequence[Mapping[str, Any]],
) -> dict[str, str]:
    base = validate_output_dir(out_dir, repo_root)
    assert_no_forbidden_terms(run_record, candidates)
    run_dir = base / "full-market-screener" / str(run_record["as_of"])
    run_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = run_dir / "metrics.jsonl"
    with metrics_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    candidates_path = run_dir / "candidates.json"
    candidates_path.write_text(
        json.dumps({"run": dict(run_record), "candidates": list(candidates)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {"metrics": str(metrics_path), "candidates": str(candidates_path)}
