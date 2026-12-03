"""共通部品「データの日付と経過日数」（#1189 slice I1）。

設計の正本: ``docs/design/prototypes/issue-1189-data-date.md`` と⭐️ミナ #1189 comment 7349211912。

- 事実だけを出す。データの日付と、Pages の生成日（JST）からの経過日数。閾値・良し悪しの判定は持たない。
- 上流の状態（``source_status``）があれば、状態チップとしてそのまま並べる。部品の中で判定しない。
- 日付が ``YYYY-MM-DD`` として読めない（存在しない暦日を含む）ときは「不明」と出す。JST の推測はしない。
- 生成日は呼び出し側（``build_site.main()``）で1回だけ決めて渡す。ここでは今日の日付を取らない。
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 上流の source_status をそのまま見せるための表示（試作 issue-1189-data-date.html の STATUS と同じ）。
# 値は design-system.css に定義済みの data-state だけを使う。生のコードは必ずラベルの後ろに出す。
UPSTREAM_STATUS_DISPLAY = {
    "OK": ("正常", "normal"),
    "PARTIAL": ("一部欠損", "challenging"),
    "STALE": ("鮮度不足", "stale"),
    "MISSING": ("未取得", "unavailable"),
    "UNKNOWN": ("未確認", "unknown"),
}
# 上記以外のコードは、OK や空欄にせず「状態不明」として生のコードを添える。
UPSTREAM_STATUS_OTHER = ("状態不明", "unknown")


def parse_data_date(value: object) -> date | None:
    """``YYYY-MM-DD`` の文字列だけを日付にする。それ以外（存在しない暦日を含む）は ``None``。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not _ISO_DATE.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _coerce_generated_on(generated_on: date | str) -> date:
    if isinstance(generated_on, datetime):
        raise TypeError("generated_on は JST の日付（date）で渡してください（datetime は受け付けません）")
    if isinstance(generated_on, date):
        return generated_on
    parsed = parse_data_date(generated_on)
    if parsed is None:
        raise ValueError(f"generated_on が YYYY-MM-DD ではありません: {generated_on!r}")
    return parsed


def _render_upstream_chip(upstream_status: str) -> str:
    code = str(upstream_status).strip()
    label, state = UPSTREAM_STATUS_DISPLAY.get(code.upper(), UPSTREAM_STATUS_OTHER)
    return (
        f'<span class="codex-status-chip" data-state="{state}">'
        f"{html.escape(label)} / {html.escape(code)}</span>"
    )


def render_data_date(
    as_of: object,
    generated_on: date | str,
    *,
    label: str = "データの日付",
    upstream_status: str | None = None,
) -> str:
    """「データの日付と経過日数」の HTML（``<p class="codex-data-date">``）を返す。

    - ``as_of``: データの日付。``YYYY-MM-DD`` だけを受け付け、それ以外は「不明」。
    - ``generated_on``: Pages の生成日（JST の ``date`` か ``YYYY-MM-DD``）。経過日数の基準。
    - ``label``: 何の日付か（「観測基準日」「最新記録の日付」など）。
    - ``upstream_status``: 上流の ``source_status``。あればチップで並べる（判定はしない）。
    """
    generated = _coerce_generated_on(generated_on)
    parsed = parse_data_date(as_of)
    has_upstream = upstream_status is not None and str(upstream_status).strip() != ""

    parts: list[str] = []
    if has_upstream:
        parts.append(_render_upstream_chip(str(upstream_status)))

    label_html = f'<span class="codex-data-date__label">{html.escape(label)}: </span>'
    if parsed is None:
        # 上流の状態があるときはチップを1つにする（⭐️ミナ 7349211912 の2）。
        if not has_upstream:
            parts.append('<span class="codex-status-chip" data-state="unknown">日付不明</span>')
        parts.append(f'<span class="codex-data-date__fact">{label_html}不明（新しいとは限りません）</span>')
    else:
        days = (generated - parsed).days
        if days == 0:
            age = "今日"
        elif days > 0:
            age = f"{days}日前"
        else:
            age = f"生成日より{-days}日後（要確認）"
        iso = parsed.isoformat()
        parts.append(
            f'<span class="codex-data-date__fact">{label_html}'
            f'<time datetime="{iso}">{iso}</time>'
            f'（<span class="codex-data-date__age">{age}</span>）</span>'
        )

    parts.append(f'<span class="codex-data-date__basis">生成日 {generated.isoformat()} 時点</span>')
    return '<p class="codex-data-date">' + "".join(parts) + "</p>"
