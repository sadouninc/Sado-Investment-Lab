"""🎐リン宛ての依頼の受け箱（#1247 8123529117）。

リポジトリ全体の Issue コメントから「🎐リン宛ての依頼」を機械的に拾い、
🎐リンのコメントがその ID をまだ引用していない（＝受付・回答の跡がない）ものだけを返す。

- 依頼とみなす条件: 先頭6行の `To:` 行に🎐リンがあり、先頭6行に依頼を表す語がある。
  🎐リン自身のコメントは対象外。
- 受付済みとみなす条件: その依頼より後に書かれた🎐リンのコメントが、依頼のコメント ID を含む。
  まとめて受け付けるときは「受付: 8123..., 8124...」と ID を並べて書けばよい。
  未処理の一覧を貼るだけのコメントには `<!-- rin-inbox-list -->` を入れる（受付に数えない）。

コメント本文は出力しない（一覧の行だけを出す）ので、定期 run が読む量は候補の数に比例する。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Iterable

RIN_PREFIX = "From: 🎐リン"
LIST_MARKER = "<!-- rin-inbox-list -->"
HEAD_LINES = 6
TO_RE = re.compile(r"^To:.*🎐リン", re.M)
# 「確認願います」「〜してほしい」も依頼に数える（🌙ルナ #1247 8204483147 の取りこぼし、12/30）
KEYWORD_RE = re.compile(r"依頼|願い|ほしい|承認|要求|request", re.I)
CC_RE = re.compile(r"[（(]\s*CC[:：][^）)]*[）)]")
FROM_RE = re.compile(r"^From:\s*(\S+)")
KIND_RE = re.compile(r"^種別:\s*(.+)$", re.M)


def _head(body: str) -> str:
    return "\n".join((body or "").split("\n")[:HEAD_LINES])


def is_rin(comment: dict) -> bool:
    return (comment.get("body") or "").startswith(RIN_PREFIX)


def is_request(comment: dict) -> bool:
    if is_rin(comment):
        return False
    head = _head(comment.get("body") or "")
    # 「To: 🌸サクラ（CC: 🎐リン）」のように CC にだけいるものは🎐リン宛ての依頼に数えない（12/30）
    to_part = CC_RE.sub("", head)
    return bool(TO_RE.search(to_part) and KEYWORD_RE.search(head))


def _issue_number(comment: dict) -> str:
    url = comment.get("issue_url") or ""
    return url.rstrip("/").split("/")[-1] if url else str(comment.get("issue", ""))


def find_unacked(comments: Iterable[dict], now: datetime | None = None) -> list[dict]:
    """依頼のうち、後の🎐リンのコメントが ID を引用していないものを古い順に返す。"""
    comments = list(comments)
    rin = [c for c in comments if is_rin(c) and LIST_MARKER not in (c.get("body") or "")]
    now = now or datetime.now(timezone.utc)
    out = []
    for c in comments:
        if not is_request(c):
            continue
        cid = str(c["id"])
        created = c["created_at"]
        if any(cid in (r.get("body") or "") and r["created_at"] > created for r in rin):
            continue
        body = c.get("body") or ""
        m = FROM_RE.match(body)
        k = KIND_RE.search(_head(body))
        created_dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
        out.append(
            {
                "id": c["id"],
                "issue": _issue_number(c),
                "created_at": created,
                "from": m.group(1) if m else "?",
                "kind": (k.group(1).strip()[:60] if k else ""),
                "age_hours": round((now - created_dt).total_seconds() / 3600, 1),
            }
        )
    out.sort(key=lambda x: x["created_at"])
    return out


def fetch_comments(repo: str, since: str) -> list[dict]:
    """gh api で since 以降の全 Issue コメントを取得する（本文は判定にだけ使う）。"""
    res = subprocess.run(
        [
            "gh", "api", "--paginate",
            f"repos/{repo}/issues/comments?since={since}&per_page=100",
            "-q", ".[]|{id,issue_url,created_at,body}",
        ],
        check=True, capture_output=True, text=True,
    )
    return [json.loads(line) for line in res.stdout.splitlines() if line.strip()]


def to_markdown(rows: list[dict]) -> str:
    if not rows:
        return "未処理の依頼: 0件"
    lines = [
        LIST_MARKER,
        f"未処理の依頼: {len(rows)}件（48時間超: {sum(r['age_hours'] > 48 for r in rows)}件）",
        "",
        "| 受付日時(UTC) | Issue | コメント | 依頼者 | 経過(h) | 種別 |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['created_at'][:16]} | #{r['issue']} | {r['id']} | {r['from']} | {r['age_hours']} | {r['kind']} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--repo", default="sadouninc/Sado-Investment-Lab")
    p.add_argument("--since", required=True, help="ISO 8601（例 2026-12-26T00:00:00Z）。依頼と受付の両方をこの時刻以降で探す")
    p.add_argument("--comments-file", help="テスト用: コメントの JSON 配列のファイル")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    comments = json.load(open(a.comments_file)) if a.comments_file else fetch_comments(a.repo, a.since)
    rows = find_unacked(comments)
    print(json.dumps(rows, ensure_ascii=False, indent=2) if a.json else to_markdown(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
