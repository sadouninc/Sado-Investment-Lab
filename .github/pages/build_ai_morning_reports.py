from __future__ import annotations

import html
import importlib.util
import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site-src"
REPORT_DIR = ROOT / "05_Daily_Reports" / "Morning"
DIAG_DIR = ROOT / "data" / "generated" / "diagnostics" / "openai"
MORNING_DATASET = ROOT / "data" / "generated" / "public" / "morning-dataset.json"
DEVELOPING_SIGNALS_BUILDER = Path(__file__).with_name("build_developing_signals.py")
JST = timezone(timedelta(hours=9))


def front_matter(title: str, description: str, permalink: str) -> str:
    return (
        "---\n"
        "layout: site\n"
        f"title: {title}\n"
        f"description: {description}\n"
        f"permalink: {permalink}\n"
        "---\n\n"
    )


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.rstrip() + "\n", encoding="utf-8")


def strip_source_front_matter(text: str) -> str:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end >= 0:
            return text[end + 5 :].lstrip()
    return text


def report_date(path: Path) -> str:
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.stem):
        return path.stem
    return path.stem


def section_content(text: str, *headings: str) -> str:
    """Return a level-2 report section without performing AI re-summarization."""
    body = strip_source_front_matter(text)
    sections = list(re.finditer(r"^##\s+(.+?)\s*$", body, re.MULTILINE))
    for index, match in enumerate(sections):
        if match.group(1).strip() not in headings:
            continue
        end = sections[index + 1].start() if index + 1 < len(sections) else len(body)
        return body[match.end() : end].strip()
    return ""


# #1563: words the AI uses as small headings inside a section. A line made only of
# one of these (optionally with a note in brackets, e.g. 「事実（最新バー基準）」)
# is not a summary. 「解釈: 本文」 keeps its body.
HEADING_WORDS = (
    "事実",
    "前提",
    "ファクト",
    "主要株価",
    "注記",
    "解釈",
    "方針",
    "方針案",
    "補足",
    "概要",
    "含意",
)
_HEADING_WORD_RE = re.compile(
    r"^(" + "|".join(HEADING_WORDS) + r")\s*(?:（([^）]*)）|\(([^)]*)\))?\s*(?:[:：]\s*(.*))?$"
)
# The same words as a leading tag: 「[事実] 日経225 …」「[前提/事実] …」.
_HEADING_TAG_RE = re.compile(r"^[\[［]([^\]］]{1,20})[\]］]\s*(.*)$")
# A parent bullet that only introduces its child bullets (e.g. 「日本」「米国」).
_MAX_PARENT_HEADING_CHARS = 40
CARD_HEADLINE_LIMIT = 70
NO_HEADLINE_LABEL = "要約なし — 本文で確認"
_MARKDOWN_HEADING_RE = re.compile(r"^#{1,6}(?:\s|$)")


def _clean_line(raw: str) -> str:
    line = raw.strip()
    line = re.sub(r"^[-*+]\s+", "", line)
    line = re.sub(r"^\d+[.)]\s+", "", line)
    line = re.sub(r"^>\s*", "", line)
    line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
    line = re.sub(r"`([^`]+)`", r"\1", line)
    line = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", line)
    return re.sub(r"\s+", " ", line).strip()


def _section_items(text: str) -> list[tuple[int, str]]:
    """(indent, cleaned text) of each non-empty line; Markdown headings are skipped.

    Only ATX headings (``#`` to ``######`` followed by a space or the end of
    the line) are headings, so an empty ``##`` line is skipped too (#1575).
    A body line such as ``#1 日銀会合を通過。`` is kept (❤️レイ P3-1, #1573).
    """
    items: list[tuple[int, str]] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or _MARKDOWN_HEADING_RE.match(stripped):
            continue
        line = _clean_line(raw)
        if line:
            items.append((len(raw) - len(raw.lstrip()), line))
    return items


def _heading(line: str) -> tuple[str, str] | None:
    """(label with its note, body) when the line starts with a heading word, else None."""
    word = _HEADING_WORD_RE.fullmatch(line)
    if word:
        label = word.group(1) + (word.group(2) or word.group(3) or "")
        return label, (word.group(4) or "").strip()
    tag = _HEADING_TAG_RE.fullmatch(line)
    if tag:
        # A bracket made only of separators (「[/]」) has no words and is not a heading.
        words = [part for part in re.split(r"[/／・,、\s]+", tag.group(1)) if part]
        if words and all(word in HEADING_WORDS for word in words):
            return tag.group(1), tag.group(2).strip()
    return None


