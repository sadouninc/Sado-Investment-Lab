"""#1175 S1: 企業行動表（corporate actions）の schema・ローダー・検証。

担当: 🪐ソラ（SORA_SCHEDULED）
種別: Implementation（#1175 §3 C1 / Owner判断 comment 7308601157）

株式分割などの企業行動を根拠付きで記録し、保有ロット導出（S2）で使う
調整係数を決定的に計算する。約定記録そのものは書き換えない。

方針（fail-closed）:
- 不正な行（形式違反・必須欠落・比率0/負・日付不正・同一銘柄同日の重複や矛盾）は
  行単位で INVALID とし、理由を付けて返す。残りの有効行は使える。全体を例外で止めない。
- `adjustment_factor` は期間内の分割・併合を掛け合わせる。該当なしは NOT_REQUIRED、
  INVALID 行が絡む場合は UNKNOWN（係数は返さない）。BROKER_RECONCILED（推定）行を
  使った場合は ESTIMATED と明示し、一次資料（PRIMARY_SOURCE）だけなら ADJUSTED。
- 係数を持たない企業行動（DELISTING / CODE_CHANGE / MERGER）が期間内にある場合は、
  ロットの同一性が変わるため UNKNOWN とする（推測で調整しない）。
- JSON 出力は `allow_nan=False`。

期間の境界:
- SPLIT / REVERSE_SPLIT は `ex_rights_date`（権利落ち日）が必須で、基準日は権利落ち日
  （#1175 S1-fix、❤️レイ P2-1）。欠落行は INVALID とし、効力発生日以前に取得したロットの
  期間は UNKNOWN（推測の窓は持たない）。
- 係数を持たない企業行動の基準日は `ex_rights_date` があればそれ、なければ `effective_date`。
- `from_date < 基準日 <= to_date` の行を適用する。`from_date` はロットの取得日（約定日）、
  `to_date` は数量を評価したい日。権利落ち日以降の買付は分割の対象外。

本 module は情報提供のみで、売買判断を出さない。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterator, Mapping

SCHEMA_VERSION = 1
DEFAULT_PATH = Path("data/reference/corporate-actions.json")

ACTION_SPLIT = "SPLIT"
ACTION_REVERSE_SPLIT = "REVERSE_SPLIT"
ACTION_DELISTING = "DELISTING"
ACTION_CODE_CHANGE = "CODE_CHANGE"
ACTION_MERGER = "MERGER"
ACTION_TYPES = frozenset(
    {ACTION_SPLIT, ACTION_REVERSE_SPLIT, ACTION_DELISTING, ACTION_CODE_CHANGE, ACTION_MERGER}
)
RATIO_ACTION_TYPES = frozenset({ACTION_SPLIT, ACTION_REVERSE_SPLIT})

EVIDENCE_PRIMARY = "PRIMARY_SOURCE"
EVIDENCE_BROKER_RECONCILED = "BROKER_RECONCILED"
EVIDENCE_TYPES = frozenset({EVIDENCE_PRIMARY, EVIDENCE_BROKER_RECONCILED})

STATUS_NOT_REQUIRED = "NOT_REQUIRED"
STATUS_ADJUSTED = "ADJUSTED"
STATUS_ESTIMATED = "ESTIMATED"
STATUS_UNKNOWN = "UNKNOWN"

REQUIRED_FIELDS = (
    "security_code",
    "action_type",
    "effective_date",
    "evidence_type",
    "evidence_checked_at",
    "recorded_by",
)
OPTIONAL_FIELDS = ("ex_rights_date", "ratio_from", "ratio_to", "evidence_url", "reviewed_by")
ALLOWED_FIELDS = frozenset(REQUIRED_FIELDS + OPTIONAL_FIELDS)

# 先頭が数字の4文字（6622 / 278A）。小文字・空白・英字始まり（ABCD）は受け付けない。
_CODE_RE = re.compile(r"^[0-9][0-9A-Z]{3}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2}))?$"
)
_URL_RE = re.compile(r"^https?://[^\s]+$")


@dataclass(frozen=True)
class CorporateAction:
    row_index: int
    security_code: str
    action_type: str
    effective_date: date
    ex_rights_date: date | None
    ratio_from: int | None
    ratio_to: int | None
    evidence_type: str
    evidence_url: str | None
    evidence_checked_at: str
    recorded_by: str
    reviewed_by: str | None

    @property
    def boundary_date(self) -> date:
        return self.ex_rights_date or self.effective_date

    @property
    def factor(self) -> Fraction | None:
        if self.action_type in RATIO_ACTION_TYPES and self.ratio_from and self.ratio_to:
            return Fraction(self.ratio_to, self.ratio_from)
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "row_index": self.row_index,
            "security_code": self.security_code,
            "action_type": self.action_type,
            "effective_date": self.effective_date.isoformat(),
            "ex_rights_date": self.ex_rights_date.isoformat() if self.ex_rights_date else None,
            "ratio_from": self.ratio_from,
            "ratio_to": self.ratio_to,
            "evidence_type": self.evidence_type,
            "evidence_url": self.evidence_url,
            "evidence_checked_at": self.evidence_checked_at,
            "recorded_by": self.recorded_by,
            "reviewed_by": self.reviewed_by,
        }


@dataclass(frozen=True)
class InvalidRow:
    row_index: int
    reasons: tuple[str, ...]
    # 読み取れた範囲の識別情報。UNKNOWN 判定の対象範囲を決めるのに使う。
    security_code: str | None = None
    boundary_date: date | None = None
    boundary_unknown: bool = True
    # 権利落ち日が欠落した分割・併合行: 真の基準日は不明だが効力発生日以前にある。
    boundary_latest: date | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "row_index": self.row_index,
            "reasons": list(self.reasons),
            "security_code": self.security_code,
            "boundary_date": self.boundary_date.isoformat() if self.boundary_date else None,
            "boundary_latest": self.boundary_latest.isoformat() if self.boundary_latest else None,
        }


@dataclass(frozen=True)
class AdjustmentResult:
    factor: Fraction | None
    status: str
    applied_rows: tuple[int, ...] = ()
    reasons: tuple[str, ...] = ()

    def __iter__(self) -> Iterator[Any]:
        # `factor, status = adjustment_factor(...)` で受け取れるようにする。
        yield self.factor
        yield self.status

    def to_dict(self) -> dict[str, Any]:
        return {
            "factor": None if self.factor is None else _fraction_str(self.factor),
            "status": self.status,
            "applied_rows": list(self.applied_rows),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class CorporateActionTable:
    actions: tuple[CorporateAction, ...] = ()
    invalid: tuple[InvalidRow, ...] = ()
    document_errors: tuple[str, ...] = field(default_factory=tuple)

    @property
    def usable(self) -> bool:
        return not self.document_errors

    def adjustment_factor(self, security_code: str, from_date: date, to_date: date) -> AdjustmentResult:
        return adjustment_factor(self, security_code, from_date, to_date)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "document_errors": list(self.document_errors),
            "actions": [a.to_dict() for a in self.actions],
            "invalid": [r.to_dict() for r in self.invalid],
        }


def _fraction_str(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else f"{value.numerator}/{value.denominator}"


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _valid_datetime_text(value: Any) -> bool:
    if not isinstance(value, str) or not _DATETIME_RE.match(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _positive_int(value: Any) -> bool:
    # bool は int のサブクラスなので明示的に除外する。float（5.0 や NaN）も受け付けない。
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _non_empty_text(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _validate_row(index: int, row: Any) -> CorporateAction | InvalidRow:
    if not isinstance(row, Mapping):
        return InvalidRow(index, ("row_not_object",))

    reasons: list[str] = []
    unknown = sorted(str(k) for k in row.keys() if k not in ALLOWED_FIELDS)
    if unknown:
        reasons.append("unknown_fields:" + ",".join(unknown))
    for name in REQUIRED_FIELDS:
        if row.get(name) is None:
            reasons.append(f"missing:{name}")

    code = row.get("security_code")
    code_ok = isinstance(code, str) and bool(_CODE_RE.match(code))
    if code is not None and not code_ok:
        reasons.append("invalid:security_code")

    action_type = row.get("action_type")
    if action_type is not None and action_type not in ACTION_TYPES:
        reasons.append("invalid:action_type")

    effective = _parse_date(row.get("effective_date"))
    if row.get("effective_date") is not None and effective is None:
        reasons.append("invalid:effective_date")

    ex_rights_raw = row.get("ex_rights_date")
    ex_rights = _parse_date(ex_rights_raw)
    if ex_rights_raw is not None and ex_rights is None:
        reasons.append("invalid:ex_rights_date")
    if effective and ex_rights and ex_rights > effective:
        reasons.append("invalid:ex_rights_date_after_effective_date")

    ratio_from = row.get("ratio_from")
    ratio_to = row.get("ratio_to")
    if action_type in RATIO_ACTION_TYPES and ex_rights_raw is None:
        # 権利落ち日以降の買付は分割の対象外。効力発生日で代用すると過大な数量になるため必須。
        reasons.append("missing:ex_rights_date")
    if action_type in RATIO_ACTION_TYPES:
        for name, value in (("ratio_from", ratio_from), ("ratio_to", ratio_to)):
            if value is None:
                reasons.append(f"missing:{name}")
            elif not _positive_int(value):
                reasons.append(f"invalid:{name}")
        if _positive_int(ratio_from) and _positive_int(ratio_to):
            if action_type == ACTION_SPLIT and ratio_to <= ratio_from:
                reasons.append("invalid:split_ratio_not_increasing")
            if action_type == ACTION_REVERSE_SPLIT and ratio_to >= ratio_from:
                reasons.append("invalid:reverse_split_ratio_not_decreasing")
    elif action_type in ACTION_TYPES and (ratio_from is not None or ratio_to is not None):
        # 係数を持たない企業行動に比率を書くと意味が曖昧になるため拒否する。
        reasons.append("invalid:ratio_not_applicable")

    evidence_type = row.get("evidence_type")
    if evidence_type is not None and evidence_type not in EVIDENCE_TYPES:
        reasons.append("invalid:evidence_type")
    evidence_url = row.get("evidence_url")
    if evidence_url is not None and not (isinstance(evidence_url, str) and _URL_RE.match(evidence_url)):
        reasons.append("invalid:evidence_url")
    if evidence_type == EVIDENCE_PRIMARY and evidence_url is None:
        reasons.append("missing:evidence_url")

    checked_at = row.get("evidence_checked_at")
    if checked_at is not None and not _valid_datetime_text(checked_at):
        reasons.append("invalid:evidence_checked_at")

    recorded_by = row.get("recorded_by")
    if recorded_by is not None and not _non_empty_text(recorded_by):
        reasons.append("invalid:recorded_by")
    reviewed_by = row.get("reviewed_by")
    if reviewed_by is not None and not _non_empty_text(reviewed_by):
        reasons.append("invalid:reviewed_by")

    if reasons:
        boundary = ex_rights or effective
        boundary_latest = None
        if action_type in RATIO_ACTION_TYPES and ex_rights_raw is None and effective is not None:
            # 基準日は効力発生日以前のどこか（下限不明）。
            boundary, boundary_latest = None, effective
        # 基準日が確定できないときは、その銘柄の全期間に絡むものとして扱う。
        boundary_unknown = boundary_latest is None and (
            boundary is None
            or (ex_rights_raw is not None and ex_rights is None)
            or bool(effective and ex_rights and ex_rights > effective)
        )
        return InvalidRow(
            index,
            tuple(reasons),
            security_code=code if code_ok else None,
            boundary_date=boundary,
            boundary_unknown=boundary_unknown,
            boundary_latest=boundary_latest,
        )

    return CorporateAction(
        row_index=index,
        security_code=code,
        action_type=action_type,
        effective_date=effective,
        ex_rights_date=ex_rights,
        ratio_from=ratio_from if action_type in RATIO_ACTION_TYPES else None,
        ratio_to=ratio_to if action_type in RATIO_ACTION_TYPES else None,
        evidence_type=evidence_type,
        evidence_url=evidence_url,
        evidence_checked_at=checked_at,
        recorded_by=recorded_by,
        reviewed_by=reviewed_by,
    )


def _same_content(a: CorporateAction, b: CorporateAction) -> bool:
    return (a.action_type, a.ratio_from, a.ratio_to, a.ex_rights_date, a.effective_date) == (
        b.action_type,
        b.ratio_from,
        b.ratio_to,
        b.ex_rights_date,
        b.effective_date,
    )


def load_corporate_actions(document: Any) -> CorporateActionTable:
    """Validate a parsed JSON document. Never raises for bad content."""
    if not isinstance(document, Mapping):
        return CorporateActionTable(document_errors=("document_not_object",))
    errors: list[str] = []
    version = document.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        errors.append("unsupported_schema_version")
    rows = document.get("actions")
    if not isinstance(rows, list):
        errors.append("actions_not_list")
    if errors:
        return CorporateActionTable(document_errors=tuple(errors))

    parsed = [_validate_row(i, row) for i, row in enumerate(rows)]
    valid = [p for p in parsed if isinstance(p, CorporateAction)]
    invalid = [p for p in parsed if isinstance(p, InvalidRow)]

    # 同一銘柄で効力発生日または基準日（権利落ち日）が同じ行が複数あれば、
    # どれが正しいか決められないため全て INVALID（effective_date だけ違う二重入力も拾う）。
    groups: dict[tuple[str, str, date], list[CorporateAction]] = {}
    for action in valid:
        groups.setdefault((action.security_code, "effective", action.effective_date), []).append(action)
        # 全行に基準日キーを付ける（ex_rights == effective の行と ex_rights だけ同じ行の二重入力も拾う）。
        groups.setdefault((action.security_code, "boundary", action.boundary_date), []).append(action)
    row_reasons: dict[int, list[str]] = {}
    by_index = {a.row_index: a for a in valid}
    for (_, key_kind, _), members in groups.items():
        if len(members) < 2:
            continue
        identical = all(_same_content(members[0], m) for m in members[1:])
        reason = ("duplicate" if identical else "conflict") + f":same_code_same_{key_kind}_date"
        for m in members:
            reasons_for = row_reasons.setdefault(m.row_index, [])
            if reason not in reasons_for:
                reasons_for.append(reason)
    demoted = set(row_reasons)
    for index, reasons_for in row_reasons.items():
        m = by_index[index]
        invalid.append(
            InvalidRow(
                index,
                tuple(reasons_for),
                security_code=m.security_code,
                boundary_date=m.boundary_date,
                boundary_unknown=False,
            )
        )
    valid = [a for a in valid if a.row_index not in demoted]
    invalid.sort(key=lambda r: r.row_index)
    return CorporateActionTable(actions=tuple(valid), invalid=tuple(invalid))


def load_corporate_actions_file(path: str | Path = DEFAULT_PATH) -> CorporateActionTable:
    """Read and validate the JSON file. Unreadable/invalid JSON becomes a document error."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return CorporateActionTable(document_errors=("file_unreadable",))

    def _reject_constant(token: str) -> Any:
        raise ValueError(f"non-finite constant {token}")

    try:
        document = json.loads(text, parse_constant=_reject_constant)
    except ValueError:
        return CorporateActionTable(document_errors=("invalid_json",))
    return load_corporate_actions(document)


