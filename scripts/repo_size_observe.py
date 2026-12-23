"""#1709（#1677 S6）: 保存済みの GitHub API 応答から容量の観測1件を作り、観測履歴に追記した文書を出す。

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract #1709（🎐リン）。契約の説明は
``docs/process/repo-health-budget.md`` の「観測の作成（S6）」。

- 入力: ``GET /repos/{owner}/{repo}`` の応答を保存した JSON（``--response``）か、取得失敗の事実（``--fetch-status``）。
  任意で既存の ``repo-size-observations-v1``（``--history``）。
- 出力: ``repo-size-observations-v1``（JSON）。既定は標準出力、``--output`` を指定したときだけその1ファイルに書く
  （同じディレクトリの一時ファイル＋``os.replace``。書けなければ ``output_unwritable`` で終了コード 2。#1711）。
- ``build_observation(...)`` と ``append_observation(...)``: 本体（純関数）。

ネットワークに出ない。API の呼び出し・保存先・日次実行・通知は後続 slice の範囲。
取得の失敗も「観測した結果」として ``size_kb: null`` で残し、0 や「変化なし」に見せない。
標準エラーには理由コードだけを出し、repo 名や応答の値は出さない。投資判断・売買推奨ではない。
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

try:  # python3 scripts/repo_size_observe.py と from scripts import ... の両方で動かす
    from scripts import repo_size_budget as rsb
except ImportError:  # pragma: no cover - スクリプトとして直接実行したとき
    import repo_size_budget as rsb  # type: ignore[no-redef]

SOURCE = "github_api_repos_size"
FAILURE_STATUSES = ("FETCH_FAILED", "FORBIDDEN")
EXIT_USAGE = 2


class ObserveError(ValueError):
    """何も書かずに終了コード 2 で止めるとき。``code`` は理由コード（入力の値を含めない）。"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# --- 応答の読み取り ----------------------------------------------------------------------------------


def read_response(path: str) -> tuple[Any, str | None]:
    """保存済み応答を読む。(中身, None) か (None, 理由コード)。理由は unreadable / invalid_json。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, "unreadable"
    try:
        return json.loads(text), None
    except json.JSONDecodeError:
        return None, "invalid_json"


def _is_size(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def observation(repo: str, observed_at: str, size_kb: int | None, status: str) -> dict[str, Any]:
    """観測1件。出力には必ずこの5項目だけを入れる（応答の他の値を持ち込まない）。"""
    return {
        "repo": repo,
        "observed_at": observed_at,
        "size_kb": size_kb,
        "status": status,
        "source": SOURCE,
    }


def build_observation(
    repo: str,
    observed_at: str,
    response: Any = None,
    response_error: str | None = None,
    fetch_status: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    """観測1件と、取得失敗として残したときの理由コード（OK なら None）を返す。

    ``repo`` は許可リストで照合済みの表記。応答の ``full_name`` が別の repo を指していれば
    ``ObserveError("full_name_mismatch")``（取り違え防止）。容量を OK として記録するときは
    ``full_name`` が無い・文字列でない応答も照合できないので ``ObserveError("missing_full_name")``。
    """
    if fetch_status is not None:
        if fetch_status not in FAILURE_STATUSES:
            raise ObserveError("invalid_fetch_status")
        return observation(repo, observed_at, None, fetch_status), None
    if response_error is not None:
        return observation(repo, observed_at, None, "FETCH_FAILED"), response_error
    if not isinstance(response, dict):
        return observation(repo, observed_at, None, "FETCH_FAILED"), "not_an_object"

    full_name = response.get("full_name")
    if isinstance(full_name, str) and full_name.lower() != repo.lower():
        raise ObserveError("full_name_mismatch")

    if "size" not in response:
        return observation(repo, observed_at, None, "FETCH_FAILED"), "missing_size"
    size = response.get("size")
    if not _is_size(size):
        return observation(repo, observed_at, None, "FETCH_FAILED"), "invalid_size"
    if not isinstance(full_name, str):
        # 容量の値はあるが、どの repo の応答か確かめられない。記録しない（取り違え防止、fail-closed）。
        raise ObserveError("missing_full_name")
    return observation(repo, observed_at, size, rsb.STATUS_OK), None


# --- 履歴への追記 -------------------------------------------------------------------------------------


def load_history(path: str) -> dict[str, Any]:
    """既存の履歴を読む。壊れていれば ObserveError（上書きしないため、何も書かずに止める）。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ObserveError("history_unreadable") from exc
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ObserveError("history_invalid_json") from exc
    validate_history(document)
    return document


def validate_history(document: Any) -> None:
    if not isinstance(document, dict) or document.get("schema") != rsb.INPUT_SCHEMA:
        raise ObserveError("history_wrong_schema")
    if not isinstance(document.get("observations"), list):
        raise ObserveError("history_observations_not_array")


