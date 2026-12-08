"""Target universe from the J-Quants listed-company master (#1319 M2).

担当: 🪐ソラ（SORA_SCHEDULED）

Every master row ends up either in ``members`` (target common stocks) or in
``excluded`` with exactly one reason, so counts always reconcile:
``universe_count == len(members) + sum(len(codes) for codes in excluded.values())``.

Field names and code values below are **assumptions** taken from the J-Quants V1/V2
documentation conventions and have not been checked against real responses (M1 2.1
[推測]). The output therefore carries ``field_mapping_status: UNCONFIRMED`` until a
private real-data run (after 👑Owner O-1 / O-4 / O-5) confirms them.
"""
from __future__ import annotations

from collections import Counter
import re
from typing import Any, Iterable, Mapping

SCHEMA = "full_market_universe_v1"
FIELD_MAPPING_STATUS = "UNCONFIRMED"

REASON_NOT_COMMON_STOCK = "NOT_COMMON_STOCK"
REASON_MALFORMED = "MALFORMED"

# Candidate keys per logical field (V2 short names first, then V1 long names).
FIELD_KEYS: dict[str, tuple[str, ...]] = {
    "code": ("Code",),
    "name": ("CoName", "CompanyName"),
    "market": ("Mkt", "MarketCode"),
    "sector33": ("S33", "Sector33Code"),
    "sector33_name": ("S33Nm", "Sector33CodeName"),
    "sector17": ("S17", "Sector17Code"),
}

# Market segment codes treated as target (プライム / スタンダード / グロース) [推測].
TARGET_MARKETS: dict[str, str] = {"0111": "PRIME", "0112": "STANDARD", "0113": "GROWTH"}
# Sector33 code used for ETF / REIT / fund-type listings ("その他") [推測].
NON_OPERATING_SECTOR33 = "9999"
# 5-character local code; a non-zero 5th character marks preferred / other share classes [推測].
_CODE_RE = re.compile(r"^[0-9A-Z]{4}[0-9]$")


def _field(row: Mapping[str, Any], name: str) -> str | None:
    for key in FIELD_KEYS[name]:
        value = row.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def classify_row(row: Any) -> tuple[dict[str, Any] | None, str | None, str | None, str | None]:
    """Return ``(member, code, reason, detail)``; exactly one of member / reason is set."""
    if not isinstance(row, Mapping):
        return None, None, REASON_MALFORMED, "row is not an object"
    code = _field(row, "code")
    if code is None or not _CODE_RE.fullmatch(code):
        return None, code, REASON_MALFORMED, "code missing or not a 5-character local code"
    market = _field(row, "market")
    sector33 = _field(row, "sector33")
    if market is None or sector33 is None:
        return None, code, REASON_MALFORMED, "market or sector33 missing"
    if market not in TARGET_MARKETS:
        return None, code, REASON_NOT_COMMON_STOCK, f"market {market} is not a target segment"
    if sector33 == NON_OPERATING_SECTOR33:
        return None, code, REASON_NOT_COMMON_STOCK, "sector33 9999 (ETF/REIT/fund type)"
    if not code.endswith("0"):
        return None, code, REASON_NOT_COMMON_STOCK, "non-zero 5th code character (share class)"
    member = {
        "code": code,
        "name": _field(row, "name"),
        "market": TARGET_MARKETS[market],
        "sector33": sector33,
        "sector33_name": _field(row, "sector33_name"),
        "sector17": _field(row, "sector17"),
    }
    return member, code, None, None


def build_universe(master_rows: Iterable[Any]) -> dict[str, Any]:
    """Split master rows into target members and per-reason exclusions.

    A code that appears more than once is excluded on every row (which row is right is
    unknown), each counted as ``MALFORMED``.
    """
    rows = list(master_rows)
    classified = [classify_row(row) for row in rows]
    seen = Counter(code for _, code, _, _ in classified if code is not None)
    members: dict[str, dict[str, Any]] = {}
    excluded: dict[str, list[str]] = {}
    details: list[dict[str, Any]] = []
    total = 0
    for index, (member, code, reason, detail) in enumerate(classified):
        total += 1
        if code is not None and seen[code] > 1:
            member, reason, detail = None, REASON_MALFORMED, "duplicate code in master"
        if member is not None:
            members[member["code"]] = member
            continue
        assert reason is not None
        label = code if code is not None else f"row#{index}"
        excluded.setdefault(reason, []).append(label)
        details.append({"code": label, "reason": reason, "detail": detail})
    return {
        "schema": SCHEMA,
        "field_mapping_status": FIELD_MAPPING_STATUS,
        "universe_count": total,
        "target_count": len(members),
        "members": [members[c] for c in sorted(members)],
        "excluded": {k: sorted(v) for k, v in sorted(excluded.items())},
        "excluded_details": sorted(details, key=lambda d: (d["reason"], d["code"])),
    }
