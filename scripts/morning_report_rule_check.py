#!/usr/bin/env python3
"""Check whether an AI Morning Report followed the writing rules (#1470). Read only.

Every item ends as one of three results: kept, not kept, or cannot tell (with the reason).
Anything that is not certain is never reported as kept. The truth of the content is not checked.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date
import json
from pathlib import Path
import re
import sys
from typing import Any
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.ai_morning_analyst import SYSTEM_PROMPT

NOTE = "書き方の確認で、内容の正しさは確かめていない"
KEPT, BROKEN, UNKNOWN = "守られた", "守られていない", "確認できない"

HOLDINGS_HEADING = "## 保有株へ影響しそうなテーマ"
EVENTS_HEADING = "## 今日の注目イベント"
FOCUS_HEADING = "## 注目銘柄"
TITLES = {
    1: "決めた見出しが1回ずつある",
    2: "内部の項目名・英語の状態値が出ていない",
    3: "候補ごとに、変わったこと・未確認のこと・確認日・公表日がある",
    4: "保有が古い朝に、判断保留と最終確認日を書いている",
    5: "保有が古い朝に、保有だけの銘柄を挙げていない",
    6: "信用建玉の銘柄に、建玉の日付がある",
}
# The instructions are the only source of the headings and of the statuses rule 1 applies to.
REQUIRED_HEADINGS = tuple(re.findall(r"^##? .+$", SYSTEM_PROMPT, flags=re.MULTILINE))
_RULE_1 = re.search(r"marks portfolio as ([A-Z, or]+?), do not name", " ".join(SYSTEM_PROMPT.split()))
OLD_STATUSES = frozenset(re.findall(r"[A-Z]+", _RULE_1.group(1))) if _RULE_1 else frozenset()

_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[a-z][a-z0-9]*(?:_[a-z0-9]+)+|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|STALE|PARTIAL|MISSING)"
    r"(?![A-Za-z0-9_])"
)
# The English kinds of events (#1510, rule 5). Counted only on the count lines of the events section
# (#1512), in any case: an ordinary English word elsewhere in the report, or in an event's own title
# such as 「Monetary Policy Meeting」, is not a kind name.
EVENT_KINDS = ("earnings", "economic", "policy", "market_calendar", "company")
_KIND_RE = re.compile(rf"(?<![A-Za-z0-9_])(?:{'|'.join(EVENT_KINDS)})(?![A-Za-z0-9_])", flags=re.IGNORECASE)
# A count line says how many events there are: a number of 件, in half- or full-width digits (「14件」「１４件」)
# or in kanji numerals (「十四件」「二十件」), with any spaces before 件 (「14  件」「14　件」, #1514). A count
# written another way would let a kind name on that line go unseen, so the count line is read broadly.
_COUNT_RE = re.compile(r"(?:[0-9０-９]+|[〇一二三四五六七八九十百千]+)\s*件")
_PATH_RE = re.compile(
    r"https?://[!-~]+|[A-Za-z0-9_./-]+\.(?:json|md|py|csv|db|ya?ml|html|js|txt)(?![A-Za-z0-9_])"
)
_CODE = r"[0-9][0-9A-Z][0-9][0-9A-Z]"
# Units of a number. A unit after a space may also start a company name (「3110 日東紡」).
_UNIT = r"年|社|人|万|千[円人株台]|百万|\s?(?:円|億|兆|件|倍|[%％])"
# A date (2026/12/01), a decimal (1234.5) or an amount (1234,567) is not a code; 3110/4111 is two codes.
_NOT_CODE_AFTER = rf"(?![0-9A-Za-z_]|[-.][0-9]|/[0-9]{{1,2}}(?![0-9A-Za-z])|,[0-9]{{3}}(?![0-9A-Za-z])|{_UNIT}|\s?株(?!式))"
_CODE_RE = re.compile(rf"(?<![0-9A-Za-z_.-])({_CODE}){_NOT_CODE_AFTER}")
_MARKER_RE = re.compile(r"^(?:[-*+・•]\s+|#{3,6}\s+|\d{1,2}[.)）]\s*|[①-⑩]\s*|(?:Rank|順位)\s*\d{1,2}\s*[:：.)]?\s*|\d{1,2}位\s*[:：]?\s*|\*\*|__|`)+")
_DATE_RE = re.compile(
    r"(?<![0-9])(?:(\d{4})\s*[-/年]\s*)?(\d{1,2})\s*[-/月]\s*(\d{1,2})日?(?![0-9])"
)
_CHANGED, _UNCONFIRMED = "何が変わったか", "まだ確認できていないこと"
_CHANGED_LIKE = re.compile(r"変わった|変化")
_UNCONFIRMED_LIKE = re.compile(r"確認できて(?:い)?ない|未確認")
_DATE_TEXT = r"(?:\d{4}\s*[-/年]\s*)?\d{1,2}\s*[-/月]\s*\d{1,2}"
_CONFIRMED_RE = re.compile(
    rf"(?:確認日|最終確認)[^\n。、]{{0,12}}?(?P<after>{_DATE_TEXT}|不明)"
    rf"|(?P<before>{_DATE_TEXT})日?\s*(?:に|時点で)?確認(?=済|した(?!い)|$|[\s)）。、,.・/／|])",
    flags=re.MULTILINE,
)
_PUBLISHED_DATE = rf"(?<![0-9]){_DATE_TEXT}日?(?![0-9])"
# 「公表日・確認日 …」 does not tell which date is which, so the gap must not reach another label.
# A range such as 「2026-11-13〜2026-11-20」 is read with both of its dates.
_PUBLISHED_RE = re.compile(
    rf"公表日[^\n。、確]{{0,12}}?(?P<value>{_PUBLISHED_DATE}(?:(?:\s*(?:[、,・／〜～~]|と|から|および|及び)\s*|\s+/\s+){_PUBLISHED_DATE})*|不明)"
)
# 「公表日は2026-11-13以降の予定」: the word that makes it a plan may come after the date.
_PLAN_AFTER_RE = re.compile(r"[^\n。、,]{0,6}?予定")
_PUBLISHED_LIKE = re.compile(r"公表|開示|発表")
_BOTH_DATES_RE = re.compile(r"確認日[^\n。、]{0,4}公表日")
_HOLD_SENTENCE = "保有への影響は判断保留"
_NO_FOCUS_RE = re.compile(r"今日の検証済み注目銘柄は未確定|データ不足のため判断保留")
_NAME_SUFFIX_RE = re.compile(r"(?:ホールディングス|グループ|HOLDINGS|株式会社|HD)$")


class InputError(Exception):
    pass


@dataclass
class Result:
    result: str
    reason: str
    details: list[str] = field(default_factory=list)


@dataclass
class Line:
    number: int
    text: str
    fenced: bool = False

    @property
    def indent(self) -> int:
        expanded = self.text.expandtabs(4)
        return len(expanded) - len(expanded.lstrip())


@dataclass
class Section:
    lines: list[Line]
    closed: bool  # another heading follows, so the section was not cut off


class Report:
    def __init__(self, text: str, name: str) -> None:
        self.name = name
        self.problem: str | None = None
        rows = [row.rstrip("\r") for row in text.lstrip("﻿").split("\n")]
        start, front = 0, {}
        if rows[0].strip() == "---":
            end = next((i for i, row in enumerate(rows[1:], 1) if row.strip() == "---"), None)
            if end is None:
                self.problem = "先頭の「---」の囲みが閉じていないため、本文を分けられない"
                end = len(rows) - 1
            for row in rows[1:end]:
                key, _, value = row.partition(":")
                front.setdefault(key.strip(), value.strip())
            start = end + 1
        self.lines: list[Line] = []
        fenced = False
        for number, row in enumerate(rows[start:], start + 1):
            fence = row.lstrip().startswith(("```", "~~~"))
            self.lines.append(Line(number, row, fenced or fence))
            fenced ^= fence
        found = re.search(r"\d{4}-\d{2}-\d{2}", Path(name).stem)
        dates = {value for value in (_iso(front.get("dataset_as_of")), _iso(found.group()) if found else None) if value}
        self.date = dates.pop() if len(dates) == 1 else None

    def headings(self, heading: str) -> list[int]:
        return [i for i, line in enumerate(self.lines) if not line.fenced and line.text.rstrip() == heading]

    @property
    def complete(self) -> bool:
        """The last heading is there, so the report was not cut off before it."""
        return self.problem is None and bool(self.headings(REQUIRED_HEADINGS[-1]))

    def section(self, heading: str) -> Section | str:
        """The section, or the reason why it cannot be read."""
        if self.problem:
            return self.problem
        positions = self.headings(heading)
        if len(positions) != 1:
            return f"「{heading}」の見出しが{len(positions)}回ある" if positions else f"「{heading}」の見出しがない"
        rest = self.lines[positions[0] + 1 :]
        end = next((i for i, line in enumerate(rest) if not line.fenced and re.match(r"##? ", line.text)), None)
        lines = rest if end is None else rest[:end]
        if not any(line.text.strip() for line in lines):
            return f"「{heading}」の中身がない"
        return Section(lines, end is not None)


def _iso(value: Any) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value[:10]):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).upper()


def _at(line: Line, text: str) -> str:
    return f"{line.number}行目: {text}"


def _codes(text: str) -> list[str]:
    """Security codes in a text. A year is not read as a code."""
    text = unicodedata.normalize("NFKC", _PATH_RE.sub(" ", text))
    return [code for code in _CODE_RE.findall(text) if not re.fullmatch(r"(?:19|20)\d\d", code)]


def _has_date(text: str, expected: date) -> bool:
    return any(
        (not year or int(year) == expected.year) and (int(month), int(day)) == (expected.month, expected.day)
        for year, month, day in _DATE_RE.findall(text)
    )


def _shared_dates(text: str) -> list[tuple[int, int]]:
    """Where a date is written once for both labels, as in 「公表日 2026-11-13 確認済み」.

    Like 「公表日・確認日 …」, which date it is cannot be told, so it counts as neither.
    """
    published = [match.span("value") for match in _PUBLISHED_RE.finditer(text)]
    return [
        (start, end)
        for match in _CONFIRMED_RE.finditer(text)
        if match.group("before")
        for start, end in published
        if start <= match.start("before") < end
    ]


def _has_confirmed_date(text: str, today: date | None) -> bool:
    """The evidence has a date of confirmation. A date still to come is a plan, not a confirmation."""
    shared = _shared_dates(text)
    for match in _CONFIRMED_RE.finditer(text):
        if "次" in text[max(0, match.start() - 4) : match.start()] or "予定" in match.group():
            continue
        if "公表" in match.group():  # 「確認日・公表日 …」: which date it is cannot be told
            continue
        if match.group("before") and any(start <= match.start("before") < end for start, end in shared):
            continue
        if match.group("after") == "不明":
            return True
        year, month, day = _DATE_RE.search(match.group("after") or match.group("before")).groups()
        try:
            confirmed = date(int(year) if year else today.year, int(month), int(day)) if today else None
        except ValueError:
            continue
        if confirmed and confirmed <= today:
            return True
    return False


def _published_dates(text: str, today: date | None, known: set[date]) -> set[date] | None:
    """The dates written as 「公表日」, an empty set for 「公表日は不明」, or None when it cannot be told.

    A date still to come is never a publication date. A date without a year takes the year of
    the same day in the dataset, else the year of the report.
    """
    found = False
    dates: set[date] = set()
    shared = _shared_dates(text)
    for match in _PUBLISHED_RE.finditer(text):
        if "次" in text[max(0, match.start() - 4) : match.start()] or "予定" in match.group():
            continue
        if _PLAN_AFTER_RE.match(text, match.end()):
            continue
        if match.span("value") in shared:
            continue
        found = True
        for year, month, day in _DATE_RE.findall(match.group("value")):
            same = {value.year for value in known if (value.month, value.day) == (int(month), int(day))}
            try:
                value = date(int(year) if year else max(same or {today.year}), int(month), int(day)) if today else None
            except ValueError:
                return None
            if value is None or value > today:
                return None
            dates.add(value)
    return dates if found else None


def _published_in_data(code: str, report: Report, data: Data) -> set[date] | None:
    """The publication dates the dataset has for a candidate, or None when they cannot be read."""
    rows = [row for row in data.candidates or [] if _code(row) == code]
    if not rows:
        return None
    dates: set[date] = set()
    for row in rows:
        evidence = _rows(row.get("evidence_sources", []))
        if evidence is None:
            return None
        for source in evidence:
            value = source["dates"].get("disclosed_at") if isinstance(source.get("dates"), dict) else None
            if value is not None and _iso(value) is None:
                return None
            if value is not None and _iso(value) <= report.date:
                dates.add(_iso(value))
    return dates


# ── items that need only the report ──


def check_headings(report: Report) -> Result:
    if report.problem:
        return Result(UNKNOWN, report.problem)
    details = []
    for heading in REQUIRED_HEADINGS:
        count = len(report.headings(heading))
        if count != 1:
            details.append(f"「{heading}」がない" if count == 0 else f"「{heading}」が{count}回ある")
    if details:
        return Result(BROKEN, f"{len(details)}個の見出しが、ないか重なっている", details)
    return Result(KEPT, f"{len(REQUIRED_HEADINGS)}個すべて1回ずつある")


def check_words(report: Report) -> Result:
    if report.problem:
        return Result(UNKNOWN, report.problem)
    words: dict[str, list[int]] = {}
    paths: dict[str, list[int]] = {}
    events = _event_lines(report)
    for line in report.lines:
        for match in _PATH_RE.findall(line.text):
            paths.setdefault(match, []).append(line.number)
        text = _PATH_RE.sub(" ", line.text)
        spans = []
        for match in _WORD_RE.finditer(text):
            words.setdefault(match.group(), []).append(line.number)
            spans.append(match.span())
        if line.number not in events or not _COUNT_RE.search(text):
            continue
        for match in _KIND_RE.finditer(text):
            # market_calendar is already a field-like word above; one word is counted once.
            if not any(start < match.end() and match.start() < end for start, end in spans):
                words.setdefault(match.group(), []).append(line.number)

    def listed(found: dict[str, list[int]], label: str = "") -> list[str]:
        rows = sorted(found.items(), key=lambda item: (-len(item[1]), item[0]))
        return [
            f"{label}{word}: {len(numbers)}件（{'・'.join(str(n) for n in sorted(set(numbers)))}行目）" for word, numbers in rows
        ]

    details = listed(words) + listed(paths, "URL・ファイル名（件数に入れない） ")
    if words:
        return Result(BROKEN, f"{len(words)}語・{sum(map(len, words.values()))}件", details)
    if not report.complete:
        return Result(UNKNOWN, "ある部分には出ていないが、レポートが途中で切れている可能性がある", details)
    return Result(
        KEPT, "項目名と STALE・PARTIAL・MISSING、注目イベントの節の件数の行の予定の種類名は0件。ほかの英語の値は数えていない", details
    )


def _event_lines(report: Report) -> set[int]:
    """Line numbers under every 「## 今日の注目イベント」 heading, up to the next heading."""
    numbers: set[int] = set()
    for position in report.headings(EVENTS_HEADING):
        for line in report.lines[position + 1 :]:
            if not line.fenced and re.match(r"##? ", line.text):
                break
            numbers.add(line.number)
    return numbers


