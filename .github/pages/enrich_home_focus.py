from __future__ import annotations

import html
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from scripts.cockpit_focus_read_model import SCHEMA as FOCUS_READ_MODEL_SCHEMA
from scripts.cockpit_focus_read_model import build_cockpit_focus_read_model

ROOT = Path(__file__).resolve().parents[2]
SITE_HOME = ROOT / "site-src" / "index.md"
MORNING_DATASET = ROOT / "data" / "generated" / "public" / "morning-dataset.json"
MORNING_DIAGNOSTICS_ROUTE = "/research/morning-dataset/"
MAP_MARKER = '  <section class="home-os-section" aria-labelledby="map-title">'
FOCUS_MARKER = '  <section class="home-os-section home-today-focus" aria-labelledby="today-focus-title">'

STATUS_LABELS = {
    "OK": ("normal", "確認可能"),
    "PARTIAL": ("challenging", "一部情報不足"),
    "STALE": ("stale", "情報が古い"),
    "MISSING": ("unavailable", "取得できません"),
}


# #1051 Stage A: focus delta labels. Classification values come from the
# #1114 read model unchanged; these are display labels only.
DELTA_STATUS_LABELS = {
    "OK": ("normal", "確認済み"),
    "PARTIAL": ("challenging", "一部欠損"),
    "CONFLICT": ("critical", "矛盾あり"),
    "UNKNOWN": ("unknown", "未確認"),
}
DELTA_GROUPS = (
    ("ADDED", "新規", "前日の注目候補になかった銘柄"),
    ("CONTINUED", "継続", "前日から続いている銘柄"),
    ("EVIDENCE_CHANGED", "継続（根拠更新）", "前日から続き、根拠の日付・内容が変わった銘柄"),
    ("REMOVED", "除外", "今日の注目候補に行がなくなった銘柄"),
)
DELTA_COUNT_KEYS = ("ADDED", "CONTINUED", "EVIDENCE_CHANGED", "REMOVED", "UNKNOWN")
DELTA_COUNT_LABELS = {
    "ADDED": "新規",
    "CONTINUED": "継続",
    "EVIDENCE_CHANGED": "根拠更新",
    "REMOVED": "除外",
    "UNKNOWN": "分類未確認",
}
RUN_STATUS_LABELS = {
    "EXACT": "営業日暦で確認",
    "LOWER_BOUND_DATA_GAP": "データ欠損日があるため下限値",
    "UNKNOWN_NO_CALENDAR": "営業日暦がないため未確認",
}
DELTA_NOTE = (
    "新規・継続・除外は前日との差分の分類で、推奨・順位・売買判断ではありません。"
    "値は #1114 read model をそのまま表示し、Homeで再計算しません。"
)


DATE_UNKNOWN_NOTICE = "基準日を確認できないため、今日の結果かどうか分かりません。記録として表示します。"
_ISO_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _focus_read_model(read_model: Any) -> Mapping[str, Any]:
    """Accept only the #1114 contract; anything else is shown as UNKNOWN."""

    if isinstance(read_model, Mapping) and read_model.get("schema") == FOCUS_READ_MODEL_SCHEMA:
        return read_model
    # No inputs connected: the read model itself reports UNKNOWN (never zero).
    return build_cockpit_focus_read_model(None, None)


def _text(value: Any, fallback: str = "未確認") -> str:
    return value if isinstance(value, str) and value.strip() else fallback


def _security_name(row: Mapping[str, Any]) -> str:
    code = _text(row.get("security_code"), "コード不明")
    name = row.get("company_name")
    return f"{name}（{code}）" if isinstance(name, str) and name.strip() else code


