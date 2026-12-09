"""Compare three ways of ordering the morning candidates (#1125 P-S2).

The conditions are fixed before looking at the results (design 7531508702,
handoff 7559007772):

* A — current order: confirmed-signal average (``attractiveness``), the order
  ``build_selector`` produces today.
* B — every unknown (null) signal filled with 50, then the weighted average.
* C — two bands by ``coverage`` with the boundary fixed at 0.5 (coverage >= 0.5
  first), ``attractiveness`` order inside each band.

Each time point is rebuilt only from the candidate inputs as they were in git
at that commit (``Current_Status.md``, ``03_Companies/`` and the
``data/candidates`` sources), with ``as_of`` set to that commit's JST date.
Today's inputs are never replayed with a past ``as_of``. The commits that make
time points also include commits that changed only the target of a
``03_Companies`` symlink (P-S2b, P3-1): every link target that any version of a
link in the first-parent history points to inside the repository is added to
the pathspec.

The result is a measurement, not a decision: it does not say which order to
adopt, uses no future returns, and does not change ``candidate_selector``.
``research_priority`` is not used for any order; only its ties are counted.

Usage::

    python3 -m scripts.candidate_priority_comparison --output /tmp/compare.json

The JSON is written to stdout, or to ``--output``. An ``--output`` inside the
repository's ``data/`` is refused (nothing is written).
"""

from __future__ import annotations

import argparse
import json
import posixpath
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from typing import Any

from scripts.candidate_selector import (
    SIGNAL_KEYS,
    CandidateSelectorError,
    build_selector,
    load_config,
)
from scripts.candidate_selector_signal_sources import build_all_candidate_sources

COVERAGE_BAND_BOUNDARY = 0.5
NULL_FILL_VALUE = 50.0
TOP_N = 5
MIN_TIMEPOINTS_FOR_CONCLUSION = 5
ERROR_TEXT_LIMIT = 300
SYMLINK_MODE = "120000"
SYMLINK_SOURCE = "03_Companies"
MAX_LINK_TARGET_LENGTH = 1024
JST = timezone(timedelta(hours=9))

INPUT_PATHS = (
    "Current_Status.md",
    "03_Companies",
    "data/candidates/owner-picks.json",
    "data/candidates/news-theme.json",
    "data/candidates/earnings-change.json",
    "data/candidates/quant-valuation.json",
)

METHOD_NOTES = {
    "A": "現行。確認済みの信号だけの平均（attractiveness）の高い順。全て未確認は最後。",
    "B": "未確認（null）の信号を 50 で埋めて、重み付き平均の高い順。",
    "C": "coverage ≥ 0.5 の帯を先、< 0.5 の帯を後にして、帯の中は attractiveness の高い順（境界 0.5 は固定）。",
}


# --------------------------------------------------------------------------
# Orders


def candidate_key(row: dict[str, Any]) -> str:
    code = row.get("security_code")
    return f"code:{code}" if code else f"name:{row.get('company_name')}"


def _tie_break(row: dict[str, Any]) -> tuple[str, str]:
    return (row.get("security_code") or "", row.get("company_name") or "")


def filled_score(row: dict[str, Any], weights: dict[str, float]) -> float:
    """Weighted average with every unknown (null) signal replaced by 50."""
    applicable = [key for key in SIGNAL_KEYS if weights[key] > 0]
    total = sum(weights[key] for key in applicable)
    value = sum(
        (NULL_FILL_VALUE if row["signals"].get(key) is None else float(row["signals"][key])) * weights[key]
        for key in applicable
    )
    return round(value / total, 2)


def coverage_band(coverage: float) -> int:
    """0 = upper band (coverage >= 0.5, the boundary itself included), 1 = lower band."""
    return 0 if coverage >= COVERAGE_BAND_BOUNDARY else 1


def order_a(rows: Iterable[dict[str, Any]], weights: dict[str, float]) -> list[dict[str, Any]]:
    def key(row: dict[str, Any]) -> tuple[Any, ...]:
        value = row["attractiveness"]
        return (value is None, -(value or 0), *_tie_break(row))

    return sorted(rows, key=key)


def order_b(rows: Iterable[dict[str, Any]], weights: dict[str, float]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda row: (-filled_score(row, weights), *_tie_break(row)))


