"""#1685（#1677 S2）: 現行ツリー（ある commit のファイル一覧）の大きさの内訳を出す。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1685（🎐リン）。説明は ``docs/process/repo-health-budget.md`` の
「現行ツリーの内訳」節。

- 測るもの: ``--ref`` の commit が指すツリーの blob のバイト数（``current_tree_blob_bytes``）。
  GitHub API の ``size``（#1681 ``repo_size_budget.py``）や Git 全履歴の大きさとは **別の測定量**。
- 作業ツリーの未 commit ファイルは数えない。submodule（commit エントリ）はサイズ不明として件数だけ数える。
- 出力: ``repo-tree-breakdown-v1``（JSON）。既定は標準出力、``--output`` を指定したときだけその1ファイルに書く。

ネットワークに出ない（ローカルの ``git`` を読み取りだけで呼ぶ）。ファイルの削除・移動・履歴の書き換えはしない。
非公開 repo に対して実行した結果を公開側に保存・コミットしない。投資判断・売買推奨ではない。
"""
from __future__ import annotations

import argparse
import json
import posixpath
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

OUTPUT_SCHEMA = "repo-tree-breakdown-v1"
MEASURED_QUANTITY = "current_tree_blob_bytes"
DOC = "docs/process/repo-health-budget.md"
MEASURED_NOTE = (
    "commit が指すツリーの blob のバイト数の合計。GitHub API の size（repo_size_budget.py）や"
    " Git 全履歴の大きさとは別の測定量。作業ツリーの未 commit ファイルは数えない。"
)

BYTES_PER_KIB = 1024
BYTES_PER_MIB = 1024 * 1024

# --- 1ファイルの大きさの目安（ここ1か所）。GitHub の通常 Git の制約に合わせた目安で、課金・強制上限の判定ではない。 ---
SIZE_WARNING_THRESHOLDS: tuple[tuple[str, int], ...] = (
    # (種類, この値を「超える」と該当)。大きい順に判定し、当たった1つだけを付ける。
    ("OVER_100MIB_GIT_LIMIT", 100 * BYTES_PER_MIB),
    ("WARN_OVER_50MIB", 50 * BYTES_PER_MIB),
)
SIZE_WARNING_NOTE = (
    "GitHub の通常 Git で 50MiB 超は警告、100MiB 超は push できない、という制約に合わせた目安。"
    " 課金・強制上限の判定ではない。"
)

ROOT_DIR = "(root)"
NO_EXTENSION = "(none)"
DEFAULT_TOP = 20


# --- 生成物らしいファイルの規則（ここ1か所）。規則に当たらないものを推測で生成物と呼ばない。 -----------------
def _under(prefix: str, suffix: str = "") -> Callable[[str], bool]:
    # ディレクトリ名は大文字小文字を区別し、拡張子は by_extension と同じく小文字にそろえて見る。
    return lambda path: path.startswith(prefix) and path.lower().endswith(suffix)


def _name_suffix(suffix: str) -> Callable[[str], bool]:
    return lambda path: posixpath.basename(path).lower().endswith(suffix)


GENERATED_LIKE_RULES: tuple[tuple[str, Callable[[str], bool]], ...] = (
    # (規則の表記, 判定)。上から順に見て、最初に当たった規則に数える（1ファイルは1回だけ）。
    ("data/**/*.json", _under("data/", ".json")),
    ("*.sqlite", _name_suffix(".sqlite")),
    ("*.db", _name_suffix(".db")),
    ("site/**", _under("site/")),
)


class BreakdownError(RuntimeError):
    """git が無い・ref が無いなど。メッセージにパスや ref の中身を入れない。"""


# --- 小さな道具 -----------------------------------------------------------------------------------


def mib(value: int | float) -> float:
    return round(value / BYTES_PER_MIB, 1)


def size_view(size: int) -> dict[str, Any]:
    return {"bytes": size, "kib": round(size / BYTES_PER_KIB, 1), "mib": mib(size)}


def top_dir(path: str) -> str:
    head, sep, _ = path.partition("/")
    return head if sep else ROOT_DIR


def extension(path: str) -> str:
    """小文字の拡張子（``.json`` など）。拡張子が無い・ドットで始まるだけの名前は ``(none)``。"""
    _, ext = posixpath.splitext(posixpath.basename(path))
    return ext.lower() if ext else NO_EXTENSION


def size_warning_kind(size: int) -> str | None:
    for kind, limit in SIZE_WARNING_THRESHOLDS:
        if size > limit:
            return kind
    return None


def generated_rule(path: str) -> str | None:
    for name, matches in GENERATED_LIKE_RULES:
        if matches(path):
            return name
    return None


# --- git の読み取り -------------------------------------------------------------------------------