def _persistence_disclosure(row: Mapping[str, Any]) -> str:
    persistence = row.get("persistence")
    if not isinstance(persistence, Mapping):
        return ""
    observed_days = persistence.get("observed_days")
    observed_text = (
        f"{observed_days}日"
        if isinstance(observed_days, int) and not isinstance(observed_days, bool)
        else "未確認"
    )
    run = persistence.get("consecutive_sessions")
    run_status = persistence.get("consecutive_sessions_status")
    run_text = f"{run}営業日" if isinstance(run, int) and not isinstance(run, bool) else "未確認"
    run_label = RUN_STATUS_LABELS.get(run_status, "未確認") if isinstance(run_status, str) else "未確認"
    regressed = "あり（根拠日が前より古くなりました）" if persistence.get("evidence_date_regressed") is True else "なし"
    return (
        '<details class="codex-disclosure">'
        f'<summary>{_e(_security_name(row))}の固定化の診断を見る（推奨ではありません）</summary>'
        '<div class="codex-disclosure__body"><ul>'
        f'<li>観測された日数: {_e(observed_text)}'
        f'（初回: {_date_html(_text(persistence.get("first_observed")))}）</li>'
        f'<li>連続: {_e(run_text)}（{_e(run_label)}）</li>'
        f'<li>根拠日が変わっていない観測開始日: {_date_html(_text(persistence.get("evidence_unchanged_since_observation")))}</li>'
        f'<li>根拠日が最後に変わった観測日: {_date_html(_text(persistence.get("evidence_last_changed_observed_on")))}</li>'
        f'<li>根拠日の後退: {_e(regressed)}</li>'
        '</ul><p>同じ銘柄が続いていることの診断です。新規の推奨ではありません。</p></div>'
        '</details>'
    )


def _delta_security_item(row: Mapping[str, Any], *, removed: bool) -> str:
    evidence = row.get("previous_evidence_date") if removed else row.get("evidence_date")
    evidence_label = "前日の根拠日" if removed else "根拠日"
    parts = [f'<li><strong>{_e(_security_name(row))}</strong>']
    parts.append(f'<span class="codex-evidence__meta"> {evidence_label}: {_date_html(_text(evidence))}')
    if not removed and isinstance(row.get("previous_evidence_date"), str):
        parts.append(f' / 前日の根拠日: {_date_html(row["previous_evidence_date"])}')
    missing = [str(item) for item in row.get("missing") or [] if item]
    if missing:
        parts.append(f' / 不足: {_e(", ".join(missing))}')
    parts.append('</span></li>')
    return "".join(parts)


def project_focus_delta(read_model: Any) -> dict[str, Any]:
    """Group #1114 read-model securities for display without recomputing values."""

    connected = isinstance(read_model, Mapping) and read_model.get("schema") == FOCUS_READ_MODEL_SCHEMA
    model = _focus_read_model(read_model)
    status = model.get("status") if model.get("status") in DELTA_STATUS_LABELS else "UNKNOWN"
    delta = model.get("delta") if isinstance(model.get("delta"), Mapping) else {}
    securities = [row for row in model.get("securities") or [] if isinstance(row, Mapping)]
    delta_ok = delta.get("status") == "OK"
    counts = delta.get("counts") if delta_ok and isinstance(delta.get("counts"), Mapping) else None

    groups: dict[str, list[Mapping[str, Any]]] = {key: [] for key, _, _ in DELTA_GROUPS}
    unresolved: list[Mapping[str, Any]] = []
    for row in securities:
        classification = row.get("classification")
        if row.get("status") in {"OK", "PARTIAL"} and classification in groups:
            groups[classification].append(row)
        else:
            unresolved.append(row)

    confirmed_zero = (
        delta_ok
        and counts is not None
        and status != "CONFLICT"
        and all(counts.get(key) == 0 for key in DELTA_COUNT_KEYS)
        and not securities
    )
    return {
        "status": status,
        "observation_date": model.get("observation_date"),
        "previous_date": delta.get("previous_date") if delta_ok else None,
        "delta_ok": delta_ok,
        "delta_reason": (
            (delta.get("upstream_reason") or delta.get("reason"))
            if connected
            else "差分の read model（#1114）が未接続です"
        ),
        "counts": counts,
        "counts_withheld_reason": delta.get("counts_withheld_reason"),
        "groups": groups,
        "unresolved": unresolved,
        "confirmed_zero": confirmed_zero,
        "reasons": [str(item) for item in model.get("reasons") or [] if item],
        "missing": [str(item) for item in model.get("missing") or [] if item],
    }


