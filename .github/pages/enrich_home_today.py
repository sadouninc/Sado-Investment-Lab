from __future__ import annotations

from datetime import date, datetime, timedelta
import html
import json
from pathlib import Path
import re
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from scripts.cockpit_source_alignment import explain_source_alignment
from scripts.cockpit_source_quality_read_model import (
    COVERAGE_UNKNOWN,
    _coverage_view,
    build_source_quality_read_model,
)
from scripts.home_portfolio_impact import project_portfolio_impact
from scripts.japan_market_calendar import is_japan_market_business_day
from scripts.morning_dataset.providers.sector_rotation import _previous_market_business_day

ROOT = Path(__file__).resolve().parents[2]
SITE_HOME = ROOT / "site-src" / "index.md"
MORNING_DATASET = ROOT / "data" / "generated" / "public" / "morning-dataset.json"
# #1143 A-2b: read only, for the English theme name fallback (never written here).
MONEY_FLOW_THEMES_CONFIG = ROOT / "data" / "config" / "money-flow-themes-v1.json"
SECTOR_ROTATION_ROUTE = "/market-analysis/2026/sector-rotation/"
PORTFOLIO_PREFLIGHT_ROUTE = "/risk-preflight/"

STATUS_SECTION_START = '  <section class="home-os-section" aria-labelledby="status-title">'
STATUS_SECTION_END = '  <section class="home-os-section" aria-labelledby="map-title">'

STATUS_LABELS = {
    "OK": ("normal", "確認可能"),
    "PARTIAL": ("challenging", "一部情報不足"),
    "STALE": ("stale", "情報が古い"),
    "MISSING": ("unavailable", "取得できません"),
}

SECTOR_STATE_LABELS = {
    "COLD": "静穏",
    "WARMING": "温まり始め",
    "INFLOW": "資金流入",
    "HOT": "高温",
    "OVERHEATED": "過熱",
}

# Display-only Japanese names for the TOPIX-17 ids in
# data/config/money-flow-sector-v1.json (#1349). Unknown ids keep the payload name.
SECTOR_NAME_JA = {
    "sector:foods": "食品",
    "sector:energy-resources": "エネルギー資源",
    "sector:construction-materials": "建設・資材",
    "sector:raw-materials-chemicals": "素材・化学",
    "sector:pharmaceutical": "医薬品",
    "sector:automobiles-transportation-equipment": "自動車・輸送機",
    "sector:steel-nonferrous": "鉄鋼・非鉄",
    "sector:machinery": "機械",
    "sector:electric-appliances-precision": "電機・精密",
    "sector:it-services": "情報通信・サービスその他",
    "sector:electric-power-gas": "電力・ガス",
    "sector:transportation-logistics": "運輸・物流",
    "sector:commercial-wholesale": "商社・卸売",
    "sector:retail": "小売",
    "sector:banks": "銀行",
    "sector:financial-ex-banks": "金融（除く銀行）",
    "sector:real-estate": "不動産",
}

# ❤️レイ PR #1350 review 6214235276 B1: the detector has no outflow state, so COLD
# holds both neutral and clearly weaker sectors. Do not claim COLD excludes decline.
SECTOR_COLD_EXPLANATION = (
    "静穏（COLD）は「資金流入のサインがまだ無い」状態です。"
    "TOPIXと同じくらいの動き（中立）の業種も、TOPIXより弱い業種も、同じ静穏に入ります。"
    "どちらかは各業種の「TOPIX比」で確認してください。"
)

# #1538 (#1466 S2): the sector state is a current money-flow indicator; whether it
# relates to later price moves is still under verification (#1466 tally). Shared
# verbatim with Sector_Rotation.md (tests pin the same sentence on both pages).
SECTOR_STATE_CAVEAT_ISSUE_URL = "https://github.com/sadouninc/Sado-Investment-Lab/issues/1466"
SECTOR_STATE_CAVEAT_LEAD = (
    "業種の状態は、いまの資金の動きを示す指標です。"
    "その後の値動きとの関係は検証中で、まだ判断できません（記録の集計と限界: "
)
SECTOR_STATE_CAVEAT_LINK_TEXT = "#1466"
SECTOR_STATE_CAVEAT_TAIL = "）。"
SECTOR_STATE_CAVEAT = SECTOR_STATE_CAVEAT_LEAD + SECTOR_STATE_CAVEAT_LINK_TEXT + SECTOR_STATE_CAVEAT_TAIL

_RELATIVE_RETURN_RE = re.compile(r"^relative_return_(5d|20d)=([+-]?\d+(?:\.\d+)?)%$")


def _sector_display_name(row: Mapping[str, Any]) -> str:
    sector_id = row.get("id")
    if isinstance(sector_id, str) and sector_id in SECTOR_NAME_JA:
        return SECTOR_NAME_JA[sector_id]
    return str(row.get("name") or row.get("id") or "名称不明")


def _sector_relative_returns(row: Mapping[str, Any]) -> dict[str, str]:
    """Read canonical relative_return_* evidence verbatim; never compute or guess."""
    evidence = row.get("evidence")
    if not isinstance(evidence, list):
        return {}
    found: dict[str, set[str]] = {}
    for item in evidence:
        if not isinstance(item, str):
            continue
        match = _RELATIVE_RETURN_RE.match(item.strip())
        if match:
            found.setdefault(match.group(1), set()).add(match.group(2))
    values: dict[str, str] = {}
    for horizon, raw_values in found.items():
        if len(raw_values) != 1:  # conflicting duplicates are unknown, not picked
            continue
        raw = next(iter(raw_values))
        if not raw.startswith(("+", "-")) and float(raw) != 0:
            raw = "+" + raw
        values[horizon] = f"{raw}%"
    return values


def _sector_relative_text(row: Mapping[str, Any]) -> str:
    values = _sector_relative_returns(row)
    if not values:
        return "TOPIX比 不明"
    parts = [f"{label} {values.get(horizon, '不明')}" for horizon, label in (("5d", "5日"), ("20d", "20日"))]
    return "TOPIX比 " + " / ".join(parts)


def _sector_relative_html(row: Mapping[str, Any]) -> str:
    """Same text as ``_sector_relative_text`` with each period/value pair kept on one line.

    ⭐️ミナ PR #1350 review 6213965786 B1: a line break between 「20日」 and its value
    lets the reader pair a value with the wrong period.
    """
    values = _sector_relative_returns(row)
    if not values:
        return _e("TOPIX比 不明")
    parts = [
        f'<span style="{_DATE_STYLE}">{_e(label)} {_e(values.get(horizon, "不明"))}</span>'
        for horizon, label in (("5d", "5日"), ("20d", "20日"))
    ]
    return "TOPIX比 " + " / ".join(parts)


# #1051 Stage A: upstream source_status shown as a state, never rephrased.
# The raw upstream code is always printed next to the label.
SOURCE_STATUS_DISPLAY = {
    "OK": ("normal", "正常"),
    "PARTIAL": ("challenging", "一部欠損"),
    "STALE": ("stale", "鮮度不足"),
    "MISSING": ("unknown", "未確認"),
    "UNKNOWN": ("unknown", "未確認"),
}
# Any other upstream code is shown verbatim with this label (never as OK or zero).
SOURCE_STATUS_OTHER = ("unknown", "状態不明")

# #1051 slice B (U3): summary chips and problem-first order. Display only: the
# upstream status is counted and grouped, never re-judged.
FRESHNESS_GROUPS = (  # (group key, label, token), in display order: problems first
    ("UNCONFIRMED", "未確認", "unknown"),
    ("OTHER", "その他・状態不明", "unknown"),
    ("STALE", "鮮度不足", "stale"),
    ("PARTIAL", "一部欠損", "challenging"),
    ("OK", "正常", "normal"),
)

# #1051 slice B (U1): Japanese name first, upstream code as a secondary label.
SOURCE_NAMES_JA = {
    "market": "市場",
    "portfolio": "保有",
    "capital": "資金",
    "candidates": "注目候補",
    "investor_dna": "投資家DNA",
    "events": "イベント予定",
    "watchlist": "監視リスト",
    "sector_rotation": "セクター循環",
}

