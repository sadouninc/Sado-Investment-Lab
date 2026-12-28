"""#1816（#1647 研究速報フィード S3）: 研究速報を公開のたびに取得して /research-feed/ を作る。

担当: 🪐ソラ（SORA_SCHEDULED）
種別: Implementation（#1816、🎐リン handoff 8114128343）

publish-site の build job から1回だけ呼ぶ。手順は次の3つで、既存の S0〜S2 をそのまま使う。

1. 許可リスト（``data/config/research-feed-allow.json``）の Issue のコメントを GitHub REST
   ``issues/{n}/comments`` から**全ページ**取得する（読み取りだけ。``GITHUB_TOKEN`` を使う）。
2. ``scripts/research_feed_collect.py`` の ``collect`` で read model を作り、``--output`` に書く
   （workspace の一時ファイル。read model はコミットしない）。
3. ``.github/pages/build_research_feed.py`` の ``build`` で ``/research-feed/`` を作る。

守ること:

* **取得・抽出の失敗で build を落とさない。** 失敗したら read model は作らず、画面は S2 の
  「速報を読み込めませんでした（理由）」の状態にする（理由は取得の失敗の内容）。終了コードは 0。
* 取得は許可リストの Issue だけ。書き込みはしない。コメント本文をシェルに渡さない。
* ページが途中で切れたまま「全件」として扱わない（上限 ``MAX_PAGES`` を超えたら失敗にする）。
* 画面には生成時刻（この実行の時刻）を出す。失敗のときも出す。
* **除外した記録を実行画面に出す**（#1853）。除外ごとに ``research_id``・版・理由を注釈（``::warning::``）と
  ジョブの要約（``GITHUB_STEP_SUMMARY`` があるときだけ）に出す。記録の中身（要約・仮説・URL）は出さず、
  公開画面・read model・抽出の規則は変えない。
* **書き手を確かめる**（❤️レイ P1-1）。``From:`` の名乗りは認証ではないため、``author_association`` が
  ``TRUSTED_ASSOCIATIONS``（repo の OWNER・MEMBER・COLLABORATOR）のコメントだけを抽出に渡す。外部の
  アカウントのコメントは名乗りが一致しても載せない（件数だけ ``untrusted_skipped`` に数える）。

速報は担当の第一報で、レビュー前の内容を含む。投資判断・売買推奨ではない。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

try:  # python3 scripts/research_feed_fetch.py でも python3 -m scripts.research_feed_fetch でも動かす
    from scripts import research_feed_collect as rfc
except ModuleNotFoundError:  # pragma: no cover - 直接実行
    import research_feed_collect as rfc  # type: ignore[no-redef]

ROOT = Path(__file__).resolve().parents[1]
ALLOW_FILE = ROOT / "data" / "config" / "research-feed-allow.json"
BUILDER = ROOT / ".github" / "pages" / "build_research_feed.py"
SITE_DIR = ROOT / "site-src" / "research-feed"

PER_PAGE = 100
# 抽出に渡してよい書き手（GitHub の author_association）。外部の書き手のなりすまし掲載を防ぐ（❤️レイ P1-1）。
# workflow の build if: / concurrency の条件と同じ集合にする（tests/test_research_feed_publish.py で固定）。
TRUSTED_ASSOCIATIONS = ("OWNER", "MEMBER", "COLLABORATOR")
MAX_PAGES = 50  # 1 Issue あたり 5,000 件まで。超えたら切れたまま出さずに失敗にする
TIMEOUT_SECONDS = 20

# 取得関数: URL とヘッダーを受け取り、(HTTP ステータス, 本文のバイト列) を返す。テストで差し替える。
Fetcher = Callable[[str, dict[str, str]], tuple[int, bytes]]


class FetchError(RuntimeError):
    """コメントを全件取得できなかった（画面は「読み込めません」にする）。"""


def _load_builder():
    # 画面の生成器が読めないのはコードの不備（取得の失敗ではない）。「読み込めません」の画面も
    # この生成器で作るため、ここは握りつぶさずに止める。
    spec = importlib.util.spec_from_file_location("build_research_feed", BUILDER)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"画面の生成器を読み込めない: {BUILDER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def urllib_fetch(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - https の API だけ
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""


def fetch_issue_comments(
    issue: int,
    *,
    repo: str,
    token: str,
    api_url: str = "https://api.github.com",
    fetcher: Fetcher = urllib_fetch,
) -> list[Any]:
    """1つの Issue のコメントを全ページ取得する。1ページでも失敗したら ``FetchError``。"""
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "sado-investment-lab-research-feed",
    }
    comments: list[Any] = []
    for page in range(1, MAX_PAGES + 1):
        url = f"{api_url.rstrip('/')}/repos/{repo}/issues/{issue}/comments?per_page={PER_PAGE}&page={page}"
        try:
            status, body = fetcher(url, headers)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FetchError(f"#{issue} のコメントを取得できない（{type(exc).__name__}）") from exc
        if status != 200:
            raise FetchError(f"#{issue} のコメントを取得できない（HTTP {status}）")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FetchError(f"#{issue} のコメントの応答が JSON ではない") from exc
        if not isinstance(data, list):
            raise FetchError(f"#{issue} のコメントの応答が配列ではない")
        comments.extend(data)
        if len(data) < PER_PAGE:
            return comments
    raise FetchError(f"#{issue} のコメントが {MAX_PAGES} ページを超えた（途中で切れたまま出さない）")


def is_trusted(comment: Any) -> bool:
    """書き手が repo の OWNER・MEMBER・COLLABORATOR のコメントか。形が違うものも信頼しない。"""
    return isinstance(comment, dict) and comment.get("author_association") in TRUSTED_ASSOCIATIONS


# --- #1853: 除外した記録を実行画面（注釈・ジョブの要約）に出す ------------------------------
# 出すのは research_id・版・理由（抽出器の定型文）・件数だけ。要約・仮説・URL など記録の中身は出さない。
UNKNOWN_LABEL = "不明"
MAX_ANNOTATION_VALUE = 200  # 1つの値の上限（注釈の行を読める長さに保つ）
# 理由の定型文の末尾に入る値の repr（例 「…にする: 'https://…'」「…: ['https://…']」「…: {'u': …}」）。
# 値が文字列・リスト・辞書・タプルのどれでも、記録の中身なので出さない（❤️レイ review P3-1）。
_REPR_TAIL = re.compile(r":\s*[\[{('\"].*$", re.DOTALL)


def _clean(value: str) -> str:
    """注釈・要約の1行に入れてよい形にする（改行と ``::`` を空白にして、ワークフロー命令の注入を防ぐ）。"""
    text = re.sub(r"[\r\n\u2028\u2029]+", " ", value)
    while "::" in text:
        text = text.replace("::", " ")
    text = text.strip()
    if len(text) > MAX_ANNOTATION_VALUE:
        text = text[:MAX_ANNOTATION_VALUE] + "…"
    return text or UNKNOWN_LABEL


def _id_label(value: Any) -> str:
    """research_id は文字列だけ。無い・文字列でないものは「不明」。"""
    return _clean(value) if isinstance(value, str) else UNKNOWN_LABEL


def _revision_label(value: Any) -> str:
    """版は read model では整数（読めなければ null）。整数か文字列だけ出し、ほかは「不明」。"""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return _clean(value) if isinstance(value, str) else UNKNOWN_LABEL


def _reason_text(raw: Any) -> str:
    reason = _REPR_TAIL.sub("（値は省略）", raw) if isinstance(raw, str) else ""
    return _clean(reason) if reason.strip() else UNKNOWN_LABEL


def rejection_rows(feed: Any) -> list[tuple[str, str, str]]:
    """read model の ``rejected`` と ``collect.blocks_rejected`` を (research_id, 版, 理由) の並びにする。"""
    rows: list[tuple[str, str, str]] = []
    sources: list[Any] = []
    if isinstance(feed, dict):
        rejected = feed.get("rejected")
        collect = feed.get("collect")
        blocks = collect.get("blocks_rejected") if isinstance(collect, dict) else None
        for group in (rejected, blocks):
            if isinstance(group, list):
                sources.extend(group)
    for entry in sources:
        if not isinstance(entry, dict):
            rows.append((UNKNOWN_LABEL, UNKNOWN_LABEL, UNKNOWN_LABEL))
            continue
        raw = entry.get("reasons")
        if raw is None:
            raw = [entry.get("reason")]
        if not isinstance(raw, list):
            raw = [raw]
        reasons = [_reason_text(r) for r in raw] or [UNKNOWN_LABEL]
        rows.append((_id_label(entry.get("research_id")), _revision_label(entry.get("revision")), "／".join(reasons)))
    return rows


def _cell(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|")


def report_rejections(rows: list[tuple[str, str, str]]) -> None:
    """1件につき1行の注釈を stderr に出し、``GITHUB_STEP_SUMMARY`` があれば要約に追記する。"""
    for rid, rev, reasons in rows:
        print(f"::warning::研究速報を除外: {rid} 版{rev}: {reasons}", file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary:
        return
    lines = [f"### 研究速報の除外（{len(rows)}件）", ""]
    if rows:
        lines += ["| research_id | 版 | 理由 |", "| --- | --- | --- |"]
        lines += [f"| {_cell(rid)} | {_cell(rev)} | {_cell(reasons)} |" for rid, rev, reasons in rows]
    else:
        lines.append("除外なし")
    try:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n\n")
    except OSError as exc:
        print(f"::warning::研究速報の除外をジョブの要約に書けない（{type(exc).__name__}）", file=sys.stderr)


def run(
    *,
    allow_file: Path,
    output: Path,
    site_dir: Path,
    now: datetime,
    repo: str | None,
    token: str | None,
    api_url: str = "https://api.github.com",
    fetcher: Fetcher = urllib_fetch,
) -> dict[str, Any]:
    """取得 → 抽出 → 画面。結果の要約を返す（``state`` は ``published`` か ``unavailable``）。"""
    brf = _load_builder()
    if output.exists():
        output.unlink()  # 前の実行の read model を使い回さない
    try:
        try:
            allow = json.loads(allow_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FetchError(f"許可リストを読めない（{type(exc).__name__}）") from exc
        issues, _markers = rfc.parse_allow(allow)
        if issues and not token:
            raise FetchError("取得用のトークンがない")
        if issues and not repo:
            raise FetchError("リポジトリ名がない")
        comments: list[Any] = []
        for issue in sorted(issues):
            comments.extend(fetch_issue_comments(issue, repo=repo or "", token=token or "",
                                                 api_url=api_url, fetcher=fetcher))
        trusted = [c for c in comments if is_trusted(c)]
        untrusted_skipped = len(comments) - len(trusted)
        feed = rfc.collect(trusted, allow, now)
    except (FetchError, rfc.AllowListError) as exc:
        reason = str(exc)
        site_dir.mkdir(parents=True, exist_ok=True)
        page = site_dir / "index.md"
        generated = brf.format_time(now.isoformat())
        page.write_text(brf.page_content(brf.unavailable_html(reason), generated), encoding="utf-8")
        print(f"::warning::/research-feed/ は「読み込めません」で生成します: {reason}", file=sys.stderr)
        return {"state": "unavailable", "reason": reason, "page": str(page)}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(feed, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    page = brf.build(output, site_dir)
    report_rejections(rejection_rows(feed))
    return {
        "state": "published",
        "comments": len(comments),
        "untrusted_skipped": untrusted_skipped,
        "items": len(feed["items"]),
        "rejected": feed["counts"]["rejected"],
        "blocks_rejected": len(feed["collect"]["blocks_rejected"]),
        "page": str(page),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="研究速報のコメントを取得して /research-feed/ を作る（#1816）")
    parser.add_argument("--allow", type=Path, default=ALLOW_FILE, help="許可リスト（既定 data/config/research-feed-allow.json）")
    parser.add_argument("--output", type=Path, required=True, help="read model の書き先（workspace の一時ファイル。コミットしない）")
    parser.add_argument("--site-dir", type=Path, default=SITE_DIR, help="出力先（既定 site-src/research-feed）")
    parser.add_argument("--now", help="基準時刻（タイムゾーン付き ISO 8601）。省略時は実行時刻")
    args = parser.parse_args(argv)
    if args.now:
        now = rfc.rf.parse_datetime(args.now)
        if now is None:
            print("--now はタイムゾーン付きの ISO 8601 日時にする", file=sys.stderr)
            return 2
    else:
        now = datetime.now(timezone.utc).replace(microsecond=0)
    result = run(
        allow_file=args.allow,
        output=args.output,
        site_dir=args.site_dir,
        now=now,
        repo=os.environ.get("GITHUB_REPOSITORY"),
        token=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"),
        api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
    )
    print("Research feed fetch: " + json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