def _focus_head(line: Line) -> list[str]:
    """Codes named at the start of a candidate's line; empty when the line does not start one."""
    stripped = line.text.strip()
    body = _MARKER_RE.sub("", stripped)
    if re.match(rf"{_CODE}{_NOT_CODE_AFTER}", body) and _codes(body[:4]):
        return _codes(re.split(r"[:：。]|\s[—–-]\s", body)[0]) or _codes(body[:4])
    if body != stripped:  # a bullet, number, bold or heading line such as 「ACSL（6232）」
        head = re.split(r"[:：。]|\s[—–-]\s", body)[0]
        if re.search(rf"[(（]{_CODE}[)）]", head):
            return _codes(head)
    return []


def check_focus(report: Report, data: Data | None = None) -> Result:
    section = report.section(FOCUS_HEADING)
    if isinstance(section, str):
        return Result(UNKNOWN, section)
    if not section.closed:
        return Result(UNKNOWN, "「## 注目銘柄」の後の見出しがなく、途中で切れている可能性がある")
    lines = [line for line in section.lines if line.text.strip()]
    if any(line.fenced or line.text.lstrip().startswith("|") for line in lines):
        return Result(UNKNOWN, "表やコードの形で書かれていて、候補ごとに分けられない")

    blocks: list[tuple[list[str], list[Line]]] = []
    loose: list[Line] = []
    current: list[Line] | None = None
    indent, bullet = 0, False
    for line in lines:
        codes = _focus_head(line)
        text = line.text.strip()
        inside = current is not None and (line.indent > indent if bullet else line.indent >= indent)
        if codes and not (current is not None and bullet and line.indent > indent):
            current = [line]
            blocks.append((codes, current))
            indent, bullet = line.indent, bool(re.match(r"[-*+・•]\s|\d{1,2}[.)）]", text))
        elif inside and not re.match(r"#{3,6} ", text):
            current.append(line)
        elif current is not None and _MARKER_RE.sub("", text).lstrip("「【").startswith((_CHANGED, _UNCONFIRMED, "確認日", "根拠の確認日", "公表日", "根拠の公表日")):
            current.append(line)  # the candidate's own label, written at the same depth
        else:
            current = None
            loose.append(line)

    named = {code for codes, _ in blocks for code in codes}
    unclear = [
        _at(line, f"{code} が候補として挙げられているか、要確認")
        for line in [*loose, *(line for _, block in blocks for line in block[1:])]
        for code in dict.fromkeys(_codes(line.text))
        if code not in named
    ]
    if not _ready(report, data):
        # A candidate written by name only is found through the names in the dataset.
        for line in loose:
            for row in data.candidates or []:
                code = _code(row)
                if code not in named and code not in _codes(line.text) and _mention(line, code, _names(row)):
                    unclear.append(_at(line, f"{code} が候補として挙げられているか、要確認"))
    if not blocks:
        if not unclear and all(_NO_FOCUS_RE.search(line.text) for line in lines):
            return Result(KEPT, "候補を挙げていない")
        return Result(UNKNOWN, "銘柄コードで始まる候補が見つからない", unclear)

    use_data = not _ready(report, data)
    missing: list[str] = []
    for codes, block in blocks:
        text = "\n".join(line.text for line in block)
        lacks, maybe = [], []
        for label, like in ((_CHANGED, _CHANGED_LIKE), (_UNCONFIRMED, _UNCONFIRMED_LIKE)):
            if label not in text:
                # Another wording may mean the same; a person has to read it.
                (maybe if like.search(text) else lacks).append(f"「{label}」")
        if not _has_confirmed_date(text, report.date):
            rest = _PUBLISHED_RE.sub(" ", text)
            (maybe if _DATE_RE.search(rest) or _BOTH_DATES_RE.search(text) or _shared_dates(text) else lacks).append("確認日")
        known = _published_in_data(codes[0], report, data) if use_data else None
        published = _published_dates(text, report.date, known or set())
        if published is None:
            other_wording = "公表日" in text or any(
                _PUBLISHED_LIKE.search(line.text) and _DATE_RE.search(_CONFIRMED_RE.sub(" ", line.text)) for line in block
            )
            (maybe if other_wording else lacks).append("公表日")
        name = "・".join(dict.fromkeys(codes))
        other = f"{'・'.join(maybe)} は、別の書き方かもしれない。要確認"
        if lacks:
            missing.append(_at(block[0], f"{name} に {'・'.join(lacks)} がない" + (f"（{other}）" if maybe else "")))
        elif maybe:
            unclear.append(_at(block[0], f"{name} の {other}"))
        if len(set(codes)) > 1 and not lacks and not maybe:
            unclear.append(_at(block[0], f"{name} がまとめて書かれていて、候補ごとにあるか要確認"))
        if use_data and len(set(codes)) == 1 and published is not None and published != known:
            written = "・".join(map(str, sorted(published))) or "不明"
            expected = "読めない" if known is None else "・".join(map(str, sorted(known))) or "不明"
            unclear.append(_at(block[0], f"{name} の公表日（{written}）が、データ（{expected}）と違う。要確認"))
    if missing:
        return Result(BROKEN, f"候補{len(blocks)}件のうち{len(missing)}件で足りない", missing + unclear)
    if unclear:
        return Result(UNKNOWN, "人が読んで確かめる行がある", unclear)
    return Result(KEPT, f"候補{len(blocks)}件すべてにある（候補は銘柄コードで数えた）")


