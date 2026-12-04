#!/usr/bin/env python3
"""Read-only Pages UX evidence preflight. Not an AI or investor recommendation."""
from __future__ import annotations

import argparse
import json
import math
import re
from datetime import date, datetime
from pathlib import Path

MAX_JSON_INTEGER_DIGITS = 64
REQUIRED_MORNING_EVIDENCE = frozenset({"as_of", "generated_at", "source_status", "candidates"})


def _strict_json(text: str):
    def parse_int(raw: str) -> int:
        if len(raw.lstrip("-")) > MAX_JSON_INTEGER_DIGITS:
            raise ValueError("JSON integer exceeds bounded precision")
        return int(raw)

    def parse_float(raw: str) -> float:
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError("non-finite JSON number")
        return value

    def reject_constant(_raw: str):
        raise ValueError("non-finite JSON constant")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    return json.loads(text, parse_int=parse_int, parse_float=parse_float,
                      parse_constant=reject_constant, object_pairs_hook=unique_object)


def finding(rule: str, severity: str, route: str, evidence: str, recommendation: str) -> dict:
    return {"rule": rule, "severity": severity, "route": route,
            "evidence": evidence, "recommendation": recommendation}


def _iso_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _iso_datetime(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _finite_number(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _verified_candidate(item, as_of):
    # Provider status OK is not the row-level research freshness enum.
    if not isinstance(item, dict) or as_of is None:
        return False
    code = item.get("security_code")
    name = item.get("company_name")
    researched = _iso_date(item.get("last_researched_at"))
    rank = item.get("rank")
    return (
        isinstance(code, str) and bool(re.fullmatch(r"[0-9][0-9A-Z][0-9][0-9A-Z]", code.strip()))
        and isinstance(name, str) and bool(name.strip())
        and item.get("status") == "CURRENT"
        and _finite_number(item.get("total_priority"))
        and _finite_number(rank) and rank > 0 and rank == int(rank)
        and researched is not None and researched <= as_of
    )


def inspect(root: Path) -> dict:
    findings = []
    manifest = {"source": "repository_artifact", "ai_review": "NOT_RUN",
                "browser_review": "NOT_RUN", "public_http_verified": False}
    dataset_file = root / "data/generated/public/morning-dataset.json"
    if not dataset_file.is_file():
        findings.append(finding("MORNING_DATA_MISSING", "P0", "/",
                                str(dataset_file.relative_to(root)), "生成済みDatasetの入力元を確認"))
    else:
        try:
            data = _strict_json(dataset_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("morning dataset root must be an object")
            invalid_evidence = sorted(
                (REQUIRED_MORNING_EVIDENCE - data.keys())
                | ({"as_of"} if _iso_date(data.get("as_of")) is None else set())
                | ({"generated_at"} if _iso_datetime(data.get("generated_at")) is None else set())
                | ({"source_status"} if not isinstance(data.get("source_status"), list) else set())
                | ({"candidates"} if not isinstance(data.get("candidates"), list) else set())
            )
            if invalid_evidence:
                findings.append(finding("MORNING_EVIDENCE_INCOMPLETE", "P0", "/",
                    "鮮度・入力証跡が未確認（欠損または不正）: " + ", ".join(invalid_evidence),
                    "必須証跡を再生成し、欠損状態を正常とみなさない"))
            manifest["morning_as_of"] = data.get("as_of")
            manifest["generated_at"] = data.get("generated_at")
            statuses = {x.get("name"): x for x in data.get("source_status", []) if isinstance(x, dict)}
            for name in ("portfolio", "capital", "events", "watchlist", "candidates"):
                row = statuses.get(name)
                if row is None:
                    findings.append(finding("SOURCE_STATUS_ABSENT", "P0", "/", name, "source_statusへ情報を記録"))
                elif row.get("status") != "OK":
                    findings.append(finding("SOURCE_NOT_CURRENT", "P1", "/",
                        f"{name}: {row.get('status')} as_of={row.get('as_of')} reason={row.get('reason')}",
                        "冒頭に確認日と未取得原因を表示し、今の投資判断に使わない"))
            candidates = data.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                reason = "missing" if "candidates" not in data else ("empty" if candidates == [] else "invalid")
                findings.append(finding("NO_VERIFIED_FOCUS", "P0", "/",
                    f"candidates {reason}",
                    "今日の検証済み注目銘柄は未確定（候補データなし／未取得）"))
            else:
                as_of = _iso_date(data.get("as_of"))
                source = statuses.get("candidates", {})
                if (source.get("status") != "OK"
                        or not any(_verified_candidate(item, as_of) for item in candidates)):
                    findings.append(finding("NO_VERIFIED_FOCUS", "P0", "/",
                        f"candidates={len(candidates)}; no verified CURRENT row with valid identity, priority, rank and research date under an OK candidate source",
                        "今日の検証済み注目候補は未確定と表示。過去の保有/Researchを新情報として昇格しない"))
        except (OSError, ValueError, TypeError, AttributeError, RecursionError) as ex:
            findings.append(finding("MORNING_DATA_UNREADABLE", "P0", "/",
                type(ex).__name__, "データ生成・JSON構造を確認。欠損を正常とみなさない"))
            findings.append(finding("NO_VERIFIED_FOCUS", "P0", "/",
                "candidate evidence unavailable because morning dataset is invalid",
                "今日の検証済み注目候補は未確定と表示し、入力修復後に再確認"))
    cockpit_file = root / ".github/pages/build_daihen_cockpit.py"
    if not cockpit_file.is_file():
        findings.append(finding("DAIHEN_SOURCE_MISSING", "P0", "/decision-cockpit/daihen/",
                                "builder missing", "公開ルート生成器を確認"))
    else:
        try:
            source = cockpit_file.read_text(encoding="utf-8")
            # This is a source heuristic; a browser review must establish actual UX.
            # Only extract the teaser function, not unrelated page sections or links.
            match = re.search(r"^def _expectation_first_view\(.*?(?=^def |^class |\Z)",
                              source, flags=re.S | re.M)
            teaser = match.group(0) if match else ""
            if not match or not re.search(
                r"<(?:div|a)\b[^>]*cockpit-expectation-summary[^>]*>", teaser
            ):
                findings.append(finding("REQUIRED_EXPECTATION_TEASER_MISSING", "P1",
                    "/decision-cockpit/daihen/",
                    "expected teaser function or card not found in source; browser NOT_RUN",
                    "市場期待カードの生成コードを確認し、ブラウザでも確認する"))
            else:
                # A link anywhere else in this function is not proof that the teaser navigates.
                # Only treat an anchor inside the teaser itself as a source-level indication;
                # actual target existence and click behavior still require browser validation.
                card = re.search(r"<(?:div|a)[^>]*cockpit-expectation-summary[^>]*>.*?</(?:div|a)>",
                                 teaser, flags=re.S)
                # The target link may wrap the card, be inside it, or be the card itself.
                # Unrelated anchors outside the card must not satisfy this check.
                target_href = r"""<a\b[^>]*\bhref\s*=\s*['"]#market-expectations['"][^>]*>"""
                has_inner_or_self_link = bool(card and re.search(target_href, card.group(0), re.S))
                has_outer_link = bool(re.search(
                    target_href + r"\s*<(?:div|a)\b[^>]*cockpit-expectation-summary",
                    teaser, re.S))
                has_card_anchor = has_inner_or_self_link or has_outer_link
                # Do not suppress a dead-link finding merely because href exists.
                # This proves only the source contains a matching target ID, not real navigation.
                target_declared = bool(re.search(r"""id\s*=\s*['"]market-expectations['"]""", source))
                if not (has_card_anchor and target_declared):
                    findings.append(finding("DEAD_EXPECTATION_TEASER", "P1",
                        "/decision-cockpit/daihen/", "teaser has no verified local market-expectations anchor; browser NOT_RUN",
                        "市場期待比較への実際に動作するアンカーリンクを設け、ブラウザで確認する"))
            if "company-research:6622" in source or "### Must happen" in source:
                findings.append(finding("DEVELOPER_VOCABULARY_REVIEW", "P2",
                    "/decision-cockpit/daihen/", "technical references/English labels in builder",
                    "日本語の投資判断文を上位に置き、参照IDは詳細へ"))
        except (OSError, UnicodeError) as ex:
            findings.append(finding("DAIHEN_SOURCE_UNREADABLE", "P0", "/decision-cockpit/daihen/",
                type(ex).__name__, "生成器の読み込みを確認。未検証を正常とみなさない"))
    return {"schema_version": 1, "review_as_of": date.today().isoformat(),
            "run_scope": manifest, "findings": findings, "finding_count": len(findings),
            "result": "FINDINGS" if findings else "NO_STATIC_FINDINGS_AI_NOT_RUN"}


def render_markdown(report: dict) -> str:
    result = ["# Pages 読み取り専用レビュー — 静的前提検査", "",
              f"Review: {report['review_as_of']}",
              "**AIによる意味理解レビュー／ブラウザ表示検証／公開HTTP検証は未実施。**",
              "このレポートが空でもUX合格を意味しません。", "",
              f"静的指摘: {report['finding_count']}件", ""]
    for item in report["findings"]:
        result += [f"## {item['severity']} {item['rule']}",
                   f"- 対象: `{item['route']}`",
                   f"- 根拠: {item['evidence']}",
                   f"- 対応案: {item['recommendation']}", ""]
    return "\n".join(result) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, default=Path("pages-review"))
    args = parser.parse_args()
    report = inspect(args.root)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.out / "review.md").write_text(render_markdown(report), encoding="utf-8")
    print(json.dumps({"result": report["result"], "findings": report["finding_count"],
                      "ai_review": "NOT_RUN"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
