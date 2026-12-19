"""#1656（#1647 研究速報フィード S0）: 研究速報1件の形式 ``research-feed-v1`` の検証と read model。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1656（🎐リン）。形式の正本は
``docs/platform/research-feed-v1.md``。

- ``validate_entry(entry)``: 1件の記録を検査し、問題を日本語の文字列のリストで返す（空なら合格）。
- ``entry_warnings(entry)``: 合格でも注意が要る点（HTML タグらしい文字列など）を返す。
- ``build_feed(entries, now)``: 不正な記録を除外して理由を残し、同じ ``research_id`` は最大の
  ``revision`` を表に出して旧版を ``history`` に残し、``feed_published_at`` の新しい順に並べる。

入力はリポジトリ内のファイル（呼び出し側が読んだ dict）だけ。ネットワークに触れない。
値を推測で埋めない（欠けはエラーか ``null``）。投資判断・売買推奨ではない。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = "research-feed-v1"
READ_MODEL_SCHEMA = "research-feed-read-model-v1"
DOC = "docs/platform/research-feed-v1.md"

STATUSES = ("flash", "investigating", "review_waiting", "verified", "corrected", "retracted")
IMPORTANCES = ("high", "normal", "low")
REPLACING_STATUSES = frozenset({"corrected", "retracted"})

FIELDS = (
    "research_id",
    "revision",
    "tickers",
    "theme",
    "author",
    "source_url",
    "event_as_of",
    "recorded_at",
    "feed_published_at",
    "status",
    "importance",
    "summary",
    "hypothesis_impact",
    "open_questions",
    "formal_links",
)
DATETIME_FIELDS = ("event_as_of", "recorded_at", "feed_published_at")

# 個人の取引・保有を思わせるキー。未知のキーとは別の理由で拒否する（#1647「取り込まない」）。
FORBIDDEN_KEYS = frozenset(
    {
        "quantity",
        "qty",
        "shares",
        "cash",
        "pnl",
        "profit_loss",
        "account",
        "account_id",
        "holding",
        "holdings",
        "position",
        "positions",
        "price_paid",
        "average_cost",
        "cost_basis",
        "balance",
        "buying_power",
        "margin",
        "order",
        "orders",
        "execution",
        "executions",
    }
)

# 長さの上限（文字数）。doc の表と同じ値。
MAX_LENGTHS = {
    "research_id": 64,
    "theme": 80,
    "author": 40,
    "source_url": 500,
    "summary": 400,
    "hypothesis_impact": 400,
}
MAX_TICKERS = 20
MAX_OPEN_QUESTIONS = 10
MAX_OPEN_QUESTION_LENGTH = 200
MAX_FORMAL_LINKS = 10

RESEARCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
TICKER_RE = re.compile(r"^[0-9A-Z]{4}$")
# 正式証跡: このリポジトリの PR、またはリポジトリ内の相対パス。
REPO_URL = "https://github.com/sadouninc/Sado-Investment-Lab"
PR_LINK_RE = re.compile(r"^https://github\.com/sadouninc/sado-investment-lab/pull/([1-9][0-9]*)$", re.IGNORECASE)
REPO_PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")
HTML_TAG_RE = re.compile(r"<\s*/?\s*[A-Za-z!][^>]*>")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_datetime(value: Any) -> datetime | None:
    """タイムゾーン付きの ISO 8601 だけを受け付ける。それ以外は ``None``。"""
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00") if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _formal_link_kind(link: str) -> str | None:
    """``pr`` / ``path`` / 正式証跡でなければ ``None``。"""
    if PR_LINK_RE.fullmatch(link):
        return "pr"
    if link.startswith(("/", "http:", "https:")) or "//" in link:
        return None
    if not REPO_PATH_RE.fullmatch(link):
        return None
    if any(part in ("", ".", "..") for part in link.rstrip("/").split("/")):
        return None
    return "path"


def _check_text(entry: dict[str, Any], key: str, errors: list[str], *, nullable: bool = False) -> None:
    value = entry.get(key)
    if value is None and nullable:
        return
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{key} は空でない文字列にする" + ("（無ければ null）" if nullable else ""))
        return
    limit = MAX_LENGTHS.get(key)
    if limit is not None and len(value) > limit:
        errors.append(f"{key} が長すぎる（{len(value)} 字、上限 {limit} 字）")


def validate_entry(entry: Any, *, merged_prs: set[int] | None = None) -> list[str]:
    """1件の記録を検査する。問題があれば日本語の説明を返す（空なら合格）。

    ``merged_prs`` を渡すと、``verified`` の正式証跡として数える PR リンクを merge 済みの番号に
    限る。渡さなければ形だけを確かめる（merge の確認は取り込み側の責務、doc §5）。
    """
    if not isinstance(entry, dict):
        return ["記録は JSON オブジェクトにする"]
    errors: list[str] = []

    forbidden = sorted(k for k in entry if k in FORBIDDEN_KEYS)
    if forbidden:
        errors.append(f"個人の取引・保有を思わせる項目は取り込まない: {', '.join(forbidden)}")
    unknown = sorted(k for k in entry if k not in FIELDS and k not in FORBIDDEN_KEYS)
    if unknown:
        errors.append(f"形式にない項目がある: {', '.join(unknown)}")
    missing = [k for k in FIELDS if k not in entry]
    if missing:
        errors.append(f"必須項目が無い: {', '.join(missing)}")

    research_id = entry.get("research_id")
    if "research_id" in entry:
        _check_text(entry, "research_id", errors)
        if isinstance(research_id, str) and research_id.strip() and not RESEARCH_ID_RE.fullmatch(research_id):
            errors.append("research_id は英数字で始まり、英数字と . _ - だけにする")

    if "revision" in entry:
        revision = entry["revision"]
        if not _is_int(revision) or revision < 1:
            errors.append("revision は 1 以上の整数にする")

    if "tickers" in entry:
        tickers = entry["tickers"]
        if not isinstance(tickers, list):
            errors.append("tickers は配列にする（無ければ空配列）")
        else:
            bad = [t for t in tickers if not isinstance(t, str) or not TICKER_RE.fullmatch(t)]
            if bad:
                errors.append(f"tickers は4桁の英数字（大文字）のコードにする: {bad!r}")
            if len(tickers) > MAX_TICKERS:
                errors.append(f"tickers が多すぎる（{len(tickers)} 件、上限 {MAX_TICKERS} 件）")
            if len(set(map(str, tickers))) != len(tickers):
                errors.append("tickers に同じコードが重複している")

    for key in ("theme", "author", "summary"):
        if key in entry:
            _check_text(entry, key, errors)
    if "hypothesis_impact" in entry:
        _check_text(entry, "hypothesis_impact", errors, nullable=True)

    if "source_url" in entry:
        url = entry["source_url"]
        if not isinstance(url, str) or not url.startswith("https://") or len(url) <= len("https://"):
            errors.append("source_url は https:// で始まる URL にする")
        elif len(url) > MAX_LENGTHS["source_url"] or any(c.isspace() for c in url):
            errors.append("source_url が長すぎるか、空白を含む")

    parsed: dict[str, datetime] = {}
    for key in DATETIME_FIELDS:
        if key not in entry:
            continue
        value = parse_datetime(entry[key])
        if value is None:
            errors.append(f"{key} はタイムゾーン付きの ISO 8601 日時にする（例 2026-12-19T09:00:00+09:00）")
        else:
            parsed[key] = value
    if "recorded_at" in parsed and "feed_published_at" in parsed and parsed["feed_published_at"] < parsed["recorded_at"]:
        errors.append("feed_published_at が recorded_at より前になっている")

    status = entry.get("status")
    if "status" in entry and status not in STATUSES:
        errors.append(f"status は {' / '.join(STATUSES)} のどれかにする")
    if "importance" in entry and entry["importance"] not in IMPORTANCES:
        errors.append(f"importance は {' / '.join(IMPORTANCES)} のどれかにする")

    if "open_questions" in entry:
        questions = entry["open_questions"]
        if not isinstance(questions, list):
            errors.append("open_questions は文字列の配列にする（無ければ空配列）")
        else:
            if len(questions) > MAX_OPEN_QUESTIONS:
                errors.append(f"open_questions が多すぎる（{len(questions)} 件、上限 {MAX_OPEN_QUESTIONS} 件）")
            for q in questions:
                if not isinstance(q, str) or not q.strip():
                    errors.append("open_questions の各項目は空でない文字列にする")
                    break
                if len(q) > MAX_OPEN_QUESTION_LENGTH:
                    errors.append(f"open_questions の項目が長すぎる（上限 {MAX_OPEN_QUESTION_LENGTH} 字）")
                    break

    if "formal_links" in entry:
        links = entry["formal_links"]
        if not isinstance(links, list):
            errors.append("formal_links は配列にする（無ければ空配列）")
        else:
            if len(links) > MAX_FORMAL_LINKS:
                errors.append(f"formal_links が多すぎる（{len(links)} 件、上限 {MAX_FORMAL_LINKS} 件）")
            kinds: list[tuple[str, str]] = []
            for link in links:
                kind = _formal_link_kind(link) if isinstance(link, str) else None
                if kind is None:
                    errors.append(
                        f"formal_links は {REPO_URL}/pull/<番号> かリポジトリ内の相対パスにする: {link!r}"
                    )
                else:
                    kinds.append((kind, link))
            if status == "verified":
                formal = [
                    link
                    for kind, link in kinds
                    if kind == "path"
                    or merged_prs is None
                    or int(PR_LINK_RE.fullmatch(link).group(1)) in merged_prs  # type: ignore[union-attr]
                ]
                if not formal:
                    errors.append("verified には正式証跡（merge 済み PR かリポジトリ内パス）が1件以上要る")
    return errors


def entry_warnings(entry: dict[str, Any], *, now: datetime | None = None) -> list[str]:
    """合格した記録の注意点。表示を止める理由にはしない。"""
    warnings: list[str] = []
    texts = [("summary", entry.get("summary")), ("hypothesis_impact", entry.get("hypothesis_impact")), ("theme", entry.get("theme"))]
    texts += [("open_questions", q) for q in entry.get("open_questions") or []]
    for key, value in texts:
        if isinstance(value, str) and HTML_TAG_RE.search(value):
            warnings.append(f"{key} に HTML タグらしい文字列がある（平文として扱い、画面では無害化する）")
    if now is not None:
        for key in ("event_as_of", "feed_published_at"):
            value = parse_datetime(entry.get(key))
            if value is not None and value > now:
                warnings.append(f"{key} が現在時刻より未来")
    return list(dict.fromkeys(warnings))


def _canonical(entry: dict[str, Any]) -> str:
    return json.dumps(entry, ensure_ascii=False, sort_keys=True)


def _age_days(entry: dict[str, Any], now: datetime) -> int | None:
    event = parse_datetime(entry["event_as_of"])
    if event is None or event > now:
        return None
    return (now - event).days


def _history_row(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "revision": entry["revision"],
        "status": entry["status"],
        "feed_published_at": entry["feed_published_at"],
        "summary": entry["summary"],
    }


def rejection_warnings(item: dict[str, Any], rejected: list[dict[str, Any]], *, where: str = "rejected") -> list[str]:
    """表に出した item と同じ ``research_id`` の除外行から、item に付ける注意を作る。

    - より大きい revision が除外されている（#1656）
    - 同じ revision の別の記録が除外されている（#1658 仕様7、❤️レイ P3-1'）
    - revision を読めない記録が除外されている（同上）

    ``rejected`` の各行は ``research_id`` と ``revision``（読めなければ ``None``）を持つ。
    """
    same = [r for r in rejected if r.get("research_id") == item["research_id"]]
    revisions = {r.get("revision") for r in same}
    warnings: list[str] = []
    for revision in sorted(r for r in revisions if _is_int(r) and r > item["revision"]):
        warnings.append(f"revision {revision} が除外されている（{where} を参照）。この版は最新ではない可能性がある")
    if item["revision"] in revisions:
        warnings.append(
            f"同じ revision {item['revision']} の別の記録が除外されている（{where} を参照）。この版は最新ではない可能性がある"
        )
    if any(not _is_int(r) for r in revisions):
        warnings.append(f"revision を読めない記録が除外されている（{where} を参照）。この版は最新ではない可能性がある")
    return warnings


def build_feed(entries: list[Any], now: datetime, *, merged_prs: set[int] | None = None) -> dict[str, Any]:
    """記録の並びから read model を作る（入力の順番には依存しない）。"""
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now はタイムゾーン付きの datetime にする")

    rejected: list[dict[str, Any]] = []
    # research_id → revision → 内容（正規化した JSON）→ (記録, 件数)
    accepted: dict[str, dict[int, dict[str, tuple[dict[str, Any], int]]]] = {}
    duplicates = 0

    def reject(entry: Any, reasons: list[str]) -> None:
        rid = entry.get("research_id") if isinstance(entry, dict) else None
        rev = entry.get("revision") if isinstance(entry, dict) else None
        rejected.append(
            {
                "research_id": rid if isinstance(rid, str) else None,
                "revision": rev if _is_int(rev) else None,
                "reasons": reasons,
            }
        )

    for entry in entries:
        errors = validate_entry(entry, merged_prs=merged_prs)
        if errors:
            reject(entry, errors)
            continue
        contents = accepted.setdefault(entry["research_id"], {}).setdefault(entry["revision"], {})
        key = _canonical(entry)
        held, count = contents.get(key, (entry, 0))
        contents[key] = (held, count + 1)

    # 同じ内容の重複は内容ごとに1件にまとめて数える（入力の順番に依存しない）。
    for by_revision in accepted.values():
        for contents in by_revision.values():
            duplicates += sum(count - 1 for _, count in contents.values())

    items: list[dict[str, Any]] = []
    for research_id in sorted(accepted):
        by_revision = accepted[research_id]
        # 同じ revision で内容が違う記録は、どれが正しいか決められないので内容ごとに1件ずつ全部除外する。
        kept: list[dict[str, Any]] = []
        for revision in sorted(by_revision):
            contents = by_revision[revision]
            if len(contents) > 1:
                for key in sorted(contents):
                    reject(contents[key][0], [f"同じ revision {revision} に内容の違う記録がある"])
            else:
                kept.append(next(iter(contents.values()))[0])
        # 巻き戻り: 大きい revision の公開時刻が、小さい revision より前。
        ordered: list[dict[str, Any]] = []
        for v in kept:
            if ordered and parse_datetime(v["feed_published_at"]) < parse_datetime(ordered[-1]["feed_published_at"]):  # type: ignore[operator]
                reject(v, [f"revision {v['revision']} の feed_published_at が revision {ordered[-1]['revision']} より前（巻き戻り）"])
                continue
            ordered.append(v)
        if not ordered:
            continue
        latest = ordered[-1]
        previous = ordered[-2] if len(ordered) > 1 else None
        item = dict(latest)
        item["age_days"] = _age_days(latest, now)
        item["history"] = [_history_row(v) for v in reversed(ordered[:-1])]
        item["supersedes"] = (
            {"revision": previous["revision"], "status": previous["status"]}
            if previous is not None and latest["status"] in REPLACING_STATUSES
            else None
        )
        item["warnings"] = entry_warnings(latest, now=now)
        items.append(item)

    # 表に出した版より新しい版・同じ版・revision の読めない版が除外されていれば、表の版が注意なしに
    # 「最新」に見えないよう注意を付ける（#1658 仕様7）。
    for item in items:
        item["warnings"].extend(rejection_warnings(item, rejected))

    items.sort(key=lambda i: (parse_datetime(i["feed_published_at"]), i["research_id"]), reverse=True)
    rejected.sort(key=lambda r: (r["research_id"] or "", r["revision"] or 0, r["reasons"]))
    return {
        "schema": READ_MODEL_SCHEMA,
        "entry_schema": SCHEMA,
        "doc": DOC,
        "generated_at": now.isoformat(),
        "counts": {
            "input": len(entries),
            "items": len(items),
            "rejected": len(rejected),
            "duplicates": duplicates,
        },
        "items": items,
        "rejected": rejected,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="研究速報の記録（research-feed-v1）を検証して read model を作る")
    parser.add_argument("inputs", nargs="+", type=Path, help="記録の JSON ファイル（1件のオブジェクトか配列）")
    parser.add_argument("--now", required=True, help="基準時刻（タイムゾーン付き ISO 8601）")
    parser.add_argument("--output", type=Path, help="省略時は標準出力")
    args = parser.parse_args(argv)
    now = parse_datetime(args.now)
    if now is None:
        print("--now はタイムゾーン付きの ISO 8601 日時にする", file=sys.stderr)
        return 2
    entries: list[Any] = []
    for path in args.inputs:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"読めない: {path}: {exc}", file=sys.stderr)
            return 2
        entries.extend(data if isinstance(data, list) else [data])
    feed = build_feed(entries, now)
    text = json.dumps(feed, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