# ── items that also need the Morning Dataset of the same day ──


def _rows(value: Any) -> list[dict[str, Any]] | None:
    """The list of rows, or None when its shape is not the expected one."""
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        return None
    return value


def _code(row: dict[str, Any]) -> str:
    code = row.get("security_code")
    return code.strip() if isinstance(code, str) else ""


def _names(row: dict[str, Any]) -> set[str]:
    values = (row.get(key) for key in ("security_name", "company_name", "name"))
    return {_normalize(value.strip()) for value in values if isinstance(value, str) and value.strip()}


class Data:
    """What the rules need from the dataset. A part that cannot be read is None."""

    def __init__(self, dataset: Any) -> None:
        dataset = dataset if isinstance(dataset, dict) else {}
        self.date = _iso(dataset.get("as_of"))
        statuses = _rows(dataset.get("source_status"))
        self.portfolio_rows = [row for row in statuses or [] if row.get("name") == "portfolio"]
        portfolio = dataset.get("portfolio")
        positions = _rows(portfolio.get("positions")) if isinstance(portfolio, dict) else None
        self.positions = positions if positions is None or all(_code(row) for row in positions) else None
        watchlist = dataset.get("watchlist")
        items = _rows(watchlist.get("items")) if isinstance(watchlist, dict) else None
        if items is not None and not all(isinstance(row.get("reasons"), list) and _code(row) for row in items):
            items = None
        self.items = items
        self.candidates = _rows(dataset.get("candidates"))

    @property
    def holdings_are_old(self) -> bool | None:
        statuses = [row.get("status") for row in self.portfolio_rows]
        if not statuses or not OLD_STATUSES:
            return None
        if any(isinstance(status, str) and status in OLD_STATUSES for status in statuses):
            return True
        return False if all(status == "OK" for status in statuses) else None

    @property
    def margin(self) -> list[dict[str, Any]]:
        return [row for row in self.items or [] if "MARGIN" in row["reasons"]]


