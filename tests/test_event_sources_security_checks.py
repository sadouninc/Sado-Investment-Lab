"""#2001 (#1195 D7): supplier-side contract test for ``security_checks`` in data/events/sources.

担当: 🪐ソラ（SORA_SCHEDULED）

The index (``scripts/risk_check/build_security_risk_index.py``) silently drops a
``security_checks`` row that does not match its rules and only counts it as
``security_checks_invalid``. This test makes the same rows fail the supplier's PR
instead: in earnings.json / economic.json / policy.json, an optional top-level
``security_checks`` must be a list whose every row is valid for the index, judged
as of today in JST. A file without the key is not checked. Nothing is fetched here.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

# Reuse the index's private judge so the rule is written only once (#2001).
from scripts.risk_check.build_security_risk_index import _security_check

SOURCES = Path(__file__).resolve().parents[1] / "data" / "events" / "sources"
FILES = ("earnings.json", "economic.json", "policy.json")
JST = timezone(timedelta(hours=9))


def _today_jst() -> date:
    return datetime.now(JST).date()


def security_check_errors(path: Path, as_of: date) -> list[str]:
    """Return one message per problem (file name, row number, code); [] if fine."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        # A broken file must not pass as "no security_checks" (#2003).
        return [f"{path.name}: 最上位が dict ではない（{type(data).__name__}）"]
    if "security_checks" not in data:
        return []
    rows = data["security_checks"]
    if not isinstance(rows, list):
        return [f"{path.name}: security_checks がリストではない（{type(rows).__name__}）"]
    errors = []
    for number, raw in enumerate(rows):
        if _security_check(raw, as_of) is None:
            code = raw.get("code") if isinstance(raw, dict) else None
            errors.append(f"{path.name}: security_checks[{number}] が無効（code={code!r}）: {raw!r}")
    return errors


@pytest.mark.parametrize("name", FILES)
def test_real_source_security_checks_are_valid(name: str) -> None:
    path = SOURCES / name
    assert path.exists(), f"{name} が無い"
    errors = security_check_errors(path, _today_jst())
    assert not errors, "\n".join(errors)


AS_OF = date(2027, 1, 2)
VALID = {
    "code": "6622",
    "result": "DATE_POSTED",
    "checked_at": "2027-01-02T10:00:00+09:00",
    "source_url": "https://www.example.co.jp/ir/calendar.html",
}


def _row(**changes: Any) -> dict[str, Any]:
    row = dict(VALID)
    row.update(changes)
    return {k: v for k, v in row.items() if v is not None}


@pytest.mark.parametrize(
    "row",
    [
        _row(),
        _row(checked_at="2027-01-02T01:00:00Z"),
        _row(result="DATE_NOT_POSTED"),
        _row(result="UNREACHABLE"),
        _row(code="130A"),
        _row(note="IR カレンダーに次回の日付なし"),
        # End of the as_of day in JST is still allowed (#1969).
        _row(checked_at="2027-01-02T23:59:59+09:00"),
    ],
)
def test_judge_accepts_valid_rows(row: dict[str, Any]) -> None:
    assert _security_check(row, AS_OF) is not None


@pytest.mark.parametrize(
    "row",
    [
        _row(checked_at="2027-01-02T10:00:00"),  # no time zone
        _row(checked_at="2027-01-02"),  # date only
        _row(source_url="http://www.example.co.jp/ir/calendar.html"),
        _row(result="DATE_POSTD"),  # misspelt result
        _row(result="date_posted"),
        _row(code="662"),
        _row(code="66222"),
        _row(code=6622),
        _row(checked_at="2027-01-03T00:00:00+09:00"),  # after the as_of day in JST
        _row(checked_at="2027-01-02T15:00:00Z"),  # = 2027-01-03 00:00 JST
        _row(code=None),
        _row(source_url=None),
        _row(result=None),  # result missing (#2003)
        {**VALID, "checked_at": 1798851600},  # number, not a string (#2003)
        {**VALID, "checked_at": None},  # null, not a string (#2003)
        "6622",
    ],
)
def test_judge_rejects_invalid_rows(row: Any) -> None:
    assert _security_check(row, AS_OF) is None


def test_invalid_row_in_a_copy_fails_with_file_name_and_row_number(tmp_path: Path) -> None:
    data = {
        "source": "earnings",
        "events": [],
        "security_checks": [
            _row(),
            _row(code="7203", checked_at="2027-01-02T10:00:00"),
        ],
    }
    path = tmp_path / "earnings.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    errors = security_check_errors(path, AS_OF)
    assert len(errors) == 1
    assert errors[0].startswith("earnings.json: security_checks[1] が無効（code='7203'）")


def test_non_list_and_absent_key(tmp_path: Path) -> None:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"security_checks": {"code": "6622"}}), encoding="utf-8")
    assert security_check_errors(path, AS_OF) == ["policy.json: security_checks がリストではない（dict）"]
    path.write_text(json.dumps({"events": []}), encoding="utf-8")
    assert security_check_errors(path, AS_OF) == []


def test_null_security_checks_fails(tmp_path: Path) -> None:
    # #2005: the key is there but empty (null) -> not "no key", one error.
    path = tmp_path / "earnings.json"
    path.write_text(json.dumps({"security_checks": None}), encoding="utf-8")
    assert security_check_errors(path, AS_OF) == ["earnings.json: security_checks がリストではない（NoneType）"]


@pytest.mark.parametrize(
    ("content", "type_name"),
    [
        ([{"security_checks": []}], "list"),
        ("security_checks", "str"),
        # #2005: null and a number are the commonest other broken tops.
        (None, "NoneType"),
        (42, "int"),
    ],
)
def test_top_level_not_a_dict_fails(tmp_path: Path, content: Any, type_name: str) -> None:
    # #2003: a file whose top level is not an object used to pass as "no key".
    path = tmp_path / "economic.json"
    path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    assert security_check_errors(path, AS_OF) == [f"economic.json: 最上位が dict ではない（{type_name}）"]
