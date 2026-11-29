"""Offline combined judgment of PR review evidence (#1024, parent #977).

担当: 🪐ソラ

Composes two outputs that already exist on main, without replacing either:

* the #983 collector report (``scripts/pr_review_evidence.py`` ``build_report``),
* the #999 refresh plan (``scripts/review_evidence_refresh_plan.py`` ``plan_refresh``).

It answers one question: "is the collected evidence about the PR's latest head,
and what does it say?" The answer is one of:

* ``CONSISTENT`` - collector saw no machine-visible blocker on the exact head,
  and the planner sees nothing newer on that same head. This is **not** a PASS,
  an approval or a merge decision.
* ``BLOCKED``    - the collector reported a blocker on the latest head.
* ``PENDING``    - CI was not completed on the latest head.
* ``STALE``      - the evidence is about an older head, or newer CI/review
  observations exist on the head since the evidence was collected.
* ``CLOSED``     - the planner observed that the PR was closed or merged.
* ``UNKNOWN``    - an input is missing, malformed or self-contradictory.

Pure and offline: no API call, network, scheduling, dispatch, comment or write
other than the optional output files named on the command line.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

try:  # imported both as ``scripts.review_evidence_summary`` and as a script
    from scripts import pr_review_evidence as collector
except ImportError:  # pragma: no cover - direct ``python scripts/...`` execution
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import pr_review_evidence as collector

SCHEMA_VERSION = 1
EVIDENCE_SCHEMA_VERSION = 1
PLAN_SCHEMA_VERSION = 1
MAX_INPUT_BYTES = 5_000_000
MAX_JSON_DEPTH = 64
MAX_INT_DIGITS = 32

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_KEY_RE = re.compile(r"^[0-9a-f]{16}$")

EVIDENCE_STATUSES = set(collector.STATUS_LABELS_JA)
HEAD_STATUSES = {"CURRENT", "STALE", "UNKNOWN"}
PLAN_DECISIONS = {"REFRESH", "WAIT", "DONE", "UNKNOWN"}
# Exact reason strings emitted by plan_refresh for a terminal DONE.
PLAN_CLOSED_REASONS = {"pull request merged": "MERGED", "pull request closed": "CLOSED"}
PLAN_BOUND_PREFIX = "refresh bound reached for this head ("

STATUS_LABELS_JA = {
    "CONSISTENT": "証跡は最新HEADで整合（承認ではありません）",
    "BLOCKED": "最新HEADに阻害要因あり",
    "PENDING": "最新HEADのCIが未完了",
    "STALE": "証跡が古い（再取得が必要）",
    "CLOSED": "PRはクローズ済み",
    "UNKNOWN": "判定できません（入力の欠損・不正・矛盾）",
}

NEXT_ACTION_JA = {
    "CONSISTENT": "❤️レイ / ⭐️ミナ の独立レビュー → 🌙ルナ のGate（このサマリーは承認ではありません）",
    "BLOCKED": "実装担当が阻害要因を解消し、新しいHEADで証跡を取り直す",
    "PENDING": "CIの完了後に証跡を取り直す",
    "STALE": "最新HEADで証跡を取り直す（plannerの refresh_key で重複を抑止）",
    "CLOSED": "対応不要（PRはクローズ済み）",
    "UNKNOWN": "入力（collectorのreport・plannerのplan）を手動で確認する",
}

REASON_LABELS_JA = {
    "evidence report missing or malformed": "collectorのreportがない、または形式が不正",
    "evidence report claims approval": "collectorのreportが承認を主張している（契約違反）",
    "evidence verdict contradicts its sections": "collectorの判定が各項目の内容と矛盾している",
    "evidence head contradicts its status": "collectorのHEAD情報が判定と矛盾している",
    "refresh plan missing or malformed": "plannerのplanがない、または形式が不正",
    "refresh plan is internally inconsistent": "plannerのplanの内容が矛盾している",
    "refresh plan could not decide": "plannerが判定できていない（UNKNOWN）",
    "evidence status is UNKNOWN": "collectorの証跡が未確認（UNKNOWN）",
    "close observed on a head the evidence does not describe": "クローズが観測されたHEADが証跡のHEADと異なり、同じPRか確認できない",
    "pull request merged": "PRはマージ済み",
    "pull request closed": "PRはクローズ済み",
    "evidence head is older than the pull request head at collection": "収集時点で、イベントのHEADがPRのHEADより古い",
    "evidence head could not be verified": "collectorの証跡でHEADを確認できていない",
    "evidence head differs from the planner's latest head":"証跡のHEADがplannerの最新HEADと異なる",
    "collector reported a blocker on the latest head": "collectorが最新HEADの阻害要因を報告している",
    "newer CI or review observations since the evidence": "証跡の収集後に、新しいCI・レビューの観測がある",
    "refresh bound reached; newer observations cannot be ruled out": "再取得の上限に達しており、新しい観測がないとは言えない",
    "workflow run observed in progress after the evidence": "証跡の収集後に、実行中のworkflow runが観測されている",
    "CI not completed on the latest head": "最新HEADのCIが完了していない",
}


# --------------------------------------------------------------------------
# Input validation (pure). Anything unexpected is reported, never repaired.
# --------------------------------------------------------------------------


def _sha(value: Any) -> str | None:
    return value if isinstance(value, str) and _SHA_RE.fullmatch(value) else None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _member(value: Any, allowed: set[str] | dict[str, Any]) -> bool:
    """Set membership only for strings (unhashable JSON values never raise)."""
    return isinstance(value, str) and value in allowed


def _nullable_sha(value: Any) -> bool:
    return value is None or _sha(value) is not None


def _validate_evidence(report: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Return (normalized evidence, error reason)."""
    if not isinstance(report, dict) or report.get("schema_version") != EVIDENCE_SCHEMA_VERSION \
            or not _is_int(report.get("schema_version")):
        return None, "evidence report missing or malformed"
    if report.get("is_approval") is not False:
        return None, "evidence report claims approval"
    status = report.get("status")
    head = report.get("head")
    sections = {name: report.get(name) for name in ("ci", "reviews", "review_threads")}
    if not _member(status, EVIDENCE_STATUSES) or not isinstance(head, dict) \
            or not all(isinstance(s, dict) and isinstance(s.get("status"), str) for s in sections.values()):
        return None, "evidence report missing or malformed"
    head_status = head.get("status")
    shas = [head.get(k) for k in ("event_head_sha", "current_head_sha", "head_sha_after_collection")]
    if not _member(head_status, HEAD_STATUSES) or not all(_nullable_sha(s) for s in shas):
        return None, "evidence report missing or malformed"
    if head_status == "CURRENT" and (shas[0] is None or len(set(shas)) != 1):
        return None, "evidence head contradicts its status"
    if head_status == "STALE" and (None in shas or len(set(shas)) == 1):
        return None, "evidence head contradicts its status"
    threads = sections["review_threads"]
    unresolved = threads.get("unresolved")
    expected_count = {"UNRESOLVED": lambda n: _is_int(n) and n > 0,
                      "NONE_UNRESOLVED": lambda n: n == 0 and _is_int(n),
                      "UNKNOWN": lambda n: n is None}
    if not _member(threads["status"], expected_count) or not expected_count[threads["status"]](unresolved):
        return None, "evidence verdict contradicts its sections"
    try:
        recomputed, _ = collector.overall_status(head, sections["ci"], sections["reviews"],
                                                 sections["review_threads"])
    except (KeyError, TypeError):
        return None, "evidence report missing or malformed"
    if recomputed != status:
        return None, "evidence verdict contradicts its sections"
    provenance = report.get("provenance") if isinstance(report.get("provenance"), dict) else {}
    number = provenance.get("pull_request")
    return {
        "status": status,
        "head_status": head_status,
        "event_head_sha": shas[0],
        "current_head_sha": shas[1],
        "pull_request": number if _is_int(number) and number > 0 else None,
    }, None


