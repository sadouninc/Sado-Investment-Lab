from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping


USABLE_SOURCE_STATES = {"OK", "PARTIAL", "STALE"}

# #1775: ホームの保有カードの見出しの字幅をそろえるため、全角の英字・数字だけを半角にする。
# NFKC 全体は使わない（半角カナや記号まで変わり、意味が変わる恐れがあるため）。
_FULLWIDTH_ALNUM_TO_HALFWIDTH = {
    **{code: code - 0xFEE0 for code in range(0xFF10, 0xFF1A)},  # ０-９
    **{code: code - 0xFEE0 for code in range(0xFF21, 0xFF3B)},  # Ａ-Ｚ
    **{code: code - 0xFEE0 for code in range(0xFF41, 0xFF5B)},  # ａ-ｚ
}
_DISPLAY_NAME_FIELDS = ("name", "security_name")


def _halfwidth_alnum(value: Any) -> Any:
    """Return value with only full-width ASCII letters/digits made half-width.

    Non-string values are returned unchanged.
    """
    if not isinstance(value, str):
        return value
    return value.translate(_FULLWIDTH_ALNUM_TO_HALFWIDTH)


def _normalize_display_names(row: dict[str, Any]) -> dict[str, Any]:
    # Home 用の写しの中だけで行う。元データ・security_code・照合キーは変えない。
    for field in _DISPLAY_NAME_FIELDS:
        if field in row:
            row[field] = _halfwidth_alnum(row[field])
    return row


def _source_status(dataset: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    for row in dataset.get("source_status") or []:
        if isinstance(row, Mapping) and row.get("name") == name:
            return row
    return {
        "name": name,
        "status": "MISSING",
        "reason": "source status not available",
    }


def project_portfolio_impact(dataset: Mapping[str, Any]) -> dict[str, Any]:
    """Project canonical holdings for Home without inventing an impact judgement.

    Home is a read-only consumer. Until a canonical security-level signal/research
    join exists in Morning Dataset, the projection exposes holdings and freshness
    but keeps impact_state UNKNOWN instead of deriving recommendations from names,
    sectors, or market movement.
    """
    source = _source_status(dataset, "portfolio")
    status = str(source.get("status") or "MISSING").upper()
    portfolio = dataset.get("portfolio") if isinstance(dataset.get("portfolio"), Mapping) else {}
    raw_positions = portfolio.get("positions") if isinstance(portfolio.get("positions"), list) else []
    positions = [
        _normalize_display_names(deepcopy(dict(row)))
        for row in raw_positions
        if isinstance(row, Mapping)
    ]

    if status not in USABLE_SOURCE_STATES or not positions:
        return {
            "status": status if status else "MISSING",
            "as_of": source.get("as_of"),
            "source_reference": source.get("source_reference") or source.get("source"),
            "reason": source.get("reason") or "canonical portfolio holdings are unavailable",
            "positions": [],
            "impact_state": "UNAVAILABLE",
            "impact_reason": "保有銘柄を確認できないため、自分への影響を判定しません。",
        }

    return {
        "status": status,
        "as_of": source.get("as_of"),
        "source_reference": source.get("source_reference") or source.get("source"),
        "reason": source.get("reason"),
        "positions": positions,
        "impact_state": "UNKNOWN",
        "impact_reason": (
            "保有銘柄は確認できますが、"
            "銘柄ごとの市場・研究・シグナルとのひも付けはまだ接続していません。"
        ),
    }
