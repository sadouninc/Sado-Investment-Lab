"""Read-only reach of an automated review bot over merged PRs (#1802, #1302).

Counts, for PRs merged into ``main`` in a JST date range, how many received a
review from the bot (default ``amazon-q-developer[bot]``), whether that review
was on the PR's final head, and how many inline comments the bot left.  It is
the baseline for comparing a successor service with the same yardstick.  It
measures *reach only*: whether findings were useful is out of scope.

Contract points:

* **Read-only.**  Only ``GET`` through ``scripts.dev_metrics_github``'s
  transport; nothing on GitHub is changed and no workflow uses this script.
* **Fail closed.**  On the first failed GET (403, 429, network, unexpected
  shape) reading stops without retrying, ``status`` is ``PARTIAL`` and the
  output says how far it got and why.  A PR whose reviews could not be read is
  listed as unread, never counted as "no bot review", and nothing is filled
  with 0.  ``status: COMPLETE`` only when every PR in the range was read
  *and* the listing count matched the Search API (below).
* **Listing check (#1804).**  The listing pages by ``sort=updated``; a PR
  updated while it is read can shift between pages and be missed silently.
  After the listing, ``GET search/issues`` is read once (``per_page=1``) and its
  ``total_count`` is compared with the number listed: ``list_check.status`` is
  ``MATCH``, ``MISMATCH`` or ``UNAVAILABLE`` (403, 429, network, unexpected
  shape or ``incomplete_results``; no retry).  Anything but ``MATCH`` makes the
  report ``PARTIAL`` with ``stopped.stage = list_check``; the numbers that were
  read are still given.  The Search index can lag just after a merge, so a
  ``MISMATCH`` for a range ending recently may be temporary: on ``MISMATCH`` the
  ``note`` says to re-run later and compare only ``MATCH`` results (#1806).
* **Rates carry numerator and denominator.**  The denominator is the PRs that
  were actually read; for ``prs_with_bot_review_on_final_head`` the PRs whose
  final head is unknown are left out of it as well (#1804).

Usage::

    python -m scripts.review_bot_coverage [--since YYYY-MM-DD] [--until YYYY-MM-DD]
        [--bot LOGIN] [--repo OWNER/NAME]

Dates are JST and inclusive, filtered on ``merged_at``.  The default range is
the 30 days ending the day before the run (JST).  The token is read from
``GITHUB_TOKEN`` or ``GH_TOKEN`` and is required (exit 2 without one).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Mapping

from scripts.dev_metrics_github import (
    DEFAULT_REPO,
    JST,
    ApiError,
    Reader,
    Transport,
    UrllibTransport,
    iso_jst,
    parse_ts,
)

SCHEMA = "review_bot_coverage_v1"
DEFAULT_BOT = "amazon-q-developer[bot]"
DEFAULT_DAYS = 30
COMPLETE = "COMPLETE"
PARTIAL = "PARTIAL"
MATCH = "MATCH"
MISMATCH = "MISMATCH"
UNAVAILABLE = "UNAVAILABLE"
SEARCH_PATH = "/search/issues"
DENOMINATOR_NOTE = (
    "分母: prs_with_bot_review は読めた PR の数、"
    "prs_with_bot_review_on_final_head は読めた PR から最終 head が不明な PR を除いた数"
)
RERUN_NOTE = "直近の merge が search の索引に未反映のことがある。時間をおいて再実行し、MATCH の結果だけを比較に使う"


@dataclass(frozen=True)
class MergedPR:
    number: int
    url: str
    merged_at: datetime
    head_sha: str | None


def jst_range(since: date, until: date) -> tuple[datetime, datetime]:
    """[since 00:00 JST, until+1 00:00 JST) in UTC."""

    start = datetime.combine(since, time.min, tzinfo=JST).astimezone(timezone.utc)
    end = datetime.combine(until + timedelta(days=1), time.min, tzinfo=JST).astimezone(timezone.utc)
    return start, end


def default_range(now: datetime) -> tuple[date, date]:
    until = now.astimezone(JST).date() - timedelta(days=1)
    return until - timedelta(days=DEFAULT_DAYS - 1), until


def _login(item: Mapping[str, Any]) -> str | None:
    user = item.get("user")
    return user.get("login") if isinstance(user, Mapping) and isinstance(user.get("login"), str) else None


def fetch_merged_prs(reader: Reader, start: datetime, end: datetime) -> list[MergedPR]:
    """PRs into ``main`` with ``start <= merged_at < end`` (closed PRs by update)."""

    def page_is_older(chunk: list[Any]) -> bool:
        last = parse_ts(chunk[-1].get("updated_at")) if chunk and isinstance(chunk[-1], Mapping) else None
        return last is not None and last < start

    raw = reader.paginate(
        reader.path("/pulls"),
        {"state": "closed", "base": "main", "sort": "updated", "direction": "desc"},
        stop=page_is_older,
    )
    seen: dict[int, MergedPR] = {}
    for item in raw:
        if not isinstance(item, Mapping) or not isinstance(item.get("number"), int):
            continue
        merged = parse_ts(item.get("merged_at"))
        if merged is None or not (start <= merged < end) or item["number"] in seen:
            continue
        base = item.get("base") if isinstance(item.get("base"), Mapping) else {}
        if base.get("ref") != "main":
            continue  # unknown base is not counted as main
        head = item.get("head") if isinstance(item.get("head"), Mapping) else {}
        seen[item["number"]] = MergedPR(
            number=item["number"],
            url=str(item.get("html_url") or ""),
            merged_at=merged,
            head_sha=head.get("sha") if isinstance(head.get("sha"), str) else None,
        )
    return sorted(seen.values(), key=lambda pr: (pr.merged_at, pr.number))


def search_query(repo: str, start: datetime, end: datetime) -> str:
    """Search qualifier for the same range; ``..`` is inclusive, so the end is 1 s before ``end``."""

    last = end - timedelta(seconds=1)
    return f"repo:{repo} is:pr is:merged base:main merged:{iso_jst(start)}..{iso_jst(last)}"


def check_listing(reader: Reader, start: datetime, end: datetime, listed: int) -> dict[str, Any]:
    """Compare the listed count with Search's ``total_count``.  One GET, never retried."""

    query = search_query(reader.repo, start, end)
    check: dict[str, Any] = {"search_total": None, "listed": listed, "status": UNAVAILABLE, "query": query}
    try:
        data = reader.get(SEARCH_PATH, {"q": query, "per_page": 1})
    except ApiError as exc:
        check.update(path=exc.path, http_status=exc.status, reason=str(exc))
        return check
    total = data.get("total_count") if isinstance(data, Mapping) else None
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        check["reason"] = "search の応答に total_count（0 以上の整数）がない"
        return check
    if data.get("incomplete_results") is not False:
        check["reason"] = "search の incomplete_results が false でない（件数が確定していない）"
        return check
    check["search_total"] = total
    check["status"] = MATCH if total == listed else MISMATCH
    return check