def _readable_iso_date(value: Any) -> bool:
    if not isinstance(value, str) or not _ISO_DATE_RE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def render_focus_delta(read_model: Any, *, dataset_as_of: Any = None) -> str:
    projection = project_focus_delta(read_model)
    status = projection["status"]
    token, label = DELTA_STATUS_LABELS[status]
    observed = projection["observation_date"]
    # #1143 / ミナ条件 P2: when the Morning Dataset base date cannot be read as
    # an ISO date, the delta cannot be tied to today and is shown as a record.
    date_unknown = not _readable_iso_date(dataset_as_of)
    # #1051 Design review B1/B2: a delta observed on a different day than the
    # Morning Dataset base date is never shown as today's confirmed result.
    date_mismatch = (
        not date_unknown
        and isinstance(observed, str)
        and bool(observed)
        and observed != dataset_as_of
    )
    mismatch_notice = (
        f'<strong>差分の観測日（{_date_html(observed)}）がMorning Datasetの基準日（{_date_html(dataset_as_of)}）と異なります</strong>'
        '<p>この差分を今日の注目候補として扱わず、記録として表示します。</p>'
        if date_mismatch else ""
    )
    unknown_date_notice = f'<strong>{_e(DATE_UNKNOWN_NOTICE)}</strong>' if date_unknown else ""
    header = (
        '<div class="home-focus-delta">'
        '<p class="eyebrow">FOCUS DELTA</p>'
        '<h3 id="today-focus-delta-title">注目候補の前日差分</h3>'
    )

    if projection["confirmed_zero"] and date_unknown:
        return (
            header
            + '<div class="codex-alert" data-state="unknown">'
            + unknown_date_notice
            + f'<span class="codex-status-chip" data-state="unknown">基準日未確認 / {_e(status)}</span>'
            f'<p>観測日 {_date_html(_text(observed))} の結果では0件でした。今日の結果かどうかは確認できません。</p>'
            '<p>新しい推奨がないことを示すものではありません。</p>'
            '</div>'
            f'<p class="codex-evidence__meta">{_e(DELTA_NOTE)}</p>'
            '</div>'
        )

    if projection["confirmed_zero"] and date_mismatch:
        return (
            header
            + '<div class="codex-alert" data-state="stale">'
            + mismatch_notice
            + f'<span class="codex-status-chip" data-state="stale">基準日と不一致 / {_e(status)}</span>'
            f'<p>観測日 {_date_html(observed)} の結果では0件でした。今日（基準日 {_date_html(dataset_as_of)}）の結果ではありません。</p>'
            '<p>未確認ではありません。新しい推奨がないことを示すものでもありません。</p>'
            '</div>'
            f'<p class="codex-evidence__meta">{_e(DELTA_NOTE)}</p>'
            '</div>'
        )

    if projection["confirmed_zero"]:
        zero_token = "normal" if status == "OK" else "challenging"
        return (
            header
            + f'<div class="codex-alert" data-state="{zero_token}">'
            f'<span class="codex-status-chip" data-state="{zero_token}">確認済み・候補0件 / {_e(status)}</span>'
            f'<p>観測日 {_date_html(_text(observed))} の注目候補は、前日（{_date_html(_text(projection["previous_date"]))}）と比べて確認済みで0件です。</p>'
            '<p>未確認ではありません。新しい推奨がないことを示すものでもありません。</p>'
            '</div>'
            f'<p class="codex-evidence__meta">{_e(DELTA_NOTE)}</p>'
            '</div>'
        )

    if not projection["delta_ok"]:
        reason = projection["delta_reason"] or "差分の入力が接続されていません"
        return (
            header
            + '<div class="codex-alert" data-state="unknown">'
            '<span class="codex-status-chip" data-state="unknown">未確認 / UNKNOWN</span>'
            '<p>前日差分を確認できません。件数は表示しません（0件ではありません）。'
            '確認できない候補を、今日の注目候補として表示しません。</p>'
            f'<p class="codex-evidence__meta">理由: {_e(reason)} / read model: {_e(label)} / {_e(status)}</p>'
            '</div>'
            f'<p class="codex-evidence__meta">{_e(DELTA_NOTE)}</p>'
            '</div>'
        )

    # CONFLICT / UNKNOWN keep their own treatment; the date mismatch never overrides them.
    stale_view = (date_mismatch or date_unknown) and status not in {"CONFLICT", "UNKNOWN"}
    group_token = "stale" if stale_view else "normal"
    if projection["counts"] is not None:
        counts = projection["counts"]
        count_text = " / ".join(
            f"{DELTA_COUNT_LABELS[key]} {_e(counts.get(key))}件" for key in DELTA_COUNT_KEYS
        )
    else:
        withheld = projection["counts_withheld_reason"] or "未確認"
        count_text = f"件数は表示しません（理由: {_e(withheld)}）"

    cards = []
    for key, title, caption in DELTA_GROUPS:
        rows = projection["groups"][key]
        if not rows:
            continue
        removed = key == "REMOVED"
        items = "".join(_delta_security_item(row, removed=removed) for row in rows)
        disclosures = "" if removed else "".join(_persistence_disclosure(row) for row in rows)
        cards.append(
            '<article class="codex-summary-card">'
            f'<span class="codex-status-chip" data-state="{group_token}">{_e(title)} / {_e(key)}</span>'
            f'<p class="codex-evidence__meta">{_e(caption)}</p>'
            f'<ul>{items}</ul>{disclosures}'
            '</article>'
        )
    if projection["unresolved"]:
        items = "".join(
            f'<li><strong>{_e(_security_name(row))}</strong>'
            f'<span class="codex-evidence__meta"> 状態: {_e(_text(row.get("status")))} / '
            f'理由: {_e(", ".join(str(r) for r in row.get("reasons") or []) or "未確認")}</span></li>'
            for row in projection["unresolved"]
        )
        cards.append(
            '<article class="codex-summary-card">'
            '<span class="codex-status-chip" data-state="unknown">未確認・矛盾 / UNKNOWN・CONFLICT</span>'
            '<p class="codex-evidence__meta">分類や根拠日を確認できないため、新規・継続・除外に入れていません。</p>'
            f'<ul>{items}</ul>'
            '</article>'
        )
    cards_html = "".join(cards)
    missing = projection["missing"]
    missing_html = (
        f'<p class="codex-evidence__meta">不足している入力: {_e(", ".join(missing))}</p>' if missing else ""
    )
    alert_token = "critical" if status == "CONFLICT" else ("challenging" if status == "PARTIAL" else "normal")
    chip_token, chip_label = token, label
    notice = ""
    if stale_view and date_unknown:
        alert_token, chip_token, chip_label = "unknown", "unknown", "基準日未確認"
        notice = unknown_date_notice
    elif stale_view:
        alert_token, chip_token, chip_label = "stale", "stale", "基準日と不一致"
        notice = mismatch_notice
    return (
        header
        + f'<div class="codex-alert" data-state="{alert_token}">'
        + notice
        + f'<span class="codex-status-chip" data-state="{chip_token}">{_e(chip_label)} / {_e(status)}</span>'
        f'<p>観測日: {_date_html(_text(observed))} / 前日: {_date_html(_text(projection["previous_date"]))}</p>'
        f'<p>{count_text}</p>{missing_html}'
        '</div>'
        + f'<div class="summary-grid home-today-focus-grid">{cards_html}</div>'
        f'<p class="codex-evidence__meta">{_e(DELTA_NOTE)}</p>'
        '</div>'
    )