def _in_window(boundary: date | None, from_date: date, to_date: date) -> bool:
    return boundary is not None and from_date < boundary <= to_date


def _invalid_row_affects(row: InvalidRow, from_date: date, to_date: date) -> bool:
    if row.boundary_unknown:
        return True
    if row.boundary_latest is not None:
        # 真の基準日 b は b <= boundary_latest（下限不明）。(from, to] に入りうるのは
        # from < boundary_latest かつ期間が空でないとき。
        return from_date < row.boundary_latest and from_date < to_date
    return _in_window(row.boundary_date, from_date, to_date)


def _plain_date(value: Any) -> bool:
    return isinstance(value, date) and not isinstance(value, datetime)


def adjustment_factor(
    table: CorporateActionTable, security_code: str, from_date: date, to_date: date
) -> AdjustmentResult:
    """Multiply split/reverse-split ratios with boundary in (from_date, to_date]."""
    if not table.usable:
        return AdjustmentResult(None, STATUS_UNKNOWN, reasons=("table_unusable",))
    if not _plain_date(from_date) or not _plain_date(to_date) or from_date > to_date:
        return AdjustmentResult(None, STATUS_UNKNOWN, reasons=("invalid_period",))

    reasons: list[str] = []
    for row in table.invalid:
        if row.security_code is None:
            # どの銘柄の行か読めない不正行は、全銘柄に絡みうる。
            reasons.append(f"invalid_row_unknown_code:{row.row_index}")
        elif row.security_code == security_code and _invalid_row_affects(row, from_date, to_date):
            reasons.append(f"invalid_row:{row.row_index}")

    factor = Fraction(1)
    applied: list[int] = []
    estimated = False
    for action in sorted(table.actions, key=lambda a: (a.boundary_date, a.row_index)):
        if action.security_code != security_code:
            continue
        if not _in_window(action.boundary_date, from_date, to_date):
            continue
        ratio = action.factor
        if ratio is None:
            reasons.append(f"non_ratio_action:{action.action_type}:{action.row_index}")
            continue
        factor *= ratio
        applied.append(action.row_index)
        if action.evidence_type == EVIDENCE_BROKER_RECONCILED:
            estimated = True

    if reasons:
        return AdjustmentResult(None, STATUS_UNKNOWN, tuple(applied), tuple(reasons))
    if not applied:
        return AdjustmentResult(Fraction(1), STATUS_NOT_REQUIRED)
    status = STATUS_ESTIMATED if estimated else STATUS_ADJUSTED
    return AdjustmentResult(factor, status, tuple(applied))


def adjust_quantity(quantity: int | Fraction | str, factor: Fraction) -> Fraction:
    """分割調整後の数量（1:5 なら ×5）。端数の扱いは呼び出し側が決める。float は受け付けない。"""
    if isinstance(quantity, float):
        raise TypeError("quantity must be int, Fraction or decimal string")
    return Fraction(quantity) * factor


def adjust_unit_cost(unit_cost: int | Fraction | str, factor: Fraction) -> Fraction:
    """分割調整後の単価（1:5 なら ÷5）。float は誤差を避けるため受け付けない。"""
    if isinstance(unit_cost, float):
        raise TypeError("unit_cost must be int, Fraction or decimal string")
    if factor == 0:
        raise ValueError("factor must be non-zero")
    return Fraction(unit_cost) / factor


def dumps(payload: Any) -> str:
    """JSON 出力（NaN/Infinity を拒否）。"""
    if hasattr(payload, "to_dict"):
        payload = payload.to_dict()
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=True)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Validate the corporate actions table (#1175 S1).")
    parser.add_argument("path", nargs="?", default=str(DEFAULT_PATH))
    args = parser.parse_args(argv)
    table = load_corporate_actions_file(args.path)
    print(dumps(table))
    return 0 if table.usable and not table.invalid else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