def _body_lines(items: list[tuple[int, str]]) -> list[str]:
    """Lines that carry content, skipping heading words and parents that only introduce children."""
    bodies: list[str] = []
    for index, (indent, line) in enumerate(items):
        has_children = index + 1 < len(items) and items[index + 1][0] > indent
        heading = _heading(line)
        content = heading[1] if heading else line
        if not content:
            continue
        if has_children and "。" not in content and len(content) <= _MAX_PARENT_HEADING_CHARS:
            continue
        bodies.append(content)
    return bodies


def _truncate(line: str, limit: int) -> str:
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def compact_summary(text: str, *, limit: int = 110) -> str:
    """Extract the first statement with content deterministically (no AI re-summarization)."""
    bodies = _body_lines(_section_items(text))
    return _truncate(bodies[0], limit) if bodies else ""


def interpretation_summary(text: str) -> str:
    """The body of the first interpretation item: its own text after the colon, or its first child."""
    items = _section_items(text)
    for index, (indent, line) in enumerate(items):
        heading = _heading(line)
        # 「解釈」, or a heading whose note says it is the interpretation (「補足（解釈）」).
        if not heading or "解釈" not in heading[0]:
            continue
        if heading[1]:
            return heading[1]
        children: list[tuple[int, str]] = []
        for child_indent, child in items[index + 1 :]:
            if child_indent <= indent:
                break
            children.append((child_indent, child))
        bodies = _body_lines(children)
        if bodies:
            return bodies[0]
    return ""


def first_sentence(line: str) -> str:
    end = line.find("。")
    return line[: end + 1] if 0 <= end < len(line) - 1 else line


def card_headline(text: str) -> str:
    """One short sentence for a past report card (#1563).

    Order: the market 「解釈」 body → the first market body → the first strategy body.
    Only text written in that day's report is used.
    """
    market = section_content(text, "市場概況", "Market")
    for candidate in (
        interpretation_summary(market),
        compact_summary(market, limit=10_000),
        compact_summary(section_content(text, "今日の戦略", "Today Strategy"), limit=10_000),
    ):
        if candidate:
            return _truncate(first_sentence(candidate), CARD_HEADLINE_LIMIT)
    return NO_HEADLINE_LABEL


def report_card_summary(text: str) -> dict[str, str]:
    """Build navigation metadata only from stable report sections."""
    market = compact_summary(section_content(text, "市場概況", "Market"))
    strategy = compact_summary(section_content(text, "今日の戦略", "Today Strategy"))
    watch = compact_summary(section_content(text, "注目銘柄", "Key Watch", "Watchlist"))
    risk = compact_summary(section_content(text, "リスク要因", "Risk Factors"))
    return {
        "market": market,
        "strategy": strategy,
        "watch": watch,
        "risk": risk,
        "headline": card_headline(text),
    }


def generated_at_label(value: object) -> str:
    """Format diagnostics generated_at for the owner-facing latest card in JST."""
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        return ""
    return parsed.astimezone(JST).strftime("%Y-%m-%d %H:%M JST")


def dataset_status_label(status: object) -> str:
    """Keep internal status semantics while making the primary label Japanese-first."""
    normalized = str(status or "unknown").strip().upper()
    labels = {
        "OK": "データ状態: 取得済み",
        "COMPLETE": "データ状態: 取得済み",
        "PARTIAL": "データ状態: 一部取得できていません",
        "STALE": "データ状態: 情報が古いため再確認が必要",
        "UNAVAILABLE": "データ状態: 現在取得できません",
        "UNKNOWN": "データ状態: 確認できません",
    }
    return labels.get(normalized, f"データ状態: 確認が必要 ({normalized})")