def order_c(rows: Iterable[dict[str, Any]], weights: dict[str, float]) -> list[dict[str, Any]]:
    def key(row: dict[str, Any]) -> tuple[Any, ...]:
        value = row["attractiveness"]
        return (coverage_band(row["coverage"]), value is None, -(value or 0), *_tie_break(row))

    return sorted(rows, key=key)


METHODS: dict[str, Callable[[Iterable[dict[str, Any]], dict[str, float]], list[dict[str, Any]]]] = {
    "A": order_a,
    "B": order_b,
    "C": order_c,
}


# --------------------------------------------------------------------------
# Measures


def spearman(previous: list[str], current: list[str]) -> float | None:
    """Spearman rank correlation over the candidates present at both points.

    Ranks are re-numbered inside the common set. Fewer than 2 common
    candidates gives None (not comparable).
    """
    common = [key for key in previous if key in set(current)]
    n = len(common)
    if n < 2:
        return None
    prev_rank = {key: index for index, key in enumerate(common)}
    curr_order = [key for key in current if key in prev_rank]
    curr_rank = {key: index for index, key in enumerate(curr_order)}
    d2 = sum((prev_rank[key] - curr_rank[key]) ** 2 for key in common)
    return round(1 - (6 * d2) / (n * (n * n - 1)), 4)


def mean_rank_shift(previous: list[str], current: list[str]) -> float | None:
    common = [key for key in previous if key in set(current)]
    if not common:
        return None
    prev_rank = {key: index for index, key in enumerate(common)}
    curr_rank = {key: index for index, key in enumerate(key for key in current if key in prev_rank)}
    return round(sum(abs(prev_rank[key] - curr_rank[key]) for key in common) / len(common), 4)


def top_turnover(previous: list[str], current: list[str], *, top_n: int = TOP_N) -> int:
    """Number of candidates in the current top N that were not in the previous top N."""
    return len(set(current[:top_n]) - set(previous[:top_n]))


def low_coverage_in_top(ordered: list[dict[str, Any]], *, top_n: int = TOP_N) -> dict[str, Any]:
    top = ordered[:top_n]
    count = sum(1 for row in top if row["coverage"] < COVERAGE_BAND_BOUNDARY)
    return {
        "top_size": len(top),
        "count": count,
        "ratio": round(count / len(top), 4) if top else None,
    }


def signal_state_counts(rows: Iterable[dict[str, Any]], weights: dict[str, float]) -> dict[str, Any]:
    """Count unknown and not-applicable signals separately.

    The supply side has no way to say "not applicable" yet (P-S1b), so every
    null is unknown and not-applicable is a real 0, not a filled-in 0.
    """
    rows = list(rows)
    confirmed = unknown = 0
    for row in rows:
        for key in SIGNAL_KEYS:
            if weights[key] <= 0:
                continue
            if row["signals"].get(key) is None:
                unknown += 1
            else:
                confirmed += 1
    return {
        "confirmed": confirmed,
        "unknown": unknown,
        "not_applicable": 0,
        "not_applicable_note": "供給側に「適用外」の表し方がまだない（P-S1b）。null はすべて未確認として数え、適用外は 0 件。0 で埋めた値ではない。",
        "candidates_all_unknown": sum(1 for row in rows if row["attractiveness"] is None),
    }


