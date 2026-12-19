"""#1530 E4（最小版）: 💰ユメの仮想運用 /yume/ の Pages 生成。

担当: 🪐ソラ（SORA_SCHEDULED）
種別: Implementation（handoff #1530 7867372917 / 7865809725）

入力は ``data/yume/summary.json``（``yume-summary-v1``、#1530 E3 の公開要約）**だけ**。
台帳・日足・判断記録など、ほかのファイルは読まない。

守ること:

* 出すのは要約にある項目だけ: 運用開始日、台帳の基準日・日足の最終日・状態、注文ごとの
  判断ID・売買・銘柄・注文の種類・数量・状態・有効になった日・約定日・約定数量・終わった日
  （判断記録 #1531 へのリンク）、状態ごとの件数、注記。
* **成績の数値・金額・約定値は出さない。** 要約に無いものを他から計算しない。要約に出さない
  項目（``scripts/yume/summary.py`` の ``FORBIDDEN_KEYS``）が混ざっていたら、中身を一切出さず
  「読み込めません」のページにする。表示は許可した項目を名指しで取り出すだけなので、知らない
  キーは画面に出ない。
* ``status`` が ``OK`` でないときは、ページの先頭に「確定値ではありません」を出す。
* 要約が読めない・形が違うときは、推測で埋めずに「読み込めません」のページにする（サイト全体の
  公開は止めない）。
* 既存の Design System（``design-system.css`` の ``codex-*`` 部品とトークン）だけを使う。
  ナビには追加しない（URL 直、⭐️ミナの確認で別に決める）。

仮想運用であり、実資金・実発注・投資助言ではない。
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SUMMARY_FILE = ROOT / "data" / "yume" / "summary.json"
SITE_DIR = ROOT / "site-src" / "yume"
PERMALINK = "/yume/"
DECISIONS_ISSUE_URL = "https://github.com/sadouninc/Sado-Investment-Lab/issues/1531"

SUPPORTED_SCHEMA = "yume-summary-v1"

# scripts/yume/summary.py の FORBIDDEN_KEYS と同じ（要約に現れてはいけないキー）。
# 生成スクリプトを import せず、ここでも持つ（Pages の生成を scripts の変更から切り離す）。
# 一致はテストで確かめる。
FORBIDDEN_KEYS = frozenset(
    {
        "price", "limit_price", "limit_price_basis", "reserve_price", "start_price", "average_cost",
        "cost_jpy", "notional_jpy", "cash_change_jpy", "value_jpy", "holdings_value_jpy",
        "reservation_jpy", "reserved_jpy", "usable_cash_before_jpy", "close", "open", "high", "low",
        "units", "post_fill_extreme", "range_low", "range_high", "benchmark_value_jpy", "cash_jpy",
        "initial_cash_jpy", "excess_vs_benchmark_jpy", "total_jpy", "cum_return_pct",
        "topix_cum_return_pct", "cash_ratio_pct", "cash_ratio", "return_pct", "return_rate",
        "excess_return_rate",
    }
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DECISION_ID_RE = re.compile(r"^YD-\d{8}-\d{2}$")
CODE_RE = re.compile(r"^[0-9A-Z]{1,8}$")

LEDGER_STATUSES = {
    "OK": {"label": "確定（OK）", "state": "normal"},
    "PARTIAL": {"label": "一部が確定していない（PARTIAL）", "state": "stale"},
    "UNKNOWN": {"label": "確定していない（UNKNOWN）", "state": "unknown"},
}

ORDER_STATUSES = {
    "PENDING": {"label": "未約定（有効期間中）", "state": "normal"},
    "FILLED": {"label": "約定", "state": "normal"},
    "EXPIRED": {"label": "失効（期間内に約定せず）", "state": "unknown"},
    "CANCELLED": {"label": "取消", "state": "unknown"},
    "INSUFFICIENT_CASH": {"label": "現金不足で不成立", "state": "challenging"},
    "NO_POSITION": {"label": "保有不足で不成立", "state": "challenging"},
    "INVALID_ORDER": {"label": "無効な注文", "state": "challenging"},
    "PRICE_MISSING": {"label": "日足が欠けて未決定", "state": "stale"},
    "UNKNOWN": {"label": "結果を決められない（UNKNOWN）", "state": "unknown"},
}
# 件数の欄に出す順番（契約 yume-summary-v1 の order_status の順）。
ORDER_STATUS_ORDER = tuple(ORDER_STATUSES)

# #1661（⭐️ミナ D-P3-2）: 台帳が出す status_reasons のコード → 日本語の説明。コードは隠さず併記する。
# scripts/yume/ledger.py が status_reasons に入れるコードを全部載せる（_empty_ledger と self.status_reasons）。
# 表に無いコードは推測で説明を作らず、コードだけを出す。
STATUS_REASONS = {
    "NO_START": "運用開始の記録がない",
    "BENCHMARK_MISSING": "比較用の TOPIX（1306）の日足が渡されていない",
    "BENCHMARK_UNREADABLE": "比較用の TOPIX（1306）の日足を読めない",
    "BENCHMARK_NO_ROWS": "比較用の TOPIX（1306）の日足に行がない",
    "BENCHMARK_START_PRICE_MISSING": "比較用の TOPIX（1306）の運用開始日の価格がない",
    "NO_TRADING_DAY_SINCE_START": "運用開始から取引日の日足がまだない",
    "PRICE_MISSING": "日足が欠けて約定・失効を決められない注文がある",
    "ORDER_UNKNOWN": "結果を決められない注文がある",
    "DEPENDS_ON_UNDETERMINED": "決まっていない注文の結果しだいで判定が変わる注文がある",
    "VALUATION_UNKNOWN": "評価を確定できない日がある",
}

SIDES = {"BUY": "買い", "SELL": "売り"}
ORDER_TYPES = {"LIMIT": "指値", "MARKET_NEXT_OPEN": "翌取引日の始値で成行"}

TEXT = {
    "title": "💰ユメの仮想運用",
    "lead": "AI トレーダー💰ユメの仮想運用で、注文がいまどうなっているかを並べます。約定と状態は Lab のコードが日足から機械的に計算したものです（ユメの自己申告ではありません）。",
    "virtual": "仮想運用です（実資金・実発注・投資助言ではありません）",
    "virtual_body": "成績の数値（評価額・損益率・TOPIX 比較など）と約定の明細（約定値・金額）は、この画面には出しません。非公開側で計算しています。",
    "not_final_title": "この台帳は確定値ではありません",
    "not_final_body": "日足の欠けや、結果を決められない注文があります。下の状態と件数は途中の値として読んでください。",
    "not_final_reasons": "理由",
    "unavailable_title": "読み込めません",
    "unavailable_body": "仮想運用の要約を読み込めませんでした（{reason}）。注文が無いという意味ではありません。",
    "basis_title": "基準",
    "orders_title": "注文（{count}件）",
    "orders_empty": "注文はまだ記録されていません。",
    "counts_title": "状態ごとの件数",
    "counts_mismatch": "件数の集計と注文の一覧が合いません（集計 {total}件・一覧 {listed}件）。どちらかが欠けている可能性があります。",
    "notes_title": "注記",
    "decision_link": "判断記録 #1531",
    "none": "—",
    "unknown_date": "不明",
}


class YumeSummaryError(ValueError):
    """要約を安全に表示できない（形が違う・出さない項目が混ざっている）。"""


def esc(value: Any) -> str:
    """HTML と Liquid（``{{`` / ``{%``）の両方で文字のまま出す。"""
    return html.escape(str(value), quote=True).replace("{", "&#123;").replace("}", "&#125;")


def _forbidden_paths(value: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key in FORBIDDEN_KEYS:
                found.append(f"{path}.{key}")
            found.extend(_forbidden_paths(child, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_forbidden_paths(child, f"{path}[{index}]"))
    return found


def _date_or_none(value: Any, where: str) -> None:
    if value is not None and not (isinstance(value, str) and DATE_RE.match(value)):
        raise YumeSummaryError(f"{where} が日付ではない")


def validate_summary(summary: Any) -> None:
    """表示に使う項目の形だけを確かめる。合わなければ ``YumeSummaryError``。"""
    if not isinstance(summary, dict):
        raise YumeSummaryError("要約が object ではない")
    forbidden = _forbidden_paths(summary)
    if forbidden:
        raise YumeSummaryError("出さない項目が含まれている: " + ", ".join(sorted(forbidden)))
    if summary.get("schema") != SUPPORTED_SCHEMA:
        raise YumeSummaryError(f"schema が {SUPPORTED_SCHEMA} ではない")
    for key in ("status", "status_reasons", "as_of", "market_data_as_of", "notes", "start", "order_counts", "orders"):
        if key not in summary:
            raise YumeSummaryError(f"必須の項目がない: {key}")
    if not isinstance(summary["status"], str):
        raise YumeSummaryError("status が文字列ではない")
    reasons = summary["status_reasons"]
    if not isinstance(reasons, list) or not all(isinstance(r, str) and r for r in reasons):
        raise YumeSummaryError("status_reasons が文字列の一覧ではない")
    if not (isinstance(summary["as_of"], str) and DATE_RE.match(summary["as_of"])):
        raise YumeSummaryError("as_of が日付ではない")
    _date_or_none(summary["market_data_as_of"], "market_data_as_of")
    notes = summary["notes"]
    if not isinstance(notes, list) or not all(isinstance(n, str) and n.strip() for n in notes):
        raise YumeSummaryError("notes が文字列の一覧ではない")
    start = summary["start"]
    if start is not None:
        if not isinstance(start, dict):
            raise YumeSummaryError("start が object ではない")
        if not (isinstance(start.get("decision_id"), str) and DECISION_ID_RE.match(start["decision_id"])):
            raise YumeSummaryError("start.decision_id の形が違う")
        if not (isinstance(start.get("start_date"), str) and DATE_RE.match(start["start_date"])):
            raise YumeSummaryError("start.start_date が日付ではない")
        _date_or_none(start.get("start_trading_day"), "start.start_trading_day")
    counts = summary["order_counts"]
    if not isinstance(counts, dict) or not isinstance(counts.get("by_status"), dict):
        raise YumeSummaryError("order_counts の形が違う")
    if not isinstance(counts.get("total"), int) or isinstance(counts.get("total"), bool) or counts["total"] < 0:
        raise YumeSummaryError("order_counts.total が 0 以上の整数ではない")
    for status, n in counts["by_status"].items():
        if not isinstance(status, str) or not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise YumeSummaryError("order_counts.by_status の形が違う")
    orders = summary["orders"]
    if not isinstance(orders, list):
        raise YumeSummaryError("orders が一覧ではない")
    for i, order in enumerate(orders):
        where = f"orders[{i}]"
        if not isinstance(order, dict):
            raise YumeSummaryError(f"{where} が object ではない")
        if not (isinstance(order.get("decision_id"), str) and DECISION_ID_RE.match(order["decision_id"])):
            raise YumeSummaryError(f"{where}.decision_id の形が違う")
        if not (isinstance(order.get("code"), str) and CODE_RE.match(order["code"])):
            raise YumeSummaryError(f"{where}.code の形が違う")
        for key in ("side", "order_type", "status"):
            if not isinstance(order.get(key), str):
                raise YumeSummaryError(f"{where}.{key} が文字列ではない")
        for key in ("quantity", "fill_quantity"):
            value = order.get(key)
            if key == "fill_quantity" and value is None:
                continue
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise YumeSummaryError(f"{where}.{key} が 1 以上の整数ではない")
        for key in ("effective_from", "fill_date", "closed_on"):
            _date_or_none(order.get(key), f"{where}.{key}")


def load_summary(path: Path = SUMMARY_FILE) -> dict[str, Any]:
    if not path.is_file():
        raise YumeSummaryError("要約のファイルがない")
    try:
        summary = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise YumeSummaryError(f"要約を JSON として読めない（{type(exc).__name__}）") from exc
    validate_summary(summary)
    return summary


def _label(table: dict[str, Any], key: str, unknown: str = "不明（{key}）") -> str:
    entry = table.get(key)
    if entry is None:
        return unknown.format(key=key)
    return entry["label"] if isinstance(entry, dict) else entry


def _state(table: dict[str, dict[str, str]], key: str) -> str:
    entry = table.get(key)
    return entry["state"] if entry else "unknown"


def _chip(state: str, text: str) -> str:
    return f'<span class="codex-status-chip" data-state="{esc(state)}">{esc(text)}</span>'


def _alert(state: str, title: str, body: str = "", extra: str = "") -> str:
    """``body`` は段落の中身（エスケープ済み）、``extra`` は段落の後ろに置く HTML（一覧など）。"""
    inner = f"<strong>{esc(title)}</strong>"
    if body:
        inner += f"<p>{body}</p>"
    inner += extra
    return f'<div class="codex-alert" data-state="{esc(state)}" role="status">{inner}</div>'


def _date(value: Any) -> str:
    text = TEXT["none"] if value is None else str(value)
    return f'<span class="yume-nowrap">{esc(text)}</span>'


def _fact(label: str, value_html: str) -> str:
    return f'<li><span class="yume-fact-label">{esc(label)}</span> {value_html}</li>'


def _sort_key(order: dict[str, Any]) -> str:
    return order["decision_id"]


def order_card(order: dict[str, Any]) -> str:
    side = SIDES.get(order["side"], f"不明（{order['side']}）")
    kind = ORDER_TYPES.get(order["order_type"], f"不明（{order['order_type']}）")
    status = order["status"]
    head = (
        f'<p class="codex-evidence__meta">{_chip(_state(ORDER_STATUSES, status), _label(ORDER_STATUSES, status))}</p>'
        f'<p class="yume-order-title"><span class="yume-nowrap">{esc(side)}</span> '
        f'<span class="yume-nowrap">{esc(order["code"])}</span> '
        f'<span class="yume-nowrap">{esc(order["quantity"])}株</span> '
        f'<span class="yume-nowrap">（{esc(kind)}）</span></p>'
    )
    facts = [
        _fact("判断ID", f'<a class="yume-nowrap" href="{esc(DECISIONS_ISSUE_URL)}" rel="noopener noreferrer">'
              f'{esc(order["decision_id"])}</a>'),
        _fact("有効になった日", _date(order.get("effective_from"))),
        _fact("約定日", _date(order.get("fill_date"))),
    ]
    if order.get("fill_quantity") is not None and order["fill_quantity"] != order["quantity"]:
        facts.append(_fact("約定数量", f'<span class="yume-nowrap">{esc(order["fill_quantity"])}株</span>'))
    facts.append(_fact("終わった日", _date(order.get("closed_on"))))
    return f'<li class="codex-evidence">{head}<ul class="yume-facts">{"".join(facts)}</ul></li>'


def counts_section(summary: dict[str, Any]) -> str:
    counts = summary["order_counts"]
    by_status = counts["by_status"]
    keys = [k for k in ORDER_STATUS_ORDER if k in by_status] + sorted(k for k in by_status if k not in ORDER_STATUSES)
    items = "".join(
        f'<li>{_chip(_state(ORDER_STATUSES, k), _label(ORDER_STATUSES, k))} '
        f'<span class="yume-nowrap">{esc(by_status[k])}件</span></li>'
        for k in keys
    )
    parts = [f'<h2>{esc(TEXT["counts_title"])}</h2>',
             f'<p class="codex-card-question">全体: <span class="yume-nowrap">{esc(counts["total"])}件</span></p>']
    if items:
        parts.append(f'<ul class="yume-counts">{items}</ul>')
    listed = len(summary["orders"])
    if counts["total"] != listed or sum(by_status.values()) != counts["total"]:
        parts.append(_alert("unavailable", "件数が合いません",
                            esc(TEXT["counts_mismatch"].format(total=counts["total"], listed=listed))))
    return f'<section class="yume-section">{"".join(parts)}</section>'


def reason_html(code: str) -> str:
    """理由のコード1つ。表にあれば「日本語の説明（コード）」、無ければコードだけ。"""
    text = STATUS_REASONS.get(code)
    if text is None:
        return f"<code>{esc(code)}</code>"
    return f'{esc(text)}（<code>{esc(code)}</code>）'


def body_html(summary: dict[str, Any]) -> str:
    parts: list[str] = []
    status = summary["status"]
    if status != "OK":
        reasons = summary["status_reasons"]
        extra = ""
        if reasons:
            # #1661: 理由は1件ずつ行を分ける（320px で「、」つなぎの長い1段落にしない）。
            items = "".join(f"<li>{reason_html(r)}</li>" for r in reasons)
            extra = f'<p class="yume-reasons-label">{esc(TEXT["not_final_reasons"])}:</p><ul class="yume-reasons">{items}</ul>'
        parts.append(_alert("stale" if status == "PARTIAL" else "unknown", TEXT["not_final_title"],
                            esc(TEXT["not_final_body"]), extra))
    parts.append(_alert("normal", TEXT["virtual"], esc(TEXT["virtual_body"])))

    start = summary["start"]
    facts = [
        _fact("台帳の状態", _chip(_state(LEDGER_STATUSES, status), _label(LEDGER_STATUSES, status))),
        _fact("台帳の基準日", _date(summary["as_of"])),
        _fact("日足の最終日", _date(summary["market_data_as_of"]) if summary["market_data_as_of"]
              else _date(TEXT["unknown_date"])),
        _fact("運用開始日", _date(start["start_date"]) if start else _date(TEXT["unknown_date"])),
    ]
    if start:
        facts.append(_fact("最初の取引日", _date(start.get("start_trading_day"))))
        facts.append(_fact("開始の判断ID", f'<a class="yume-nowrap" href="{esc(DECISIONS_ISSUE_URL)}" '
                           f'rel="noopener noreferrer">{esc(start["decision_id"])}</a>'))
    parts.append(f'<section class="yume-section"><h2>{esc(TEXT["basis_title"])}</h2>'
                 f'<div class="codex-summary-card"><ul class="yume-facts">{"".join(facts)}</ul></div></section>')

    orders = sorted(summary["orders"], key=_sort_key, reverse=True)
    order_parts = [f'<h2>{esc(TEXT["orders_title"].format(count=len(orders)))}</h2>',
                   '<p class="codex-card-question">新しい判断から順に並べています。判断の中身は'
                   f'<a href="{esc(DECISIONS_ISSUE_URL)}" rel="noopener noreferrer">{esc(TEXT["decision_link"])}</a>'
                   'で判断IDを探して読めます。</p>']
    if orders:
        order_parts.append(f'<ul class="yume-orders">{"".join(order_card(o) for o in orders)}</ul>')
    else:
        order_parts.append(_alert("unknown", "0件", esc(TEXT["orders_empty"])))
    parts.append(f'<section class="yume-section">{"".join(order_parts)}</section>')

    parts.append(counts_section(summary))

    notes = "".join(f"<li>{esc(n)}</li>" for n in summary["notes"])
    parts.append(f'<section class="yume-section"><h2>{esc(TEXT["notes_title"])}</h2>'
                 f'<ul class="yume-notes">{notes}</ul></section>')
    return "\n".join(parts)


def unavailable_html(reason: str) -> str:
    return "\n".join([
        _alert("unavailable", TEXT["unavailable_title"], esc(TEXT["unavailable_body"].format(reason=reason))),
        _alert("normal", TEXT["virtual"], esc(TEXT["virtual_body"])),
    ])


STYLE = """
.yume-section { margin: var(--codex-space-4) 0; }
.yume-nowrap { white-space: nowrap; }
.yume-facts { list-style: none; padding: 0; margin: var(--codex-space-1) 0 0 0; display: grid; gap: .2rem; overflow-wrap: anywhere; }
.yume-fact-label { color: var(--codex-text-muted); }
.yume-fact-label::after { content: ":"; }
.yume-orders, .yume-counts { list-style: none; padding: 0; margin: 0; display: grid; gap: var(--codex-space-2); }
.yume-order-title { margin: var(--codex-space-1) 0 0 0; font-weight: 700; color: var(--codex-text-primary); }
.yume-notes { padding-left: 1.25rem; overflow-wrap: anywhere; }
.yume-reasons-label { margin-bottom: 0; }
.yume-reasons { margin: .2rem 0 0 0; padding-left: 1.25rem; overflow-wrap: anywhere; }
"""


def page_content(body: str, as_of: str) -> str:
    return f"""---
layout: site
title: 💰ユメの仮想運用
description: AI トレーダー💰ユメの仮想運用で、注文の状態と件数を並べる（成績の数値・約定値は出しません。投資助言ではありません）
permalink: {PERMALINK}
---

<p class="breadcrumb"><a href="{{{{ '/' | relative_url }}}}">Home</a> / 💰ユメの仮想運用</p>

<style>{STYLE}</style>

<div id="yume">
<div class="codex-page-header">
  <h1>{esc(TEXT["title"])}</h1>
  <p>{esc(TEXT["lead"])}</p>
  <div class="codex-page-header__meta"><span>台帳の基準日: {esc(as_of)}</span><span>要約は平日 16:05・21:05 JST に更新（画面への反映は次の公開時）</span></div>
</div>

{body}
</div>
"""


def build(summary_file: Path = SUMMARY_FILE, site_dir: Path = SITE_DIR) -> Path:
    try:
        summary = load_summary(summary_file)
        content = page_content(body_html(summary), summary["as_of"])
        print(f"Yume page: status={summary['status']} orders={len(summary['orders'])}")
    except YumeSummaryError as exc:
        content = page_content(unavailable_html(str(exc)), TEXT["unknown_date"])
        print(f"::warning::/yume/ は「読み込めません」で公開します: {exc}", file=sys.stderr)
    site_dir.mkdir(parents=True, exist_ok=True)
    page = site_dir / "index.md"
    page.write_text(content, encoding="utf-8")
    if f"permalink: {PERMALINK}" not in page.read_text(encoding="utf-8"):
        raise SystemExit("#1530 E4 publish contract: permalink is missing")
    return page


if __name__ == "__main__":
    build()
