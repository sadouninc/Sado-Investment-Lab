"""#795 統合 I2 slice A: 信用期日カードを公開 Home に差し込む。

Pages 生成時に `data/portfolio/margin-positions.json`（Owner 承認済みの公開投影）を
直接読み、`scripts.margin_expiry.calculate_expiry_status` で建玉ごとの残り日数と
段階を計算して Home に「信用期日」カードを追加する。

- 朝のデータセット（generator）・margin_expiry 本体は変更しない。
- 表示は公開許可の項目（銘柄・株数・返済期限・残り日数・段階）だけ。入力に
  ほかの項目が混入しても描画しない（allow-list）。
- 鮮度: observed_at から 7日以内 → CURRENT、超過 → STALE、欠損・不正・未来 → UNKNOWN。
  STALE / UNKNOWN では能動的な警告を出さない（margin_expiry の規則どおり）。
- authority は INFORMATION_ONLY。売買・現引・返済・ロールの推奨文言は出さない。
"""
from __future__ import annotations

import html
import json
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.margin_expiry import (  # noqa: E402
    DataSource,
    DueStatus,
    MarginExpiryInput,
    MarginTerm,
    SourceFreshness,
    calculate_expiry_status,
)

SITE_HOME = ROOT / "site-src" / "index.md"
MARGIN_POSITIONS = ROOT / "data" / "portfolio" / "margin-positions.json"

MARGIN_MARKER = '  <section class="home-os-section home-margin-expiry" aria-labelledby="margin-expiry-title">'
FOCUS_MARKER = '  <section class="home-os-section home-today-focus" aria-labelledby="today-focus-title">'
MAP_MARKER = '  <section class="home-os-section" aria-labelledby="map-title">'

EXPECTED_KIND = "margin_positions_public_projection"
CURRENT_MAX_AGE_DAYS = 7  # Owner 判断: 資金・建玉の観測は週1回
JST = timezone(timedelta(hours=9))

# 入力 source.type → margin_expiry.DataSource。未知の type は UNKNOWN（fail-closed）。
SOURCE_TYPES = {
    "broker_screen_observation": DataSource.MANUAL_VERIFIED,
    "broker_export": DataSource.BROKER_EXPORT,
    "sbi_csv": DataSource.SBI_CSV,
}

# 段階 → (design-system の data-state, 表示ラベル)
DUE_STATUS_LABELS = {
    DueStatus.OK: ("normal", "30日超"),
    DueStatus.NOTICE: ("challenging", "30日以内"),
    DueStatus.URGENT: ("critical", "7日以内"),
    DueStatus.DUE: ("critical", "期日当日"),
    DueStatus.OVERDUE: ("critical", "期日超過"),
    DueStatus.UNKNOWN: ("unknown", "未確認"),
}
SIDE_LABELS = {"BUY": "買建", "SELL": "売建"}

UNVERIFIED_TITLE = "信用期日データ未確認"
DISCLAIMER = "情報表示のみです。売買・現引・返済・ロールの推奨ではありません。"


@dataclass(frozen=True)
class MarginRow:
    security_code: str
    security_name: str
    side: str
    quantity: int | None
    quantity_derived: bool
    repayment_deadline: str
    days_to_due: int | None
    due_status: DueStatus
    is_active_alert: bool


@dataclass(frozen=True)
class MarginView:
    status: str  # "OK" | "UNVERIFIED"
    freshness: SourceFreshness
    observed_on: date | None
    as_of: date
    rows: tuple[MarginRow, ...]
    reason: str = ""


def _e(value: Any) -> str:
    # Home は Jekyll（Liquid）を通るため、波括弧もエスケープしてテンプレート解釈を防ぐ。
    return html.escape(str(value), quote=True).replace("{", "&#123;").replace("}", "&#125;")


# #1324: 日付（YYYY-MM-DD）をスマートフォン幅で途中で折らない。#1309（PR #1310）の
# `enrich_home_today._date_html` と同じ規則を、このファイル内に置く（共通化は別 slice）。
_DATE_PATTERN = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_DATE_STYLE = "white-space:nowrap;"


def _date_html(value: Any) -> str:
    """エスケープ後のテキストで、各 ``YYYY-MM-DD`` を折り返さない塊（インライン style）にする。"""
    return _DATE_PATTERN.sub(lambda m: f'<span style="{_DATE_STYLE}">{m.group(0)}</span>', _e(value))