# #1143 slice A-2b (⭐️ミナ #1143 comment 7363751459 §2, 🎐リン #1286): display
# names only. The data config is not changed; an id missing here falls back to
# the config's English ``name`` and then to the id itself (never blank).
THEME_NAMES_JA = {
    "theme:ai-data-center-power-infrastructure": "AIデータセンター・電力インフラ",
    "theme:defense-drone-small-mass-domestic": "防衛ドローン・小型量産の国内調達",
    "theme:physical-ai-robotics-core": "フィジカルAI・ロボット中核",
}
# #1143 A-1: the single whole-history entry when no theme id can be identified.
THEME_COVERAGE_ALL_THEMES = "*"
THEME_COVERAGE_DISPLAY = {
    "COMPLETE": ("normal", "欠けなし"),
    "INCOMPLETE": ("challenging", "一部欠損"),
}

# #1051 slice B (U2): structured #1117 not_comparable_reasons codes only. Upstream
# English reason sentences are never parsed or translated.
NOT_COMPARABLE_REASONS_JA = {
    "STATUS_NOT_OK": "状態が正常でないため、日付の比較はしていません",
    "AS_OF_MISSING": "日付がないため比較できません",
    "AS_OF_INVALID": "日付の形式が読めないため比較できません",
    "AS_OF_TIMEZONE_UNKNOWN": "時刻のタイムゾーンが不明なため比較できません",
    "AS_OF_AFTER_DATASET": "基準日より新しい日付のため比較できません",
    "AS_OF_OUT_OF_RANGE": "日付が扱える範囲外のため比較できません",
    "SOURCE_CONFLICT": "同じ source の行が矛盾しているため比較できません",
    "SOURCE_ROW_INVALID": "行の形式が不正なため比較できません",
    "SOURCE_STATUS_INVALID": "状態の値が不正なため比較できません",
    "DATASET_AS_OF_INVALID": "基準日が読めないため比較できません",
    "SOURCES_MISSING": "source の一覧がないため比較できません",
}

ALIGNMENT_DISPLAY = {
    "SAME_DAY": "基準日と同じ日付（日付の一致であり、鮮度の保証ではありません）",
    "BEHIND": "基準日より{lag}日前の日付",
    "NOT_COMPARABLE": "基準日と比較できません",
}

FRESHNESS_NOTE = (
    "生成時刻と観測日は別の値です。基準日が一致していても、情報が新しいことの保証ではありません。"
    "各情報源の状態は元のデータの値をそのまま表示し、ホームでは鮮度を判定しません。"
)


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _source_status_display(value: Any) -> tuple[str, str, str]:
    raw = value.upper() if isinstance(value, str) and value.strip() else "UNKNOWN"
    token, label = SOURCE_STATUS_DISPLAY.get(raw, SOURCE_STATUS_OTHER)
    return raw, token, label


def _freshness_group(status: str) -> str:
    if status in {"OK", "PARTIAL", "STALE"}:
        return status
    if status in {"MISSING", "UNKNOWN"}:
        return "UNCONFIRMED"
    return "OTHER"


def _source_name_parts(name: str | None) -> tuple[str, str | None]:
    """(main label, secondary code). Unknown names show the upstream code itself."""
    if not name:
        return "名称不明", None
    japanese = SOURCE_NAMES_JA.get(name)
    return (japanese, name) if japanese else (name, None)


def _text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _date_list(value: Any) -> list[str] | None:
    """Copy a read-model list of ISO dates; None when it is not one (never guessed)."""
    if not isinstance(value, (list, tuple)) or not all(isinstance(day, str) for day in value):
        return None
    return list(value)


# #1143 slice A-2a: coverage facts that are not missing days. Listed in the
# disclosure as upstream facts; Home never turns them into "missing".
_COVERAGE_DATE_FACTS = (
    ("duplicate_sessions", "同じ営業日に同じ内容の観測が複数"),
    ("conflict_sessions", "同じ営業日に内容の異なる観測"),
    ("market_closed_observation_dates", "休場日の日付の観測"),
)
_COVERAGE_COUNT_FACTS = (
    ("out_of_range_observation_count", "対象期間の外の日付の観測"),
    ("future_observation_count", "基準日より後の日付の観測"),
    ("invalid_observation_count", "日付を読めない観測"),
)


def _coverage_facts(coverage_side: Any) -> list[str]:
    if not isinstance(coverage_side, Mapping):
        return []
    facts: list[str] = []
    for key, label in _COVERAGE_DATE_FACTS:
        days = _date_list(coverage_side.get(key))
        if days:
            facts.append(f"{label}: " + "、".join(days))
    for key, label in _COVERAGE_COUNT_FACTS:
        count = coverage_side.get(key)
        if isinstance(count, int) and not isinstance(count, bool) and count > 0:
            facts.append(f"{label}: {count}件")
    return facts