UNVERIFIED_FOCUS_LABEL = "今日の検証済み注目銘柄は未確定"
# Past reports describe their own date, not today (⭐️ミナ UX note).
DATED_UNVERIFIED_FOCUS_LABEL = "当日時点の検証済み注目銘柄は未確定"
VERIFIED_FOCUS_LABEL = "注目（候補データで検証済み・投資推奨ではありません）"
UNVERIFIED_MEMO_POINTER = "（未検証のAI候補メモは詳細ページで確認）"
# Shown once under the past-report heading instead of on every past card (⭐️ミナ D-P2-1, #1573).
PAST_FOCUS_NOTE = "過去の日の注目銘柄は、検証済みの日だけ表示します。未検証のAI候補メモは各日の詳細ページで確認できます。"
# Existing book.css body-color token; no new color or class (⭐️ミナ D-P3-1, #1573).
_PAST_HEADLINE_STYLE = "color:var(--ink);"
SECURITY_CODE_RE = re.compile(r"^[0-9][0-9A-Z][0-9][0-9A-Z]$")
_WATCH_HEADING_RE = re.compile(r"^##\s+(?:注目銘柄|Key Watch|Watchlist)\s*$", re.MULTILINE)
_MAX_NAME_CHARS = 60

VerifiedPair = tuple[str, str]


def verified_candidates(diagnostics: object, day: str) -> tuple[VerifiedPair, ...]:
    """Return canonical (security_code, company_name) pairs verified for this report day.

    The pairs come from the deterministic ``candidate_focus`` record written from
    canonical candidate rows, never from AI prose. Legacy diagnostics, malformed
    records, any malformed entry, or a record for another date fail closed.
    """
    if not isinstance(diagnostics, dict):
        return ()
    focus = diagnostics.get("candidate_focus")
    if not isinstance(focus, dict) or focus.get("verified_focus_available") is not True:
        return ()
    if focus.get("as_of") != day:
        return ()
    entries = focus.get("verified_candidates")
    if not isinstance(entries, list) or not entries:
        return ()
    pairs: list[VerifiedPair] = []
    for entry in entries:
        if not isinstance(entry, dict):
            return ()
        code, name = entry.get("security_code"), entry.get("company_name")
        if not isinstance(code, str) or not SECURITY_CODE_RE.fullmatch(code):
            return ()
        if not isinstance(name, str) or not name.strip() or "\n" in name or len(name) > _MAX_NAME_CHARS:
            return ()
        pairs.append((code, name.strip()))
    return tuple(pairs)


def _pair_labels(pairs: tuple[VerifiedPair, ...]) -> str:
    return " / ".join(f"{code} {name}" for code, name in pairs)


def watch_line(
    summary: dict[str, str], *, pairs: tuple[VerifiedPair, ...] = (), latest: bool = False
) -> str:
    """Verified focus is rendered only from canonical pairs.

    Unverified AI security names are kept off list cards entirely and are shown
    only on the detail page under an explicit unverified-memo notice.
    """
    if pairs:
        return f"{VERIFIED_FOCUS_LABEL}: {_pair_labels(pairs)}"
    label = UNVERIFIED_FOCUS_LABEL if latest else DATED_UNVERIFIED_FOCUS_LABEL
    return f"注目: {label}{UNVERIFIED_MEMO_POINTER}"


def watch_section_notice(diagnostics: object, pairs: tuple[VerifiedPair, ...]) -> str:
    memo = (
        "以下はAIが候補データから書いたメモで、銘柄ごとの照合はしていません。"
        "当日の推奨・新しい材料・現在の保有を示すものではありません。"
    )
    if pairs:
        labels = html.escape(_pair_labels(pairs))
        return f"> **{VERIFIED_FOCUS_LABEL}: {labels}**  \n> {memo}\n\n"
    focus = diagnostics.get("candidate_focus") if isinstance(diagnostics, dict) else None
    reason = focus.get("reason") if isinstance(focus, dict) else None
    detail = html.escape(str(reason)) if reason else "この日の候補が検証済みかどうかの記録がありません"
    return f"> **{DATED_UNVERIFIED_FOCUS_LABEL}。** {memo}（理由: {detail}）\n\n"


# ── #1461: why each candidate is worth a look, taken from the dataset as written ──