def _validate_plan(plan: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(plan, dict) or plan.get("schema_version") != PLAN_SCHEMA_VERSION \
            or not _is_int(plan.get("schema_version")):
        return None, "refresh plan missing or malformed"
    decision = plan.get("decision")
    terminal = plan.get("terminal")
    head = plan.get("latest_head")
    key = plan.get("refresh_key")
    runs = plan.get("latest_runs")
    reasons = plan.get("reasons")
    side_effects = plan.get("side_effects")
    if (not _member(decision, PLAN_DECISIONS) or not isinstance(terminal, bool) or not _nullable_sha(head)
            or not (key is None or (isinstance(key, str) and _KEY_RE.fullmatch(key)))
            or not isinstance(runs, list) or not isinstance(reasons, list)
            or not all(isinstance(r, str) for r in reasons)
            or not isinstance(side_effects, str) or not side_effects.startswith("none")):
        return None, "refresh plan missing or malformed"
    run_states: list[str] = []
    for run in runs:
        if not isinstance(run, dict) or not isinstance(run.get("name"), str) \
                or not (run.get("status") is None or isinstance(run.get("status"), str)):
            return None, "refresh plan missing or malformed"
        run_states.append(run.get("status") or "")
    done_kind = None
    if decision == "DONE":
        closed = [PLAN_CLOSED_REASONS[r] for r in reasons if r in PLAN_CLOSED_REASONS]
        bound = [r for r in reasons if r.startswith(PLAN_BOUND_PREFIX)]
        if len(closed) + len(bound) != 1:
            return None, "refresh plan is internally inconsistent"
        done_kind = closed[0] if closed else "BOUND"
    # Consistency of the plan with its own decision.
    if (decision == "DONE") != terminal:
        return None, "refresh plan is internally inconsistent"
    if decision in {"REFRESH", "WAIT", "DONE"} and head is None:
        return None, "refresh plan is internally inconsistent"
    return {
        "decision": decision,
        "latest_head": head,
        "refresh_key": key,
        "done_kind": done_kind,
        "runs_in_progress": sum(1 for s in run_states if s != "completed"),
    }, None


# --------------------------------------------------------------------------
# Composition (pure).
# --------------------------------------------------------------------------


def compose(evidence_report: Any, refresh_plan: Any) -> dict[str, Any]:
    """Combine a collector report and a refresh plan into one judgment. Pure."""
    evidence, evidence_error = _validate_evidence(evidence_report)
    plan, plan_error = _validate_plan(refresh_plan)
    reasons: list[str] = []

    def result(status: str) -> dict[str, Any]:
        exact = evidence["event_head_sha"] if evidence and evidence["head_status"] == "CURRENT" else None
        return {
            "schema_version": SCHEMA_VERSION,
            "status": status,
            "status_ja": STATUS_LABELS_JA[status],
            "reasons": list(reasons),
            "is_approval": False,
            "merge_authorized": False,
            "exact_head_sha": exact if status in {"CONSISTENT", "BLOCKED", "PENDING"} else None,
            "refresh_due": bool(plan and plan["decision"] == "REFRESH"),
            "refresh_key": plan["refresh_key"] if plan else None,
            "inputs": {
                "pull_request": evidence["pull_request"] if evidence else None,
                "evidence_status": evidence["status"] if evidence else None,
                "evidence_head_status": evidence["head_status"] if evidence else None,
                "evidence_head_sha": evidence["event_head_sha"] if evidence else None,
                "plan_decision": plan["decision"] if plan else None,
                "plan_latest_head": plan["latest_head"] if plan else None,
            },
            "next_action_ja": NEXT_ACTION_JA[status],
            "limits": [
                "independent semantic review, UX and Owner gates are not evaluated",
                "inputs are trusted to describe the same pull request; only head SHAs are cross-checked",
                "collector coverage limits (third-party checks, commit statuses) still apply",
            ],
        }

    if evidence_error or plan_error:
        reasons.extend(r for r in (evidence_error, plan_error) if r)
        return result("UNKNOWN")
    if plan["decision"] == "DONE" and plan["done_kind"] in {"MERGED", "CLOSED"}:
        # Inputs are tied to one PR only by head SHA, so a close is accepted
        # only when it was observed on the head the evidence describes.
        if evidence["head_status"] != "CURRENT" or evidence["event_head_sha"] != plan["latest_head"]:
            reasons.append("close observed on a head the evidence does not describe")
            return result("UNKNOWN")
        reasons.append("pull request merged" if plan["done_kind"] == "MERGED" else "pull request closed")
        return result("CLOSED")
    if plan["decision"] == "UNKNOWN":
        reasons.append("refresh plan could not decide")
        return result("UNKNOWN")
    if evidence["status"] == "UNKNOWN":
        reasons.append("evidence status is UNKNOWN")
        return result("UNKNOWN")
    if evidence["status"] == "STALE":
        reasons.append("evidence head is older than the pull request head at collection")
        return result("STALE")
    if evidence["head_status"] != "CURRENT":
        # e.g. BLOCKED by unresolved threads while the head itself is unverified.
        reasons.append("evidence head could not be verified")
        return result("UNKNOWN")
    if evidence["event_head_sha"] != plan["latest_head"]:
        reasons.append("evidence head differs from the planner's latest head")
        return result("STALE")
    if evidence["status"] == "BLOCKED":
        # A known blocker on the latest head stays a blocker until fresh
        # evidence on that head says otherwise.
        reasons.append("collector reported a blocker on the latest head")
        if plan["decision"] == "REFRESH":
            reasons.append("newer CI or review observations since the evidence")
        return result("BLOCKED")
    if plan["decision"] == "REFRESH":
        reasons.append("newer CI or review observations since the evidence")
        return result("STALE")
    if plan["decision"] == "DONE":  # refresh bound reached on this head
        reasons.append("refresh bound reached; newer observations cannot be ruled out")
        return result("UNKNOWN")
    if evidence["status"] == "PENDING":
        reasons.append("CI not completed on the latest head")
        return result("PENDING")
    if plan["runs_in_progress"]:
        reasons.append("workflow run observed in progress after the evidence")
        return result("PENDING")
    return result("CONSISTENT")


def _reason_ja(reason: str) -> str:
    ja = REASON_LABELS_JA.get(reason)
    return f"{ja}（{reason}）" if ja else reason


def _short(sha: Any) -> str:
    return f"`{sha[:12]}`" if isinstance(sha, str) else "未確認"


def render_summary_ja(summary: dict[str, Any]) -> str:
    inputs = summary["inputs"]
    pr = f"#{inputs['pull_request']}" if inputs["pull_request"] else "未確認"
    lines = [
        f"## レビュー証跡の統合判定（#1024）: {summary['status']}",
        "",
        f"**判定: {summary['status_ja']}**",
        "",
        "> collectorのreportとplannerのplanを突き合わせた機械的な判定です。"
        "PASS・承認・merge可否を示すものではありません。"
        "❤️レイ / ⭐️ミナ の独立レビューと 🌙ルナ のGateは別途必要です。",
        "",
        f"**次に確認すること:** {summary['next_action_ja']}",
        "",
        f"- PR: {pr}",
        f"- 判定対象のHEAD: {_short(summary['exact_head_sha'])}",
        f"- collector: {inputs['evidence_status'] or '未確認'}"
        f"（HEAD {inputs['evidence_head_status'] or '未確認'}、{_short(inputs['evidence_head_sha'])}）",
        f"- planner: {inputs['plan_decision'] or '未確認'}（最新HEAD {_short(inputs['plan_latest_head'])}）",
        f"- 再取得が必要: {'はい' if summary['refresh_due'] else 'いいえ'}"
        + (f"（refresh_key `{summary['refresh_key']}`）" if summary["refresh_key"] else ""),
    ]
    if summary["reasons"]:
        lines += ["", "**理由**"] + [f"- {_reason_ja(r)}" for r in summary["reasons"]]
    lines += [
        "",
        "**対象外**: 独立レビューの内容・UX・Owner判断・外部のcheck suite・旧commit status。"
        "2つの入力が同じPRのものであることは、HEADのSHAでのみ照合しています。",
    ]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Strict JSON input and CLI.
# --------------------------------------------------------------------------


class InputError(ValueError):
    """An input file is unreadable or not strict JSON."""


def _bounded_int(text: str) -> int:
    if len(text.lstrip("-")) > MAX_INT_DIGITS:
        raise InputError(f"integer literal longer than {MAX_INT_DIGITS} digits")
    return int(text)


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise InputError("non-finite JSON number is not allowed")
    return value


def _reject_constant(name: str) -> Any:
    raise InputError(f"non-finite JSON constant {name} is not allowed")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate JSON object key")
        out[key] = value
    return out


def _check_depth(text: str) -> None:
    """Reject excessive nesting before parsing (no recursion involved)."""
    depth = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise InputError(f"JSON nesting deeper than {MAX_JSON_DEPTH}")
        elif char in "]}":
            depth -= 1


def loads_strict(text: str) -> Any:
    _check_depth(text)
    try:
        return json.loads(text, object_pairs_hook=_unique_object, parse_int=_bounded_int,
                          parse_float=_finite_float, parse_constant=_reject_constant)
    except InputError:
        raise
    except (ValueError, RecursionError):
        raise InputError("invalid JSON") from None


def _read_json(path: Path, label: str) -> Any:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_INPUT_BYTES + 1)
    except OSError:
        raise InputError(f"{label}: cannot read file") from None
    if len(raw) > MAX_INPUT_BYTES:
        raise InputError(f"{label}: file larger than {MAX_INPUT_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError(f"{label}: not UTF-8") from None
    try:
        return loads_strict(text)
    except InputError as exc:
        raise InputError(f"{label}: {exc}") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline review evidence summary (#1024)")
    parser.add_argument("--evidence", type=Path, required=True, help="collector report JSON (#983)")
    parser.add_argument("--plan", type=Path, required=True, help="refresh plan JSON (#999)")
    parser.add_argument("--output", type=Path, help="write the summary JSON here instead of stdout")
    parser.add_argument("--summary", type=Path, help="write the Japanese Markdown summary here")
    args = parser.parse_args(argv)

    try:
        evidence = _read_json(args.evidence, "evidence")
        plan = _read_json(args.plan, "plan")
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    summary = compose(evidence, plan)
    payload = json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    try:
        if args.output:
            args.output.write_text(payload, encoding="utf-8")
        if args.summary:
            args.summary.write_text(render_summary_ja(summary), encoding="utf-8")
    except OSError:
        print("error: cannot write output file", file=sys.stderr)
        return 2
    if not args.output:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
