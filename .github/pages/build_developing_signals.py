from __future__ import annotations

import html
import importlib.util
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from scripts.developing_signal_store import ACTIVE_STATUSES, StoreReadResult, read_store


ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site-src"
OUTPUT = SITE / "research" / "developing-signals" / "index.md"

JST = ZoneInfo("Asia/Tokyo")


def _load_data_date():
    """共通部品 data_date.py をファイルの場所から読む（#1189 I3）。

    このページは build_ai_morning_reports.py からファイル指定で読み込まれるため、
    ``.github/pages`` が import path に無い場合でも同じ部品を使えるようにする。
    """
    spec = importlib.util.spec_from_file_location(
        "_developing_signals_data_date", Path(__file__).with_name("data_date.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("data_date component unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


render_data_date = _load_data_date().render_data_date

DIRECTION_LABELS = {
    "STRENGTHENING": "↑ 強まっている",
    "WEAKENING": "↓ 弱まっている",
    "MIXED": "↕ 強弱が混在",
    "UNKNOWN": "? 方向不明",
}


def _front_matter() -> str:
    return """---
layout: site
title: Developing Signals
description: 継続観測すべき未確定Signalの方向・鮮度・次の確認点を追う
permalink: /research/developing-signals/
---

"""


def _display_time(value: object, *, missing: str = "UNKNOWN") -> str:
    """#1051 slice E: JST only for timezone-aware ISO 8601 (same rule as slice D).

    Naive, date-only or unparsable values are shown verbatim (never assumed
    to be JST); a missing value keeps the existing placeholder. Display only:
    the age calculation (``_age_text``) still uses the original value.
    """
    if value is None:
        return missing
    text = str(value)
    if not text.strip():
        return missing
    try:
        # "Z" normalised as in _age_text / generated_at_label (Python <3.11 safe).
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return text
    jst = parsed.astimezone(ZoneInfo("Asia/Tokyo"))
    return f"{jst:%Y-%m-%d %H:%M} JST（{text}）"


def _display_time_html(value: object, *, missing: str = "UNKNOWN") -> str:
    """#1528 B: ``_display_time`` の HTML 版（カードの「鮮度」行用）。見える文字は ``_display_time`` と同じ。

    JST に直せたときだけ「YYYY-MM-DD HH:MM JST」を1単位（``white-space: nowrap``）にし、
    スマートフォン幅で日付・時刻の途中で折らない（#1516 / #1520 と同じ書き方。ページ専用の CSS が
    無いので style 属性で指定する）。元の値の括弧書きは単位の外（そこで行が変わってよい）。
    JST に直せない値・欠損は従来どおりエスケープした文字だけを出す。
    """
    text = _display_time(value, missing=missing)
    raw = str(value).strip() if value is not None else ""
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None or parsed.utcoffset() is None:
        return html.escape(text)
    jst = parsed.astimezone(ZoneInfo("Asia/Tokyo"))
    unit = f"{jst:%Y-%m-%d %H:%M} JST"
    rest = text[len(unit):] if text.startswith(unit) else ""
    return (
        f'<span class="developing-signal-date" style="white-space: nowrap">'
        f'<time datetime="{jst.isoformat()}">{html.escape(unit)}</time></span>{html.escape(rest)}'
    )


def _age_text(value: str, *, now: datetime) -> str:
    try:
        observed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if observed.tzinfo is None:
            return "最終観測 UNKNOWN — timezone未設定"
        delta = now.astimezone(timezone.utc) - observed.astimezone(timezone.utc)
        if delta.total_seconds() < 0:
            return "最終観測 UNKNOWN — future timestamp"
        return f"最終観測 {delta.days}日前"
    except (TypeError, ValueError):
        return "最終観測 UNKNOWN"


def _entities(signal: dict[str, Any]) -> str:
    values = []
    for entity in signal.get("related_entities", []):
        kind = str(entity.get("type", "UNKNOWN")).strip() or "UNKNOWN"
        identifier = str(entity.get("id", "UNKNOWN")).strip() or "UNKNOWN"
        values.append(f"{kind}: {identifier}")
    return " / ".join(values) if values else "UNKNOWN"


def _checkpoint(signal: dict[str, Any]) -> str:
    checkpoint = signal.get("next_checkpoint")
    if checkpoint:
        return str(checkpoint)
    reason = signal.get("checkpoint_reason")
    return str(reason) if reason else "UNKNOWN — 次の確認点が未設定"


def _details(signal: dict[str, Any]) -> str:
    observations = signal.get("observations", [])
    observation_items = "\n".join(
        f"<li><strong>{html.escape(_display_time(item.get('observed_at')))}</strong> — {html.escape(str(item.get('observation', 'UNKNOWN')))}</li>"
        for item in observations
    ) or "<li>Observation history unavailable</li>"
    sources = "\n".join(
        f"<li><code>{html.escape(str(ref))}</code></li>" for ref in signal.get("source_refs", [])
    ) or "<li>Source UNKNOWN</li>"
    return f"""<details class="codex-disclosure">
<summary>観測履歴・Source</summary>
<div class="codex-disclosure__body">
<h4>Observations</h4><ul>{observation_items}</ul>
<h4>Sources</h4><ul>{sources}</ul>
</div>
</details>"""


def _card(signal: dict[str, Any], *, now: datetime) -> str:
    direction = str(signal.get("direction", "UNKNOWN"))
    direction_label = DIRECTION_LABELS.get(direction, f"? {direction}")
    status = str(signal.get("status", "UNKNOWN"))
    return f"""<article class="codex-summary-card developing-signal-card">
<p class="codex-card-question">{html.escape(direction_label)} · {html.escape(status)}</p>
<h3>{html.escape(str(signal.get('title', 'UNKNOWN SIGNAL')))}</h3>
<p>{html.escape(str(signal.get('summary', 'UNKNOWN')))}</p>
<dl>
<dt>なぜ見るか</dt><dd>{html.escape(str(signal.get('why_it_may_matter', 'UNKNOWN')))}</dd>
<dt>関連</dt><dd>{html.escape(_entities(signal))}</dd>
<dt>鮮度</dt><dd>{html.escape(_age_text(str(signal.get('last_observed_at', '')), now=now))} / {_display_time_html(signal.get('last_observed_at'))}</dd>
<dt>次の確認点</dt><dd>{html.escape(_checkpoint(signal))}</dd>
</dl>
{_details(signal)}
</article>"""


def _latest_observed_jst_date(active: list[dict[str, Any]]) -> date | None:
    """Active WATCH の ``last_observed_at`` のうち最も新しいものの JST の日付（#1189 I3）。

    タイムゾーンの無い値・読めない値は使わない（JST と推測しない）。使える値が無ければ None。
    """
    latest: datetime | None = None
    for signal in active:
        value = signal.get("last_observed_at")
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            observed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            continue
        if observed.tzinfo is None or observed.utcoffset() is None:
            continue
        if latest is None or observed > latest:
            latest = observed
    return latest.astimezone(JST).date() if latest else None


def render(result: StoreReadResult, *, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    active = [signal for signal in result.signals if signal.get("status") in ACTIVE_STATUSES]
    # #1189 I3: ページ全体の「最新の観測日」と経過日数。生成日は now の JST の日付（ページ側で別に今日を取らない）。
    latest_observed = _latest_observed_jst_date(active)
    data_date = render_data_date(
        latest_observed.isoformat() if latest_observed else None,
        now.astimezone(JST).date(),
        label="最新の観測日",
    )
    cards = "\n".join(_card(signal, now=now) for signal in active)
    if not cards:
        cards = '<div class="codex-alert" data-state="unknown"><strong>Active WATCHはありません。</strong><p>Signalを推測生成しません。</p></div>'

    diagnostics = ""
    if result.status != "OK":
        diagnostic_text = " / ".join(result.diagnostics) if result.diagnostics else "canonical store unavailable"
        diagnostics = (
            '<div class="codex-alert" data-state="unavailable">'
            f'<strong>Data status: {html.escape(result.status)}</strong>'
            f'<p>{html.escape(diagnostic_text)}。欠損を正常値・negative signalへ変換しません。</p></div>'
        )

    return _front_matter() + f"""<link rel="stylesheet" href="{{{{ '/assets/design-system.css' | relative_url }}}}">

<div class="codex-page-shell">
<header class="codex-page-header">
<p class="codex-card-question">Observe / Developing Signal Registry</p>
<h1>Developing Signals</h1>
<p>まだResearch結論ではないが、継続観測すべき兆候の方向・鮮度・次の確認点を確認します。</p>
<div class="codex-page-header__meta"><span>Active WATCH: {len(active)}</span><span>Canonical store: {html.escape(result.status)}</span></div>
</header>

{data_date}

{diagnostics}

<section aria-labelledby="active-watch">
<h2 id="active-watch">継続観測中</h2>
<p>STRENGTHENING / WEAKENING は変化の方向であり、BUY / SELL推奨ではありません。UNKNOWNはnegativeへ丸めません。</p>
<div class="codex-summary-grid developing-signals-grid">
{cards}
</div>
</section>

<details class="codex-disclosure">
<summary>責務境界</summary>
<div class="codex-disclosure__body"><p>#356 Seedはcapture/triage、#170は継続観測、Research CandidateはTransmission検証、Cockpitは最終Decision Contextです。この画面はCanonical Signal storeをread-onlyで表示し、SignalやPortfolioを変更しません。</p></div>
</details>
</div>
"""


def build(path: Path = OUTPUT) -> Path:
    result = read_store(ROOT / "data" / "signals" / "developing-signals.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(result), encoding="utf-8")
    return path


if __name__ == "__main__":
    build()