def research_priority_ties(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    values = Counter(row.get("research_priority") for row in rows if row.get("research_priority") is not None)
    if not values:
        return {"most_common_value": None, "count": 0, "candidates": 0}
    value, count = values.most_common(1)[0]
    return {"most_common_value": value, "count": count, "candidates": sum(values.values())}


def describe_timepoint(selector: dict[str, Any], weights: dict[str, float]) -> dict[str, Any]:
    rows = selector["candidates"]
    orders: dict[str, Any] = {}
    for name, method in METHODS.items():
        ordered = method(rows, weights)
        orders[name] = {
            "order": [candidate_key(row) for row in ordered],
            "top": [
                {
                    "key": candidate_key(row),
                    "company_name": row["company_name"],
                    "coverage": row["coverage"],
                    "attractiveness": row["attractiveness"],
                    "filled_score": filled_score(row, weights),
                }
                for row in ordered[:TOP_N]
            ],
            "low_coverage_in_top": low_coverage_in_top(ordered),
        }
    return {
        "candidates": len(rows),
        "coverage_bands": {
            "upper": sum(1 for row in rows if coverage_band(row["coverage"]) == 0),
            "lower": sum(1 for row in rows if coverage_band(row["coverage"]) == 1),
        },
        "signal_states": signal_state_counts(rows, weights),
        "research_priority_ties": research_priority_ties(rows),
        "methods": orders,
    }


def compare_timepoints(points: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure the change between neighbouring usable time points, per method."""
    usable = [point for point in points if point.get("status") == "OK"]
    notes: list[str] = []
    if len(usable) < 2:
        notes.append("比較不能：使える時点が1つ以下のため、順位の変動は出さない。")
    if len(usable) < MIN_TIMEPOINTS_FOR_CONCLUSION:
        notes.append(
            f"時点数が少なく結論に使えない（使える時点 {len(usable)} < {MIN_TIMEPOINTS_FOR_CONCLUSION}）。足りない時点は作っていない。"
        )
    differs = {
        name: sum(
            1
            for point in usable
            if point["result"]["methods"][name]["order"] != point["result"]["methods"]["A"]["order"]
        )
        for name in METHODS
        if name != "A"
    }
    for name, count in differs.items():
        if usable and count < MIN_TIMEPOINTS_FOR_CONCLUSION:
            notes.append(
                f"方式 {name} の並びが A と違った時点は {count} 件だけ（< {MIN_TIMEPOINTS_FOR_CONCLUSION}）。その他の時点では同じ並びのため、差の比較には使えない。"
            )
    pairs: list[dict[str, Any]] = []
    for previous, current in pairwise(usable):
        row: dict[str, Any] = {"from": previous["as_of"], "to": current["as_of"], "methods": {}}
        for name in METHODS:
            before = previous["result"]["methods"][name]["order"]
            after = current["result"]["methods"][name]["order"]
            row["methods"][name] = {
                "common_candidates": len(set(before) & set(after)),
                "spearman": spearman(before, after),
                "mean_rank_shift": mean_rank_shift(before, after),
                "top_turnover": top_turnover(before, after),
            }
        pairs.append(row)

    summary: dict[str, Any] = {}
    for name in METHODS:
        rhos = [pair["methods"][name]["spearman"] for pair in pairs if pair["methods"][name]["spearman"] is not None]
        shifts = [
            pair["methods"][name]["mean_rank_shift"]
            for pair in pairs
            if pair["methods"][name]["mean_rank_shift"] is not None
        ]
        turnover = [pair["methods"][name]["top_turnover"] for pair in pairs]
        low = [point["result"]["methods"][name]["low_coverage_in_top"] for point in usable]
        low_count = sum(item["count"] for item in low)
        low_slots = sum(item["top_size"] for item in low)
        summary[name] = {
            "pairs": len(pairs),
            "spearman_mean": round(sum(rhos) / len(rhos), 4) if rhos else None,
            "mean_rank_shift_mean": round(sum(shifts) / len(shifts), 4) if shifts else None,
            "top_turnover_total": sum(turnover) if pairs else None,
            "top_turnover_mean": round(sum(turnover) / len(turnover), 4) if turnover else None,
            "low_coverage_in_top_total": low_count,
            "low_coverage_in_top_ratio": round(low_count / low_slots, 4) if low_slots else None,
        }
    return {
        "comparable": len(usable) >= 2,
        "usable_timepoints": len(usable),
        "timepoints_order_differs_from_a": differs,
        "notes": notes,
        "pairs": pairs,
        "summary": summary,
    }


# --------------------------------------------------------------------------
# History


def _git(repo: Path, *args: str, binary: bool = False) -> Any:
    completed = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return completed.stdout if binary else completed.stdout.decode("utf-8")


def shorten_error(text: str, *, limit: int = ERROR_TEXT_LIMIT) -> str:
    """Cut an error text to ``limit`` characters, with a visible mark when cut (P3-2)."""
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…（以下省略、全 {len(text)} 文字）"


def _link_target_path(link_path: str, target: str) -> str | None:
    """Repository-relative path a symlink at ``link_path`` points to, or None.

    Absolute targets, targets that leave the repository, and blobs that are not
    a plausible link target (multi-line text, very long) are ignored.
    """
    if not target or "\n" in target or "\0" in target or len(target) > MAX_LINK_TARGET_LENGTH:
        return None
    if target.startswith("/"):
        return None
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(link_path), target))
    if joined in {".", ".."} or joined.startswith(("../", "/")):
        return None
    return joined


def symlink_target_paths(repo: Path, source: str = SYMLINK_SOURCE) -> list[str]:
    """Every in-repository target of any version of a symlink under ``source`` (P3-1).

    Collected from the first-parent history up to HEAD (raw diffs, new mode
    120000), so a link that was later removed or retargeted still contributes
    its old targets. Targets under ``source`` itself are already covered.
    """
    log = _git(
        repo,
        "log",
        "--first-parent",
        "--no-renames",
        "--raw",
        "--no-abbrev",
        "--format=",
        "HEAD",
        "--",
        source,
    )
    blobs: dict[str, str] = {}
    for line in log.splitlines():
        if not line.startswith(":"):
            continue
        meta, _, path = line.partition("\t")
        fields = meta[1:].split()
        if len(fields) < 4 or fields[1] != SYMLINK_MODE:
            continue
        blobs[fields[3]] = path
    targets: set[str] = set()
    for blob, link_path in blobs.items():
        content = _git(repo, "cat-file", "blob", blob, binary=True).decode("utf-8", "replace")
        resolved = _link_target_path(link_path, content)
        if resolved is None or resolved == source or resolved.startswith(f"{source}/"):
            continue
        targets.add(resolved)
    return sorted(targets)


def input_commits(
    repo: Path, paths: Iterable[str] = INPUT_PATHS, link_targets: Iterable[str] | None = None
) -> list[dict[str, str]]:
    """Commits that changed a candidate input, oldest first, one per JST day (the last of the day).

    Commits that changed only the target of a ``03_Companies`` symlink count as
    input changes as well (see ``symlink_target_paths``). ``link_targets`` lets
    the caller pass the targets it already collected, so the recorded pathspec
    and the one used here are the same.
    """
    if link_targets is None:
        link_targets = symlink_target_paths(repo)
    pathspec = [*paths, *link_targets]
    log = _git(repo, "--literal-pathspecs", "log", "--first-parent", "--format=%H %cI", "HEAD", "--", *pathspec)
    by_day: dict[str, dict[str, str]] = {}
    for line in reversed([line for line in log.splitlines() if line.strip()]):
        sha, stamp = line.split()
        day = datetime.fromisoformat(stamp).astimezone(JST).date().isoformat()
        by_day[day] = {"commit": sha, "committed_at": stamp, "as_of": day}
    return [by_day[day] for day in sorted(by_day)]


def restore_inputs(repo: Path, commit: str, target: Path, paths: Iterable[str] = INPUT_PATHS) -> list[str]:
    """Write the input paths as they were at ``commit`` into ``target``. Returns the paths present."""
    present = [
        path for path in paths if _git(repo, "ls-tree", "--name-only", commit, "--", path).strip()
    ]
    if present:
        archive = _git(repo, "archive", "--format=tar", commit, "--", *present, binary=True)
        with tarfile.open(fileobj=BytesIO(archive)) as tar:
            tar.extractall(target, filter="data")
    return present


def restore_symlink_targets(repo: Path, commit: str, target: Path) -> list[str]:
    """Restore files that restored symlinks point to, as they were at ``commit``.

    ``03_Companies`` holds symlinks into ``docs/`` (for example a handoff note).
    A real checkout resolves them, so the target file is restored as well. A
    link that leaves the repository or points to nothing at that commit is left
    dangling, exactly as a checkout of that commit would be.
    """
    restored: list[str] = []
    root = target.resolve()
    for link in sorted(path for path in target.rglob("*") if path.is_symlink()):
        try:
            destination = (link.parent / link.readlink()).resolve(strict=False)
            relative = destination.relative_to(root).as_posix()
            if destination.exists():
                continue
        except (ValueError, OSError):
            continue
        try:
            blob = _git(repo, "show", f"{commit}:{relative}", binary=True)
        except subprocess.CalledProcessError:
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(blob)
        restored.append(relative)
    return restored


def build_at(root: Path, *, config: dict[str, Any], as_of: date) -> tuple[dict[str, Any], dict[str, Any]]:
    def optional(path: str) -> Path | None:
        candidate = root / path
        return candidate if candidate.is_file() else None

    rows, status = build_all_candidate_sources(
        current_status=root / "Current_Status.md",
        research_root=root / "03_Companies",
        owner_picks=optional("data/candidates/owner-picks.json"),
        news_theme=optional("data/candidates/news-theme.json"),
        earnings_change=optional("data/candidates/earnings-change.json"),
        quant_valuation=optional("data/candidates/quant-valuation.json"),
        as_of=as_of,
    )
    source_status = {
        name: {"status": item.get("status"), "reason_code": item.get("reason_code"), "count": item.get("count")}
        for name, item in status.items()
    }
    return build_selector(rows, config=config, as_of=as_of), source_status


def run(repo: Path, config_path: Path) -> dict[str, Any]:
    config = load_config(config_path)
    weights = {key: float(config["weights"][key]) for key in SIGNAL_KEYS}
    points: list[dict[str, Any]] = []
    link_targets = symlink_target_paths(repo)
    for commit in input_commits(repo, link_targets=link_targets):
        point: dict[str, Any] = dict(commit)
        with tempfile.TemporaryDirectory() as tmp:
            try:
                point["inputs_present"] = restore_inputs(repo, commit["commit"], Path(tmp))
                point["symlink_targets_restored"] = restore_symlink_targets(repo, commit["commit"], Path(tmp))
                selector, point["source_status"] = build_at(
                    Path(tmp), config=config, as_of=date.fromisoformat(commit["as_of"])
                )
                point["status"] = "OK"
                point["result"] = describe_timepoint(selector, weights)
            except subprocess.CalledProcessError as exc:
                # A git failure at one commit is recorded for that point; the other points are kept.
                point["status"] = "ERROR"
                stderr = (exc.stderr or b"").decode("utf-8", "replace").strip()
                point["error"] = shorten_error(f"CalledProcessError: {' '.join(exc.cmd[3:])}: {stderr}")
            except (CandidateSelectorError, ValueError, KeyError, TypeError, OSError, tarfile.TarError) as exc:
                # tarfile.TarError covers FilterError from extractall(filter="data") (P3-3).
                point["status"] = "ERROR"
                point["error"] = shorten_error(f"{type(exc).__name__}: {exc}")
        points.append(point)
    return {
        "schema": "candidate_priority_comparison_v1",
        "issue": "#1125 P-S2 / P-S2b",
        "head": _git(repo, "rev-parse", "HEAD").strip(),
        "config": str(config_path),
        "weights": weights,
        "conditions": {
            "methods": METHOD_NOTES,
            "coverage_band_boundary": COVERAGE_BAND_BOUNDARY,
            "null_fill_value": NULL_FILL_VALUE,
            "top_n": TOP_N,
            "timepoint_rule": "候補の入力（03_Companies のシンボリックリンクのリンク先を含む）を変えた commit を JST の日ごとにまとめ、その日の最後の commit の内容だけで作り直す。as_of はその日付。",
            "symlink_targets_in_pathspec": link_targets,
            "uses_future_returns": False,
            "research_priority_used_for_order": False,
        },
        "timepoints": points,
        "comparison": compare_timepoints(points),
        "note": "測定結果のみ。どの方式を採るかの判断は含めない。投資判断・売買推奨ではない。",
    }


def output_inside_data(repo: Path, output: Path) -> bool:
    """True when ``output`` resolves to the repository's ``data/`` or below (P3-4)."""
    data_dir = (repo / "data").resolve()
    resolved = output.resolve()
    return resolved == data_dir or data_dir in resolved.parents


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare candidate ordering methods A/B/C over git history (#1125 P-S2)")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--config", type=Path, default=Path("data/config/candidate-selector-v1.json"))
    parser.add_argument("--output", type=Path, help="write JSON here instead of stdout (refused inside the repository's data/)")
    args = parser.parse_args(argv)

    if args.output and output_inside_data(args.repo, args.output):
        parser.exit(2, f"--output must not be inside the repository's data/: {args.output}\n")
    if _git(args.repo, "rev-parse", "--is-shallow-repository").strip() == "true":
        parser.exit(2, "history is shallow; run `git fetch --unshallow` first\n")
    result = run(args.repo, args.config)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
