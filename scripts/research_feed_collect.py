"""#1658（#1647 研究速報フィード S1）: Issue コメントに埋め込んだ ``research-feed-v1`` の記録を取り出す抽出器。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1658（🎐リン）。形式と抽出の正本は
``docs/platform/research-feed-v1.md``（§6 がこの抽出器）。

入力は GitHub REST ``issues/{n}/comments`` の応答を**保存した JSON ファイル**だけ。ネットワークは使わない。
どのコメントを載せてよいか（対象 Issue と書き手の印）は、この抽出器では決めない。許可リストは
``--allow`` で渡し、**既定は空（何も載せない）**。

- ``collect(comments, allow, now, merged_prs=None)``: コメントの並びから記録を取り出し、S0 の
  ``build_feed`` に渡した結果に ``collect``（数と除外の理由）を足して返す。
- 除外は推測で直さない。入力の順番に依存しない（同じ入力なら同じ出力）。

``From:`` 行は名乗りであって認証ではない（だれでも同じ行を書ける）。対象 Issue と組み合わせた
運用上の絞り込みにすぎない。投資判断・売買推奨ではない。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

try:  # python3 scripts/research_feed_collect.py でも python3 -m scripts.research_feed_collect でも動かす
    from scripts import research_feed as rf
except ImportError:  # pragma: no cover - scripts/ を直接実行したとき
    import research_feed as rf  # type: ignore[no-redef]

FENCE_INFO = "research-feed-v1"
MAX_BLOCKS_PER_COMMENT = 5
MAX_BODY_BYTES = 64 * 1024
FILLED_FIELDS = ("source_url", "feed_published_at")
FROM_PREFIX = "From: "

ISSUE_URL_RE = re.compile(r"/issues/([1-9][0-9]*)$")
FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")  # CommonMark: 行頭の字下げは3文字まで

REASONS = {
    "malformed_comment": "コメントの形が違う（id・html_url・issue_url・created_at・updated_at・body）",
    "conflicting_comment": "同じコメント ID で内容の違うものが入力にある",
    "too_large": f"本文が {MAX_BODY_BYTES // 1024}KB を超えるコメント",
    "unclosed": "閉じていない research-feed-v1 のブロック",
    "too_many": f"1コメントのブロックが上限 {MAX_BLOCKS_PER_COMMENT} 件を超えた",
    "edited": "編集されたコメント。訂正は新しい revision を新しいコメントで出す",
    "bad_json": "JSON として読めない",
    "not_object": "JSON オブジェクトではない",
    "filled_field": "抽出器が埋める項目（source_url・feed_published_at）が記録に書かれている",
}


class AllowListError(ValueError):
    """許可リストの形が違う。"""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_allow(data: Any) -> tuple[frozenset[int], tuple[str, ...]]:
    """``{"issues": [整数…], "from_markers": ["[RUNTIME_ID]"…]}`` を読む。``None`` は空。"""
    if data is None:
        return frozenset(), ()
    if not isinstance(data, dict) or set(data) - {"issues", "from_markers"}:
        raise AllowListError("許可リストは issues と from_markers だけを持つ JSON オブジェクトにする")
    issues = data.get("issues", [])
    markers = data.get("from_markers", [])
    if not isinstance(issues, list) or not all(_is_int(n) and n > 0 for n in issues):
        raise AllowListError("issues は 1 以上の整数の配列にする")
    if not isinstance(markers, list) or not all(isinstance(m, str) and m.strip() for m in markers):
        raise AllowListError("from_markers は空でない文字列の配列にする")
    return frozenset(issues), tuple(markers)


def issue_number(comment: Any) -> int | None:
    if not isinstance(comment, dict) or not isinstance(comment.get("issue_url"), str):
        return None
    m = ISSUE_URL_RE.search(comment["issue_url"])
    return int(m.group(1)) if m else None


def from_line_matches(body: str, markers: tuple[str, ...]) -> bool:
    """本文の最初の空でない行が ``From: `` で始まり、印のどれかを含むか。"""
    for line in body.splitlines():
        if line.strip():
            return line.startswith(FROM_PREFIX) and any(m in line for m in markers)
    return False


def _comment_ok(comment: dict[str, Any]) -> bool:
    return (
        _is_int(comment.get("id"))
        and isinstance(comment.get("html_url"), str)
        and comment["html_url"].startswith("https://")
        and isinstance(comment.get("body"), str)
        and rf.parse_datetime(comment.get("created_at")) is not None
        and rf.parse_datetime(comment.get("updated_at")) is not None
    )


def extract_blocks(body: str) -> tuple[list[str], bool]:
    """``research-feed-v1`` のフェンス付きコードブロックの中身を順に返す。2つ目は閉じていないブロックの有無。

    情報文字列がちょうど ``research-feed-v1`` のバッククォートのフェンスだけを拾う。ほかのフェンス
    （``json`` など、チルダのフェンスを含む）の中は読み飛ばす（入れ子の中の同じ書き方は拾わない）。
    """
    blocks: list[str] = []
    lines = body.splitlines()
    i = 0
    while i < len(lines):
        m = FENCE_OPEN_RE.match(lines[i])
        if not m:
            i += 1
            continue
        fence, info = m.group(1), m.group(2).strip()
        char, size = fence[0], len(fence)
        if char == "`" and "`" in info:  # CommonMark: バッククォートのフェンスの情報文字列に ` は入らない
            i += 1
            continue
        close = re.compile("^ {0,3}" + re.escape(char) + "{" + str(size) + r",}\s*$")
        j = i + 1
        while j < len(lines) and not close.match(lines[j]):
            j += 1
        target = char == "`" and info == FENCE_INFO
        if j >= len(lines):
            return blocks, target
        if target:
            blocks.append("\n".join(lines[i + 1 : j]))
        i = j + 1
    return blocks, False


def _identity(record: Any) -> tuple[str | None, int | None]:
    if not isinstance(record, dict):
        return None, None
    rid = record.get("research_id")
    rev = record.get("revision")
    return (rid if isinstance(rid, str) else None, rev if _is_int(rev) else None)


def _canonical_comment(comment: dict[str, Any]) -> str:
    keys = ("id", "html_url", "issue_url", "created_at", "updated_at", "body")
    return json.dumps({k: comment.get(k) for k in keys}, ensure_ascii=False, sort_keys=True)


def collect(
    comments: list[Any],
    allow: Any,
    now: datetime,
    *,
    merged_prs: set[int] | None = None,
) -> dict[str, Any]:
    """コメントの並びから記録を取り出して read model を作る（入力の順番に依存しない）。"""
    issues, markers = parse_allow(allow)
    rejected: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    blocks_found = 0
    skipped = 0

    def reject(comment: dict[str, Any] | None, reason: str, record: Any = None, block: int | None = None) -> None:
        rid, rev = _identity(record)
        row: dict[str, Any] = {
            "comment_id": comment.get("id") if isinstance(comment, dict) and _is_int(comment.get("id")) else None,
            "comment_url": comment.get("html_url") if isinstance(comment, dict) and isinstance(comment.get("html_url"), str) else None,
            "reason": REASONS[reason],
        }
        if block is not None:
            row["block"] = block
        if rid is not None:
            row["research_id"] = rid
            row["revision"] = rev
        rejected.append(row)

    # 同じ ID のコメントは1件にまとめる（ページの重なり）。内容が違えば決められないので除外する。
    by_id: dict[int, dict[str, dict[str, Any]]] = {}
    malformed: list[Any] = []
    for comment in comments:
        if isinstance(comment, dict) and _is_int(comment.get("id")):
            by_id.setdefault(comment["id"], {})[_canonical_comment(comment)] = comment
        else:
            malformed.append(comment)
    seen = len(by_id) + len(malformed)

    for comment in malformed:
        number = issue_number(comment)
        if number in issues:  # 対象 Issue のものだけ理由を残す。それ以外は数えて飛ばす
            reject(comment if isinstance(comment, dict) else None, "malformed_comment")
        else:
            skipped += 1

    def targeted(comment: dict[str, Any]) -> bool:
        body = comment.get("body")
        return issue_number(comment) in issues and isinstance(body, str) and from_line_matches(body, markers)

    for comment_id in sorted(by_id):
        variants = by_id[comment_id]
        comment = variants[min(variants)]
        # 食い違いは対象の判定より先に見る（どれか1つの版でも対象なら理由を残す。❤️レイ P3-2）。
        if len(variants) > 1 and any(targeted(v) for v in variants.values()):
            reject(next(v for _, v in sorted(variants.items()) if targeted(v)), "conflicting_comment")
            continue
        number = issue_number(comment)
        body = comment.get("body")
        if not targeted(comment):
            if number in issues and not isinstance(body, str):
                reject(comment, "malformed_comment")
            else:
                skipped += 1
            continue
        if not _comment_ok(comment):
            reject(comment, "malformed_comment")
            continue
        if len(body.encode("utf-8")) > MAX_BODY_BYTES:
            reject(comment, "too_large")
            continue
        blocks, unclosed = extract_blocks(body)
        blocks_found += len(blocks)
        if unclosed:
            reject(comment, "unclosed")
        edited = comment["created_at"] != comment["updated_at"]
        for index, text in enumerate(blocks):
            # 読めれば research_id・revision を除外の行に残す（表の版の注意に使う）。理由は次の順で1つ。
            try:
                record = json.loads(text)
                parsed = True
            except (ValueError, RecursionError):  # JSONDecodeError・桁の多すぎる整数・深すぎる入れ子
                record, parsed = None, False
            if index >= MAX_BLOCKS_PER_COMMENT:
                bad: str | None = "too_many"
            elif edited:
                bad = "edited"
            elif not parsed:
                bad = "bad_json"
            elif not isinstance(record, dict):
                bad = "not_object"
            elif any(k in record for k in FILLED_FIELDS):
                bad = "filled_field"
            else:
                bad = None
            if bad is not None:
                reject(comment, bad, record, index)
                continue
            entry = dict(record)
            entry["source_url"] = comment["html_url"]
            entry["feed_published_at"] = comment["created_at"]
            entries.append(entry)

    feed = rf.build_feed(entries, now, merged_prs=merged_prs)
    # 抽出の段階で落ちた記録も、表に出した版の注意に反映する（S0 の rejected と同じ考え方）。
    for item in feed["items"]:
        for warning in rf.rejection_warnings(item, rejected, where="collect.blocks_rejected"):
            if warning not in item["warnings"]:
                item["warnings"].append(warning)
    # comment_id の無い行どうしも入力の順番に依存しないよう comment_url でも並べる（❤️レイ P3-1）。
    rejected.sort(key=lambda r: (r["comment_id"] is None, r["comment_id"] or 0, r["comment_url"] or "",
                                 r.get("block", -1), r["reason"]))
    feed["collect"] = {
        "comments_seen": seen,
        "skipped_not_allowed": skipped,
        "blocks_found": blocks_found,
        "blocks_rejected": rejected,
    }
    return feed


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue コメントの research-feed-v1 の記録を取り出して read model を作る")
    parser.add_argument("--comments", nargs="+", required=True, type=Path, help="GitHub REST issues/{n}/comments の応答を保存した JSON（配列）")
    parser.add_argument("--allow", type=Path, help='許可リスト {"issues": […], "from_markers": […]}。省略時は何も載せない')
    parser.add_argument("--now", required=True, help="基準時刻（タイムゾーン付き ISO 8601）")
    parser.add_argument("--merged-prs", type=Path, help="merge 済み PR 番号の配列（verified の正式証跡の確認に使う）")
    parser.add_argument("--output", type=Path, help="省略時は標準出力")
    args = parser.parse_args(argv)
    now = rf.parse_datetime(args.now)
    if now is None:
        print("--now はタイムゾーン付きの ISO 8601 日時にする", file=sys.stderr)
        return 2
    try:
        comments: list[Any] = []
        for path in args.comments:
            data = _read_json(path)
            if not isinstance(data, list):
                print(f"コメントのファイルは配列にする: {path}", file=sys.stderr)
                return 2
            comments.extend(data)
        allow = _read_json(args.allow) if args.allow else None
        merged: set[int] | None = None
        if args.merged_prs:
            raw = _read_json(args.merged_prs)
            if not isinstance(raw, list) or not all(_is_int(n) and n > 0 for n in raw):
                print("--merged-prs は 1 以上の整数の配列にする", file=sys.stderr)
                return 2
            merged = set(raw)
        feed = collect(comments, allow, now, merged_prs=merged)
    except (OSError, json.JSONDecodeError, AllowListError) as exc:
        print(f"読めない: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(feed, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