def _source_status(dataset: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    for row in dataset.get("source_status") or []:
        if isinstance(row, Mapping) and row.get("name") == name:
            return row
    return {"name": name, "status": "MISSING", "reason": "source status not available"}


# #1308 (⭐️ミナ PR #1306 review 6171059181 P3-1): each "（YYYY-MM-DD 観測）" moves to
# the next line as one unit instead of splitting mid-date at 320px. Same approach as
# #1307's _FACT_STYLE: an inline-block only breaks inside when wider than the card,
# so it never overflows. The reason label itself still wraps normally.
_DATE_CLASS = "home-focus-date"
_DATE_STYLE = "display:inline-block;"


def _date_chunk(text: str) -> str:
    return f'<span class="{_DATE_CLASS}" style="{_DATE_STYLE}">{text}</span>'


# #1331 (⭐️ミナ PR #1327 review 6185251598 P3-1): the remaining dates in this section
# (STALE note, delta observation / previous / base / evidence dates, persistence
# diagnosis) no longer split mid-date at 360px. Escape first, then turn only each
# "YYYY-MM-DD" into the same #1308 inline-block chunk; surrounding text and anything
# that is not a complete date are output exactly as before.
_DATE_IN_TEXT = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")


def _date_html(value: Any) -> str:
    return _DATE_IN_TEXT.sub(lambda m: _date_chunk(m.group(0)), _e(value))


def _split_reason_labels(reason: str) -> list[str]:
    """Split "注目候補・信用建玉（買・売）" on ・ outside full-width parentheses."""
    labels, depth, current = [], 0, ""
    for char in reason:
        if char == "（":
            depth += 1
        elif char == "）":
            depth = max(depth - 1, 0)
        if char == "・" and depth == 0:
            labels.append(current)
            current = ""
        else:
            current += char
    labels.append(current)
    return labels


def _reason_dates(row: Mapping[str, Any], reason: str) -> list[dict[str, str]] | None:
    """#1295: per-reason observation dates from the derived watchlist (#1244).

    Returns None (the card falls back to the source date) unless every reason has a
    display label and a readable ISO date; dates are never guessed.
    """
    reasons = row.get("reasons")
    dates = row.get("as_of")
    if not isinstance(reasons, list) or not reasons or not isinstance(dates, Mapping):
        return None
    labels = _split_reason_labels(reason)
    if len(labels) != len(reasons):
        return None
    pairs = []
    for code, label in zip(reasons, labels):
        observed = dates.get(code) if isinstance(code, str) else None
        if not label.strip() or not _readable_iso_date(observed):
            return None
        pairs.append({"label": label, "as_of": observed})
    return pairs


def project_today_focus(dataset: Mapping[str, Any] | None) -> dict[str, Any]:
    """Read-only Home projection. Preserve the provider's order; never invent ranking."""
    if not isinstance(dataset, Mapping):
        return {"status": "MISSING", "as_of": None, "items": [], "reason": "Morning Datasetを取得できません"}

    source = _source_status(dataset, "watchlist")
    status = str(source.get("status") or "MISSING").upper()
    payload = dataset.get("watchlist") if isinstance(dataset.get("watchlist"), Mapping) else {}
    raw_items = payload.get("items") if isinstance(payload.get("items"), list) else []
    items: list[dict[str, Any]] = []
    for row in raw_items[:3]:
        if not isinstance(row, Mapping):
            continue
        text = row.get("text") or row.get("reason")
        if text:
            reason = str(row.get("reason") or text)
            items.append({"text": str(text), "reason": reason, "reason_dates": _reason_dates(row, reason)})

    reason = source.get("reason")
    if not items and not reason:
        reason = "Current Focusに表示可能な項目がありません"
    return {
        "status": status,
        "as_of": source.get("as_of"),
        "items": items,
        "reason": reason,
    }


def render_today_focus(
    dataset: Mapping[str, Any] | None, focus_read_model: Any = None
) -> str:
    projection = project_today_focus(dataset)
    dataset_as_of = dataset.get("as_of") if isinstance(dataset, Mapping) else None
    delta_html = render_focus_delta(focus_read_model, dataset_as_of=dataset_as_of)
    status = projection["status"]
    token, label = STATUS_LABELS.get(status, ("unknown", "状態不明"))
    as_of = projection.get("as_of") or "時点不明"
    items = projection.get("items") or []

    if not items:
        return f'''{FOCUS_MARKER}
    <p class="eyebrow">TODAY FOCUS</p>
    <h2 id="today-focus-title">では今日何を見る？</h2>
    <div class="codex-alert" data-state="unavailable">
      <strong>今日見る項目を取得できません / {status}</strong>
      <p>{_e(projection.get('reason') or 'Canonical Current Focusが未接続です。')}</p>
    </div>
    <div class="codex-evidence">
      <a href="{{{{ '{MORNING_DIAGNOSTICS_ROUTE}' | relative_url }}}}">Morning Datasetの状態を確認する</a>
    </div>
    {delta_html}
  </section>

'''

    cards = []
    for index, item in enumerate(items, start=1):
        reason_dates = item.get("reason_dates")
        if reason_dates:
            # #1295: each reason with its own observation date, so an old holding is not
            # read as today's focus (and a fresh pick is not shown with the oldest date).
            why = "・".join(
                _e(pair["label"]) + _date_chunk("（" + _e(pair["as_of"]) + " 観測）") for pair in reason_dates
            )
            date_meta = ""
        else:
            why = _e(item["reason"])
            date_meta = f'<p class="codex-evidence__meta">観測日（Current Focus as of）: {_date_chunk(_e(as_of))}</p>'
        cards.append(
            '<article class="codex-summary-card">'
            f'<span class="codex-status-chip" data-state="{token}">{_e(label)} / {_e(status)}</span>'
            f'<p class="eyebrow">FOCUS {index}</p>'
            f'<h3>{_e(item["text"])}</h3>'
            f'<p>なぜ見る: {why}</p>'
            f'{date_meta}'
            f'<a href="{{{{ \'{MORNING_DIAGNOSTICS_ROUTE}\' | relative_url }}}}" aria-label="{_e(item["text"])}の根拠をMorning Datasetで確認する">根拠・鮮度を確認する</a>'
            '</article>'
        )
    cards_html = "\n".join(cards)
    stale_note = (
        '<div class="codex-alert" data-state="stale"><strong>Current Focusは古い情報です</strong>'
        f'<p>STALEを現在の優先順位へ昇格せず、組み立てた順のまま参考表示します。入力のうち最も古い日付: {_date_html(as_of)}</p></div>'
        if status == "STALE" else ""
    )
    return f'''{FOCUS_MARKER}
    <p class="eyebrow">TODAY FOCUS</p>
    <h2 id="today-focus-title">では今日何を見る？</h2>
    <p>保有・信用建玉・朝の注目候補から組み立てた先頭最大3件を表示します。Home独自の順位付け（score・ranking）や売買判断（BUY/SELL）はしません。</p>
    {stale_note}
    <div class="summary-grid home-today-focus-grid">
{cards_html}
    </div>
    {delta_html}
  </section>

'''


def enrich_home_focus(
    dataset: Mapping[str, Any] | None = None,
    *,
    home_path: Path = SITE_HOME,
    focus_read_model: Any = None,
) -> None:
    if not home_path.is_file():
        return
    if dataset is None:
        try:
            loaded = json.loads(MORNING_DATASET.read_text(encoding="utf-8"))
            dataset = loaded if isinstance(loaded, Mapping) else None
        except (OSError, json.JSONDecodeError):
            dataset = None

    text = home_path.read_text(encoding="utf-8")
    if FOCUS_MARKER in text:
        return
    if MAP_MARKER not in text:
        raise RuntimeError("#312 Slice C: Home map marker is missing")
    text = text.replace(MAP_MARKER, render_today_focus(dataset, focus_read_model) + MAP_MARKER, 1)
    home_path.write_text(text, encoding="utf-8")