def read_pr(reader: Reader, pr: MergedPR, bot: str) -> dict[str, Any]:
    """Bot reviews and inline comments of one PR.  Raises ApiError on any failed GET."""

    reviews = reader.paginate(reader.path(f"/pulls/{pr.number}/reviews"))
    bot_reviews: dict[Any, Mapping[str, Any]] = {}
    for review in reviews:
        if isinstance(review, Mapping) and _login(review) == bot and review.get("id") not in bot_reviews:
            bot_reviews[review.get("id")] = review
    comments = reader.paginate(reader.path(f"/pulls/{pr.number}/comments"))
    inline_ids = {
        c.get("id") for c in comments if isinstance(c, Mapping) and _login(c) == bot
    }
    on_final: bool | None
    if pr.head_sha is None:
        on_final = None  # final head unknown: not counted either way
    else:
        on_final = any(r.get("commit_id") == pr.head_sha for r in bot_reviews.values())
    return {
        "merged_at": iso_jst(pr.merged_at),
        "final_head": pr.head_sha,
        "bot_reviews": len(bot_reviews),
        "bot_review_on_final_head": on_final,
        "bot_inline_comments": len(inline_ids),
    }


def _rate(numerator: int, denominator: int) -> dict[str, Any]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": round(numerator / denominator, 4) if denominator else None,
    }