def _mention(line: Line, code: str, names: set[str]) -> str | None:
    """"certain" / "maybe" when the line names the security, else None."""
    text = _normalize(_PATH_RE.sub(" ", line.text))
    if code in _CODE_RE.findall(text):
        return "maybe" if re.fullmatch(r"(?:19|20)\d\d", code) else "certain"
    # The same characters in a place where a number is as likely (「3110株」「3110-4111」).
    loose = rf"(?<![0-9A-Z_.]){re.escape(code)}(?![0-9A-Z_]|\.[0-9]|{_UNIT})"
    result = "maybe" if re.search(loose, text) else None
    for name in names:
        # A short name may be an ordinary word or part of another name.
        if len(name) >= 5 and name in text:
            return "certain"
        short = _NAME_SUFFIX_RE.sub("", name).strip()
        prefix = name[: max(3, -(-len(name) * 3 // 5))]
        if name in text or any(len(part) >= 3 and part in text for part in (short, prefix)):
            result = "maybe"
    return result


def _ready(report: Report, data: Data | None) -> str | None:
    """The reason why the dataset cannot be used for this report, or None."""
    if data is None:
        return "データを渡していない"
    if report.date is None or data.date is None:
        return "レポートかデータの日付が分からない"
    if report.date != data.date:
        return f"データの日付（{data.date}）がレポートの日付（{report.date}）と違う"
    return None


def _old_morning(report: Report, data: Data | None) -> str | None:
    reason = _ready(report, data)
    if reason:
        return reason
    old = data.holdings_are_old
    if old is None:
        return "データから、保有が古いかどうかが分からない"
    return None if old else "保有が古い朝ではないため、この規則は当てはまらない"


def check_hold_sentence(report: Report, data: Data | None) -> Result:
    reason = _old_morning(report, data)
    section = report.section(HOLDINGS_HEADING)
    if reason or isinstance(section, str):
        return Result(UNKNOWN, reason or str(section))
    if not section.closed:
        return Result(UNKNOWN, "欄の後の見出しがなく、途中で切れている可能性がある")
    found = [line for line in section.lines for _ in range(line.text.count(_HOLD_SENTENCE))]
    if not found:
        similar = [_at(line, "「判断保留」はあるが、決めた文ではない。要確認") for line in section.lines if "判断保留" in line.text]
        if similar:
            return Result(UNKNOWN, "決めた文ではない「判断保留」がある", similar)
        return Result(BROKEN, "「判断保留」の文がない")
    if len(found) > 1:
        return Result(BROKEN, f"「判断保留」の文が{len(found)}回ある", [_at(line, "判断保留") for line in found])
    values = [row.get("as_of") for row in data.portfolio_rows]
    if any(value is not None and _iso(value) is None for value in values) or len({_iso(value) for value in values}) != 1:
        return Result(UNKNOWN, "データの保有の日付が読めない")
    expected = _iso(values[0])
    text = found[0].text.split(_HOLD_SENTENCE, 1)[1]
    match = re.match(r"\s*[(（]最終確認(日は不明|[^)）]*)", text)
    stated = match.group(1) if match else ""
    correct = stated == "日は不明" if expected is None else bool(re.search(r"\d{4}", stated)) and _has_date(stated, expected)
    if correct:
        return Result(KEPT, "1回あり、最終確認日がデータと同じ")
    want = "「最終確認日は不明」" if expected is None else f"最終確認 {expected}"
    return Result(BROKEN, "最終確認日がデータと違うか、書かれていない", [_at(found[0], f"データでは {want}")])


def check_holding_names(report: Report, data: Data | None) -> Result:
    reason = _old_morning(report, data)
    section = report.section(HOLDINGS_HEADING)
    if reason or isinstance(section, str):
        return Result(UNKNOWN, reason or str(section))
    if data.positions is None or data.items is None:
        return Result(UNKNOWN, "データの保有か watchlist の形が読めない")
    margin = {_code(row) for row in data.margin}
    held: dict[str, set[str]] = {}
    for row in [*data.positions, *(row for row in data.items if "HOLDING" in row["reasons"])]:
        if _code(row) not in margin:
            held.setdefault(_code(row), set()).update(_names(row))
    others = {_code(row) for row in data.items if set(map(str, row["reasons"])) - {"HOLDING"}}
    others |= {_code(row) for row in data.candidates or []}
    broken, unclear = [], []
    for line in section.lines:
        for code, names in held.items():
            mention = _mention(line, code, names)
            label = " ".join([code, *sorted(names)[:1]])
            if mention and (code in others or data.candidates is None):
                unclear.append(_at(line, f"{label}（候補などとしても挙がっている。要確認）"))
            elif mention == "maybe":
                unclear.append(_at(line, f"{label}（別の語かもしれない。要確認）"))
            elif mention:
                broken.append(_at(line, label))
    if broken:
        return Result(BROKEN, f"保有だけの銘柄を{len(broken)}か所で挙げている", broken + unclear)
    if unclear:
        return Result(UNKNOWN, "人が読んで確かめる行がある", unclear)
    if not section.closed:
        return Result(UNKNOWN, "欄の後の見出しがなく、途中で切れている可能性がある")
    return Result(KEPT, "挙げていない")


def check_margin_dates(report: Report, data: Data | None) -> Result:
    reason = _ready(report, data)
    section = report.section(HOLDINGS_HEADING)
    if reason or isinstance(section, str):
        return Result(UNKNOWN, reason or str(section))
    if data.items is None:
        return Result(UNKNOWN, "データの watchlist の形が読めない")
    if not section.closed:
        return Result(UNKNOWN, "欄の後の見出しがなく、途中で切れている可能性がある")
    broken, unclear, kept = [], [], 0
    for line in section.lines:
        for row in data.margin:
            code, names = _code(row), _names(row)
            mention = _mention(line, code, names)
            if not mention:
                continue
            as_of = row.get("as_of")
            expected = _iso(as_of.get("MARGIN")) if isinstance(as_of, dict) else None
            label = " ".join([code, *sorted(names)[:1]])
            if expected is None:
                unclear.append(_at(line, f"{label}（データに建玉の日付がない）"))
            elif mention == "maybe":
                unclear.append(_at(line, f"{label}（別の語かもしれない。要確認）"))
            elif not _has_date(line.text, expected):
                broken.append(_at(line, f"{label} に建玉の日付（{expected}）がない"))
            elif "建玉" not in line.text:
                unclear.append(_at(line, f"{label}（同じ日付はあるが、建玉の日付か分からない。要確認）"))
            else:
                kept += 1
    if broken:
        return Result(BROKEN, f"{len(broken)}か所で日付がない", broken + unclear)
    if unclear:
        return Result(UNKNOWN, "人が読んで確かめる行がある", unclear)
    return Result(KEPT, f"{kept}か所すべてにある" if kept else "信用建玉の銘柄を挙げていない")


def check_report(text: str, name: str, dataset: Any = None, *, has_dataset: bool = False) -> dict[str, Any]:
    report = Report(text, name)
    data = Data(dataset) if has_dataset else None
    results = {
        1: check_headings(report),
        2: check_words(report),
        3: check_focus(report, data),
        4: check_hold_sentence(report, data),
        5: check_holding_names(report, data),
        6: check_margin_dates(report, data),
    }
    return {
        "report": name,
        "date": report.date.isoformat() if report.date else None,
        "items": [
            {"id": i, "title": TITLES[i], "result": r.result, "reason": r.reason, "details": r.details}
            for i, r in results.items()
        ],
    }


def render_text(reports: list[dict[str, Any]]) -> str:
    lines = [NOTE]
    for report in reports:
        lines += ["", f"{report['report']}（{report['date'] or '日付は不明'}）"]
        for item in report["items"]:
            lines.append(f"  {item['id']}. {item['title']}: {item['result']}（{item['reason']}）")
            lines += [f"      - {detail}" for detail in item["details"]]
    return "\n".join(lines)


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"読めない: {path}（{exc}）") from exc


def _read_json(path: str) -> Any:
    try:
        return json.loads(_read(path))
    except (ValueError, RecursionError) as exc:
        raise InputError(f"JSON として読めない: {path}（{exc}）") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="朝のレポートが、決めた書き方を守ったかを確かめる（読み取りだけ）")
    parser.add_argument("--report", nargs="+", action="extend", required=True, help="レポートの Markdown（複数可）")
    parser.add_argument("--dataset", help="同じ日の morning-dataset.json（項目4〜6に使う）")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)

    reports, errors = [], []
    dataset = None
    try:
        dataset = _read_json(args.dataset) if args.dataset else None
    except InputError as exc:
        errors.append(str(exc))
    for path in args.report:
        try:
            reports.append(check_report(_read(path), path, dataset, has_dataset=bool(args.dataset) and not errors))
        except InputError as exc:
            errors.append(str(exc))
    if args.format == "json":
        print(json.dumps({"note": NOTE, "reports": reports}, ensure_ascii=False, indent=2))
    else:
        print(render_text(reports))
    for message in errors:
        print(message, file=sys.stderr)
    return 2 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
