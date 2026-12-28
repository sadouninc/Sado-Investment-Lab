"""#1844 (#1247 D8): research coverage of the discovery registry, on one denominator.

Counts, per security in ``data/research/discovery-registry.json``, which research
information has reached the pre-purchase risk check (the security risk index
built by ``scripts/risk_check/build_security_risk_index.py``). It is a measuring
tool for the 12/30 shortfall list and the 1/8 re-measurement, so both use the
same procedure and the same denominator.

* Denominator: the unique ``code`` of registry rows that the index itself would
  load (same exclusion rule as the index; excluded rows are counted, not hidden).
* A registry code that is not in the index's ``securities`` stays as a row whose
  items are ``null`` with reason ``not_in_index``. It is never filled with 0.
* Each summary item is a numerator over a denominator. No combined score.
* Same input -> same output (no generation time, deterministic order).

Read only, no network. Not an investment judgement or a trading recommendation.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.risk_check.build_security_risk_index import (  # noqa: E402
    DISCOVERY_EMITTED_KEYS,
    DISCOVERY_REGISTRY_PATH,
    _parse_day,
    _validate_discovery,
)

SCHEMA = "discovery-coverage-audit-v1"
NOT_IN_INDEX = "not_in_index"
EVIDENCE_UNKNOWN = "hypothesis_evidence_unknown"
HYPOTHESES_SOURCE_UNKNOWN = "hypotheses_source_unknown"
REGISTRY_SCHEMA = "discovery-registry-v1"

# Per-security fields that are counts or states read from the index.
INDEX_FIELDS = (
    "hypotheses", "hypotheses_with_observations", "evidence_states", "direct",
    "direct_fresh", "latest_direct_date", "upcoming", "relations_status",
)

# Summary items, in display order: (key, label).
SUMMARY_ITEMS = (
    ("hypotheses", "仮説あり"),
    ("observations", "観測登録あり"),
    ("direct", "直接材料あり"),
    ("direct_fresh", "鮮度内の直接材料あり"),
    ("upcoming", "予定あり"),
    ("relations", "関係あり（CURATED）"),
    ("hypotheses_and_direct_fresh", "仮説あり かつ 鮮度内の直接材料あり"),
)

NOTES = (
    "研究記述の6項目充足（従来 20/45）は本スクリプトの対象外で未計測。",
    "購入前リスクチェックに届いた情報の有無であり、投資判断・売買推奨ではない。",
    "項目が無いこと、情報源が STALE / MISSING であることは「リスクなし」を意味しない。",
    "項目ごとの分子/分母だけを出し、合算スコアは作らない。",
)


# ---------------------------------------------------------------- registry

def _emitted_row(raw: dict[str, Any]) -> dict[str, Any]:
    """The row the index itself would write for a valid registry row (#1846).

    Built as the index's loader builds it: only ``DISCOVERY_EMITTED_KEYS``,
    ``name`` / ``origin_url`` stripped, an empty note as ``None``. A key the
    index does not emit (``discovered_by``) is therefore not checked here.
    """
    row = {out: raw.get(key) for key, out in DISCOVERY_EMITTED_KEYS.items()}
    for key in ("name", "origin_url"):
        row[key] = row[key].strip()
    note = row["note"].strip() if isinstance(row["note"], str) else ""
    row["note"] = note or None
    return row


def load_registry(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Registry rows usable as the denominator, per code, and the exclusion counts.

    The exclusion rule is the index's own (``_validate_discovery``), so the
    denominator is exactly the set of registry codes the index loads.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    # Same format check as the index's loader: a different format is not a
    # denominator at all (the index would show the registry as UNKNOWN).
    if not isinstance(data, dict) or data.get("schema") != REGISTRY_SCHEMA \
            or data.get("schema_version") != 1 or isinstance(data.get("schema_version"), bool) \
            or not isinstance(data.get("discoveries"), list):
        raise ValueError("発掘台帳の形式が契約と違う（schema / schema_version / discoveries）")
    rows = data["discoveries"]
    excluded: dict[str, int] = {"missing_origin_ref": 0, "invalid": 0}
    by_code: dict[str, list[dict[str, Any]]] = {}
    for raw in rows:
        reason = _validate_discovery(raw)
        if not reason:
            try:  # the index also drops a row whose emitted keys it cannot write as UTF-8
                json.dumps(_emitted_row(raw), ensure_ascii=False).encode("utf-8")
            except UnicodeEncodeError:
                reason = "invalid"
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        by_code.setdefault(raw["code"], []).append(raw)
    chosen: dict[str, dict[str, Any]] = {}
    for code, items in by_code.items():
        # Newest discovery decides name / research_state; same day -> stable order.
        items = sorted(items, key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))
        items.sort(key=lambda row: row["discovered_at"], reverse=True)
        chosen[code] = {"rows": len(items), **items[0]}
    meta = {
        "rows": len(rows),
        "usable_rows": sum(len(items) for items in by_code.values()),
        "excluded": dict(sorted(excluded.items())),
        "unique_codes": len(chosen),
    }
    return chosen, meta


# ---------------------------------------------------------------- per security

def _null_row(code: str, reg: dict[str, Any], reason: str) -> dict[str, Any]:
    row: dict[str, Any] = {
        "code": code,
        "name": reg["name"].strip(),
        "research_state": reg["research_state"],
    }
    row.update({key: None for key in INDEX_FIELDS})
    row["missing"] = None
    row["unknown"] = sorted(INDEX_FIELDS)
    row["reason"] = reason
    return row


def security_row(
    code: str, reg: dict[str, Any], sec: dict[str, Any] | None, hypotheses_known: bool = True
) -> dict[str, Any]:
    if sec is None:
        return _null_row(code, reg, NOT_IN_INDEX)
    hypotheses = sec.get("hypotheses") or []
    direct = sec.get("direct") or []
    upcoming = sec.get("upcoming") or []
    unknown: list[str] = []
    reasons: list[str] = []

    evidences = [hyp.get("evidence") for hyp in hypotheses]
    n_hypotheses: int | None = len(hypotheses)
    if not hypotheses_known:
        # The index could not read the hypotheses at all and left every list
        # empty: that is "unknown", never "no hypothesis".
        n_hypotheses = None
        with_obs = None
        states = None
        unknown += ["evidence_states", "hypotheses", "hypotheses_with_observations"]
        reasons.append(HYPOTHESES_SOURCE_UNKNOWN)
    elif any(not isinstance(ev, dict) for ev in evidences):
        # The ledger could not be read for at least one hypothesis: never 0.
        with_obs: int | None = None
        states: list[Any] | None = None
        unknown += ["evidence_states", "hypotheses_with_observations"]
        reasons.append(EVIDENCE_UNKNOWN)
    else:
        with_obs = sum(1 for ev in evidences if ev.get("observations"))
        states = [ev.get("evidence_state") for ev in evidences]

    days = [day for day in (_parse_day(item.get("occurred_at")) for item in direct) if day]
    relations = ((sec.get("research_scope") or {}).get("relations") or {}).get("status") or "UNKNOWN"
    if relations == "UNKNOWN":
        unknown.append("relations_status")

    row: dict[str, Any] = {
        "code": code,
        "name": reg["name"].strip(),
        "research_state": reg["research_state"],
        "hypotheses": n_hypotheses,
        "hypotheses_with_observations": with_obs,
        "evidence_states": states,
        "direct": len(direct),
        "direct_fresh": sum(1 for item in direct if item.get("freshness") == "FRESH"),
        "latest_direct_date": max(days).isoformat() if days else None,
        "upcoming": len(upcoming),
        "relations_status": relations,
    }
    missing: list[str] = []
    if n_hypotheses == 0:
        missing.append("hypotheses")
    elif with_obs == 0:
        # Observations can only exist on a hypothesis; without one, "hypotheses" says it.
        missing.append("observations")
    if not row["direct"]:
        missing.append("direct")
    if not row["direct_fresh"]:
        missing.append("direct_fresh")
    if not row["upcoming"]:
        missing.append("upcoming")
    if relations == "NOT_CURATED":
        missing.append("relations")
    row["missing"] = missing
    row["unknown"] = sorted(unknown)
    row["reason"] = ",".join(reasons) or None
    return row


# ---------------------------------------------------------------- summary

def _ratio(numerator: int, denominator: int, unknown: int, **extra: Any) -> dict[str, Any]:
    return {"numerator": numerator, "denominator": denominator, "unknown": unknown, **extra}


def summarize(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Numerator / denominator per item. Rows whose value is unknown are counted
    in ``unknown`` and left out of the numerator; the denominator stays the
    whole registry, so an unknown is never read as "has" or as "has not"."""
    total = len(rows)

    def count(pred, known) -> tuple[int, int]:
        hit = unknown = 0
        for row in rows:
            if not known(row):
                unknown += 1
            elif pred(row):
                hit += 1
        return hit, unknown

    in_index = lambda row: row["reason"] != NOT_IN_INDEX  # noqa: E731
    obs_known = lambda row: in_index(row) and row["hypotheses_with_observations"] is not None  # noqa: E731
    rel_known = lambda row: in_index(row) and row["relations_status"] != "UNKNOWN"  # noqa: E731

    hyp_known = lambda row: in_index(row) and row["hypotheses"] is not None  # noqa: E731

    out: dict[str, dict[str, Any]] = {}
    hit, unk = count(lambda r: r["hypotheses"] > 0, hyp_known)
    out["hypotheses"] = _ratio(hit, total, unk)
    with_hyp = sum(1 for row in rows if hyp_known(row) and row["hypotheses"] > 0)
    hit, unk = count(lambda r: r["hypotheses_with_observations"] > 0, obs_known)
    out["observations"] = _ratio(hit, total, unk, denominator_with_hypotheses=with_hyp)
    hit, unk = count(lambda r: r["direct"] > 0, in_index)
    out["direct"] = _ratio(hit, total, unk)
    hit, unk = count(lambda r: r["direct_fresh"] > 0, in_index)
    out["direct_fresh"] = _ratio(hit, total, unk)
    hit, unk = count(lambda r: r["upcoming"] > 0, in_index)
    out["upcoming"] = _ratio(hit, total, unk)
    hit, unk = count(lambda r: r["relations_status"] == "CURATED", rel_known)
    out["relations"] = _ratio(hit, total, unk)
    hit, unk = count(lambda r: r["hypotheses"] > 0 and r["direct_fresh"] > 0, hyp_known)
    out["hypotheses_and_direct_fresh"] = _ratio(hit, total, unk)
    return out


def build_audit(index: dict[str, Any], registry: dict[str, dict[str, Any]], registry_meta: dict[str, Any]) -> dict[str, Any]:
    securities = index.get("securities") if isinstance(index.get("securities"), dict) else {}
    hypotheses_status = (index.get("hypotheses_source") or {}).get("status")
    rows = [
        security_row(code, registry[code], securities.get(code), hypotheses_status == "OK")
        for code in sorted(registry)
    ]
    index_registry = index.get("discovery_registry") if isinstance(index.get("discovery_registry"), dict) else {}
    coverage = index.get("source_coverage") if isinstance(index.get("source_coverage"), dict) else {}
    return {
        "schema": SCHEMA,
        "as_of": index.get("as_of"),
        "notes": list(NOTES),
        "denominator": {
            "registry_rows": registry_meta["rows"],
            "usable_rows": registry_meta["usable_rows"],
            "excluded_rows": registry_meta["excluded"],
            "unique_codes": registry_meta["unique_codes"],
            "not_in_index": sum(1 for row in rows if row["reason"] == NOT_IN_INDEX),
        },
        "source_coverage": {
            key: {"status": value.get("status"), "last_updated": value.get("last_updated")}
            for key, value in sorted(coverage.items()) if isinstance(value, dict)
        },
        "hypotheses_source": {"status": hypotheses_status},
        # The index's own reading of the registry, to check the denominator matches.
        "index_discovery_registry": {
            "status": index_registry.get("status"),
            "loaded": index_registry.get("loaded"),
            "excluded": index_registry.get("excluded"),
        },
        "summary": summarize(rows),
        "securities": rows,
    }


# ---------------------------------------------------------------- markdown

def _cell(value: Any) -> str:
    if value is None:
        return "UNKNOWN"
    if isinstance(value, list):
        return "、".join(str(v) for v in value) or "—"
    return str(value).replace("|", "\\|")


def render_markdown(audit: dict[str, Any]) -> str:
    den = audit["denominator"]
    lines = [
        f"## 発掘台帳の研究情報の到達（as_of {audit['as_of']}）",
        "",
        *[f"- {note}" for note in audit["notes"]],
        "",
        f"分母: 発掘台帳 {den['registry_rows']} 行のうち、索引と同じ条件で読める {den['usable_rows']} 行の一意な銘柄 "
        f"**{den['unique_codes']}**（除外 {json.dumps(den['excluded_rows'], ensure_ascii=False)}、索引に無い銘柄 {den['not_in_index']}）",
        "",
        f"索引側の発掘台帳の読み込み: 状態 {_cell(audit['index_discovery_registry']['status'])}、"
        f"読めた行 {_cell(audit['index_discovery_registry']['loaded'])}、"
        f"除外 {json.dumps(audit['index_discovery_registry']['excluded'], ensure_ascii=False, sort_keys=True)}",
        "",
        "| 項目 | 分子/分母 | UNKNOWN |",
        "|---|---|---|",
    ]
    labels = dict(SUMMARY_ITEMS)
    for key, item in audit["summary"].items():
        ratio = f"{item['numerator']}/{item['denominator']}"
        if "denominator_with_hypotheses" in item:
            ratio += f"（仮説ありの銘柄では {item['numerator']}/{item['denominator_with_hypotheses']}）"
        lines.append(f"| {labels[key]} | {ratio} | {item['unknown']} |")
    lines += ["", "情報源の状態（索引の source_coverage）:", "", "| 情報源 | 状態 | 最終更新 |", "|---|---|---|"]
    for key, value in audit["source_coverage"].items():
        lines.append(f"| {key} | {_cell(value['status'])} | {_cell(value['last_updated'])} |")
    lines.append(f"| hypotheses（仮説の台帳） | {_cell(audit['hypotheses_source']['status'])} | — |")

    rows = sorted(
        audit["securities"],
        key=lambda row: (row["missing"] is not None, -len(row["missing"] or []), row["code"]),
    )
    lines += [
        "",
        "### 銘柄ごと（不足の多い順。UNKNOWN の銘柄が先頭）",
        "",
        "| code | 銘柄 | 研究状態 | 仮説 | 観測のある仮説 | 直接 | 鮮度内 | 最新の直接 | 予定 | 関係 | 不足 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        missing = _cell(row["missing"]) if row["missing"] is not None else f"UNKNOWN（{row['reason']}）"
        if row["missing"] is not None and row["unknown"]:
            missing += f"（UNKNOWN: {_cell(row['unknown'])}）"
        lines.append(
            "| " + " | ".join([
                row["code"], _cell(row["name"]), _cell(row["research_state"]), _cell(row["hypotheses"]),
                _cell(row["hypotheses_with_observations"]), _cell(row["direct"]), _cell(row["direct_fresh"]),
                "UNKNOWN" if row["reason"] == NOT_IN_INDEX else (row["latest_direct_date"] or "—"),
                _cell(row["upcoming"]), _cell(row["relations_status"]), missing,
            ]) + " |"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- cli

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#1844 discovery registry research coverage (read only)")
    parser.add_argument("--index", type=Path, required=True, help="security risk index JSON")
    parser.add_argument("--registry", type=Path, default=Path(DISCOVERY_REGISTRY_PATH))
    parser.add_argument("--output", type=Path, help="JSON output path")
    parser.add_argument("--markdown", type=Path, help="Markdown output path")
    args = parser.parse_args(argv)
    index = json.loads(args.index.read_text(encoding="utf-8"))
    registry, meta = load_registry(args.registry)
    audit = build_audit(index, registry, meta)
    text = json.dumps(audit, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(render_markdown(audit), encoding="utf-8")
    if not args.output and not args.markdown:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
