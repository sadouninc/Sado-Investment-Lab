"""#1662（#1647 研究速報フィード S2）: 研究速報 /research-feed/ の Pages 生成スクリプト。

担当: 🪐ソラ（SORA_SCHEDULED）
種別: Implementation（Work Contract #1662、🎐リン）

入力は read model（``research-feed-read-model-v1``、``scripts/research_feed.py`` の ``build_feed`` の
出力。``scripts/research_feed_collect.py`` の出力でもよい）の JSON ファイル**だけ**。形式の正本は
``docs/platform/research-feed-v1.md``（画面は §7）。

守ること:

* 公開は #1816（#1647 S3）: ``publish-site.yml`` の build が #1815 のコメントを取得し
  （``scripts/research_feed_fetch.py``）、その read model を ``--feed`` でこのスクリプトに渡す。
  read model はコミットしない（公開の成果物だけに入る）。
* カードの時刻は3つを分けて出す（#1816 仕様 6）: 原発表（``event_as_of``）、発見・記録（``recorded_at``）、
  速報に登録（``feed_published_at``）。以前の発見の再掲を新着に見せない。
* ファイルが**無い**ときは「掲載元がまだ決まっていないため、速報はありません」の空の状態。
  **読めない・壊れている・schema が違う**ときは「速報を読み込めませんでした（理由）。速報が無いという
  意味ではありません」だけを出し、中身は一切出さない（``build_yume.py`` の unavailable と同じ考え方）。
  読めていないときは「速報はレビュー前の内容を含みます」の枠も出さない（#1816、⭐️ミナ P3）。
* 並びは read model のまま（``feed_published_at`` の新しい順）。並べ替えない。
* 画面に出す文字列はすべて ``esc()``（HTML と Liquid の両方で文字のまま）。リンクは ``https://`` で
  始まり危ない文字を含まないものだけ ``href`` にする。それ以外（``http://``・``javascript:`` など）は
  文字として出す。
* ``rejected`` の中身は出さない（件数だけ）。read model に無い値を他から計算しない。
  ``age_days`` が ``null`` なら「不明」。
* 状態の色は Design System（#320）の**既存の** ``data-state`` トークンだけを使う。棄却は灰（``unavailable``）と
  文字で示し、``critical`` は重要度・高の表示にだけ使う（#1691）。版の番号は「版 N」と書く（#1691）。

速報は担当の第一報で、レビュー前の内容を含む。投資判断・売買推奨ではない。
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FEED_FILE = ROOT / "data" / "research" / "feed" / "read-model.json"
SITE_DIR = ROOT / "site-src" / "research-feed"
PERMALINK = "/research-feed/"
REPO_BLOB_BASE = "https://github.com/sadouninc/Sado-Investment-Lab/blob/main/"

SUPPORTED_SCHEMA = "research-feed-read-model-v1"
JST = timezone(timedelta(hours=9), "JST")

# 状態（doc §2）。色は既存の data-state トークンだけ。
STATUSES = {
    "flash": {"label": "速報", "state": "unknown"},
    "investigating": {"label": "調査中", "state": "unknown"},
    "review_waiting": {"label": "レビュー待ち", "state": "unknown"},
    "verified": {"label": "検証済み", "state": "normal"},
    "corrected": {"label": "訂正", "state": "challenging"},
    # #1691（⭐️ミナ D-P3-2）: 棄却は灰（unavailable）と文字「棄却」で示す。銘柄の悪材料（critical）と読ませない。
    "retracted": {"label": "棄却", "state": "unavailable"},
}
IMPORTANCES = {"high": "高", "normal": "通常", "low": "低"}

# href にしてよいリンク: https:// で始まり、空白・引用符・山かっこ・バッククォート・制御文字を含まない。
# 照合は fullmatch（re.match と $ は末尾の改行の直前でも一致するため。❤️レイ P3-1）。
SAFE_HTTPS_RE = re.compile(r"^https://[^\s\"'<>`\\\x00-\x1f\x7f]+$")
PR_LINK_RE = re.compile(r"^https://github\.com/sadouninc/sado-investment-lab/pull/([1-9][0-9]*)$", re.IGNORECASE)
REPO_PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")

ITEM_STRING_FIELDS = ("research_id", "theme", "author", "source_url", "event_as_of", "recorded_at",
                      "feed_published_at", "status", "importance", "summary")
ITEM_STRING_LIST_FIELDS = ("tickers", "open_questions", "formal_links", "warnings")
COUNT_FIELDS = ("input", "items", "rejected", "duplicates")

TEXT = {
    "title": "研究速報",
    "lead": "研究の新着を、レビューや公開を待たずに新しい順に並べます。速報と正式な成果は分けて表示します。",
    "caution_title": "速報はレビュー前の内容を含みます",
    "caution_body": "速報は担当の第一報で、レビュー前の内容を含みます。正式な成果は『正式証跡』のリンク先です。投資判断・売買推奨ではありません。",
    "missing_title": "速報はありません",
    "missing_body": "掲載元がまだ決まっていないため、速報はありません。",
    "unavailable_title": "読み込めません",
    "unavailable_body": "速報を読み込めませんでした（{reason}）。速報が無いという意味ではありません。",
    "empty_title": "0件",
    "empty_body": "表示できる速報はありません。",
    "items_title": "新着（{count}件）",
    "items_order": "速報に登録した時刻の新しい順です。",
    "warnings_title": "注意",
    "history_title": "前の版（{count}件）",
    "counts": "入力 {input}件・表示 {items}件・除外 {rejected}件・重複 {duplicates}件（除外した記録の中身は表示しません）",
    "none": "—",
    "unknown": "不明",
}


class FeedError(ValueError):
    """read model を安全に表示できない（読めない・形が違う）。"""


class FeedMissing(FeedError):
    """read model のファイルが無い（掲載元が未決定）。"""


def esc(value: Any) -> str:
    """HTML と Liquid（``{{`` / ``{%``）の両方で文字のまま出す。"""
    return html.escape(str(value), quote=True).replace("{", "&#123;").replace("}", "&#125;")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _validate_item(item: Any, where: str) -> None:
    if not isinstance(item, dict):
        raise FeedError(f"{where} が object ではない")
    for key in ITEM_STRING_FIELDS:
        if not isinstance(item.get(key), str):
            raise FeedError(f"{where}.{key} が文字列ではない")
    if not _is_int(item.get("revision")) or item["revision"] < 1:
        raise FeedError(f"{where}.revision が 1 以上の整数ではない")
    if item.get("hypothesis_impact") is not None and not isinstance(item["hypothesis_impact"], str):
        raise FeedError(f"{where}.hypothesis_impact が文字列か null ではない")
    if "hypothesis_impact" not in item:
        raise FeedError(f"{where}.hypothesis_impact がない")
    for key in ITEM_STRING_LIST_FIELDS:
        if not _is_str_list(item.get(key)):
            raise FeedError(f"{where}.{key} が文字列の一覧ではない")
    if "age_days" not in item or not (item["age_days"] is None or (_is_int(item["age_days"]) and item["age_days"] >= 0)):
        raise FeedError(f"{where}.age_days が 0 以上の整数か null ではない")
    supersedes = item.get("supersedes", "missing")
    if supersedes == "missing":
        raise FeedError(f"{where}.supersedes がない")
    if supersedes is not None and not (
        isinstance(supersedes, dict) and _is_int(supersedes.get("revision")) and isinstance(supersedes.get("status"), str)
    ):
        raise FeedError(f"{where}.supersedes の形が違う")
    history = item.get("history")
    if not isinstance(history, list):
        raise FeedError(f"{where}.history が一覧ではない")
    for i, row in enumerate(history):
        if not (isinstance(row, dict) and _is_int(row.get("revision")) and isinstance(row.get("status"), str)
                and isinstance(row.get("feed_published_at"), str) and isinstance(row.get("summary"), str)):
            raise FeedError(f"{where}.history[{i}] の形が違う")


def validate_feed(feed: Any) -> None:
    """表示に使う項目の形だけを確かめる。合わなければ ``FeedError``。"""
    if not isinstance(feed, dict):
        raise FeedError("read model が object ではない")
    if feed.get("schema") != SUPPORTED_SCHEMA:
        raise FeedError(f"schema が {SUPPORTED_SCHEMA} ではない")
    if not isinstance(feed.get("generated_at"), str):
        raise FeedError("generated_at が文字列ではない")
    counts = feed.get("counts")
    if not isinstance(counts, dict):
        raise FeedError("counts の形が違う")
    for key in COUNT_FIELDS:
        if not _is_int(counts.get(key)) or counts[key] < 0:
            raise FeedError(f"counts.{key} が 0 以上の整数ではない")
    items = feed.get("items")
    if not isinstance(items, list):
        raise FeedError("items が一覧ではない")
    if not isinstance(feed.get("rejected"), list):
        raise FeedError("rejected が一覧ではない")
    for i, item in enumerate(items):
        _validate_item(item, f"items[{i}]")


def load_feed(path: Path = FEED_FILE) -> dict[str, Any]:
    if not path.exists():
        raise FeedMissing("read model のファイルがない")
    try:
        feed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FeedError(f"JSON として読めない（{type(exc).__name__}）") from exc
    validate_feed(feed)
    return feed


# --- 表示の部品 -------------------------------------------------------------


def safe_href(url: str) -> str | None:
    """``href`` にしてよい URL ならそのまま返す。だめなら ``None``（文字として出す）。"""
    return url if isinstance(url, str) and SAFE_HTTPS_RE.fullmatch(url) else None


def _link(url: str, text: str | None = None) -> str:
    href = safe_href(url)
    label = esc(text if text is not None else url)
    if href is None:
        return f'<span class="rf-plain-link">{esc(url)}</span>'
    return f'<a href="{esc(href)}" rel="noopener noreferrer">{label}</a>'


def _repo_path_href(path: str) -> str | None:
    if path.startswith(("/", "http:", "https:")) or "//" in path or not REPO_PATH_RE.fullmatch(path):
        return None
    if any(part in ("", ".", "..") for part in path.rstrip("/").split("/")):
        return None
    return REPO_BLOB_BASE + path


def formal_link_html(link: str) -> str:
    """正式証跡: PR はリンク、リポジトリ内の相対パスは GitHub 上のファイルへのリンク。それ以外は文字。"""
    match = PR_LINK_RE.fullmatch(link)
    if match:
        return _link(link, f"PR #{match.group(1)}")
    href = _repo_path_href(link)
    if href is not None:
        return f'<a href="{esc(href)}" rel="noopener noreferrer"><code>{esc(link)}</code></a>'
    return f'<span class="rf-plain-link">{esc(link)}</span>'


def format_time(value: str) -> str:
    """タイムゾーン付きの日時を JST の「YYYY-MM-DD HH:MM JST」にする。読めなければ元の文字列のまま。"""
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return value
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return value
    return parsed.astimezone(JST).strftime("%Y-%m-%d %H:%M JST")


def _chip(state: str, text: str) -> str:
    return f'<span class="codex-status-chip" data-state="{esc(state)}">{esc(text)}</span>'


def status_chip(status: str) -> str:
    entry = STATUSES.get(status)
    if entry is None:
        return _chip("unknown", f"不明（{status}）")
    return _chip(entry["state"], entry["label"])


def _status_label(status: str) -> str:
    entry = STATUSES.get(status)
    return entry["label"] if entry else f"不明（{status}）"


def _alert(state: str, title: str, body_html: str = "") -> str:
    inner = f"<strong>{esc(title)}</strong>"
    if body_html:
        inner += body_html if body_html.startswith("<ul") else f"<p>{body_html}</p>"
    return f'<div class="codex-alert" data-state="{esc(state)}" role="status">{inner}</div>'


def _fact(label: str, value_html: str) -> str:
    return f'<li><span class="rf-fact-label">{esc(label)}</span> {value_html}</li>'


def _nowrap(text: Any) -> str:
    return f'<span class="rf-nowrap">{esc(text)}</span>'


def item_card(item: dict[str, Any]) -> str:
    importance = item["importance"]
    high = importance == "high"
    meta = [status_chip(item["status"])]
    if high:
        meta.append(_chip("critical", "重要度: 高"))
    else:
        meta.append(f'<span class="rf-nowrap">重要度: {esc(IMPORTANCES.get(importance, f"不明（{importance}）"))}</span>')
    meta.append(f'<span class="rf-nowrap"><code>{esc(item["research_id"])}</code></span>')
    # #1691（⭐️ミナ D-P3-1）: 版の番号は「版 N」と書き、research_id の隣に置く。
    meta.append(_nowrap(f'版 {item["revision"]}'))

    parts = [f'<p class="codex-evidence__meta rf-meta">{" ".join(meta)}</p>',
             f'<p class="rf-summary">{esc(item["summary"])}</p>']

    if item["warnings"]:
        rows = "".join(f"<li>{esc(w)}</li>" for w in item["warnings"])
        parts.append(_alert("challenging", TEXT["warnings_title"], f'<ul class="rf-list">{rows}</ul>'))

    supersedes = item["supersedes"]
    if supersedes is not None:
        parts.append(
            f'<p class="rf-supersedes">版 {esc(supersedes["revision"])}'
            f'（{esc(_status_label(supersedes["status"]))}）を置き換えた版です。</p>'
        )

    tickers = "、".join(_nowrap(t) for t in item["tickers"]) or esc(TEXT["none"])
    age = item["age_days"]
    age_text = TEXT["unknown"] if age is None else f"{age}日前"
    facts = [
        _fact("銘柄", tickers),
        _fact("テーマ", esc(item["theme"])),
        _fact("担当", esc(item["author"])),
        # #1816 仕様 6（⭐️ミナ D1）: 時刻は3つを分ける。再掲は「発見・記録」が元の記録の時刻になる。
        _fact("原発表", f'{_nowrap(format_time(item["event_as_of"]))}（{esc(age_text)}）'),
        _fact("発見・記録", _nowrap(format_time(item["recorded_at"]))),
        _fact("速報に登録", _nowrap(format_time(item["feed_published_at"]))),
    ]
    impact = item["hypothesis_impact"]
    facts.append(_fact("投資仮説への影響", esc(impact) if impact is not None else esc(TEXT["none"])))
    if item["open_questions"]:
        rows = "".join(f"<li>{esc(q)}</li>" for q in item["open_questions"])
        facts.append(_fact("未確認事項", f'<ul class="rf-list">{rows}</ul>'))
    else:
        facts.append(_fact("未確認事項", esc(TEXT["none"])))
    facts.append(_fact("元の記録", _link(item["source_url"], "元の記録を開く")))
    if item["formal_links"]:
        links = "".join(f"<li>{formal_link_html(link)}</li>" for link in item["formal_links"])
        facts.append(_fact("正式証跡", f'<ul class="rf-list">{links}</ul>'))
    else:
        facts.append(_fact("正式証跡", "まだありません"))
    parts.append(f'<ul class="rf-facts">{"".join(facts)}</ul>')

    history = item["history"]
    if history:
        rows = "".join(
            f'<li><span class="rf-nowrap">版 {esc(h["revision"])}</span> {status_chip(h["status"])} '
            f'{_nowrap(format_time(h["feed_published_at"]))}<br>{esc(h["summary"])}</li>'
            for h in history
        )
        parts.append(
            f'<details class="codex-disclosure"><summary>{esc(TEXT["history_title"].format(count=len(history)))}</summary>'
            f'<div class="codex-disclosure__body"><ul class="rf-list">{rows}</ul></div></details>'
        )

    attr = ' data-importance="high"' if high else ""
    return f'<li class="codex-evidence rf-item"{attr}>{"".join(parts)}</li>'


def counts_html(counts: dict[str, int]) -> str:
    return f'<p class="codex-card-question rf-counts">{esc(TEXT["counts"].format(**{k: counts[k] for k in COUNT_FIELDS}))}</p>'


def caution_html() -> str:
    return _alert("unknown", TEXT["caution_title"], esc(TEXT["caution_body"]))


def body_html(feed: dict[str, Any]) -> str:
    items = feed["items"]  # read model の並びのまま
    parts = [caution_html(), '<section class="rf-section">',
             f'<h2>{esc(TEXT["items_title"].format(count=len(items)))}</h2>',
             f'<p class="codex-card-question">{esc(TEXT["items_order"])}</p>']
    if items:
        parts.append(f'<ul class="rf-items">{"".join(item_card(i) for i in items)}</ul>')
    else:
        parts.append(_alert("unknown", TEXT["empty_title"], esc(TEXT["empty_body"])))
    parts.append("</section>")
    parts.append(counts_html(feed["counts"]))
    return "\n".join(parts)


def missing_html() -> str:
    return "\n".join([caution_html(), _alert("unknown", TEXT["missing_title"], esc(TEXT["missing_body"]))])


def unavailable_html(reason: str) -> str:
    # #1816（⭐️ミナ P3）: 中身を出さないので「レビュー前の内容を含みます」の枠は出さない。
    return _alert("unavailable", TEXT["unavailable_title"], esc(TEXT["unavailable_body"].format(reason=reason)))


STYLE = """
.rf-section { margin: var(--codex-space-4) 0; }
.rf-nowrap { white-space: nowrap; }
.rf-items { list-style: none; padding: 0; margin: 0; display: grid; gap: var(--codex-space-3); }
.rf-item { overflow-wrap: anywhere; }
.rf-item[data-importance="high"] { border-left: .3rem solid var(--codex-state-critical); }
.rf-meta { display: flex; flex-wrap: wrap; align-items: center; gap: .35rem .6rem; margin: 0; }
.rf-summary { margin: var(--codex-space-2) 0; color: var(--codex-text-primary); }
.rf-supersedes { margin: var(--codex-space-2) 0; font-weight: 700; }
.rf-facts { list-style: none; padding: 0; margin: var(--codex-space-2) 0 0 0; display: grid; gap: .25rem; }
.rf-fact-label { color: var(--codex-text-muted); }
.rf-fact-label::after { content: ":"; }
.rf-list { padding-left: 1.25rem; margin: .15rem 0; }
.rf-plain-link { overflow-wrap: anywhere; color: var(--codex-text-muted); }
.rf-counts { margin-top: var(--codex-space-4); }
"""


def page_content(body: str, generated_at: str) -> str:
    return f"""---
layout: site
title: 研究速報
description: 研究の新着を新しい順に並べる（速報はレビュー前の内容を含みます。投資判断・売買推奨ではありません）
permalink: {PERMALINK}
---

<p class="breadcrumb"><a href="{{{{ '/' | relative_url }}}}">Home</a> / 研究速報</p>

<style>{STYLE}</style>

<div id="research-feed">
<div class="codex-page-header">
  <h1>{esc(TEXT["title"])}</h1>
  <p>{esc(TEXT["lead"])}</p>
  <div class="codex-page-header__meta"><span>生成: {esc(generated_at)}</span></div>
</div>

{body}
</div>
"""


def build(feed_file: Path = FEED_FILE, site_dir: Path = SITE_DIR) -> Path:
    try:
        feed = load_feed(feed_file)
        content = page_content(body_html(feed), format_time(feed["generated_at"]))
        print(f"Research feed page: items={len(feed['items'])} rejected={feed['counts']['rejected']}")
    except FeedMissing:
        content = page_content(missing_html(), TEXT["none"])
        print("Research feed page: read model がないため空の状態で生成")
    except FeedError as exc:
        content = page_content(unavailable_html(str(exc)), TEXT["unknown"])
        print(f"::warning::/research-feed/ は「読み込めません」で生成します: {exc}", file=sys.stderr)
    site_dir.mkdir(parents=True, exist_ok=True)
    page = site_dir / "index.md"
    page.write_text(content, encoding="utf-8")
    if f"permalink: {PERMALINK}" not in page.read_text(encoding="utf-8"):
        raise SystemExit("#1662 research-feed contract: permalink is missing")
    return page


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="研究速報の read model から /research-feed/ を生成する（#1662）")
    parser.add_argument("--feed", type=Path, default=FEED_FILE, help=f"read model の JSON（既定 {FEED_FILE.relative_to(ROOT)}）")
    parser.add_argument("--site-dir", type=Path, default=SITE_DIR, help="出力先（既定 site-src/research-feed）")
    args = parser.parse_args(argv)
    build(args.feed, args.site_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
