"""#1687（#1677 S3）: 保存済みのコメント一覧から Issue の読込負荷（件数・ページ数・文字数）を数える。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1687（🎐リン）。入力の形式と出力項目の説明は
``docs/process/ai-read-load.md``。

- 入力: GitHub REST の ``issues/{n}`` と ``issues/{n}/comments`` を1ファイルにまとめた JSON
  ``{"issue": {...}, "comments": [...]}``。``--input`` で1つ以上。
- 出力: ``issue-read-load-v1``（JSON）。既定は標準出力、``--output`` を指定したときだけその1ファイルに書く。
- ``evaluate(sources, per_page, as_of)``: 計算の本体（純関数）。

この計算はネットワークに出ない。取得（API 呼び出し）・日次実行・通知は範囲外。
出力にはコメントの本文・ユーザー名を出さない（件数・文字数・コメント id・日時だけ）。
``estimated_tokens_approx`` は文字数から出した **概算** で、実測のトークン数ではない。
この数え方は broadcast-head の完全照合（TEAM_RULES「Broadcast Read Verification Rule」）の代わりにはならない。
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

OUTPUT_SCHEMA = "issue-read-load-v1"
DOC = "docs/process/ai-read-load.md"

JST = timezone(timedelta(hours=9))

DEFAULT_PER_PAGE = 100
MAX_PER_PAGE = 100  # GitHub REST の per_page の上限

# 概算トークンの係数（ここ1か所）。日本語と英数字・記号が混ざった Issue を想定した粗い目安で、
# 実測のトークン数ではない。モデルやトークナイザで実際の値は変わる。
CHARS_PER_ESTIMATED_TOKEN = 2
ESTIMATE_METHOD = f"ceil(chars / {CHARS_PER_ESTIMATED_TOKEN})"
ESTIMATE_NOTE = "estimated_tokens_approx は文字数からの概算で、実測のトークン数ではない。"

RECENT_WINDOWS_DAYS = (7, 30)

BROADCAST_HEAD_RE = re.compile(r"<!--\s*broadcast-head:\s*comment_id=(\d+)\s+comments=(\d+)\s*-->")

# INVALID の理由コード
INVALID_UNREADABLE = "UNREADABLE"
INVALID_JSON = "INVALID_JSON"
INVALID_NOT_OBJECT = "NOT_OBJECT"
INVALID_MISSING_ISSUE = "MISSING_ISSUE"
INVALID_MISSING_NUMBER = "MISSING_NUMBER"
INVALID_BAD_BODY = "BAD_ISSUE_BODY"
INVALID_MISSING_COMMENTS = "MISSING_COMMENTS"
INVALID_BAD_COMMENT = "BAD_COMMENT"
INVALID_DUPLICATE_NUMBER = "DUPLICATE_ISSUE_NUMBER"


class InputError(ValueError):
    """CLI の引数が使えないとき。"""


class _Invalid(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# --- 小さな道具 -----------------------------------------------------------------------------------


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def text_of(value: Any) -> str:
    """GitHub の body は null のことがある。null は空文字として数える。文字列以外は呼び出し側で弾く。"""
    return "" if value is None else value


def chars(text: str) -> int:
    """文字数 = Unicode のコードポイント数（Python の len）。"""
    return len(text)


def utf8_bytes(text: str) -> int:
    return len(text.encode("utf-8"))


def estimated_tokens(char_count: int) -> int:
    return math.ceil(char_count / CHARS_PER_ESTIMATED_TOKEN)


def parse_aware(value: Any) -> datetime | None:
    """タイムゾーン付きの ISO 8601 だけを受け付ける（GitHub の ``Z`` も可）。"""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None or moment.utcoffset() is None:
        return None
    return moment


def pages(count: int, per_page: int) -> int:
    """コメント一覧のページ数 ``ceil(件数 / per_page)``。0件は 0。"""
    return math.ceil(count / per_page)


def api_calls_with_body(count: int, per_page: int) -> int:
    """本文 ``issues/{n}`` の 1 回 + コメント一覧の呼び出し回数。

    0件でも「空であること」を確かめるためにコメント一覧を 1 回呼ぶので、一覧側は最低 1 回。
    件数が per_page のちょうど倍数のとき、末尾を確かめる空ページの追加呼び出しは数えない
    （Link ヘッダの ``next`` が無ければ終わりと分かるため）。
    """
    return 1 + max(1, pages(count, per_page))


# --- 1ファイルの検査 ---------------------------------------------------------------------------------


def validate(document: Any) -> tuple[int, str, list[dict[str, Any]], Any]:
    """(number, body, comments, issue_comments_field) を返す。形式が違えば _Invalid。"""
    if not isinstance(document, dict):
        raise _Invalid(INVALID_NOT_OBJECT)
    issue = document.get("issue")
    if not isinstance(issue, dict):
        raise _Invalid(INVALID_MISSING_ISSUE)
    number = issue.get("number")
    if not is_int(number) or number <= 0:
        raise _Invalid(INVALID_MISSING_NUMBER)
    body = issue.get("body")
    if body is not None and not isinstance(body, str):
        raise _Invalid(INVALID_BAD_BODY)
    comments = document.get("comments")
    if not isinstance(comments, list):
        raise _Invalid(INVALID_MISSING_COMMENTS)
    parsed: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for comment in comments:
        if not isinstance(comment, dict):
            raise _Invalid(INVALID_BAD_COMMENT)
        comment_id = comment.get("id")
        comment_body = comment.get("body")
        created = parse_aware(comment.get("created_at"))
        if (
            not is_int(comment_id)
            or comment_id in seen_ids
            or (comment_body is not None and not isinstance(comment_body, str))
            or created is None
        ):
            raise _Invalid(INVALID_BAD_COMMENT)
        seen_ids.add(comment_id)
        parsed.append({"id": comment_id, "body": text_of(comment_body), "created_at": created})
    # GitHub の一覧は作成順。保存時に順序が崩れても同じ結果になるよう、作成時刻・id の順に並べ直す。
    parsed.sort(key=lambda c: (c["created_at"], c["id"]))
    return number, text_of(body), parsed, issue.get("comments")


# --- 計算 ----------------------------------------------------------------------------------------


def comment_length_stats(comments: list[dict[str, Any]]) -> dict[str, Any]:
    if not comments:
        return {"max_chars": None, "max_comment_id": None, "median_chars": None}
    lengths = [chars(c["body"]) for c in comments]
    longest = max(comments, key=lambda c: (chars(c["body"]), -c["id"]))  # 同じ長さなら id の小さい方
    median = statistics.median(lengths)
    return {
        "max_chars": max(lengths),
        "max_comment_id": longest["id"],
        "median_chars": int(median) if float(median).is_integer() else median,
    }


def recent_growth(comments: list[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """as_of（JST 日付）を含む直近 N 日（as_of−(N−1) 〜 as_of）に作られたコメントの件数と文字数。

    as_of より後の日付のコメントはどの窓にも入れず ``after_as_of`` に件数だけ出す。
    """
    result: dict[str, Any] = {}
    for days in RECENT_WINDOWS_DAYS:
        start = as_of - timedelta(days=days - 1)
        window = [c for c in comments if start <= c["created_at"].astimezone(JST).date() <= as_of]
        result[f"last_{days}d"] = {
            "from_jst": start.isoformat(),
            "to_jst": as_of.isoformat(),
            "comments": len(window),
            "chars": sum(chars(c["body"]) for c in window),
        }
    result["after_as_of"] = sum(1 for c in comments if c["created_at"].astimezone(JST).date() > as_of)
    return result


def broadcast_head(body: str, comments: list[dict[str, Any]]) -> dict[str, Any]:
    markers = BROADCAST_HEAD_RE.findall(body)
    if not markers:
        return {"status": "ABSENT"}
    head_id, declared = int(markers[0][0]), int(markers[0][1])
    result: dict[str, Any] = {
        "comment_id": head_id,
        "declared_comments": declared,
        "actual_comments": len(comments),
        "count_check": "MATCH" if declared == len(comments) else "MISMATCH",
        "markers_found": len(markers),
    }
    position = next((i for i, c in enumerate(comments, start=1) if c["id"] == head_id), None)
    if position is None:
        result.update({"status": "NOT_FOUND", "position": None, "after_head": None})
        return result
    after = comments[position:]
    result.update(
        {
            "status": "FOUND",
            "position": position,  # 1 始まり。作成順で何番目か
            "after_head": {"comments": len(after), "chars": sum(chars(c["body"]) for c in after)},
        }
    )
    return result


def evaluate_issue(
    number: int,
    body: str,
    comments: list[dict[str, Any]],
    issue_comments_field: Any,
    per_page: int,
    as_of: date,
) -> dict[str, Any]:
    count = len(comments)
    body_chars, body_bytes = chars(body), utf8_bytes(body)
    comments_chars = sum(chars(c["body"]) for c in comments)
    comments_bytes = sum(utf8_bytes(c["body"]) for c in comments)
    if is_int(issue_comments_field):
        field_check = "MATCH" if issue_comments_field == count else "MISMATCH"
    else:
        field_check = "UNKNOWN"
    return {
        "number": number,
        "comments": count,
        "issue_comments_field": issue_comments_field if is_int(issue_comments_field) else None,
        "issue_comments_field_check": field_check,
        "pages_at_per_page": pages(count, per_page),
        "api_calls_with_body": api_calls_with_body(count, per_page),
        "body_chars": body_chars,
        "comments_chars": comments_chars,
        "total_chars": body_chars + comments_chars,
        "total_bytes_utf8": body_bytes + comments_bytes,
        "estimated_tokens_approx": estimated_tokens(body_chars + comments_chars),
        "comment_length": comment_length_stats(comments),
        "recent": recent_growth(comments, as_of),
        "broadcast_head": broadcast_head(body, comments),
    }


def evaluate(sources: list[tuple[str, Any]], per_page: int, as_of: date) -> dict[str, Any]:
    """sources: (表示名, 読み込んだ JSON か _Invalid の理由コード) の並び。"""
    if not is_int(per_page) or not 1 <= per_page <= MAX_PER_PAGE:
        raise InputError(f"per_page は 1〜{MAX_PER_PAGE} の整数で指定してください")
    issues: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    seen_numbers: set[int] = set()
    for name, document in sources:
        try:
            if isinstance(document, _Invalid):
                raise document
            number, body, comments, field = validate(document)
            if number in seen_numbers:
                raise _Invalid(INVALID_DUPLICATE_NUMBER)
        except _Invalid as exc:
            invalid.append({"source": name, "status": "INVALID", "reason": exc.code})
            continue
        seen_numbers.add(number)
        result = evaluate_issue(number, body, comments, field, per_page, as_of)
        result["source"] = name
        issues.append(result)

    ranking = sorted(issues, key=lambda r: (-r["total_chars"], r["number"]))
    total_chars = sum(r["total_chars"] for r in issues)
    return {
        "schema": OUTPUT_SCHEMA,
        "doc": DOC,
        "as_of_jst": as_of.isoformat(),
        "per_page": per_page,
        "estimate": {
            "chars_per_estimated_token": CHARS_PER_ESTIMATED_TOKEN,
            "method": ESTIMATE_METHOD,
            "note": ESTIMATE_NOTE,
        },
        "counts": {"input_files": len(sources), "valid": len(issues), "invalid": len(invalid)},
        "totals": {
            "issues": len(issues),
            "comments": sum(r["comments"] for r in issues),
            "pages_at_per_page": sum(r["pages_at_per_page"] for r in issues),
            "api_calls_with_body": sum(r["api_calls_with_body"] for r in issues),
            "total_chars": total_chars,
            "total_bytes_utf8": sum(r["total_bytes_utf8"] for r in issues),
            "estimated_tokens_approx": estimated_tokens(total_chars),
        },
        "heaviest_first": [
            {"number": r["number"], "total_chars": r["total_chars"], "comments": r["comments"]} for r in ranking
        ],
        "issues": ranking,
        "invalid": invalid,
        "note": ESTIMATE_NOTE + " broadcast-head の完全照合（TEAM_RULES）の代わりにはならない。",
    }


# --- CLI ------------------------------------------------------------------------------------------


def load_source(path: str) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return _Invalid(INVALID_UNREADABLE)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return _Invalid(INVALID_JSON)


def parse_as_of(value: str | None) -> date:
    if value is None:
        return datetime.now(JST).date()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise InputError("--as-of は YYYY-MM-DD（JST の日付）で指定してください") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="保存済みの Issue 本文とコメント一覧から読込負荷（件数・ページ数・文字数）を数える（読み取り専用）"
    )
    parser.add_argument(
        "--input",
        action="append",
        required=True,
        help='{"issue": {...}, "comments": [...]} の JSON ファイル。複数指定可',
    )
    parser.add_argument("--per-page", type=int, default=DEFAULT_PER_PAGE, help="コメント一覧の per_page（既定 100）")
    parser.add_argument("--as-of", help="直近 7/30 日の基準日（JST の YYYY-MM-DD）。省略時は今日（JST）")
    parser.add_argument("--output", help="出力先ファイル。省略時は標準出力")
    args = parser.parse_args(argv)

    try:
        as_of = parse_as_of(args.as_of)
        # 出力にはファイル名だけを出す（手元のディレクトリ構成を出さない）。
        sources = [(Path(path).name, load_source(path)) for path in args.input]
        result = evaluate(sources, args.per_page, as_of)
    except InputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    if result["counts"]["valid"] == 0:
        print("ERROR: すべての入力が INVALID でした", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