# #1328: 残り日数の表記（「残り53日」「残り日数: 53日」「期日から3日超過」）も、
# 「残り」と数字・数字と「日」の間で折らない。日付と同じ style の塊に、1回の置換で入れる
# （日付の塊と重ならないよう、両方を1つの正規表現の選択肢にする）。
_DATE_OR_DAYS_PATTERN = re.compile(
    r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)"
    r"|残り日数: \d+日"
    r"|期日から\d+日超過"
    r"|残り\d+日"
)


def _date_days_html(value: Any) -> str:
    """エスケープ後のテキストで、日付と残り日数の表記を折り返さない塊（インライン style）にする。"""
    return _DATE_OR_DAYS_PATTERN.sub(lambda m: f'<span style="{_DATE_STYLE}">{m.group(0)}</span>', _e(value))


def today_jst(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(JST).date()


def _parse_observed_on(value: Any) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # タイムゾーン不明の時刻は観測日を確定できない。
        return None
    return parsed.astimezone(JST).date()


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def classify_freshness(observed_on: date | None, as_of: date) -> SourceFreshness:
    if observed_on is None:
        return SourceFreshness.UNKNOWN
    age = (as_of - observed_on).days
    if age < 0:
        return SourceFreshness.UNKNOWN
    if age <= CURRENT_MAX_AGE_DAYS:
        return SourceFreshness.CURRENT
    return SourceFreshness.STALE


def load_projection(path: Path = MARGIN_POSITIONS) -> Mapping[str, Any] | None:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    return loaded if isinstance(loaded, Mapping) else None


def _unverified(as_of: date, reason: str) -> MarginView:
    return MarginView(
        status="UNVERIFIED",
        freshness=SourceFreshness.UNKNOWN,
        observed_on=None,
        as_of=as_of,
        rows=(),
        reason=reason,
    )


def build_margin_view(projection: Any, as_of: date) -> MarginView:
    if not isinstance(projection, Mapping):
        return _unverified(as_of, "建玉の公開データを読めません。")
    if projection.get("kind") != EXPECTED_KIND or projection.get("schema_version") != 1:
        return _unverified(as_of, "建玉の公開データの形式を確認できません。")
    positions = projection.get("positions")
    if not isinstance(positions, list) or not positions:
        return _unverified(as_of, "建玉の明細を確認できません。")

    observed_on = _parse_observed_on(projection.get("observed_at"))
    freshness = classify_freshness(observed_on, as_of)
    source_meta = projection.get("source")
    source_type = source_meta.get("type") if isinstance(source_meta, Mapping) else None
    source = SOURCE_TYPES.get(source_type, DataSource.UNKNOWN) if isinstance(source_type, str) else DataSource.UNKNOWN

    # 同一銘柄・同一方向・同一期限の明細をまとめる（キーの順序は入力順を維持）。
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for raw in positions:
        if not isinstance(raw, Mapping):
            continue
        code = raw.get("security_code")
        if not isinstance(code, str) or not code.strip():
            continue
        name = raw.get("security_name")
        side = raw.get("side") if raw.get("side") in SIDE_LABELS else "UNKNOWN"
        deadline = raw.get("repayment_deadline")
        deadline_key = deadline.strip() if isinstance(deadline, str) else ""
        key = (code.strip(), side, deadline_key)
        group = groups.setdefault(
            key,
            {
                "name": name.strip() if isinstance(name, str) and name.strip() else code.strip(),
                "quantity": 0,
                "quantity_known": True,
                "derived": False,
            },
        )
        quantity = raw.get("quantity")
        if type(quantity) is int and quantity > 0:
            group["quantity"] += quantity
        else:
            group["quantity_known"] = False
        if raw.get("quantity_source") != "EXACT":
            # DERIVED または表記なしは推定扱い（確定値として見せない）。
            group["derived"] = True

    if not groups:
        return _unverified(as_of, "建玉の明細を確認できません。")

    rows = []
    for (code, side, deadline_key), group in groups.items():
        result = calculate_expiry_status(
            MarginExpiryInput(
                repayment_due_date=_parse_date(deadline_key),
                as_of=as_of,
                position_id=f"{code}:{side}:{deadline_key}",
                security_code=code,
                margin_term=MarginTerm.UNKNOWN,
                source=source,
                source_as_of=observed_on,
                source_freshness=freshness,
            )
        )
        rows.append(
            MarginRow(
                security_code=code,
                security_name=group["name"],
                side=side,
                quantity=group["quantity"] if group["quantity_known"] else None,
                quantity_derived=group["derived"],
                repayment_deadline=deadline_key if _parse_date(deadline_key) else "",
                days_to_due=result.days_to_due,
                due_status=result.due_status,
                is_active_alert=result.is_active_alert,
            )
        )
    rows.sort(key=lambda r: (r.days_to_due is None, r.days_to_due if r.days_to_due is not None else 0, r.security_code))
    return MarginView(
        status="OK",
        freshness=freshness,
        observed_on=observed_on,
        as_of=as_of,
        rows=tuple(rows),
    )


def _row_html(row: MarginRow, freshness: SourceFreshness) -> str:
    if freshness is SourceFreshness.CURRENT:
        token, label = DUE_STATUS_LABELS[row.due_status]
        chip = f"{label} / {row.due_status.value}"
    else:
        token, chip = "stale", "最新の建玉は未確認"
    if row.days_to_due is None:
        days = "残り日数: 未確認"
    elif row.days_to_due < 0:
        days = f"残り日数: 期日から{-row.days_to_due}日超過"
    else:
        days = f"残り日数: {row.days_to_due}日"
    if freshness is not SourceFreshness.CURRENT and row.days_to_due is not None:
        days += "（観測時点の建玉での参考値）"
    if row.quantity is None:
        quantity = "株数: 未確認"
    else:
        quantity = f"株数: {row.quantity:,}株" + ("（推定）" if row.quantity_derived else "")
    deadline = row.repayment_deadline or "未確認"
    side = SIDE_LABELS.get(row.side, "方向未確認")
    # 観測が CURRENT でないときは計算上の段階（例 NOTICE）を属性に出さず、鮮度の状態を出す。
    # 将来 CSS や検証スクリプトがこの属性を見ても警告として扱われないようにする。
    due_attr = row.due_status.value if freshness is SourceFreshness.CURRENT else freshness.value
    return (
        f'<article class="codex-summary-card home-margin-position" data-due-status="{_e(due_attr)}">'
        f'<span class="codex-status-chip" data-state="{token}">{_e(chip)}</span>'
        f'<p class="eyebrow">{_e(row.security_code)} / {_e(side)}</p>'
        f"<h3>{_e(row.security_name)}</h3>"
        f"<p>返済期限: {_date_html(deadline)}</p>"
        f"<p>{_date_days_html(days)}</p>"
        f"<p>{_e(quantity)}</p>"
        "</article>"
    )


def _ok_row_html(row: MarginRow) -> str:
    """30日超（OK）の建玉を1行で表す。例: ダイヘン（6622）買建 — 2027-01-14・残り44日・300株（推定）"""
    side = SIDE_LABELS.get(row.side, "方向未確認")
    if row.quantity is None:
        quantity = "株数未確認"
    else:
        quantity = f"{row.quantity:,}株" + ("（推定）" if row.quantity_derived else "")
    text = f"{row.security_name}（{row.security_code}）{side} — {row.repayment_deadline}・残り{row.days_to_due}日・{quantity}"
    return f'          <li data-due-status="{_e(row.due_status.value)}">{_date_days_html(text)}</li>'


def _summary_html(view: MarginView) -> str:
    observed = view.observed_on.isoformat() if view.observed_on else "観測日不明"
    if view.freshness is not SourceFreshness.CURRENT:
        return (
            '<div class="codex-alert" data-state="stale">'
            f"<strong>期日データは {_date_html(observed)} 時点。最新の建玉は未確認</strong>"
            "<p>観測が古いか観測日を確認できないため、期日の警告は出しません。残り日数は観測時点の建玉での参考値です。</p>"
            "</div>"
        )
    unknown_rows = [row for row in view.rows if row.due_status is DueStatus.UNKNOWN]
    if unknown_rows and len(unknown_rows) == len(view.rows):
        # 全建玉の段階が UNKNOWN: 「該当なし」とは見せず、データ未確認として扱う。
        return (
            '<div class="codex-alert" data-state="unavailable">'
            f"<strong>{UNVERIFIED_TITLE} / UNKNOWN</strong>"
            "<p>どの建玉も返済期限までの日数を確認できません。期日の警告は出しません（0件ではありません）。</p>"
            "</div>"
        )
    parts = []
    alerts = [row for row in view.rows if row.is_active_alert]
    if alerts:
        critical = any(row.due_status is not DueStatus.NOTICE for row in alerts)
        names = "、".join(f"{row.security_name}（{row.repayment_deadline}）" for row in alerts)
        parts.append(
            f'<div class="codex-alert" data-state="{"critical" if critical else "challenging"}">'
            f"<strong>30日以内に返済期限を迎える建玉: {len(alerts)}件</strong>"
            f"<p>{_date_html(names)}</p>"
            "</div>"
        )
    if unknown_rows:
        names = "、".join(row.security_name for row in unknown_rows)
        parts.append(
            '<div class="codex-alert" data-state="unknown">'
            f"<strong>返済期限を確認できない建玉: {len(unknown_rows)}件</strong>"
            f"<p>{_e(names)}。期日の警告は、返済期限を確認できた建玉だけが対象です。</p>"
            "</div>"
        )
    if not alerts and not unknown_rows:
        nearest = next((row for row in view.rows if row.days_to_due is not None), None)
        nearest_text = (
            f"最も近い期限は {nearest.security_name} の {nearest.repayment_deadline}（残り{nearest.days_to_due}日）です。"
            if nearest
            else ""
        )
        parts.append(
            '<div class="codex-alert" data-state="normal">'
            "<strong>30日以内に返済期限を迎える建玉はありません</strong>"
            f"<p>{_date_days_html(nearest_text)}</p>"
            "</div>"
        )
    return "".join(parts)


def render_margin_section(view: MarginView) -> str:
    head = f"""{MARGIN_MARKER}
    <p class="eyebrow">MARGIN EXPIRY</p>
    <h2 id="margin-expiry-title">信用建玉の返済期限</h2>
"""
    if view.status != "OK":
        return f"""{head}    <div class="codex-alert" data-state="unavailable">
      <strong>{UNVERIFIED_TITLE} / UNKNOWN</strong>
      <p>{_e(view.reason)} 期日の警告は出しません（0件ではありません）。</p>
    </div>
    <p class="codex-evidence__meta">{DISCLAIMER}</p>
  </section>

"""
    # ⭐️ミナ review 6142235218 B1: 観測が CURRENT のとき、30日超（OK）の建玉は対応不要なので
    # 1行ずつの一覧に折りたたむ。30日以内・期限不明（OK 以外）はカードのまま見せる。
    # 観測が CURRENT でないときは段階を確定できないため、全件をカードで見せる（従来どおり）。
    if view.freshness is SourceFreshness.CURRENT:
        card_rows = [row for row in view.rows if row.due_status is not DueStatus.OK]
        ok_rows = [row for row in view.rows if row.due_status is DueStatus.OK]
    else:
        card_rows, ok_rows = list(view.rows), []
    cards_html = ""
    if card_rows:
        cards = "\n".join(_row_html(row, view.freshness) for row in card_rows)
        cards_html = f"""
    <div class="summary-grid home-margin-grid">
{cards}
    </div>"""
    ok_html = ""
    if ok_rows:
        items = "\n".join(_ok_row_html(row) for row in ok_rows)
        ok_html = f"""
    <details class="codex-disclosure home-margin-ok">
      <summary>30日超の建玉（{len(ok_rows)}件）を見る</summary>
      <div class="codex-disclosure__body">
        <ul class="home-margin-ok-list">
{items}
        </ul>
      </div>
    </details>"""
    observed = view.observed_on.isoformat() if view.observed_on else "観測日不明"
    derived_note = (
        "<p class=\"codex-evidence__meta\">株数は推定です（証券会社画面に株数が表示されないため、表示額から100株単位で推定）。</p>"
        if any(row.quantity_derived for row in view.rows)
        else ""
    )
    return f"""{head}    <p>建玉ごとの返済期限と、{_date_html(view.as_of.isoformat())} 時点の残り日数を期限の近い順に表示します。同じ銘柄・同じ期限の明細は株数を合計しています。</p>
    {_summary_html(view)}{cards_html}{ok_html}
    <div class="codex-evidence">
      <p class="codex-evidence__meta">出典: 証券会社画面の観測（{_date_html(observed)}）。建単価・損益・資金は表示しません。</p>
      {derived_note}
      <p class="codex-evidence__meta">{DISCLAIMER}</p>
    </div>
  </section>

"""


def enrich_home_margin(
    home_path: Path = SITE_HOME,
    positions_path: Path = MARGIN_POSITIONS,
    *,
    as_of: date | None = None,
) -> None:
    if not home_path.is_file():
        return
    text = home_path.read_text(encoding="utf-8")
    if MARGIN_MARKER in text:
        return
    anchor = FOCUS_MARKER if FOCUS_MARKER in text else MAP_MARKER
    if anchor not in text:
        raise RuntimeError("#795 slice A: Home insertion marker is missing")
    view = build_margin_view(load_projection(positions_path), as_of or today_jst())
    text = text.replace(anchor, render_margin_section(view) + anchor, 1)
    home_path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    enrich_home_margin()
