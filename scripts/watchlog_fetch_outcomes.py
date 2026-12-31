"""Count the Web-fetch outcomes that scheduled runs report in their watch logs (#1925, #1247 D6).

Each supply / watch run of 🌅アサヒ (and, once it uses the same wording, 🍁カエデ)
writes a self-reported line such as::

    **取得: 試行 17 件／開けた 4 件／許可の確認で拒否 12 件／サイト側エラー 1 件**

This CLI reads *saved* ``gh api repos/<repo>/issues/<n>/comments`` responses
(the pages concatenated into one JSON array) and totals those lines per JST
day and per worker, so that the effect of the fetch countermeasures
(#99 8152467855 and later) is measured with the same yardstick every day.

Rules:

* Read-only.  No network access, input files are never written.
* A comment counts for a worker only when its header ``From:`` line names that
  worker (e.g. ``From: 🌅アサヒ [ASAHI_SCHEDULED]``).  The ``From:`` line may be
  the first line or a later line of the header block (the lines before the
  first blank line).  ``user.login`` is ignored because every member posts
  with the same GitHub account.
* The first fetch line in a comment is used.  Bold markers, full-width /
  half-width colons, slashes, digits and spaces may vary.  A quoted line
  (starting with ``>``, e.g. the previous run's line quoted again) is never
  used; the author's own line after it is.  A quote inside a list item
  (``- > 取得: …``) is a quote too, and lines inside a code fence (from a line
  starting with three or more backticks or ``~~~`` to its closing line; an unclosed
  fence runs to the end of the comment) are never used (#1930).
* A worker comment with no fetch line is **not** counted as 0 attempts.  It
  is counted only as "記録の形式なし（未計測）".
* A line where 試行 ≠ 開けた + 拒否 + エラー is kept as ``INCONSISTENT`` and
  left out of the totals (it is never dropped silently).
* Rates are shown with numerator and denominator (開けた率 = 開けた / 試行,
  拒否率 = 拒否 / 試行).  With 試行 = 0 the rate is ``null``, never 0.  A day
  with no usable fetch line has ``null`` counts ("未計測"), never 0.  When no
  worker comment falls in the period, the table shows one "該当する記録なし
  （未計測）" row, not a row of 0s (the JSON ``days`` stays ``[]``).
* Each comment must have an integer ``id`` and string ``body`` /
  ``created_at``; anything else is malformed input (exit 2).

This is a tally of self-reported records, not a record from the fetch tool.

Exit codes: 0 = ok, 2 = bad arguments or unreadable / malformed input.

Usage::

    python3 scripts/watchlog_fetch_outcomes.py --log ASAHI=/path/1204.json \
        [--log KAEDE=/path/1205.json] [--since 2026-12-24] [--until 2026-12-31] \
        [--format table|json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

SCHEMA = "watchlog-fetch-outcomes-v1"
NOTE = "自己申告の記録の集計。取得ツールの記録ではない。"
JST = timezone(timedelta(hours=9))

# --log key -> header label written after "From:".
WORKERS: dict[str, str] = {
    "ASAHI": "🌅アサヒ [ASAHI_SCHEDULED]",
    "KAEDE": "🍁カエデ [KAEDE_SCHEDULED]",
}

# Applied to an NFKC-normalised line with "*" removed, so full-width colons,
# slashes, digits and ideographic spaces are already ASCII here.
FETCH_RE = re.compile(
    r"取得\s*:\s*"
    r"試行\s*(?P<attempted>\d+)\s*件\s*/\s*"
    r"開けた\s*(?P<opened>\d+)\s*件\s*/\s*"
    r"許可の確認で拒否\s*(?P<rejected>\d+)\s*件\s*/\s*"
    r"サイト側エラー\s*(?P<site_error>\d+)\s*件"
)
FROM_RE = re.compile(r"^From\s*:\s*(?P<who>.+)$")


class InputError(Exception):
    """Unusable input; reported on stderr with exit code 2."""


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("*", "")
    return re.sub(r"\s+", " ", text).strip()


def header_from(body: str) -> str | None:
    """Return the normalised ``From:`` value of the header block, if any."""

    started = False
    for raw in body.splitlines():
        line = _norm(raw)
        if not line:
            if raw.strip() == "" and started:
                break  # end of the header block
            continue
        started = True
        m = FROM_RE.match(line)
        if m:
            return m.group("who")
    return None


def is_worker_comment(body: str, label: str) -> bool:
    who = header_from(body)
    if who is None:
        return False
    want = _norm(label)
    return who == want or who.startswith(want + " ") or who.startswith(want + "(")


@dataclass(frozen=True)
class FetchLine:
    attempted: int
    opened: int
    rejected: int
    site_error: int

    @property
    def consistent(self) -> bool:
        return self.attempted == self.opened + self.rejected + self.site_error


# A quote, also inside a list item ("- > …", "+ > …"; "*" is already removed by
# _norm).  CommonMark allows a block quote inside a list item (#1930).
QUOTE_RE = re.compile(r"^(?:[-+]\s+)?>")
# Opening / closing code fence: 3 or more "`" or "~" at the start of the line.
FENCE_RE = re.compile(r"^(?P<fence>`{3,}|~{3,})(?P<rest>.*)$")


def parse_fetch_line(body: str) -> FetchLine | None:
    fence: str | None = None  # the opening fence run while inside a code fence
    for raw in body.splitlines():
        line = _norm(raw)
        f = FENCE_RE.match(line)
        if fence is not None:
            # Inside a fence: only a run of the same character, at least as long,
            # with nothing after it, closes it.  An unclosed fence runs to the end
            # of the comment (its lines are not counted).
            if f and f.group("fence")[0] == fence[0] and len(f.group("fence")) >= len(fence) and not f.group("rest").strip():
                fence = None
            continue
        if f:
            fence = f.group("fence")
            continue  # example / template text, not this run's record
        if QUOTE_RE.match(line):
            continue  # quoted text (e.g. the previous run's line), not this run's record
        m = FETCH_RE.search(line)
        if m:
            return FetchLine(*(int(m.group(k)) for k in ("attempted", "opened", "rejected", "site_error")))
    return None


def jst_date(created_at: str) -> date:
    try:
        ts = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError) as exc:
        raise InputError(f"created_at を読めない: {created_at!r}") from exc
    return ts.astimezone(JST).date()


@dataclass
class DayWorker:
    day: date
    worker: str
    measured_runs: int = 0
    attempted: int = 0
    opened: int = 0
    rejected: int = 0
    site_error: int = 0
    unmeasured_comments: int = 0
    measured_comment_ids: list[int] = field(default_factory=list)
    inconsistent: list[dict[str, int]] = field(default_factory=list)

    def add(self, comment_id: int, line: FetchLine | None) -> None:
        if line is None:
            self.unmeasured_comments += 1
            return
        if not line.consistent:
            self.inconsistent.append(
                {
                    "comment_id": comment_id,
                    "attempted": line.attempted,
                    "opened": line.opened,
                    "rejected_permission": line.rejected,
                    "site_error": line.site_error,
                }
            )
            return
        self.measured_runs += 1
        self.measured_comment_ids.append(comment_id)
        self.attempted += line.attempted
        self.opened += line.opened
        self.rejected += line.rejected
        self.site_error += line.site_error

    @staticmethod
    def _rate(num: int, den: int) -> dict[str, Any]:
        return {"numerator": num, "denominator": den, "rate": (num / den) if den else None}

    def to_json(self) -> dict[str, Any]:
        # A day with no usable fetch line is "not measured", not "0 attempts".
        measured = self.measured_runs > 0
        return {
            "date": self.day.isoformat(),
            "worker": self.worker,
            "measured_runs": self.measured_runs,
            "attempted": self.attempted if measured else None,
            "opened": self.opened if measured else None,
            "rejected_permission": self.rejected if measured else None,
            "site_error": self.site_error if measured else None,
            "open_rate": self._rate(self.opened, self.attempted) if measured else None,
            "reject_rate": self._rate(self.rejected, self.attempted) if measured else None,
            "unmeasured_comments": self.unmeasured_comments,
            "inconsistent": list(self.inconsistent),
            "measured_comment_ids": list(self.measured_comment_ids),
        }


def _comment_id(c: dict[str, Any]) -> int:
    cid = c.get("id")
    # bool is a subclass of int; a GitHub comment id is a plain integer.
    if not isinstance(cid, int) or isinstance(cid, bool):
        raise InputError(f"id が整数でないコメントがある: {cid!r}")
    return cid


def _flatten(data: Any, path: str) -> list[dict[str, Any]]:
    """Accept one array of comments, or one array of page arrays (one level only)."""

    if not isinstance(data, list):
        raise InputError(f"{path}: コメントの配列ではない")
    out: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict):
            out.append(item)
        elif isinstance(item, list):  # pages saved as an array of arrays
            for inner in item:
                if not isinstance(inner, dict):
                    raise InputError(f"{path}: ページの配列の中にコメントでない要素がある（入れ子は1段まで）")
                out.append(inner)
        else:
            raise InputError(f"{path}: コメントでない要素がある")
    return out


def load_comments(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise InputError(f"{path}: ファイルがない") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise InputError(f"{path}: JSON として読めない（{type(exc).__name__}）") from exc
    comments = _flatten(data, str(path))
    for c in comments:
        if not isinstance(c.get("body"), str) or not isinstance(c.get("created_at"), str) or "id" not in c:
            raise InputError(f"{path}: id / body / created_at のないコメントがある")
        try:
            _comment_id(c)
        except InputError as exc:
            raise InputError(f"{path}: {exc}") from exc
    return comments


def aggregate(
    logs: Sequence[tuple[str, Iterable[dict[str, Any]]]],
    since: date | None = None,
    until: date | None = None,
) -> dict[str, Any]:
    cells: dict[tuple[date, str], DayWorker] = {}
    sources: list[dict[str, Any]] = []
    for worker, comments in logs:
        label = WORKERS[worker]
        seen: set[Any] = set()
        matched = 0
        for c in comments:
            cid = _comment_id(c)
            if cid in seen:
                continue  # the same page saved twice
            seen.add(cid)
            if not is_worker_comment(c["body"], label):
                continue
            day = jst_date(c["created_at"])
            if (since and day < since) or (until and day > until):
                continue
            matched += 1
            key = (day, worker)
            cells.setdefault(key, DayWorker(day, worker)).add(cid, parse_fetch_line(c["body"]))
        sources.append({"worker": worker, "label": label, "comments_read": len(seen), "worker_comments_in_period": matched})
    order = list(WORKERS)
    days = sorted(cells.values(), key=lambda d: (d.day, order.index(d.worker)))
    return {
        "schema": SCHEMA,
        "note": NOTE,
        "period": {
            "since": since.isoformat() if since else None,
            "until": until.isoformat() if until else None,
            "timezone": "Asia/Tokyo",
        },
        "sources": sources,
        "days": [d.to_json() for d in days],
    }


def _cell(value: Any) -> str:
    return "未計測" if value is None else str(value)


def _pct(rate: dict[str, Any] | None) -> str:
    if rate is None:
        return "未計測"
    if rate["rate"] is None:
        return f"{rate['numerator']}/{rate['denominator']}（—）"
    return f"{rate['numerator']}/{rate['denominator']}（{rate['rate'] * 100:.0f}%）"


def render_table(result: dict[str, Any]) -> str:
    lines = [NOTE, ""]
    p = result["period"]
    lines.append(f"期間（JST）: {p['since'] or '最初'} 〜 {p['until'] or '最後'}")
    lines.append("")
    lines.append("| 日付（JST） | 担当 | 記録のある run | 試行 | 開けた | 許可の確認で拒否 | サイト側エラー | 開けた率 | 拒否率 | 記録の形式なし（未計測） | 不整合 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for d in result["days"]:
        label = WORKERS[d["worker"]].split(" ")[0]
        lines.append(
            f"| {d['date']} | {label} | {d['measured_runs']} | {_cell(d['attempted'])} | {_cell(d['opened'])} | "
            f"{_cell(d['rejected_permission'])} | {_cell(d['site_error'])} | {_pct(d['open_rate'])} | {_pct(d['reject_rate'])} | "
            f"{d['unmeasured_comments']} | {len(d['inconsistent'])} |"
        )
    if not result["days"]:
        # No worker comment in the period: "not measured", never a row of 0s.
        lines.append("| 該当する記録なし（未計測） | — | — | — | — | — | — | — | — | — | — |")
    bad = [(d["date"], i) for d in result["days"] for i in d["inconsistent"]]
    if bad:
        lines.append("")
        lines.append("INCONSISTENT（試行 ≠ 開けた＋拒否＋エラー。合計に入れていない）:")
        for day, i in bad:
            lines.append(
                f"- {day} comment {i['comment_id']}: 試行 {i['attempted']}／開けた {i['opened']}／"
                f"拒否 {i['rejected_permission']}／エラー {i['site_error']}"
            )
    return "\n".join(lines) + "\n"


def _parse_day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"日付は YYYY-MM-DD: {text!r}") from exc


def _parse_log(text: str) -> tuple[str, Path]:
    key, sep, path = text.partition("=")
    key = key.strip().upper()
    if not sep or not path:
        raise argparse.ArgumentTypeError(f"--log は <担当>=<path>: {text!r}")
    if key not in WORKERS:
        raise argparse.ArgumentTypeError(f"知らない担当: {key}（{', '.join(WORKERS)}）")
    return key, Path(path)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--log", action="append", type=_parse_log, required=True, metavar="WORKER=PATH")
    ap.add_argument("--since", type=_parse_day, help="JST の日付（この日を含む）")
    ap.add_argument("--until", type=_parse_day, help="JST の日付（この日を含む）")
    ap.add_argument("--format", choices=("table", "json"), default="table")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    if args.since and args.until and args.since > args.until:
        print("--since が --until より後になっている", file=sys.stderr)
        return 2
    try:
        logs = [(worker, load_comments(path)) for worker, path in args.log]
        result = aggregate(logs, args.since, args.until)
    except InputError as exc:
        print(f"入力エラー: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(render_table(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