def _git(repo_root: str, *args: str) -> bytes:
    try:
        completed = subprocess.run(
            ["git", "-C", repo_root, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
        raise BreakdownError(f"git を実行できません: {type(exc).__name__}") from exc
    if completed.returncode != 0:
        raise BreakdownError("git の読み取りに失敗しました（リポジトリまたは ref が見つかりません）")
    return completed.stdout


def resolve_ref(repo_root: str, ref: str) -> str:
    if not ref or ref.startswith("-"):
        raise BreakdownError("ref が不正です")
    sha = _git(repo_root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}").decode().strip()
    if not sha:
        raise BreakdownError("ref を commit に解決できません")
    return sha


def list_tree(repo_root: str, sha: str) -> list[tuple[str, str, int | None]]:
    """``git ls-tree -r -l -z`` を (type, path, size) の一覧にする。submodule の size は None。"""
    raw = _git(repo_root, "ls-tree", "-r", "-l", "-z", sha)
    entries: list[tuple[str, str, int | None]] = []
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, _, path_bytes = record.partition(b"\t")
        parts = meta.split()
        if len(parts) != 4:
            raise BreakdownError("git ls-tree の出力を読めません")
        _mode, kind, _object, size_text = (p.decode("ascii", errors="replace") for p in parts)
        path = path_bytes.decode("utf-8", errors="replace")
        # ASCII の 0-9 だけを数として読む（"²" のような Unicode の数字は不可）。submodule の "-" は None。
        size = int(size_text) if size_text.isascii() and size_text.isdigit() else None
        if kind == "blob" and size is None:
            # blob の大きさが読めないときは黙って数え落とさず止める（合計を小さく見せない）。
            raise BreakdownError("git ls-tree の出力を読めません")
        entries.append((kind, path, size))
    return entries


# --- 集計 -----------------------------------------------------------------------------------------


def _ranked(groups: dict[str, list[int]], key_name: str) -> list[dict[str, Any]]:
    rows = [{key_name: name, **size_view(total), "files": files} for name, (total, files) in groups.items()]
    rows.sort(key=lambda row: (-row["bytes"], row[key_name]))
    return rows


def breakdown(entries: list[tuple[str, str, int | None]], sha: str, top: int = DEFAULT_TOP) -> dict[str, Any]:
    if top < 1:
        raise BreakdownError("--top は 1 以上にしてください")
    blobs = [(path, size) for kind, path, size in entries if kind == "blob" and size is not None]
    submodules = sum(1 for kind, _, _ in entries if kind == "commit")

    by_dir: dict[str, list[int]] = {}
    by_ext: dict[str, list[int]] = {}
    gen_by_rule: dict[str, list[int]] = {name: [0, 0] for name, _ in GENERATED_LIKE_RULES}
    warnings: list[dict[str, Any]] = []
    for path, size in blobs:
        for groups, key in ((by_dir, top_dir(path)), (by_ext, extension(path))):
            bucket = groups.setdefault(key, [0, 0])
            bucket[0] += size
            bucket[1] += 1
        rule = generated_rule(path)
        if rule is not None:
            gen_by_rule[rule][0] += size
            gen_by_rule[rule][1] += 1
        kind = size_warning_kind(size)
        if kind is not None:
            warnings.append({"kind": kind, "path": path, **size_view(size)})
    warnings.sort(key=lambda w: (-w["bytes"], w["path"]))

    ext_rows = _ranked(by_ext, "extension")
    shown, rest = ext_rows[:top], ext_rows[top:]
    largest = sorted(blobs, key=lambda item: (-item[1], item[0]))[:top]
    total = sum(size for _, size in blobs)
    gen_total = sum(v[0] for v in gen_by_rule.values())
    gen_files = sum(v[1] for v in gen_by_rule.values())

    return {
        "schema": OUTPUT_SCHEMA,
        "doc": DOC,
        "measured_quantity": MEASURED_QUANTITY,
        "measured_note": MEASURED_NOTE,
        "ref": sha,
        "total": size_view(total),
        "file_count": len(blobs),
        "submodule_count": submodules,
        "top": top,
        "by_top_dir": _ranked(by_dir, "dir"),
        "by_extension": {
            "top": shown,
            "other": {
                **size_view(sum(row["bytes"] for row in rest)),
                "files": sum(row["files"] for row in rest),
                "extensions": len(rest),
            },
        },
        "largest_files": [{"path": path, **size_view(size)} for path, size in largest],
        "size_warnings": warnings,
        "size_warning_thresholds": {
            "rules": {kind: size_view(limit) for kind, limit in SIZE_WARNING_THRESHOLDS},
            "note": SIZE_WARNING_NOTE,
        },
        "generated_like": {
            "rules": [name for name, _ in GENERATED_LIKE_RULES],
            **size_view(gen_total),
            "files": gen_files,
            "by_rule": [
                {"rule": name, **size_view(gen_by_rule[name][0]), "files": gen_by_rule[name][1]}
                for name, _ in GENERATED_LIKE_RULES
            ],
            "note": "パスの規則に当たったものだけ。規則に当たらないものを生成物と推測しない。",
        },
        "note": "投資判断・売買推奨ではない。非公開 repo に対して実行した結果を公開側に保存・コミットしない。",
    }


# --- 前回との比較 ---------------------------------------------------------------------------------


def _rows_by(rows: Any, key_name: str) -> dict[str, tuple[int, int]]:
    if not isinstance(rows, list):
        raise ValueError("rows")
    result: dict[str, tuple[int, int]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("row")
        name, size, files = row.get(key_name), row.get("bytes"), row.get("files")
        if not isinstance(name, str) or not _is_count(size) or not _is_count(files):
            raise ValueError("row")
        result[name] = (size, files)
    return result


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _diff_rows(
    current: dict[str, tuple[int, int]],
    previous: dict[str, tuple[int, int]],
    key_name: str,
    previous_has_hidden: bool = False,
    current_has_hidden: bool = False,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in sorted(set(current) | set(previous)):
        cur, prev = current.get(name), previous.get(name)
        if prev is None and previous_has_hidden:
            # 前回は「その他」にまとめられていて値が分からない。0 とみなさない。
            rows.append({key_name: name, "status": "PREVIOUS_UNKNOWN", "current_bytes": cur[0]})
            continue
        if cur is None and current_has_hidden:
            # 今回は「その他」にまとめられていて値が分からない。消えたとみなさない。
            rows.append({key_name: name, "status": "CURRENT_UNKNOWN", "previous_bytes": prev[0]})
            continue
        cur_size, cur_files = cur if cur else (0, 0)
        prev_size, prev_files = prev if prev else (0, 0)
        change = cur_size - prev_size
        rows.append(
            {
                key_name: name,
                "status": "ADDED" if prev is None else ("REMOVED" if cur is None else "OK"),
                "change": {"bytes": change, "mib": mib(change)},
                "files_change": cur_files - prev_files,
                "current_bytes": cur_size,
                "previous_bytes": prev_size,
            }
        )
    rows.sort(key=lambda row: ("change" not in row, -row.get("change", {}).get("bytes", 0), row[key_name]))
    return rows


def compare(current: dict[str, Any], previous: Any) -> dict[str, Any]:
    """前回の出力との差分。前回が読めない・schema が違う・形が壊れていれば ``INVALID``（本体は出す）。"""
    if previous is None:
        return {"status": "NOT_PROVIDED"}
    try:
        if not isinstance(previous, dict) or previous.get("schema") != OUTPUT_SCHEMA:
            raise ValueError("schema")
        prev_total = previous["total"]["bytes"]
        prev_files = previous["file_count"]
        if not _is_count(prev_total) or not _is_count(prev_files):
            raise ValueError("total")
        prev_dirs = _rows_by(previous["by_top_dir"], "dir")
        prev_ext = _rows_by(previous["by_extension"]["top"], "extension")
        prev_other_files = previous["by_extension"]["other"]["files"]
        if not _is_count(prev_other_files):
            raise ValueError("other")
        prev_ref = previous.get("ref")
        if not isinstance(prev_ref, str):
            raise ValueError("ref")
    except (KeyError, TypeError, ValueError):
        return {"status": "INVALID"}

    change = current["total"]["bytes"] - prev_total
    cur_ext = _rows_by(current["by_extension"]["top"], "extension")
    return {
        "status": "USED",
        "previous_ref": prev_ref,
        "same_ref": prev_ref == current["ref"],
        "total": {"change": {"bytes": change, "mib": mib(change)}, "files_change": current["file_count"] - prev_files},
        "by_top_dir": _diff_rows(_rows_by(current["by_top_dir"], "dir"), prev_dirs, "dir"),
        "by_extension": _diff_rows(
            cur_ext,
            prev_ext,
            "extension",
            previous_has_hidden=prev_other_files > 0,
            current_has_hidden=current["by_extension"]["other"]["files"] > 0,
        ),
        "note": (
            "拡張子の比較は上位 N に出たものだけ確かな値。前回「その他」にまとめられた拡張子は PREVIOUS_UNKNOWN、"
            "今回「その他」にまとめられた拡張子は CURRENT_UNKNOWN（0 や削除とみなさない）。"
        ),
    }


# --- CLI ------------------------------------------------------------------------------------------


def run(repo_root: str, ref: str, top: int = DEFAULT_TOP, previous: Any = None) -> dict[str, Any]:
    sha = resolve_ref(repo_root, ref)
    result = breakdown(list_tree(repo_root, sha), sha, top)
    result["compare"] = compare(result, previous)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="現行ツリー（commit のファイル一覧）の大きさの内訳を出す（読み取り専用）")
    parser.add_argument("--repo-root", default=".", help="git リポジトリの場所（既定 .）")
    parser.add_argument("--ref", default="HEAD", help="commit を指す名前（既定 HEAD）")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help=f"拡張子別・大きいファイルの上位件数（既定 {DEFAULT_TOP}）")
    parser.add_argument("--compare", help=f"前回の出力（{OUTPUT_SCHEMA}）。差分を出す")
    parser.add_argument("--output", help="出力先ファイル。省略時は標準出力")
    args = parser.parse_args(argv)

    previous = None
    if args.compare:
        try:
            previous = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {"schema": "unreadable"}  # 比較は INVALID、本体は出す
    try:
        result = run(args.repo_root, args.ref, args.top, previous)
    except BreakdownError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
