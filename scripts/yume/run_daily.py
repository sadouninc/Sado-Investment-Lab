"""#1530 E3: 💰ユメの仮想運用の日次実行（#1531 取得 → E1 → 日足 → E2 → 要約）。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1530 7733620309（👑Owner 判断 案A）。

1. #1531 のコメントを GitHub REST で全ページ取得する（``GITHUB_TOKEN`` があれば使う）。
   Issue の ``comments`` 件数より少なくしか取れなければ **失敗** にして何も書かない。
2. E1（``ingest_decisions.ingest``）で判断記録を正規化する（``--previous-decisions`` があれば
   最初に取り込んだ版を残す）。
3. ``status: OK`` の注文に出た銘柄と 1306 の日足を、Pages の市場データと同じ取得元
   （``scripts.market_phase.fetch_prices`` の Yahoo Finance、``auto_adjust=False``）から
   作業用ディレクトリ（``--prices-cache-dir``、公開しない）に取る。銘柄の日足が取れなければ
   その銘柄は E2 の ``PRICE_MISSING`` に任せる（推測しない）。1306 が取れなければ台帳を作れない
   ので失敗にする。
4. E2（``ledger.build_ledger``）で明細つき台帳を作り、``summary.build_summary`` で公開用の要約を作る。
5. すべて成功したときだけ、3つの出力（明細つき台帳・要約・E1 の出力）を書く。

E2 で決めた時刻の扱い（E3 でも変えない）:
- 「直近の終値」は、記録時刻（``created_at``）より前に大引け（15:30 JST）を迎えた最後の取引日の終値。
- ``start_date`` より前に有効になる注文は、``start_date`` 以降の最初の取引日まで持ち越す。

明細つき台帳（``--full-output``）と日足は公開しない。公開側の workflow は要約と E1 の出力だけを
commit する。仮想運用であり、実資金・実発注・投資助言ではない。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from scripts import corporate_actions as ca
from scripts.market_phase import fetch_prices as fp
from scripts.yume import ingest_decisions as e1
from scripts.yume import ledger as e2
from scripts.yume import summary as sm

REPO = "sadouninc/Sado-Investment-Lab"
API = "https://api.github.com"
PER_PAGE = 100
BENCHMARK_CODE = e2.BENCHMARK_CODE
CODE_RE = re.compile(r"^[0-9A-Z]{4}$")
# 日足は運用開始の少し前から取る（取引日の暦と直近の終値に使う）。
LEAD_DAYS = 14
JST = timezone(timedelta(hours=9))

Getter = Callable[[str], Any]


class RunError(RuntimeError):
    """日次実行を続けられない（何も書かない）。"""


# ---------------------------------------------------------------------------
# #1531 のコメント
# ---------------------------------------------------------------------------

def github_getter(token: str | None, timeout: int = 30) -> Getter:
    def get(url: str) -> Any:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        with urlopen(Request(url, headers=headers), timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    return get


def fetch_comments(get: Getter, issue: int, repo: str = REPO) -> list[dict[str, Any]]:
    """Issue のコメントを全ページ取る。件数が足りない・取得に失敗したら ``RunError``。"""
    try:
        meta = get(f"{API}/repos/{repo}/issues/{issue}")
    except Exception as exc:  # 取得の失敗は種類によらず止める
        raise RunError(f"issue #{issue} unreadable: {exc}") from exc
    expected = meta.get("comments") if isinstance(meta, dict) else None
    if not isinstance(expected, int) or isinstance(expected, bool) or expected < 0:
        raise RunError(f"issue #{issue} has no comment count")
    comments: list[dict[str, Any]] = []
    page = 1
    while True:
        url = f"{API}/repos/{repo}/issues/{issue}/comments?per_page={PER_PAGE}&page={page}"
        try:
            batch = get(url)
        except Exception as exc:
            raise RunError(f"comments page {page} unreadable: {exc}") from exc
        if not isinstance(batch, list):
            raise RunError(f"comments page {page} is not a list")
        comments.extend(batch)
        if len(batch) < PER_PAGE:
            break
        page += 1
    ids = [comment.get("id") for comment in comments if isinstance(comment, dict)]
    if len(ids) != len(comments) or len(set(ids)) != len(ids):
        raise RunError("comments contain duplicates or non-objects (pages shifted while reading)")
    if len(comments) < expected:
        # 読んでいる間に削除された・ページが欠けた。部分的な台帳は作らない。
        raise RunError(f"fetched {len(comments)} comments but issue reports {expected}")
    return comments


# ---------------------------------------------------------------------------
# 日足
# ---------------------------------------------------------------------------

def needed_codes(decisions: dict[str, Any]) -> list[str]:
    """``status: OK`` の注文に出た銘柄（不正な形のコードは除く。E2 が INVALID にする）と 1306。"""
    codes = {BENCHMARK_CODE}
    for record in decisions["records"]:
        if record.get("status") != "OK" or record.get("type") != "ORDER":
            continue
        code = str(record["decision"]["order"]["code"])
        if CODE_RE.match(code):
            codes.add(code)
    return sorted(codes)


def start_date_of(decisions: dict[str, Any]) -> date | None:
    for record in decisions["records"]:
        if record.get("status") == "OK" and record.get("type") == "START":
            return date.fromisoformat(record["decision"]["start_date"])
    return None


def fetch_daily_bars(
    provider: fp.PriceProvider, codes: list[str], cache_dir: Path, first: date, as_of: date
) -> dict[str, str]:
    """銘柄ごとに日足 CSV を作業用ディレクトリに書く。取れなかった銘柄と理由を返す。"""
    failures: dict[str, str] = {}
    end = as_of + timedelta(days=1)  # Yahoo の end は含まない
    for code in codes:
        path = cache_dir / f"{code}.csv"
        try:
            fp.update_symbol(provider, code, path, first, end)
        except Exception as exc:  # noqa: BLE001 - 取れない銘柄は PRICE_MISSING に任せる
            failures[code] = str(exc) or type(exc).__name__
    return failures


# ---------------------------------------------------------------------------
# 一連
# ---------------------------------------------------------------------------

def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def run(
    *,
    issue: int,
    as_of: date,
    previous_decisions: Path | None,
    prices_cache_dir: Path,
    full_output: Path,
    summary_output: Path,
    decisions_output: Path,
    get: Getter,
    provider: fp.PriceProvider | None,
    corporate_actions_path: Path = ca.DEFAULT_PATH,
) -> dict[str, Any]:
    """一連を実行し、成功したときだけ3つの出力を書く。``provider`` が None なら日足を取らない。"""
    comments = fetch_comments(get, issue)
    previous = None
    if previous_decisions is not None and previous_decisions.is_file():
        previous = json.loads(previous_decisions.read_text(encoding="utf-8"))
    try:
        decisions = e1.ingest(comments, previous)
    except e1.InputError as exc:
        raise RunError(f"E1 failed: {exc}") from exc

    codes = needed_codes(decisions)
    prices_cache_dir.mkdir(parents=True, exist_ok=True)
    failures: dict[str, str] = {}
    if provider is not None:
        start = start_date_of(decisions) or as_of
        failures = fetch_daily_bars(provider, codes, prices_cache_dir, start - timedelta(days=LEAD_DAYS), as_of)
        if BENCHMARK_CODE in failures:
            raise RunError(f"benchmark {BENCHMARK_CODE} unavailable: {failures[BENCHMARK_CODE]}")

    table = ca.load_corporate_actions_file(corporate_actions_path)
    benchmark_path = prices_cache_dir / f"{BENCHMARK_CODE}.csv"
    try:
        ledger = e2.build_ledger(
            decisions,
            prices_cache_dir,
            benchmark_path if benchmark_path.is_file() else None,
            as_of,
            corporate_actions=table,
        )
        summary = sm.build_summary(ledger)
    except (e2.InputError, sm.InputError, sm.PublishGuardError) as exc:
        raise RunError(f"ledger/summary failed: {exc}") from exc

    _write_atomic(full_output, e2.dumps(ledger))
    _write_atomic(decisions_output, e1.dumps(decisions))
    _write_atomic(summary_output, sm.dumps(summary))
    return {
        "comments": len(comments),
        "records": len(decisions["records"]),
        "codes": codes,
        "price_failures": failures,
        "ledger_status": ledger["status"],
        "summary_status": summary["status"],
        "market_data_as_of": ledger["market_data_as_of"],
    }


def main(argv: list[str] | None = None, *, get: Getter | None = None, provider: fp.PriceProvider | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--issue", type=int, default=e1.SOURCE_ISSUE)
    parser.add_argument("--previous-decisions", type=Path, help="前回の E1 出力（無ければ初回）")
    parser.add_argument("--prices-cache-dir", required=True, type=Path, help="日足の作業用ディレクトリ（公開しない）")
    parser.add_argument("--full-output", required=True, type=Path, help="明細つき台帳（公開しない）")
    parser.add_argument("--summary-output", required=True, type=Path)
    parser.add_argument("--decisions-output", required=True, type=Path)
    parser.add_argument("--as-of", help="YYYY-MM-DD（既定: 今日の JST の日付）")
    parser.add_argument("--corporate-actions", type=Path, default=ca.DEFAULT_PATH)
    parser.add_argument(
        "--no-fetch-prices",
        action="store_true",
        help="日足を取らず、--prices-cache-dir にある CSV だけで計算する（手元の確認用）",
    )
    args = parser.parse_args(argv)
    as_of = date.fromisoformat(args.as_of) if args.as_of else datetime.now(JST).date()
    if get is None:
        get = github_getter(os.environ.get("GITHUB_TOKEN"))
    if provider is None and not args.no_fetch_prices:
        provider = fp.YahooFinanceProvider()
    if args.no_fetch_prices:
        provider = None
    try:
        result = run(
            issue=args.issue,
            as_of=as_of,
            previous_decisions=args.previous_decisions,
            prices_cache_dir=args.prices_cache_dir,
            full_output=args.full_output,
            summary_output=args.summary_output,
            decisions_output=args.decisions_output,
            get=get,
            provider=provider,
            corporate_actions_path=args.corporate_actions,
        )
    except (RunError, ValueError, OSError) as exc:
        print(f"yume daily run failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