CANDIDATE_REASONS_TITLE = "候補と見る理由（データから）"
CANDIDATE_REASONS_LEAD = (
    "調べる順の目安です。買い候補の順位ではありません。"
    "保有の記述は記録した時点のもので、今の保有は確かめていません。"
)
MAX_CANDIDATE_REASONS = 5
SIGNAL_LABELS = {
    "investment_relevance": "見る理由",
    "change_signal": "変わったこと",
    "theme_relevance": "テーマ",
    "valuation_interest": "割安さ",
    "research_gap": "調べ足りない点",
}
# #1480: these two are long, so each card keeps them in a closed disclosure.
FOLDED_LABELS = ("変わったこと", "テーマ")
CONFIRMED_LABEL = "確認日（Lab）"
DISCLOSED_LABEL = "公表日"
# A signal starts only at the beginning or right after "; ", and is followed by its
# score and then its text, the next signal or the end (candidate_selector.selection_reason).
_SIGNAL_RE = re.compile(
    r"(?:^|; )(" + "|".join(SIGNAL_LABELS) + r") -?\d+(?:\.\d+)?(?:e[+-]?\d+)?(?: — |(?=; )|$)"
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_IN_TEXT_RE = re.compile(r"(?<![0-9])\d{4}-\d{2}-\d{2}(?![0-9])")
# The page is read by Liquid and Markdown before it becomes HTML.
_MARKUP_ENTITIES = str.maketrans({char: f"&#{ord(char)};" for char in "{}|*_`[]\\~"})


def _safe(value: str) -> str:
    """One line of outside text that HTML, Liquid and Markdown all leave as it is."""
    return html.escape(" ".join(value.split())).translate(_MARKUP_ENTITIES)


def _iso_date(value: object) -> date | None:
    if not isinstance(value, str) or not _ISO_DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _finite(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _dict_rows(value: object) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def load_morning_dataset() -> dict:
    """The candidate section is optional: a missing or broken file must not stop the build."""
    try:
        payload = json.loads(MORNING_DATASET.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return payload if isinstance(payload, dict) else {}


def split_selection_reason(value: object) -> list[tuple[str, str]]:
    """Split into (Japanese label, text as written). An unknown shape stays in one piece."""
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return [(SIGNAL_LABELS["investment_relevance"], "理由の記録がありません")]
    matches = list(_SIGNAL_RE.finditer(text))
    if not matches or matches[0].start() != 0:
        return [(SIGNAL_LABELS["investment_relevance"], text)]
    ends = [match.start() for match in matches[1:]] + [len(text)]
    return [
        (SIGNAL_LABELS[match.group(1)], text[match.end() : end].strip() or "説明の記録がありません")
        for match, end in zip(matches, ends)
    ]


def ranked_candidates(dataset: dict) -> list[dict]:
    statuses = [
        row.get("status") for row in _dict_rows(dataset.get("source_status")) if row.get("name") == "candidates"
    ]
    if not statuses or any(status != "OK" for status in statuses):
        return []
    rows = [
        row
        for row in _dict_rows(dataset.get("candidates"))
        if isinstance(row.get("security_code"), str)
        and SECURITY_CODE_RE.fullmatch(row["security_code"])
        and _finite(row.get("total_priority"))
        and _finite(row.get("rank"))
        and row["rank"] > 0
        and row["rank"] == int(row["rank"])
    ]
    return sorted(rows, key=lambda row: row["rank"])[:MAX_CANDIDATE_REASONS]


def evidence_label(row: dict, as_of: date) -> str:
    confirmed = _iso_date(row.get("evidence_as_of"))
    if confirmed is None or confirmed > as_of:
        label = "確認日は不明"
    else:
        days = (as_of - confirmed).days
        label = f"{confirmed.isoformat()}（{f'{days}日前' if days else '当日'}）"
    return label + ("。日付のない根拠を含む" if row.get("evidence_has_undated") is True else "")


def disclosed_label(row: dict, as_of: date) -> str:
    """The newest disclosure date of the evidence up to the page's day (#1480).

    A date after the page's day is never used; how many sources there were is not shown.
    #1484: when some evidence has no usable disclosure date (no ``dates`` dict, no or a
    broken ``disclosed_at``, or one after the page's day), the date is marked as the newest
    among the dated evidence, so it is not read as the date of all of it.
    """
    days = [
        day if isinstance(dates := source.get("dates"), dict)
        and (day := _iso_date(dates.get("disclosed_at"))) is not None
        and day <= as_of else None
        for source in _dict_rows(row.get("evidence_sources"))
    ]
    found = [day for day in days if day is not None]
    if not found:
        return "公表日は不明"
    newest = max(found).isoformat()
    return f"{newest}。日付のある根拠のうち最新" if len(found) < len(days) else newest


def _keep_dates_whole(escaped: str) -> str:
    """Keep each YYYY-MM-DD on one line with the existing Design System part (no new CSS).

    ``.codex-data-date__fact`` is ``inline-block``, so ``overflow-wrap: anywhere`` of the
    card cannot break inside the date. ``<time>`` is not used: ``.watch-card time`` would
    restyle the date as a small accent label.
    """
    return _DATE_IN_TEXT_RE.sub(lambda match: f'<span class="codex-data-date__fact">{match.group(0)}</span>', escaped)


def _dl(items: list[tuple[str, str]]) -> str:
    return "<dl>" + "".join(f"<dt>{label}</dt><dd>{_keep_dates_whole(_safe(text))}</dd>" for label, text in items) + "</dl>"


def upcoming_earnings(dataset: dict, code: str, as_of: date) -> list[str]:
    events = dataset.get("events")
    found: list[tuple[date, str]] = []
    for row in _dict_rows(events.get("earnings") if isinstance(events, dict) else None):
        day, title = _iso_date(row.get("date")), row.get("title")
        if row.get("security_code") != code or day is None or day < as_of:
            continue
        if isinstance(title, str) and title.strip():
            found.append((day, title))
    return [f"{day.isoformat()} {title}" for day, title in sorted(found)]


def candidate_reasons_section(dataset: object, day: str) -> str:
    """Why to look at each candidate, only on the page for the dataset's own day."""
    if not isinstance(dataset, dict) or dataset.get("as_of") != day:
        return ""
    as_of = _iso_date(day)
    if as_of is None:
        return ""
    cards: list[str] = []
    for row in ranked_candidates(dataset):
        code, name = row["security_code"], row.get("company_name")
        heading = f"{code} {name}" if isinstance(name, str) and name.strip() not in ("", code) else code
        reasons = split_selection_reason(row.get("selection_reason"))
        folded = [item for item in reasons if item[0] in FOLDED_LABELS]
        items = [item for item in reasons if item[0] not in FOLDED_LABELS]
        items.append((CONFIRMED_LABEL, evidence_label(row, as_of)))
        items.append((DISCLOSED_LABEL, disclosed_label(row, as_of)))
        items += [("決算の予定", text) for text in upcoming_earnings(dataset, code, as_of)]
        disclosure = ""
        if folded:
            summary = "・".join(label for label in FOLDED_LABELS if any(item[0] == label for item in folded))
            disclosure = (
                f'<details class="codex-disclosure"><summary>{summary}</summary>'
                f'<div class="codex-disclosure__body">{_dl(folded)}</div></details>'
            )
        cards.append(f'<article class="watch-card"><h4>{_safe(heading)}</h4>{_dl(items)}{disclosure}</article>')
    if not cards:
        return ""
    # tex2jax_ignore / mathjax_ignore: a "$" in the text must not be read as a formula.
    return (
        '<section class="tex2jax_ignore mathjax_ignore" aria-labelledby="morning-candidate-reasons">\n'
        f'<h3 id="morning-candidate-reasons">{CANDIDATE_REASONS_TITLE}</h3>\n'
        f"<p>{CANDIDATE_REASONS_LEAD}</p>\n"
        '<div class="watch-grid">\n' + "\n".join(cards) + "\n</div>\n</section>\n\n"
    )


def annotate_watch_section(text: str, diagnostics: object, day: str, dataset: object = None) -> str:
    """Always label the AI watch section as an unverified memo (display only).

    The source report is not rewritten. When canonical verified pairs exist for
    this report day they are shown separately above the memo. The reasons to look at
    each candidate come first, from ``dataset`` when it is for the same day.
    """
    match = _WATCH_HEADING_RE.search(text)
    if not match:
        return text
    notice = candidate_reasons_section(dataset, day)
    notice += watch_section_notice(diagnostics, verified_candidates(diagnostics, day))
    insert_at = match.end() + 1
    return text[:insert_at] + "\n" + notice + text[insert_at:].lstrip("\n")


def card_detail(
    summary: dict[str, str],
    status: object,
    *,
    generated_at: object = None,
    verified_pairs: tuple[VerifiedPair, ...] = (),
    latest: bool = False,
) -> str:
    """Preserve the established decision summary while adding freshness metadata."""
    rows: list[str] = []
    updated = generated_at_label(generated_at)
    if updated:
        rows.append(f"更新: {updated}")
    if summary.get("market"):
        rows.append(f"市場: {summary['market']}")
    if summary.get("strategy"):
        rows.append(f"戦略: {summary['strategy']}")
    if verified_pairs or summary.get("watch"):
        rows.append(watch_line(summary, pairs=verified_pairs, latest=latest))
    elif summary.get("risk"):
        rows.append(f"リスク: {summary['risk']}")
    rows.append(dataset_status_label(status))
    return "<br>".join(html.escape(row) for row in rows)


def past_card_detail(
    summary: dict[str, str],
    status: object,
    *,
    verified_pairs: tuple[VerifiedPair, ...] = (),
) -> str:
    """A past card: the day's one-sentence point, verified focus only, and the data state (#1563, #1573).

    The sentence is the lead and uses the body color (existing ``--ink`` token);
    focus and data state keep the card's supplementary color. A day without
    verified pairs gets no focus row: the list explains that once, above the
    past cards (``PAST_FOCUS_NOTE``), and unverified AI names never appear here.
    """
    headline = html.escape(summary.get("headline") or NO_HEADLINE_LABEL)
    rows = [f'<span style="{_PAST_HEADLINE_STYLE}">{headline}</span>']
    if verified_pairs:
        rows.append(html.escape(watch_line(summary, pairs=verified_pairs, latest=False)))
    rows.append(html.escape(dataset_status_label(status)))
    return "<br>".join(rows)


LATEST_HEADING = "今日まず見る"
# #1579: the newest report is older than the morning data, so today's report was not generated.
# #1584: keep the bracketed part on one line so a phone-width heading breaks before it,
# not inside 「未生成」 (same inline style as the Home dates; no class, CSS or color).
STALE_LATEST_HEADING = '最新のレポート<span style="white-space:nowrap;">（本日分は未生成）</span>'


def stale_latest_note(day: str, dataset_as_of: object) -> str:
    """The one-line notice when the newest report is older than the morning data's day (#1579).

    The reference day is the dataset's ``as_of`` only, never the build clock, so the
    same input gives the same page. An unreadable ``as_of`` or report day, an equal
    day, or a report newer than the data gives no notice (nothing is guessed).
    """
    as_of, report_day = _iso_date(dataset_as_of), _iso_date(day)
    if as_of is None or report_day is None or report_day >= as_of:
        return ""
    return f"本日（{as_of.isoformat()}）の朝レポートは生成されていません。以下は {report_day.isoformat()} の内容です。"


def latest_report_card(
    day: str,
    url: str,
    summary: dict[str, str],
    status: object,
    generated_at: object = None,
    verified_pairs: tuple[VerifiedPair, ...] = (),
    dataset_as_of: object = None,
) -> str:
    """Render the latest decision-oriented report before any implementation explanation.

    When the newest report is older than the morning data (#1579), the heading and a
    first line in the card say it is not today's report, and the focus row uses the
    dated label instead of the one that points at today.
    """
    note = stale_latest_note(day, dataset_as_of)
    heading = STALE_LATEST_HEADING if note else LATEST_HEADING
    lead = f'<span style="{_PAST_HEADLINE_STYLE}">{html.escape(note)}</span>' if note else ""
    detail = card_detail(
        summary, status, generated_at=generated_at, verified_pairs=verified_pairs, latest=not note
    )
    return (
        '<section aria-labelledby="morning-latest">\n'
        f'<h2 id="morning-latest">{heading}</h2>\n'
        f'<a class="content-card" href="{{{{ \'{url}\' | relative_url }}}}">'
        f"{lead}"
        f'<strong>最新レポート {html.escape(day)}</strong>'
        f"<span>{detail}</span></a>\n"
        '</section>\n'
    )


def build() -> None:
    sources = sorted(REPORT_DIR.glob("*.md"), reverse=True) if REPORT_DIR.exists() else []
    dataset = load_morning_dataset()
    cards: list[str] = []
    latest: tuple[str, str, dict[str, str], object, object, tuple[VerifiedPair, ...]] | None = None
    for source in sources:
        day = report_date(source)
        url = f"/reports/morning/{day}/"
        diagnostics_path = DIAG_DIR / f"{day}.json"
        diagnostics = {}
        if diagnostics_path.exists():
            diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
        model = diagnostics.get("model", "unknown")
        tokens = diagnostics.get("total_tokens")
        status = diagnostics.get("dataset_status", "unknown")
        generated_at = diagnostics.get("generated_at")
        report_text = source.read_text(encoding="utf-8")
        summary = report_card_summary(report_text)
        pairs = verified_candidates(diagnostics, day)
        if latest is None:
            latest = (day, url, summary, status, generated_at, pairs)
        else:
            cards.append(
                f'<a class="content-card" href="{{{{ \'{url}\' | relative_url }}}}">'
                f"<strong>{day}</strong><span>{past_card_detail(summary, status, verified_pairs=pairs)}</span></a>"
            )
        page = front_matter(
            f"朝の市場レポート {day}",
            "Morning Datasetを分析した朝の市場・投資チェック",
            url,
        )
        page += (
            '<p class="breadcrumb"><a href="{{ \'/reports/morning/\' | relative_url }}">'
            f"朝の市場レポート</a> / {day}</p>\n\n"
        )
        page += annotate_watch_section(strip_source_front_matter(report_text), diagnostics, day, dataset)
        if diagnostics:
            page += (
                "\n\n## API Diagnostics\n\n"
                f"- Model: `{model}`\n"
                f"- Dataset status: `{status}`\n"
                f"- Input tokens: `{diagnostics.get('input_tokens')}`\n"
                f"- Output tokens: `{diagnostics.get('output_tokens')}`\n"
                f"- Total tokens: `{tokens}`\n"
                f"- Execution: `{diagnostics.get('execution_seconds')} sec`\n"
                f"- Estimated cost USD: `{diagnostics.get('estimated_cost_usd')}` "
                f"({diagnostics.get('cost_basis')})\n"
            )
        write(SITE / "reports" / "morning" / day / "index.md", page)

    index = front_matter(
        "朝の市場レポート",
        "最新日の市場要点・戦略・注目銘柄から確認できる朝の投資チェック",
        "/reports/morning/",
    )
    index += "# 朝の市場レポート\n\n"
    if latest:
        index += latest_report_card(*latest, dataset_as_of=dataset.get("as_of")) + "\n"
        if cards:
            index += (
                "## 過去のレポート\n\n"
                f'<p class="muted">{html.escape(PAST_FOCUS_NOTE)}</p>\n\n'
                "<div class=\"content-grid\">\n"
            )
            index += "\n".join(cards) + "\n</div>\n\n"
        index += (
            "<details class=\"codex-disclosure\">\n"
            "<summary>このレポートについて</summary>\n"
            "<div class=\"codex-disclosure__body\" markdown=\"1\">\n\n"
            "Morning Datasetを基に生成した朝レポートの履歴です（旧称: AI Morning Reports）。"
            "一覧では市場概況・今日の戦略・注目銘柄を先に確認できます。\n\n"
            "生成処理のmodel / token / execution / costは個別レポート末尾のAPI Diagnosticsで確認できます。"
            "AIの出力は判断材料であり、事実データと推論を分離して扱います。\n\n"
            "</div>\n</details>\n"
        )
    else:
        index += "まだ朝の市場レポートは生成されていません。\n"
    write(SITE / "reports" / "morning" / "index.md", index)


def publish_developing_signals() -> None:
    """Publish the canonical Developing Signals read model in the existing post-build phase."""
    spec = importlib.util.spec_from_file_location("build_developing_signals", DEVELOPING_SIGNALS_BUILDER)
    if spec is None or spec.loader is None:
        raise RuntimeError("Developing Signals builder unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.build()


if __name__ == "__main__":
    build()
    publish_developing_signals()