def build_report(reader: Reader, since: date, until: date, bot: str, *, now: datetime) -> dict[str, Any]:
    start, end = jst_range(since, until)
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": iso_jst(now),
        "repo": reader.repo,
        "bot": bot,
        "period": {
            "since": since.isoformat(),
            "until": until.isoformat(),
            "timezone": "Asia/Tokyo",
            "filter": "merged_at, base main, until inclusive",
            "start": iso_jst(start),
            "end_exclusive": iso_jst(end),
        },
    }
    try:
        prs = fetch_merged_prs(reader, start, end)
    except ApiError as exc:
        report.update(
            status=PARTIAL,
            stopped={"stage": "list_merged_prs", "path": exc.path, "http_status": exc.status, "reason": str(exc)},
            prs_total=None,
            prs_read=0,
            note="merge 済み PR の一覧を読めなかったため分母が不明。0 では埋めない",
        )
        return report

    list_check = check_listing(reader, start, end, len(prs))
    per_pr: dict[str, Any] = {}
    unread: list[int] = []
    stopped: dict[str, Any] | None = None
    for index, pr in enumerate(prs):
        try:
            per_pr[str(pr.number)] = read_pr(reader, pr, bot)
        except ApiError as exc:
            # No retry: the rest is reported as unread, not as "no review".
            stopped = {
                "stage": "read_pr",
                "pr": pr.number,
                "path": exc.path,
                "http_status": exc.status,
                "reason": str(exc),
            }
            unread = [p.number for p in prs[index:]]
            break

    read = list(per_pr.values())
    with_review = [int(n) for n, v in per_pr.items() if v["bot_reviews"] > 0]
    without_review = sorted(int(n) for n, v in per_pr.items() if v["bot_reviews"] == 0)
    on_final = sum(1 for v in read if v["bot_review_on_final_head"] is True)
    final_unknown = sorted(int(n) for n, v in per_pr.items() if v["bot_review_on_final_head"] is None)

    notes = [DENOMINATOR_NOTE]
    if stopped is not None:
        notes.append("途中で読めなくなったため再試行せず停止。未読の PR はレビューなしに数えない")
    elif list_check["status"] != MATCH:
        # The listing may have missed PRs: report what was read, but not as COMPLETE.
        stopped = {
            "stage": "list_check",
            "reason": (
                f"一覧の件数 {list_check['listed']} が search の {list_check['search_total']} と一致しない"
                if list_check["status"] == MISMATCH
                else f"一覧の件数を search と照合できない（{list_check.get('reason', '')}）"
            ),
        }
        for key in ("path", "http_status"):
            if key in list_check:
                stopped[key] = list_check[key]
    if list_check["status"] != MATCH:
        notes.append("一覧の件数を search で確かめられていないため COMPLETE としない")
    if list_check["status"] == MISMATCH:
        notes.append(RERUN_NOTE)

    report.update(
        status=COMPLETE if stopped is None else PARTIAL,
        prs_total=len(prs),
        prs_read=len(read),
        list_check=list_check,
        prs_with_bot_review=_rate(len(with_review), len(read)),
        prs_with_bot_review_on_final_head=_rate(on_final, len(read) - len(final_unknown)),
        bot_inline_comments_total=sum(v["bot_inline_comments"] for v in read),
        prs_without_bot_review=without_review,
        prs_final_head_unknown=final_unknown,
        prs_unread=unread,
        per_pr=per_pr,
    )
    if stopped is not None:
        report["stopped"] = stopped
    report["note"] = "。".join(notes)
    return report


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="review_bot_coverage_v1 from the GitHub API, read-only")
    parser.add_argument("--since", type=date.fromisoformat, help="JST date YYYY-MM-DD (inclusive)")
    parser.add_argument("--until", type=date.fromisoformat, help="JST date YYYY-MM-DD (inclusive)")
    parser.add_argument("--bot", default=DEFAULT_BOT)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--now", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, transport: Transport | None = None) -> int:
    args = _parse_args(argv)
    now = parse_ts(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        print("--now must be an ISO 8601 timestamp with timezone", file=sys.stderr)
        return 2
    default_since, default_until = default_range(now)
    until = args.until or default_until
    since = args.since or (until - timedelta(days=DEFAULT_DAYS - 1) if args.until else default_since)
    if since > until:
        print("--since must not be after --until", file=sys.stderr)
        return 2
    if transport is None:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            # Unauthenticated limits would turn into an unexplained PARTIAL.
            print("GITHUB_TOKEN or GH_TOKEN must be set", file=sys.stderr)
            return 2
        transport = UrllibTransport(token)
    report = build_report(Reader(transport, args.repo), since, until, args.bot, now=now)
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