def project_freshness(
    dataset: Mapping[str, Any] | None,
    *,
    coverage_by_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Read-only freshness projection for #1051 Stage A.

    ``generated_at`` and ``as_of`` are copied as separate values. Per-source
    rows keep the upstream ``source_status`` order and values. Base-date
    alignment and session coverage come from the merged #1070 / #1117 read
    models unchanged; no threshold or freshness judgement is added here.
    """

    if not isinstance(dataset, Mapping):
        return {
            "generated_at": None,
            "observation_date": None,
            "sources": [],
            "sources_available": False,
            "coverage_supplied": False,
            "freshness": "NOT_ASSESSED",
        }

    coverage = coverage_by_source if isinstance(coverage_by_source, Mapping) else {}
    quality = build_source_quality_read_model(
        alignment=explain_source_alignment(dataset),
        coverage_by_source=coverage,
    )
    quality_by_name: dict[str, Mapping[str, Any]] = {}
    for entry in quality.get("sources") or []:
        if isinstance(entry, Mapping) and isinstance(entry.get("source"), str):
            quality_by_name[entry["source"]] = entry

    raw_rows = dataset.get("source_status")
    rows: list[dict[str, Any]] = []
    for row in raw_rows if isinstance(raw_rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        name = _text_or_none(row.get("name"))
        status, token, label = _source_status_display(row.get("status"))
        entry = quality_by_name.get(name) if name else None
        alignment = entry.get("alignment") if isinstance(entry, Mapping) else None
        coverage_side = entry.get("coverage") if isinstance(entry, Mapping) else None
        rows.append(
            {
                "name": name,
                "status": status,
                "token": token,
                "label": label,
                "as_of": _text_or_none(row.get("as_of")),
                "reason": _text_or_none(row.get("reason")),
                "alignment_state": (
                    alignment.get("state") if isinstance(alignment, Mapping) else None
                ),
                "lag_days": (
                    alignment.get("lag_days") if isinstance(alignment, Mapping) else None
                ),
                "coverage_state": (
                    coverage_side.get("state")
                    if isinstance(coverage_side, Mapping)
                    else None
                ),
                "not_comparable_reasons": (
                    [r for r in alignment.get("not_comparable_reasons") or [] if isinstance(r, str)]
                    if isinstance(alignment, Mapping)
                    else []
                ),
                "quality": entry.get("quality") if isinstance(entry, Mapping) else None,
                # #1143 slice A-2a: #1066 MISSING sessions and the other coverage
                # facts, copied from the #1117 read model as-is (never recomputed).
                "missing_sessions": _date_list(
                    coverage_side.get("unobserved_sessions") if isinstance(coverage_side, Mapping) else None
                ),
                "coverage_facts": _coverage_facts(coverage_side),
                # #1051 slice D: #1219/#1220 structured fields, copied as-is
                # (never recomputed here; validated only when rendered).
                "age_days": row.get("age_days"),
                "freshness_limit_days": row.get("freshness_limit_days"),
                "reason_code": row.get("reason_code"),
            }
        )

    return {
        "generated_at": _text_or_none(dataset.get("generated_at")),
        "observation_date": _text_or_none(dataset.get("as_of")),
        "sources": rows,
        "sources_available": bool(rows),
        "coverage_supplied": bool(coverage),
        "freshness": "NOT_ASSESSED",
    }


_ALIGNMENT_UNCONFIRMED = "基準日との比較: 未確認"


def _alignment_phrase(row: Mapping[str, Any]) -> str | None:
    """Comparison phrase for the one-line row, or None when it adds nothing.

    #1051 slice D (Mina 1): a NOT_COMPARABLE row whose only reason is
    STATUS_NOT_OK repeats what the status chip already says, so it is not
    shown. Any other code (including unknown ones) keeps the comparison and
    lists only the non-STATUS_NOT_OK reasons.
    """
    state = row.get("alignment_state")
    template = ALIGNMENT_DISPLAY.get(state) if isinstance(state, str) else None
    if template is None:
        return _ALIGNMENT_UNCONFIRMED
    lag = row.get("lag_days")
    if state == "BEHIND" and (isinstance(lag, bool) or not isinstance(lag, int)):
        # #1117 guarantees an integer lag for BEHIND; never print "None" if not.
        return _ALIGNMENT_UNCONFIRMED
    text = template.format(lag=lag)
    if state == "NOT_COMPARABLE":
        codes = list(row.get("not_comparable_reasons") or [])
        if codes and all(code == "STATUS_NOT_OK" for code in codes):
            return None
        others = [code for code in codes if code != "STATUS_NOT_OK"]
        reasons = [NOT_COMPARABLE_REASONS_JA.get(code, f"理由不明（{code}）") for code in others]
        text += "（" + ("、".join(reasons) if reasons else "理由不明") + "）"
    return text


def _alignment_text(row: Mapping[str, Any]) -> str | None:
    phrase = _alignment_phrase(row)
    if phrase is None or phrase == _ALIGNMENT_UNCONFIRMED:
        return phrase
    return "基準日との比較: " + phrase


def _non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _age_text(row: Mapping[str, Any]) -> str | None:
    """#1051 slice D (Mina 3): Japanese age summary from structured fields only.

    Shown only for ``reason_code == "age_exceeds_limit"`` with consistent
    non-negative integer day counts. Anything else (null, wrong type,
    inconsistent, unknown code) falls back to the generic upstream-reason
    flag; the English reason sentence is never parsed.
    """
    age = row.get("age_days")
    limit = row.get("freshness_limit_days")
    if (
        row.get("reason_code") == "age_exceeds_limit"
        and _non_negative_int(age)
        and _non_negative_int(limit)
        and age > limit
    ):
        return f"{age}日前のデータです（上限 {limit}日）"
    if row.get("reason"):
        return "上流の理由あり（原文を確認してください）"
    return None


def format_generated_at(value: str | None) -> str:
    """#1051 slice D (Mina 4): JST only for timezone-aware ISO 8601 input.

    Naive or unparsable values are shown verbatim (never assumed to be JST);
    a missing value stays 未確認.
    """
    if not value:
        return "未確認"
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return value
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return value
    jst = parsed.astimezone(ZoneInfo("Asia/Tokyo"))
    return f"{jst:%Y-%m-%d %H:%M} JST（{value}）"


# Layout only (no new CSS file in this slice): one fact per line, no bullets.
_ROW_LINE_STYLE = "margin:.15rem 0 0;"
_SOURCE_LIST_STYLE = "list-style:none;padding:0;margin:.5rem 0 0;display:grid;gap:.75rem;"
_FACT_SEPARATOR = " ・ "
# Each fact wraps as a unit when it fits, so "（上限 3日）" never splits mid-number.
_FACT_STYLE = "display:inline-block;"
# #1305 (A-2c, ⭐️ミナ PR #1287 P3-1): the row name (and its id) moves to the
# next line as one unit after the chip instead of splitting mid-name at 320px.
# A name still wider than the card (防衛ドローン・小型量産の国内調達 at 320px)
# breaks only at "・" (keep-all); "anywhere" is the no-overflow fallback.
_NAME_CLASS = "home-freshness-name"
_NAME_STYLE = "display:inline-block;word-break:keep-all;overflow-wrap:anywhere;"


# #1309 (A-2d, ⭐️ミナ PR #1307 review 6171058472 P3-1): a YYYY-MM-DD date in a
# fact (データの日付, the 未確認 reason) never breaks mid-date at 320px. The
# read-model text stays plain; the unit is added only when rendering.
# #1321 (A-2e): the same unit is used for every other Home date line (as of:,
# 表示中:, Dataset as of:, Portfolio as of:, 期待営業日, market reasons such as
# ``(2026-12-01 < expected 2026-12-02)``). Wording and order are unchanged.
_DATE_STYLE = "white-space:nowrap;"
_DATE_PATTERN = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")


def _date_html(text: str) -> str:
    """Escaped text with each ``YYYY-MM-DD`` wrapped in a no-wrap unit."""
    return _DATE_PATTERN.sub(
        lambda m: f'<span style="{_DATE_STYLE}">{m.group(0)}</span>', _e(text)
    )


def _name_html(name: str, code: str | None) -> str:
    code_html = f' <span class="codex-evidence__meta">{_e(code)}</span>' if code else ""
    return f'<span class="{_NAME_CLASS}" style="{_NAME_STYLE}"><strong>{_e(name)}</strong>{code_html}</span>'


# #1143 slice A-2a (⭐️ミナ PR #1241 review 6149846573 「B2 の表示仕様」).
_MISSING_DATES_SHOWN = 3
_COVERAGE_UNCONFIRMED = "取得状況: 未確認"


def _month_day(iso_day: str) -> str:
    """``2026-11-11`` -> ``11/11``; anything else is shown verbatim."""
    parts = iso_day.split("-")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        return f"{int(parts[1])}/{int(parts[2])}"
    return iso_day


def _coverage_phrase(row: Mapping[str, Any]) -> str | None:
    """Missing business days for the one-line row (#1066 ``MISSING`` only).

    COMPLETE adds nothing. INCOMPLETE lists the read model's unobserved
    sessions (``NOT_YET_DUE`` is never among them). Any other state (not
    supplied, UNKNOWN, INVALID, as_of mismatch) is 未確認, never "0日".
    """
    state = row.get("coverage_state")
    if state == "COMPLETE":
        return None
    missing = row.get("missing_sessions")
    if state != "INCOMPLETE" or missing is None:
        return _COVERAGE_UNCONFIRMED
    if not missing:
        # INCOMPLETE without a missing day: the other facts are in the disclosure.
        return "欠けた営業日 0日（ほかの取得の問題は「上流の理由（原文）」に記載）"
    shown = "・".join(_month_day(day) for day in missing[:_MISSING_DATES_SHOWN])
    rest = len(missing) - _MISSING_DATES_SHOWN
    if rest > 0:
        shown += f" ほか {rest}日"
    return f"欠けた営業日 {len(missing)}日（{shown}）"


def _freshness_row(row: Mapping[str, Any]) -> str:
    main, code = _source_name_parts(row["name"])
    # #1051 slice D (Mina 2): date, comparison and age/reason on one line.
    facts = ["データの日付: " + (row["as_of"] or "未確認")]
    facts += [
        text for text in (_alignment_phrase(row), _age_text(row), _coverage_phrase(row)) if text
    ]
    # #1790 (⭐️ミナ PR #1786 Design Gate 6513199812): the 「・」 between facts never
    # sits on a line by itself at 320px. It goes inside the preceding fact's span
    # (right after the fact) in a no-wrap unit, so a fact that fills the line
    # cannot leave 「 ・」 behind on its own; the space after it stays outside.
    # The visible text is still ``_FACT_SEPARATOR.join(facts)``. The last fact
    # has no 「・」.
    mark = _FACT_SEPARATOR.rstrip()
    gap = _FACT_SEPARATOR[len(mark):]
    mark_html = f'<span style="white-space:nowrap;">{mark}</span>'
    last = len(facts) - 1
    fact_html = gap.join(
        f'<span style="{_FACT_STYLE}">{_date_html(fact)}{mark_html if i < last else ""}</span>'
        for i, fact in enumerate(facts)
    )
    return (
        '<li>'
        f'<span class="codex-status-chip" data-state="{row["token"]}">'
        f'{_e(row["label"])} / {_e(row["status"])}</span> '
        + _name_html(main, code)
        + f'<p class="codex-evidence__meta" style="{_ROW_LINE_STYLE}">'
        + fact_html
        + '</p>'
        '</li>'
    )


def _theme_config_names(path: Path | None = None) -> dict[str, str]:
    """``{theme id: English name}`` from the Money Flow config; {} if unreadable."""
    try:
        payload = json.loads((path or MONEY_FLOW_THEMES_CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    themes = payload.get("themes") if isinstance(payload, Mapping) else None
    names: dict[str, str] = {}
    for theme in themes if isinstance(themes, list) else []:
        if isinstance(theme, Mapping) and isinstance(theme.get("id"), str):
            name = _text_or_none(theme.get("name"))
            if name:
                names[theme["id"]] = name
    return names


def _theme_name_parts(theme_id: str, config_names: Mapping[str, str]) -> tuple[str, str | None]:
    """(main label, theme id). Japanese name, else the config name, else the id."""
    main = THEME_NAMES_JA.get(theme_id) or config_names.get(theme_id)
    return (main, theme_id) if main else (theme_id, None)


def _as_of_mismatch_reason(dataset_as_of: str | None) -> str:
    """Why a theme whose ``as_of`` differs from the dataset is 未確認 (#1305)."""
    if dataset_as_of:
        return f"データの日付が基準日（{dataset_as_of}）と異なるため"
    return "基準日が未確認のため"


def project_theme_coverage(
    dataset: Mapping[str, Any] | None,
    *,
    config_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """#1143 slice A-2b: per-theme rows from ``theme_coverage_by_id`` (read only).

    Each entry is validated with the same #1117 coverage view as the sources
    (``_coverage_view``); nothing is recomputed. The upstream order is kept.
    UNKNOWN, an invalid entry (including INCOMPLETE without a session list) and
    an ``as_of`` that differs from the dataset are 未確認, never "0日".
    """
    raw = dataset.get("theme_coverage_by_id") if isinstance(dataset, Mapping) else None
    if not isinstance(raw, Mapping) or not raw:
        return {"available": False, "themes": []}
    names = _theme_config_names() if config_names is None else config_names
    dataset_as_of = _text_or_none(dataset.get("as_of")) if isinstance(dataset, Mapping) else None
    themes: list[dict[str, Any]] = []
    for theme_id, entry in raw.items():
        theme_id = str(theme_id)
        raw_status = entry.get("status") if isinstance(entry, Mapping) else None
        raw_as_of = _text_or_none(entry.get("as_of")) if isinstance(entry, Mapping) else None
        view, problem = _coverage_view(entry)
        reason = None
        missing: list[str] | None = None
        facts: list[str] = []
        if problem == COVERAGE_UNKNOWN:
            state = "UNKNOWN"
            reason = view.get("unknown_reason") if isinstance(view, Mapping) else None
        elif problem is not None or view is None:
            state = "INVALID"
        elif view["as_of"] != dataset_as_of:
            state = "UNKNOWN"  # different snapshot dates are never combined
            # #1305 (A-2c): say why the row is 未確認. An upstream UNKNOWN keeps
            # its own reason (the branch above), so this never replaces it.
            reason = _as_of_mismatch_reason(dataset_as_of)
        else:
            state = view["status"]
            missing = _date_list(view.get("unobserved_sessions"))
            facts = _coverage_facts(view)
            if state == "INCOMPLETE" and missing is None:
                state = "INVALID"
        main, code = _theme_name_parts(theme_id, names)
        if theme_id == THEME_COVERAGE_ALL_THEMES:
            main, code = "全テーマ", None
            if reason is None and isinstance(entry, Mapping):
                reason = _text_or_none(entry.get("input_problem"))
        themes.append(
            {
                "id": theme_id,
                "name": main,
                "code": code,
                "all_themes": theme_id == THEME_COVERAGE_ALL_THEMES,
                "coverage_state": state,
                "raw_status": raw_status if isinstance(raw_status, str) and raw_status.strip() else None,
                "as_of": raw_as_of,
                "unknown_reason": _text_or_none(reason),
                "missing_sessions": missing,
                "coverage_facts": facts,
            }
        )
    return {"available": True, "themes": themes}


def _theme_confirmed(theme: Mapping[str, Any]) -> bool:
    return not theme["all_themes"] and theme["coverage_state"] in THEME_COVERAGE_DISPLAY


def _theme_row(theme: Mapping[str, Any]) -> str:
    if _theme_confirmed(theme):
        code = theme["coverage_state"]
        token, label = THEME_COVERAGE_DISPLAY[code]
    else:
        # the upstream code when there is one; otherwise the read-model state
        code = theme["raw_status"] if theme["coverage_state"] == "UNKNOWN" and theme["raw_status"] else theme["coverage_state"]
        token, label = "unknown", "未確認"
    chip = f'<span class="codex-status-chip" data-state="{token}">{_e(label)} / {_e(code)}</span> '
    reason = f'（理由: {theme["unknown_reason"]}）' if theme["unknown_reason"] else ""
    if theme["all_themes"]:
        return f'<li>{chip}全テーマ: {_date_html("取得状況を確認できません" + reason)}</li>'
    facts = ["データの日付: " + (theme["as_of"] or "未確認")]
    if _theme_confirmed(theme):
        phrase = _coverage_phrase(theme)
        if phrase:
            facts.append(phrase)
    else:
        facts.append(_COVERAGE_UNCONFIRMED + reason)
    return (
        f'<li>{chip}{_name_html(theme["name"], theme["code"])}'
        f'<p class="codex-evidence__meta" style="{_ROW_LINE_STYLE}">'
        + _FACT_SEPARATOR.join(f'<span style="{_FACT_STYLE}">{_fact_html(fact)}</span>' for fact in facts)
        + '</p></li>'
    )


def _fact_html(fact: str) -> str:
    """Escaped fact; a trailing "（…）" is its own inline-block unit.

    At 320px "欠けた営業日 19日（11/4・11/5・11/6 ほか 16日）" is wider than the
    card, so the outer unit wraps; the inner unit makes it wrap only before
    "（" and never inside the parentheses (⭐️ミナ 7363751459 §6).
    """
    head, sep, tail = fact.partition("（")
    if not sep or not head or not tail.endswith("）"):
        return _date_html(fact)
    return f'{_date_html(head)}<span style="{_FACT_STYLE}">{_date_html(sep + tail)}</span>'


def _render_theme_coverage(projection: Mapping[str, Any]) -> str:
    heading = '<p class="home-freshness-themes-title"><strong>テーマ別の取得状況（Money Flow）</strong></p>'
    if not projection["available"]:
        return heading + (
            '<p><span class="codex-status-chip" data-state="unknown">未確認 / UNKNOWN</span> '
            'テーマ別の取得状況: Morning Dataset に記録がありません。欠けがないことを意味しません。</p>'
        )
    themes = projection["themes"]
    complete = [t for t in themes if _theme_confirmed(t) and t["coverage_state"] == "COMPLETE"]
    shown = [t for t in themes if t not in complete]  # INCOMPLETE and 未確認 are never folded
    html_parts = [heading]
    if shown:
        html_parts.append(
            f'<ul class="home-freshness-themes" style="{_SOURCE_LIST_STYLE}">'
            + "".join(_theme_row(t) for t in shown)
            + '</ul>'
        )
    if complete:
        html_parts.append(
            '<details class="codex-disclosure">'
            f'<summary>欠けのないテーマ（{len(complete)}件）を見る</summary>'
            '<div class="codex-disclosure__body">'
            f'<ul class="home-freshness-themes" style="{_SOURCE_LIST_STYLE}">'
            + "".join(_theme_row(t) for t in complete)
            + '</ul></div></details>'
        )
    return "".join(html_parts)


_COUNT_NAMES_SHOWN = 3


def _named_count(label: str, names: list[str]) -> str:
    """Escaped HTML count line; each name is one keep-all unit.

    #1619 (A-2g, ⭐️ミナ #1523 7804955104 P3): at 320px a name such as
    「AIデータセンター・電力インフラ」 no longer breaks mid-word. Wording, order,
    count and the 「ほか M件」 rule are unchanged; names are escaped first.

    #1785 (⭐️ミナ PR #1783 6512666693): the separating 「、」 sits inside the
    preceding name's span, so at 320px it never starts a new line. The last
    shown name carries no 「、」; the visible text is unchanged.

    #1788 (⭐️ミナ PR #1786 6513199812): the closing 「）」 never falls onto a line
    by itself. Without 「ほか m件」 it sits inside the last name's span; with it,
    「ほか m件）」 is one keep-all span (the space before it stays outside).
    """
    text = f"{_e(label)}: {len(names)}件"
    if names:
        shown = names[:_COUNT_NAMES_SHOWN]
        rest = len(names) - _COUNT_NAMES_SHOWN
        last = len(shown) - 1
        listed = "".join(
            f'<span style="{_NAME_STYLE}">{_e(name)}'
            f'{"、" if i < last else ("" if rest > 0 else "）")}</span>'
            for i, name in enumerate(shown)
        )
        if rest > 0:
            listed += f' <span style="{_NAME_STYLE}">ほか {rest}件）</span>'
        text += f"（{listed}"
    return text


def _source_coverage_kind(row: Mapping[str, Any]) -> str:
    """GAP / COMPLETE / UNCONFIRMED, matching what ``_coverage_phrase`` prints."""
    state = row.get("coverage_state")
    if state == "COMPLETE":
        return "COMPLETE"
    if state == "INCOMPLETE" and row.get("missing_sessions") is not None:
        return "GAP"
    return "UNCONFIRMED"  # ❤️レイ P3-3: INCOMPLETE without a list is not a gap


def render_freshness(
    dataset: Mapping[str, Any] | None,
    *,
    coverage_by_source: Mapping[str, Any] | None = None,
) -> str:
    projection = project_freshness(dataset, coverage_by_source=coverage_by_source)
    generated_at = format_generated_at(projection["generated_at"])
    observed = projection["observation_date"] or "未確認"
    theme_projection = project_theme_coverage(dataset) if isinstance(dataset, Mapping) else None
    themes_html = _render_theme_coverage(theme_projection) if theme_projection else ""
    themes = theme_projection["themes"] if theme_projection else []

    if projection["sources_available"]:
        rows = projection["sources"]
        grouped: dict[str, list[Mapping[str, Any]]] = {key: [] for key, _, _ in FRESHNESS_GROUPS}
        for row in rows:  # upstream order is kept inside each group
            grouped[_freshness_group(row["status"])].append(row)
        chips = "".join(
            f'<li><span class="codex-status-chip" data-state="{token}">{_e(label)} {len(grouped[key])}</span></li>'
            for key, label, token in FRESHNESS_GROUPS
            if grouped[key]
        )
        summary_html = (
            f'<ul class="home-freshness-summary" aria-label="状態ごとの件数（合計 {len(rows)} 件）"'
            ' style="list-style:none;display:flex;flex-wrap:wrap;gap:.5rem;padding:0;margin:.5rem 0;">'
            f'{chips}</ul>'
        )
        # Kept next to the chips so a gap inside the folded 正常 group is not hidden.
        # #1143 A-2b: body weight, named (sources first, then themes); 未確認 is
        # counted separately and never as a gap.
        gap_names = [_source_name_parts(row["name"])[0] for row in rows if _source_coverage_kind(row) == "GAP"]
        gap_names += [t["name"] for t in themes if _theme_confirmed(t) and t["coverage_state"] == "INCOMPLETE"]
        unconfirmed = sum(1 for row in rows if _source_coverage_kind(row) == "UNCONFIRMED")
        unconfirmed += sum(1 for t in themes if not _theme_confirmed(t))
        if gap_names:
            summary_html += (
                '<p class="home-freshness-coverage-count">'
                f'{_named_count("取得状況に欠けがあるもの", gap_names)}</p>'
            )
        if unconfirmed:
            summary_html += (
                '<p class="home-freshness-coverage-count">'
                f'取得状況が未確認のもの: {unconfirmed}件</p>'
            )
        problems = [row for key, _, _ in FRESHNESS_GROUPS if key != "OK" for row in grouped[key]]
        # #1619 (A-2g): an upstream-OK row with missing business days stays
        # visible outside the fold. Its chip stays OK (status is not rewritten);
        # UNCONFIRMED coverage is not a gap and stays folded (❤️レイ P3-3).
        ok_gaps = [row for row in grouped["OK"] if _source_coverage_kind(row) == "GAP"]
        healthy = [row for row in grouped["OK"] if _source_coverage_kind(row) != "GAP"]
        if problems:
            problems_html = (
                f'<p><strong>確認が必要なデータ（{len(problems)}件）</strong></p>'
                f'<ul class="home-freshness-sources" style="{_SOURCE_LIST_STYLE}">'
                + "".join(_freshness_row(row) for row in problems)
                + '</ul>'
            )
        else:
            problems_html = '<p>確認が必要なデータはありません（上流の source_status がすべて OK）。</p>'
        if ok_gaps:
            # #1621 (A-2h): each phrase is one keep-all unit so a phone-width
            # wrap falls between the phrases, never inside a word (⭐️ミナ D-P4-4).
            problems_html += (
                f'<p><strong><span style="{_NAME_STYLE}">上流は正常（OK）だが、</span>'
                f'<span style="{_NAME_STYLE}">営業日に欠けがあるデータ（{len(ok_gaps)}件）</span>'
                '</strong></p>'
                f'<ul class="home-freshness-sources" style="{_SOURCE_LIST_STYLE}">'
                + "".join(_freshness_row(row) for row in ok_gaps)
                + '</ul>'
            )
        healthy_html = (
            '<details class="codex-disclosure">'
            f'<summary>正常なデータ（{len(healthy)}件）を見る</summary>'
            '<div class="codex-disclosure__body">'
            f'<ul class="home-freshness-sources" style="{_SOURCE_LIST_STYLE}">'
            + "".join(_freshness_row(row) for row in healthy)
            + '</ul></div></details>'
            if healthy else ""
        )
        sources_html = summary_html + problems_html + themes_html + healthy_html

        reasons = []
        for row in rows:
            if row["reason"]:
                main, code = _source_name_parts(row["name"])
                label = f"{main}（{code}）" if code else main
                reasons.append(f'<li>{_e(label)}: {_date_html(row["reason"])}</li>')
        coverage_items = []
        for row in rows:
            if row.get("coverage_state") != "INCOMPLETE":
                continue
            main, code = _source_name_parts(row["name"])
            label = f"{main}（{code}）" if code else main
            facts = []
            if row.get("missing_sessions"):
                facts.append("欠けた営業日: " + "、".join(row["missing_sessions"]))
            facts += row.get("coverage_facts") or []
            if facts:
                coverage_items.append(f'<li>{_e(label)}: {_date_html(" / ".join(facts))}</li>')
        for theme in themes:  # #1143 A-2b: same form, dates never abbreviated
            if not _theme_confirmed(theme) or theme["coverage_state"] != "INCOMPLETE":
                continue
            label = f'{theme["name"]}（{theme["code"]}）' if theme["code"] else theme["name"]
            facts = []
            if theme["missing_sessions"]:
                facts.append("欠けた営業日: " + "、".join(theme["missing_sessions"]))
            facts += theme["coverage_facts"]
            if facts:
                coverage_items.append(f'<li>{_e(label)}: {_date_html(" / ".join(facts))}</li>')
        if projection["coverage_supplied"]:
            # #1143 A-2a: the gaps are drawn on each row; 未確認 never means "no gaps".
            coverage_note = "欠けた営業日は各行に表示しています。取得状況が未確認の行は欠けがないことを意味しません。"
        else:
            coverage_note = "営業日の取得状況（欠損の有無）は未接続のため未確認です。欠損0件とは扱いません。"
        coverage_html = (
            '<p class="codex-evidence__meta">営業日の取得状況（上流の記録のまま）</p>'
            f'<ul>{"".join(coverage_items)}</ul>'
            if coverage_items else ""
        )
        reason_items = "".join(reasons) or "<li>上流の source_status に理由の記載はありません。</li>"
        disclosure = (
            '<details class="codex-disclosure">'
            '<summary>上流の理由（原文）を見る</summary>'
            '<div class="codex-disclosure__body">'
            '<p class="codex-evidence__meta">上流の理由は英語の原文のまま表示します（Homeでは訳したり要約したりしません）。</p>'
            f'<ul>{reason_items}</ul>'
            f'{coverage_html}'
            f'<p>{_e(coverage_note)}</p></div>'
            '</details>'
        )
    else:
        sources_html = (
            '<p><span class="codex-status-chip" data-state="unknown">未確認 / UNKNOWN</span> '
            'sourceの状態を取得できません。0件ではありません。</p>'
            + themes_html
        )
        disclosure = ""

    return f'''    <div class="codex-summary-grid home-today-grid home-freshness">
      <article class="codex-summary-card" aria-labelledby="home-freshness-title">
        <p class="eyebrow">FRESHNESS</p>
        <h3 id="home-freshness-title">鮮度と基準日</h3>
        <p>生成時刻: <strong>{_date_html(generated_at)}</strong></p>
        <p>観測日（基準日）: <strong>{_date_html(observed)}</strong></p>
        <p class="codex-evidence__meta">{_e(FRESHNESS_NOTE)}</p>
        {sources_html}
        {disclosure}
      </article>
    </div>'''


def _status(value: Any) -> tuple[str, str, str]:
    status = str(value or "MISSING").upper()
    token, label = STATUS_LABELS.get(status, ("unknown", "状態不明"))
    return status, token, label


def jst_today(now: datetime | None = None) -> date:
    current = now or datetime.now(ZoneInfo("Asia/Tokyo"))
    return current.astimezone(ZoneInfo("Asia/Tokyo")).date()


def _business_day_on_or_before(day: date) -> date:
    while not is_japan_market_business_day(day):
        day -= timedelta(days=1)
    return day


def expected_jst_business_date(now: datetime | None = None) -> date:
    return _business_day_on_or_before(jst_today(now))


def morning_freshness(
    dataset_as_of: Any,
    *,
    expected_as_of: date,
    today: date | None = None,
) -> str:
    """Classify the morning dataset date against the expected JP business day.

    #1932: the morning generator stamps ``as_of`` with the calendar date even
    on a market holiday. When ``today`` (JST) is a holiday, i.e. later than the
    expected business day, any date in ``[expected_as_of, today]`` is today's
    data. A date after ``today`` stays invalid. Without ``today`` the strict
    business-day rule is kept.
    """
    try:
        observed = date.fromisoformat(str(dataset_as_of or ""))
    except ValueError:
        return "DATASET_DATE_INVALID"
    if observed < expected_as_of:
        return "NOT_GENERATED_TODAY"
    if today is not None and today > expected_as_of and observed <= today:
        return "CURRENT"
    if observed > expected_as_of:
        return "DATASET_DATE_INVALID"
    return "CURRENT"


def _holiday_note_html(dataset_as_of: Any, *, expected_as_of: date, today: date | None) -> str:
    """#1937: one line for the holiday branch of ``morning_freshness``.

    Only when ``today`` is later than the expected business day and the
    dataset date lies in ``[expected_as_of, today]`` (the window that branch
    accepts as CURRENT). When the dataset is older than today, its date is
    stated so a stopped holiday run is visible. State and counts are unchanged.
    """
    if today is None or today <= expected_as_of:
        return ""
    try:
        observed = date.fromisoformat(str(dataset_as_of or ""))
    except ValueError:
        return ""
    if not expected_as_of <= observed <= today:
        return ""
    note = (
        "\n      <p>今日は東証の休場日です。市場のデータは前の営業日（"
        f"{_date_html(expected_as_of.isoformat())}）の確定値です。</p>"
    )
    if observed < today:
        note += f"\n      <p>朝のデータは {_date_html(observed.isoformat())} 時点のものです。</p>"
    return note


def _source_status(dataset: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    for row in dataset.get("source_status") or []:
        if isinstance(row, Mapping) and row.get("name") == name:
            return row
    return {"name": name, "status": "MISSING", "reason": "source status not available"}


def _sector_dates_match(
    source: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    dataset_as_of: Any = None,
) -> bool:
    """Require matching source/payload dates at the prior confirmed JP business day."""
    try:
        source_date = date.fromisoformat(str(source.get("as_of") or ""))
        payload_date = date.fromisoformat(str(payload.get("as_of") or ""))
        report_date = (
            date.fromisoformat(str(dataset_as_of))
            if dataset_as_of is not None
            else source_date
        )
    except (TypeError, ValueError):
        return False
    try:
        expected_sector_date = _previous_market_business_day(report_date)
    except (OverflowError, ValueError):
        return False
    return source_date == payload_date == expected_sector_date


def _status_card(title: str, source: Mapping[str, Any], detail: str) -> str:
    status, token, label = _status(source.get("status"))
    as_of = source.get("as_of") or "時点不明"
    reason = source.get("reason")
    reason_html = f'<p class="codex-evidence__meta">{_date_html(reason)}</p>' if reason else ""
    return (
        '<article class="codex-summary-card">'
        f'<span class="codex-status-chip" data-state="{token}">{_e(label)} / {_e(status)}</span>'
        f'<h3>{_e(title)}</h3><p>{_e(detail)}</p>'
        f'<p class="codex-evidence__meta">as of: {_date_html(as_of)}</p>{reason_html}'
        '</article>'
    )


def _transition_text(row: Mapping[str, Any]) -> tuple[str, str]:
    previous = str(row.get("previous_state") or "UNKNOWN")
    current = str(row.get("state") or "UNKNOWN")
    if previous == "COLD" and current == "WARMING":
        change = "↗ 初動"
    elif previous == "WARMING" and current == "INFLOW":
        change = "⇧ 流入へ移行"
    elif previous == current:
        change = "→ 継続"
    else:
        change = "↔ 状態変化"
    return f"{previous} → {current}", change


def render_sector_heatmap(
    dataset: Mapping[str, Any], *, dataset_freshness: str = "CURRENT"
) -> str:
    source = _source_status(dataset, "sector_rotation")
    status, token, label = _status(source.get("status"))
    payload = dataset.get("sector_rotation") if isinstance(dataset.get("sector_rotation"), Mapping) else {}
    # Do not project old or unverified sector cells as current market signals.
    source_usable = status in {"OK", "PARTIAL"} and dataset_freshness == "CURRENT"
    dates_match = _sector_dates_match(source, payload, dataset_as_of=dataset.get("as_of"))
    sectors = (
        payload.get("sectors")
        if source_usable and dates_match and isinstance(payload.get("sectors"), list)
        else []
    )
    as_of = payload.get("as_of") or source.get("as_of") or "時点不明"

    if not sectors:
        date_mismatch = (
            dataset_freshness == "CURRENT" and source_usable
            and bool(payload.get("sectors")) and not dates_match
        )
        unavailable_title = (
            "Morning Datasetが古いためSector Rotationを表示しません"
            if dataset_freshness == "NOT_GENERATED_TODAY" else
            "Morning Datasetの日付を検証できないためSector Rotationを表示しません"
            if dataset_freshness != "CURRENT" else
            "Sector Rotationの日付が一致しないため表示しません"
            if date_mismatch else
            "Sector Rotationのデータは古いため表示しません"
            if status == "STALE" else
            "Sector Rotationは取得できません"
        )
        unavailable_reason = (
            "Morning Dataset全体の鮮度が確認できないため、過去のセクター状態を今日の状態として表示しません。"
            if dataset_freshness != "CURRENT" else
            "Sector Rotationの日付が不一致・無効、またはMorning Datasetの前営業日の確定値ではありません。"
            if date_mismatch else
            str(source.get("reason") or "canonical Sector snapshotが未接続です。")
        )
        alert_token = "stale" if status == "STALE" or dataset_freshness == "NOT_GENERATED_TODAY" else "unavailable"
        return f'''  <section class="home-os-section home-heatmap" aria-labelledby="heatmap-title">
    <p class="eyebrow">MARKET HEATMAP</p>
    <h2 id="heatmap-title">市場・テーマの動き</h2>
    <p>今日の判断に影響しそうな変化を、記録済みのデータだけで見渡します。</p>
    <div class="codex-alert" data-state="{alert_token}">
      <strong>{unavailable_title}</strong>
      <p>{_date_html(unavailable_reason)}</p>
    </div>
  </section>

'''

    cells: list[str] = []
    for row in sectors:
        if not isinstance(row, Mapping):
            continue
        state = str(row.get("state") or "UNKNOWN")
        transition, change = _transition_text(row)
        state_label = SECTOR_STATE_LABELS.get(state, "状態不明")
        name = _sector_display_name(row)
        relative_html = _sector_relative_html(row)
        cells.append(
            '<article class="home-heatmap-cell" '
            f'data-sector-state="{_e(state.lower())}">'
            f'<span class="home-heatmap-cell__state">{_e(state_label)} / {_e(state)}</span>'
            f'<h3>{_e(name)}</h3>'
            f'<p class="home-heatmap-cell__transition">{_e(transition)}</p>'
            f'<p class="home-heatmap-cell__change">{_e(change)}</p>'
            f'<p class="home-heatmap-cell__relative">{relative_html}</p>'
            '</article>'
        )

    grid = "\n".join(cells)
    return f'''  <section class="home-os-section home-heatmap" aria-labelledby="heatmap-title">
    <p class="eyebrow">MARKET HEATMAP</p>
    <h2 id="heatmap-title">市場・テーマの動き</h2>
    <p>TOPIX-17業種の資金の流れ（セクターローテーション）は、朝のデータの基準日の前の営業日に確定した値です。当日のリアルタイムではありません。ホームでは独自の点数・順位付けや売買の判断は出しません。</p>
    <p class="home-heatmap-note">{_e(SECTOR_COLD_EXPLANATION)}各業種の「TOPIX比」は、TOPIXに対する騰落の差（元データの値をそのまま表示）です。</p>
    <p class="home-heatmap-note home-heatmap-caveat">{_e(SECTOR_STATE_CAVEAT_LEAD)}<a href="{_e(SECTOR_STATE_CAVEAT_ISSUE_URL)}">{_e(SECTOR_STATE_CAVEAT_LINK_TEXT)}</a>{_e(SECTOR_STATE_CAVEAT_TAIL)}</p>
    <div class="codex-alert" data-state="{token}">
      <strong>Sector Rotation: {_e(label)} / {_e(status)}</strong>
      <p>as of: {_date_html(as_of)} / source: canonical sector-history.jsonl</p>
    </div>
    <div class="home-heatmap-grid" aria-label="TOPIX-17 Sector Rotation HeatMap">
{grid}
    </div>
    <div class="codex-evidence home-heatmap-evidence">
      <a href="{{{{ '{SECTOR_ROTATION_ROUTE}' | relative_url }}}}">Sector Rotationの詳細を見る</a>
      <p class="codex-evidence__meta">state / previous_state / as_of は既存Canonical値をそのまま表示しています。</p>
    </div>
  </section>

'''


def render_portfolio_impact(dataset: Mapping[str, Any]) -> str:
    projection = project_portfolio_impact(dataset)
    status, token, label = _status(projection.get("status"))
    impact_state = str(projection.get("impact_state") or "UNAVAILABLE").upper()
    positions = projection.get("positions") if isinstance(projection.get("positions"), list) else []
    as_of = projection.get("as_of") or "時点不明"
    reason = projection.get("impact_reason") or "影響判定に必要な情報を確認できません。"

    if impact_state == "UNAVAILABLE" or not positions:
        return f'''  <section class="home-os-section home-portfolio-impact" aria-labelledby="portfolio-impact-title">
    <p class="eyebrow">PORTFOLIO IMPACT</p>
    <h2 id="portfolio-impact-title">自分の保有銘柄にどう関係する？</h2>
    <div class="codex-alert" data-state="unavailable">
      <strong>自分への影響は判定できません / UNAVAILABLE</strong>
      <p>{_date_html(reason)}</p>
      <p>保有の取得元: {_e(label)} / {_e(status)} / 基準日: {_date_html(as_of)}</p>
    </div>
  </section>

'''

    cards: list[str] = []
    for row in positions:
        if not isinstance(row, Mapping):
            continue
        name = row.get("name") or row.get("security_name") or row.get("security_code") or "名称不明"
        security_code = row.get("security_code")
        code_html = f'<span class="home-portfolio-position__code">{_e(security_code)}</span>' if security_code else ""
        details: list[str] = []
        if row.get("quantity") is not None:
            details.append(f"数量: {_e(row.get('quantity'))}")
        if row.get("details"):
            details.append(_e(row.get("details")))
        detail_html = " / ".join(details) if details else "確認済みの保有に記録された銘柄"
        cards.append(
            '<article class="home-portfolio-position" role="listitem">'
            f'{code_html}<h3>{_e(name)}</h3>'
            f'<p>{detail_html}</p>'
            '<p class="home-portfolio-position__impact">影響判定: 未接続 / UNKNOWN</p>'
            '</article>'
        )

    grid = "\n".join(cards)
    alert_token = "stale" if status == "STALE" else ("challenging" if status == "PARTIAL" else "unknown")
    freshness_note = (
        "保有情報が古いため、銘柄評価ではなく鮮度問題として扱います。"
        if status == "STALE"
        else ""
    )
    return f'''  <section class="home-os-section home-portfolio-impact" aria-labelledby="portfolio-impact-title">
    <p class="eyebrow">PORTFOLIO IMPACT</p>
    <h2 id="portfolio-impact-title">自分の保有銘柄にどう関係する？</h2>
    <div class="codex-alert" data-state="{alert_token}">
      <strong>自分への影響: 未判定 / {impact_state}</strong>
      <p>{_date_html(reason)}</p>
      <p>{_e(freshness_note)}保有の基準日: {_date_html(as_of)}</p>
    </div>
    <div class="home-portfolio-grid" role="list" aria-label="保有銘柄の一覧">
{grid}
    </div>
    <div class="codex-evidence home-portfolio-evidence">
      <a href="{{{{ '{PORTFOLIO_PREFLIGHT_ROUTE}' | relative_url }}}}">売買前のポートフォリオ確認を開く</a>
      <p class="codex-evidence__meta">ホームは保有情報を表示するだけで、独自の影響スコア・売買の判断・個別銘柄への導線は作りません。</p>
    </div>
  </section>

'''


def render_status_section(
    dataset: Mapping[str, Any] | None,
    *,
    expected_as_of: date | None = None,
    coverage_by_source: Mapping[str, Any] | None = None,
    today: date | None = None,
) -> str:
    if not isinstance(dataset, Mapping):
        return f'''{STATUS_SECTION_START}
    <p class="eyebrow">STATUS</p>
    <h2 id="status-title">重要な変化・状態</h2>
    <div class="codex-alert" data-state="unavailable">
      <strong>Morning Datasetを取得できません</strong>
      <p>取得不能を「問題なし」「最新」とは扱いません。Morning Dataset生成後に再確認してください。</p>
    </div>
{render_freshness(None)}
  </section>

  <section class="home-os-section home-heatmap" aria-labelledby="heatmap-title">
    <p class="eyebrow">MARKET HEATMAP</p>
    <h2 id="heatmap-title">市場・テーマの動き</h2>
    <div class="codex-alert" data-state="unavailable">
      <strong>HeatMapを表示できません</strong>
      <p>Canonical sourceを取得できないため、状態を推測表示しません。</p>
    </div>
  </section>

  <section class="home-os-section home-portfolio-impact" aria-labelledby="portfolio-impact-title">
    <p class="eyebrow">PORTFOLIO IMPACT</p>
    <h2 id="portfolio-impact-title">自分の保有銘柄にどう関係する？</h2>
    <div class="codex-alert" data-state="unavailable">
      <strong>自分への影響は判定できません / UNAVAILABLE</strong>
      <p>Morning Datasetを取得できないため、保有情報を推測表示しません。</p>
    </div>
  </section>

'''

    if expected_as_of is None:
        today = today or jst_today()
        expected = _business_day_on_or_before(today)
    else:
        expected = expected_as_of
    freshness = morning_freshness(dataset.get("as_of"), expected_as_of=expected, today=today)
    quality = dataset.get("data_quality") if isinstance(dataset.get("data_quality"), Mapping) else {}
    quality_status, quality_token, quality_label = _status(quality.get("status"))
    market = _source_status(dataset, "market")
    sector = _source_status(dataset, "sector_rotation")
    sector_payload = dataset.get("sector_rotation") if isinstance(dataset.get("sector_rotation"), Mapping) else {}
    sector_status = str(sector.get("status") or "MISSING").upper()
    sector_usable = (
        freshness == "CURRENT"
        and sector_status in {"OK", "PARTIAL"}
        and isinstance(sector_payload.get("sectors"), list)
        and bool(sector_payload["sectors"])
        and _sector_dates_match(sector, sector_payload, dataset_as_of=dataset.get("as_of"))
    )
    sectors = (
        sector_payload.get("sectors")
        if sector_usable and isinstance(sector_payload.get("sectors"), list)
        else []
    )
    warming = sum(1 for row in sectors if isinstance(row, Mapping) and row.get("state") == "WARMING")
    inflow = sum(1 for row in sectors if isinstance(row, Mapping) and row.get("state") == "INFLOW")
    if sector_usable:
        sector_detail = (
            f"確定済みのセクター状態のうち WARMING {warming}件 / INFLOW {inflow}件。ホームでは順位や推奨を出しません。"
        )
    elif freshness != "CURRENT":
        sector_detail = (
            "朝のデータが今日の分としてまだ作られていないか日付が正しくないため、"
            "前のセクター状態の件数を今日の値として数えません。"
        )
    elif (
        sector_status in {"OK", "PARTIAL"}
        and bool(sector_payload.get("sectors"))
        and not _sector_dates_match(sector, sector_payload, dataset_as_of=dataset.get("as_of"))
    ):
        sector_detail = (
            "情報源の状態の日付とセクターのデータの日付が一致しないか無効、または朝のデータの前営業日の確定値ではないため、"
            "状態の件数を数えません。ホームでは順位や推奨を出しません。"
        )
    elif sector_status in {"OK", "PARTIAL"}:
        sector_detail = (
            "情報源の状態は OK / PARTIAL ですが、公開データのセクターの中身が欠けているか空のため、"
            "状態の件数を数えません。ホームでは順位や推奨を出しません。"
        )
    else:
        sector_detail = (
            "情報源が STALE / MISSING / UNKNOWN のため、状態の件数を数えません。"
            "ホームでは順位や推奨を出しません。"
        )
    warnings = [str(item) for item in (dataset.get("warnings") or []) if item]
    warning_html = (
        '<div class="codex-alert" data-state="challenging"><strong>既存Dataset warning</strong><ul>'
        + ''.join(f'<li>{_date_html(item)}</li>' for item in warnings[:5])
        + '</ul></div>'
        if warnings else
        '<div class="codex-alert" data-state="normal"><strong>Morning Datasetに明示warningはありません</strong><p>これはBUY/SELL判断ではありません。</p></div>'
    )

    # A source's upstream OK does not make the Home projection CURRENT when
    # its report date, confirmed cutoff or payload fails validation.
    sector_card = dict(sector)
    if sector_status in {"OK", "PARTIAL"} and not sector_usable:
        sector_card["status"] = "STALE" if freshness == "NOT_GENERATED_TODAY" else "PARTIAL"
        sector_card["reason"] = "ホームに出す確定日とデータの中身の検証が済んでいないため、前営業日の確定値として表示できません。"
    cards = "\n".join([
        _status_card("市場データ", market, "朝のデータのうち、市場の情報源の状態を表示します。"),
        _status_card("Sector Rotation", sector_card, sector_detail),
    ])
    if freshness == "NOT_GENERATED_TODAY":
        dataset_alert = f'''<div class="codex-alert" data-state="stale">
      <strong>今日のMorning Datasetはまだ生成されていません / NOT_GENERATED_TODAY</strong>
      <p>表示中: {_date_html(dataset.get('as_of') or '時点不明')} / 期待営業日: {_date_html(expected.isoformat())}</p>
      <p>情報源の一部不足（PARTIAL）とは別で、今日の朝のデータがまだ作られていない状態です。</p>
    </div>'''
    elif freshness == "DATASET_DATE_INVALID":
        dataset_alert = f'''<div class="codex-alert" data-state="unavailable">
      <strong>Morning Datasetの日付を検証できません / DATASET_DATE_INVALID</strong>
      <p>表示値: {_date_html(dataset.get('as_of') or '時点不明')} / 期待営業日: {_date_html(expected.isoformat())}</p>
    </div>'''
    else:
        dataset_alert = f'''<div class="codex-alert" data-state="{quality_token}">
      <strong>Morning Dataset: {_e(quality_label)} / {_e(quality_status)}</strong>
      <p>データの時点: {_date_html(dataset.get('as_of') or '時点不明')} / そろった情報源: {_e(quality.get('completeness_label') or '不明')}</p>{_holiday_note_html(dataset.get('as_of'), expected_as_of=expected, today=today)}
    </div>'''

    return f'''{STATUS_SECTION_START}
    <p class="eyebrow">STATUS</p>
    <h2 id="status-title">重要な変化・状態</h2>
    {dataset_alert}
{render_freshness(dataset, coverage_by_source=coverage_by_source)}
    <div class="codex-summary-grid home-primary-grid">
{cards}
    </div>
{warning_html}
  </section>

{render_sector_heatmap(dataset, dataset_freshness=freshness)}{render_portfolio_impact(dataset)}'''


def load_dataset(path: Path = MORNING_DATASET) -> Mapping[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, Mapping):
        return None
    # Home consumes the same published read model as Morning Diagnostics.
    # Do not independently collect or replace sector source metadata here.
    return payload


def enrich_text(
    text: str,
    dataset: Mapping[str, Any] | None,
    *,
    expected_as_of: date | None = None,
) -> str:
    start = text.find(STATUS_SECTION_START)
    end = text.find(STATUS_SECTION_END)
    if start < 0 or end < 0 or end <= start:
        raise ValueError("Home status section boundary not found")
    # #1143 slice B1: the dataset carries #1066 coverage per source; pass it on
    # unchanged. An older dataset without it keeps showing "未確認".
    coverage = dataset.get("coverage_by_source") if isinstance(dataset, Mapping) else None
    return text[:start] + render_status_section(
        dataset,
        expected_as_of=expected_as_of,
        coverage_by_source=coverage if isinstance(coverage, Mapping) else None,
    ) + text[end:]


def enrich_home_from_morning(home_path: Path = SITE_HOME, dataset_path: Path = MORNING_DATASET) -> None:
    text = home_path.read_text(encoding="utf-8")
    home_path.write_text(enrich_text(text, load_dataset(dataset_path)), encoding="utf-8")


if __name__ == "__main__":
    enrich_home_from_morning()
