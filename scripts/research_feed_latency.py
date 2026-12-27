"""#1842（#1647 D5）: 研究速報の「投稿 → 配備完了」の時間を、保存した JSON だけから集計する。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1842（🎐リン）。測り方の説明は
``docs/platform/research-feed-v1.md`` の「配備までの時間の測り方」。

入力はどちらも gh api の応答を**保存した JSON ファイル**だけ。ネットワークは使わない。

- ``--comments``: ``issues/1815/comments`` の応答（ページを連結した配列）。
- ``--runs``: ``actions/workflows/publish-site.yml/runs`` の応答の ``workflow_runs``（配列）。

記録の採否は ``research_feed_collect.collect()`` の結果をそのまま使い、ここで判定し直さない。
この集計は記録を表に出した版（accepted）・後の版に置き換えられた版（superseded）・除外された版
（rejected）に分け、**どれも行として残す**（分母から黙って落とさない）。

配備完了は「投稿時刻以後に作成された publish-site の run のうち、``conclusion == "success"`` の
最初の run の ``updated_at``」。``pull_request`` の run は本番へ配備しない（workflow の ``deploy``
job が ``github.event_name != 'pull_request'`` のときだけ動く）ので数えない。配備完了は
ブラウザで見えた時刻ではない（CDN の反映を含まない）。発見時刻（研究員が一次資料を見つけた時刻）は
入力に無いので計測しない。投資判断・売買推奨ではない。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # python3 scripts/research_feed_latency.py でも python3 -m scripts.research_feed_latency でも動かす
    from scripts import research_feed as rf
    from scripts import research_feed_collect as rc
except ImportError:  # pragma: no cover - scripts/ を直接実行したとき
    import research_feed as rf  # type: ignore[no-redef]
    import research_feed_collect as rc  # type: ignore[no-redef]

SCHEMA = "research-feed-latency-v1"
DEFAULT_ALLOW = Path("data/config/research-feed-allow.json")
TARGET_SECONDS = 300
REPOST_WORD = "再掲"
REPOST_HEAD_LINES = 6
REPOST_GAP_SECONDS = 600
P95_MIN_N = 20
NON_DEPLOYING_EVENTS = frozenset({"pull_request", "pull_request_target"})
STATUS_ORDER = {"accepted": 0, "superseded": 1, "rejected": 2}

NOTES = (
    "発見時刻（研究員が一次資料を見つけた時刻）は入力に無いため未計測。",
    "配備完了は publish-site の run の完了時刻（updated_at）で、ブラウザで見えた時刻ではない（CDN の反映を含まない）。",
    "pull_request の run は本番へ配備しないので数えない。",
    "百分位は最近順位法（値を小さい順に並べ、ceil(p×n) 番目）。",
)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if value is not None else None


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


# --- 入力の整理 -------------------------------------------------------------------------------


def _comments_by_id(comments: list[Any]) -> dict[int, dict[str, Any]]:
    """同じ ID のコメントは collect と同じ規則（正規化した内容の最小）で1件にする。"""
    variants: dict[int, dict[str, dict[str, Any]]] = {}
    for comment in comments:
        if isinstance(comment, dict) and _is_int(comment.get("id")):
            variants.setdefault(comment["id"], {})[rc._canonical_comment(comment)] = comment
    return {cid: v[min(v)] for cid, v in variants.items()}


def _block_index(by_id: dict[int, dict[str, Any]], allow: Any) -> list[dict[str, Any]]:
    """対象のコメントにある research-feed-v1 のブロックの一覧（行とコメントを結び付けるためだけに使う）。

    採否はここでは決めない（collect の結果を使う）。読めないブロックは ``record`` を ``None`` にする。
    """
    issues, markers = rc.parse_allow(allow)
    index: list[dict[str, Any]] = []
    for cid in sorted(by_id):
        comment = by_id[cid]
        body = comment.get("body")
        if rc.issue_number(comment) not in issues or not isinstance(body, str) or not rc.from_line_matches(body, markers):
            continue
        blocks, _ = rc.extract_blocks(body)
        for number, text in enumerate(blocks):
            try:
                record = json.loads(text)
            except (ValueError, RecursionError):
                record = None
            index.append({"comment_id": cid, "block": number, "record": record if isinstance(record, dict) else None})
    return index


def _identity(record: dict[str, Any] | None) -> tuple[Any, Any]:
    if record is None:
        return None, None
    return record.get("research_id"), record.get("revision")


def _valid_runs(runs: list[Any]) -> tuple[list[dict[str, Any]], int]:
    """配備に数える run（成功・pull_request 以外・形が正しい）を作成時刻の順に返す。2つ目は形の違う run の数。"""
    kept: list[dict[str, Any]] = []
    malformed = 0
    for run in runs:
        if not (
            isinstance(run, dict)
            and _is_int(run.get("id"))
            and rf.parse_datetime(run.get("created_at")) is not None
            and rf.parse_datetime(run.get("updated_at")) is not None
            and isinstance(run.get("event"), str)
        ):
            malformed += 1
            continue
        if run.get("conclusion") != "success" or run["event"] in NON_DEPLOYING_EVENTS:
            continue
        kept.append(run)
    kept.sort(key=lambda r: (rf.parse_datetime(r["created_at"]), r["id"]))
    return kept, malformed


def _first_deploy(posted: datetime | None, runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    if posted is None:
        return None
    for run in runs:
        if rf.parse_datetime(run["created_at"]) >= posted:  # type: ignore[operator]
            return run
    return None


def _head_lines(body: str) -> list[str]:
    """本文の先頭6行のうち、最初のコードフェンスより前の行（見出しの部分）。

    記録の JSON を1行で書くとフェンスの次の行が先頭6行に入り、要約の中の「再掲」（例: 「p.20 再掲」）を
    拾ってしまうため、フェンスから後は見ない。
    """
    head: list[str] = []
    for line in body.splitlines()[:REPOST_HEAD_LINES]:
        if rc.FENCE_OPEN_RE.match(line):
            break
        head.append(line)
    return head


def _is_repost(comment: dict[str, Any] | None, recorded: datetime | None, posted: datetime | None) -> bool | None:
    head = comment.get("body") if comment is not None else None
    if isinstance(head, str) and any(REPOST_WORD in line for line in _head_lines(head)):
        return True
    if recorded is not None and posted is not None:
        return (posted - recorded).total_seconds() >= REPOST_GAP_SECONDS
    return None if head is None else False


# --- 行 ---------------------------------------------------------------------------------------


def _row(
    status: str,
    *,
    research_id: Any,
    revision: Any,
    comment: dict[str, Any] | None,
    block: int | None,
    record: dict[str, Any] | None,
    runs: list[dict[str, Any]],
    reasons: list[str] | None = None,
    stage: str | None = None,
    candidates: list[int] | None = None,
) -> dict[str, Any]:
    posted = rf.parse_datetime(comment.get("created_at")) if comment is not None else None
    recorded_raw = record.get("recorded_at") if record is not None else None
    recorded = rf.parse_datetime(recorded_raw)
    run = _first_deploy(posted, runs)
    deployed = rf.parse_datetime(run["updated_at"]) if run is not None else None
    row: dict[str, Any] = {
        "research_id": _str_or_none(research_id),
        "revision": revision if _is_int(revision) else None,
        "status": status,
        "comment_id": comment["id"] if comment is not None else None,
        "comment_url": _str_or_none(comment.get("html_url")) if comment is not None else None,
        "block": block,
        "posted_at": _iso(posted),
        "recorded_at": _str_or_none(recorded_raw),
        "event_as_of": _str_or_none(record.get("event_as_of")) if record is not None else None,
        "deployed_at": _iso(deployed),
        "deploy_run_id": run["id"] if run is not None else None,
        "deploy_run_event": run["event"] if run is not None else None,
        "deploy_run_url": _str_or_none(run.get("html_url")) if run is not None else None,
        "latency_seconds": int((deployed - posted).total_seconds()) if deployed is not None and posted is not None else None,
        "repost": _is_repost(comment, recorded, posted),
    }
    if reasons is not None:
        row["reasons"] = reasons
        row["rejected_stage"] = stage
    if candidates is not None:
        row["comment_candidates"] = candidates
    return row


def build_rows(comments: list[Any], runs: list[Any], allow: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """記録ごとの行と、入力の数を返す（入力の順番に依存しない）。"""
    by_id = _comments_by_id(comments)
    index = _block_index(by_id, allow)
    deploy_runs, runs_malformed = _valid_runs(runs)
    # collect の now は経過日数と注意にだけ使われ、採否には効かない。再現性のため入力から決める。
    times = [t for c in by_id.values() if (t := rf.parse_datetime(c.get("created_at"))) is not None]
    now = max(times) if times else datetime(1970, 1, 1, tzinfo=timezone.utc)
    feed = rc.collect(comments, allow, now)

    used: set[tuple[int, int]] = set()
    by_url = {c.get("html_url"): c for c in by_id.values() if isinstance(c.get("html_url"), str)}

    def find(rid: Any, rev: Any, pred) -> dict[str, Any] | None:
        for entry in index:
            key = (entry["comment_id"], entry["block"])
            if key in used or _identity(entry["record"]) != (rid, rev):
                continue
            if pred(by_id[entry["comment_id"]]):
                used.add(key)
                return entry
        return None

    rows: list[dict[str, Any]] = []

    def add(status: str, rid: Any, rev: Any, entry: dict[str, Any] | None, **extra: Any) -> None:
        comment = by_id[entry["comment_id"]] if entry is not None else None
        rows.append(
            _row(status, research_id=rid, revision=rev, comment=comment,
                 block=entry["block"] if entry is not None else None,
                 record=entry["record"] if entry is not None else None, runs=deploy_runs, **extra)
        )

    # collect の段階の除外（ブロックの位置が分かる）を先に結び付ける。
    for rej in feed["collect"]["blocks_rejected"]:
        cid, number = rej.get("comment_id"), rej.get("block")
        entry = next((e for e in index if e["comment_id"] == cid and e["block"] == number), None)
        if entry is not None:
            used.add((cid, number))
        comment = by_id.get(cid) if _is_int(cid) else None
        rows.append(
            _row("rejected", research_id=rej.get("research_id"), revision=rej.get("revision"), comment=comment,
                 block=number if _is_int(number) else None, record=entry["record"] if entry else None,
                 runs=deploy_runs, reasons=[rej["reason"]], stage="collect")
        )

    for item in feed["items"]:
        rid, rev = item["research_id"], item["revision"]
        url = item.get("source_url")
        add("accepted", rid, rev, find(rid, rev, lambda c: c is by_url.get(url)))
        for old in item["history"]:
            published = rf.parse_datetime(old["feed_published_at"])
            add("superseded", rid, old["revision"],
                find(rid, old["revision"], lambda c: rf.parse_datetime(c.get("created_at")) == published))

    # build_feed の段階の除外（検査・同じ版の食い違い・巻き戻り）は research_id と revision しか持たない。
    # 結び付けられるコメントが1つに決まるときだけ結び付け、決まらなければ候補を残す（推測しない）。
    groups: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for rej in feed["rejected"]:
        groups.setdefault((rej["research_id"], rej["revision"]), []).append(rej)
    for key in sorted(groups, key=lambda k: (k[0] or "", k[1] or 0)):
        rejs = groups[key]
        free = [e for e in index if (e["comment_id"], e["block"]) not in used and _identity(e["record"]) == key]
        for rej in rejs:
            if len(rejs) == 1 and len(free) == 1:
                used.add((free[0]["comment_id"], free[0]["block"]))
                add("rejected", key[0], key[1], free[0], reasons=list(rej["reasons"]), stage="build_feed")
            else:
                rows.append(
                    _row("rejected", research_id=key[0], revision=key[1], comment=None, block=None, record=None,
                         runs=deploy_runs, reasons=list(rej["reasons"]), stage="build_feed",
                         candidates=sorted({e["comment_id"] for e in free}))
                )

    rows.sort(key=lambda r: (
        r["posted_at"] is None, r["posted_at"] or "", r["comment_id"] or 0,
        -1 if r["block"] is None else r["block"], r["research_id"] or "", r["revision"] or 0,
        STATUS_ORDER[r["status"]], json.dumps(r.get("reasons"), ensure_ascii=False),
    ))
    inputs = {
        "comments": len(by_id),
        "blocks": len(index),
        "duplicate_blocks": feed["counts"]["duplicates"],
        "runs": len(runs),
        "runs_counted_as_deploy": len(deploy_runs),
        "runs_malformed": runs_malformed,
    }
    return rows, inputs


# --- 要約 -------------------------------------------------------------------------------------


def percentile(values: list[int], p: float) -> int | None:
    """最近順位法。値が無ければ ``None``。"""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, math.ceil(p * len(ordered))) - 1]


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    main = [r for r in rows if r["status"] == "accepted" and r["repost"] is False]
    measured = [r["latency_seconds"] for r in main if r["latency_seconds"] is not None]
    n = len(measured)
    return {
        "main": {
            "definition": "status=accepted かつ repost=false、配備済みの行",
            "candidates": len(main),
            "n": n,
            "p50_seconds": percentile(measured, 0.50),
            "p95_seconds": percentile(measured, 0.95),
            "p95_note": "参考（n<20）" if n < P95_MIN_N else None,
            "max_seconds": max(measured) if measured else None,
            "within_target": {"target_seconds": TARGET_SECONDS, "count": sum(1 for v in measured if v <= TARGET_SECONDS), "of": n},
        },
        "undeployed_main": sum(1 for r in main if r["deployed_at"] is None),
        "reposts": sum(1 for r in rows if r["repost"] is True),
        "repost_unknown": sum(1 for r in rows if r["repost"] is None),
        "superseded": sum(1 for r in rows if r["status"] == "superseded"),
        "rejected": sum(1 for r in rows if r["status"] == "rejected"),
        "rejected_unlinked": sum(1 for r in rows if r["status"] == "rejected" and r["comment_id"] is None),
        "undeployed_all": sum(1 for r in rows if r["deployed_at"] is None),
        "rows": len(rows),
    }


def build_report(comments: list[Any], runs: list[Any], allow: Any, *, since: datetime | None = None) -> dict[str, Any]:
    rows, inputs = build_rows(comments, runs, allow)
    if since is not None:
        # 投稿時刻の分からない行（コメントに結び付かない除外）は比べられないので残す。
        rows = [r for r in rows if r["posted_at"] is None or rf.parse_datetime(r["posted_at"]) >= since]  # type: ignore[operator]
    return {
        "schema": SCHEMA,
        "since": _iso(since),
        "inputs": inputs,
        "summary": summarize(rows),
        "rows": rows,
        "notes": list(NOTES),
    }


def _fmt(value: Any) -> str:
    return "null" if value is None else str(value)


def to_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    m = s["main"]
    p95 = _fmt(m["p95_seconds"]) + (f"（{m['p95_note']}）" if m["p95_note"] else "")
    lines = [
        "## 研究速報 投稿→配備の時間（research-feed-latency-v1）",
        "",
        f"- 投稿時刻の下限: {_fmt(report['since'])}",
        f"- 入力: コメント {report['inputs']['comments']} 件・ブロック {report['inputs']['blocks']} 件・"
        f"run {report['inputs']['runs']} 件（配備に数えた run {report['inputs']['runs_counted_as_deploy']} 件）",
        "",
        "| 項目 | 値 |",
        "|---|---|",
        f"| 主な分母（accepted・再掲でない・配備済み） | {m['n']}（候補 {m['candidates']}） |",
        f"| p50（秒） | {_fmt(m['p50_seconds'])} |",
        f"| p95（秒） | {p95} |",
        f"| 最大（秒） | {_fmt(m['max_seconds'])} |",
        f"| {m['within_target']['target_seconds']} 秒以内 | {m['within_target']['count']}/{m['within_target']['of']} |",
        f"| 未配備（主な候補のうち） | {s['undeployed_main']} |",
        f"| 再掲 | {s['reposts']} |",
        f"| superseded | {s['superseded']} |",
        f"| rejected（うちコメント未特定） | {s['rejected']}（{s['rejected_unlinked']}） |",
        "",
        "| research_id | 版 | 状態 | 再掲 | 投稿 | 配備完了 | 秒 | run | event |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["rows"]:
        lines.append(
            f"| {_fmt(r['research_id'])} | {_fmt(r['revision'])} | {r['status']} | {_fmt(r['repost'])} | "
            f"{_fmt(r['posted_at'])} | {_fmt(r['deployed_at'])} | {_fmt(r['latency_seconds'])} | "
            f"{_fmt(r['deploy_run_id'])} | {_fmt(r['deploy_run_event'])} |"
        )
    lines.append("")
    lines.extend(f"- {note}" for note in report["notes"])
    return "\n".join(lines) + "\n"


# --- CLI --------------------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="研究速報の投稿から配備完了までの時間を集計する（保存した JSON だけを読む）")
    parser.add_argument("--comments", nargs="+", required=True, type=Path, help="issues/1815/comments の応答を保存した JSON（配列）")
    parser.add_argument("--runs", nargs="+", required=True, type=Path, help="publish-site の workflow_runs を保存した JSON（配列）")
    parser.add_argument("--allow", type=Path, default=DEFAULT_ALLOW, help=f"許可リスト（既定 {DEFAULT_ALLOW}）")
    parser.add_argument("--since", help="投稿時刻の下限（タイムゾーン付き ISO 8601）")
    parser.add_argument("--output", type=Path, help="JSON の出力先。省略時は標準出力")
    parser.add_argument("--markdown", type=Path, help="要約表（Markdown）の出力先")
    args = parser.parse_args(argv)
    since = None
    if args.since:
        since = rf.parse_datetime(args.since)
        if since is None:
            print("--since はタイムゾーン付きの ISO 8601 日時にする", file=sys.stderr)
            return 2
    try:
        loaded: dict[str, list[Any]] = {"comments": [], "runs": []}
        for name in loaded:
            for path in getattr(args, name):
                data = _read_json(path)
                if isinstance(data, dict) and name == "runs" and isinstance(data.get("workflow_runs"), list):
                    data = data["workflow_runs"]  # 応答そのものを保存した場合
                if not isinstance(data, list):
                    print(f"{name} のファイルは配列にする: {path}", file=sys.stderr)
                    return 2
                loaded[name].extend(data)
        allow = _read_json(args.allow)
        report = build_report(loaded["comments"], loaded["runs"], allow, since=since)
    except (OSError, json.JSONDecodeError, rc.AllowListError) as exc:
        print(f"読めない: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        _write(args.output, text)
    else:
        sys.stdout.write(text)
    if args.markdown:
        _write(args.markdown, to_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