def _same_observation(existing: Any, new: dict[str, Any]) -> bool:
    """同じ repo（大文字小文字を無視）・同じ時刻（表記は違ってもよい）の観測か。不正な要素は一致としない。"""
    if not isinstance(existing, dict):
        return False
    repo = existing.get("repo")
    if not isinstance(repo, str) or repo.lower() != new["repo"].lower():
        return False
    moment = rsb.parse_aware(existing.get("observed_at"))
    return moment is not None and moment == rsb.parse_aware(new["observed_at"])


def append_observation(history: dict[str, Any] | None, new: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """履歴に新しい観測を足した文書と、足したかどうかを返す。既存の観測の並び・値は変えない。"""
    if history is None:
        return {"schema": rsb.INPUT_SCHEMA, "observations": [new]}, True
    validate_history(history)
    observations = list(history["observations"])
    if any(_same_observation(item, new) for item in observations):
        return {**history, "observations": observations}, False
    return {**history, "observations": observations + [new]}, True


# --- CLI ------------------------------------------------------------------------------------------


def _current_umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def _output_mode(target: Path) -> int:
    """置き換え後の権限。既存ファイルがあればその権限ビット、無ければ ``0o666 & ~umask``。

    ``target`` がシンボリックリンクなら ``ObserveError("output_unwritable")``（リンクを使わない前提。fail closed）。
    """
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        return 0o666 & ~_current_umask()
    except OSError as exc:
        raise ObserveError("output_unwritable") from exc
    if stat.S_ISLNK(info.st_mode):
        raise ObserveError("output_unwritable")
    return stat.S_IMODE(info.st_mode)


def write_atomic(path: str, text: str) -> None:
    """``path`` と同じディレクトリの一時ファイルに書き、``fsync`` してから ``os.replace`` で置き換える。

    - 置き換え後の権限: 既存ファイルの権限ビットを保つ。無ければ ``0o666 & ~umask``（通常 0644）。
    - ``path`` がシンボリックリンクなら、置き換えずに ``ObserveError("output_unwritable")``（リンクもリンク先も変えない）。
    - 途中で失敗したとき（書き込み・``fsync``・``chmod``・置き換え）は一時ファイルを消して
      ``ObserveError("output_unwritable")``。元のファイル（``--history`` と同じパスの履歴を含む）はそのまま残る。
    """
    target = Path(path)
    mode = _output_mode(target)
    tmp_name: str | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, target)
        tmp_name = None
    except OSError as exc:
        raise ObserveError("output_unwritable") from exc
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _fail(code: str) -> int:
    print(f"ERROR: {code}", file=sys.stderr)
    return EXIT_USAGE


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="保存済みの GitHub API 応答から容量の観測1件を作り、観測履歴に追記した文書を出す（ネットワークに出ない）"
    )
    parser.add_argument("--repo", required=True, help="観測する repo（owner/name）。許可リストにあるものだけ")
    parser.add_argument("--observed-at", required=True, help="観測時刻（タイムゾーン付き ISO 8601）")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--response", help="GET /repos/{owner}/{repo} の応答を保存した JSON ファイル")
    source.add_argument("--fetch-status", choices=FAILURE_STATUSES, help="取得に失敗したときの状態")
    parser.add_argument("--history", help=f"既存の {rsb.INPUT_SCHEMA}。省略時は新しい文書を作る")
    parser.add_argument(
        "--allow-repo",
        action="append",
        dest="allow_repos",
        help="観測してよい repo（owner/name）。複数指定可。省略時は repo_size_budget の既定の許可リスト",
    )
    parser.add_argument("--output", help="出力先ファイル。省略時は標準出力")
    args = parser.parse_args(argv)

    observed_at = args.observed_at.strip()
    if rsb.parse_aware(observed_at) is None:
        return _fail("invalid_observed_at")

    allowed_list = tuple(args.allow_repos) if args.allow_repos else rsb.DEFAULT_ALLOWED_REPOS
    if not all(rsb.REPO_RE.fullmatch(repo) for repo in allowed_list):
        return _fail("invalid_allow_repo")
    allowed = {repo.lower(): repo for repo in allowed_list}
    canonical = allowed.get(args.repo.lower()) if rsb.REPO_RE.fullmatch(args.repo) else None
    if canonical is None:
        return _fail("repo_not_allowed")

    try:
        history = load_history(args.history) if args.history else None
        if args.fetch_status is not None:
            new, reason = build_observation(canonical, observed_at, fetch_status=args.fetch_status)
        else:
            response, error = read_response(args.response)
            new, reason = build_observation(canonical, observed_at, response=response, response_error=error)
        document, added = append_observation(history, new)
    except ObserveError as exc:
        return _fail(exc.code)

    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        try:
            write_atomic(args.output, text)
        except ObserveError as exc:
            return _fail(exc.code)

    if reason is not None:
        print(f"FETCH_FAILED: {reason}", file=sys.stderr)
    if not added:
        print("SKIPPED: already_observed", file=sys.stderr)
    if not args.output:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
