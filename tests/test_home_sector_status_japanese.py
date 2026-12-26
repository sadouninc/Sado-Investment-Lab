"""#1782: ホーム「重要な変化・状態」節のセクターのカードと鮮度の補足の説明文が日本語になっていること。

分岐の条件・件数・状態値（WARMING / INFLOW / OK / PARTIAL / STALE / MISSING / UNKNOWN）は変えない。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import importlib.util
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / ".github" / "pages" / "enrich_home_today.py"
spec = importlib.util.spec_from_file_location("enrich_home_today_1782", MODULE_PATH)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

CURRENT = date(2026, 8, 11)
NEXT_DAY = date(2026, 8, 12)

OLD_FRAGMENTS = (
    "Canonical snapshot",
    "順位や推奨はHomeで生成しません",
    "Morning Dataset全体が当日未生成",
    "過去のセクター状態件数",
    "source_status.as_of",
    "sector_rotation.as_of",
    "source状態はOK/PARTIAL",
    "公開JSONのSector Rotation payload",
    "sourceがSTALE/MISSING/UNKNOWN",
    "状態件数を集計しません",
    "Home表示の確定日",
    "payload検証が未成立",
    "各sourceの状態は上流の source_status",
    "Homeでは鮮度を判定しません",
)

NO_RANKING = "ホームでは順位や推奨を出しません。"
NOT_COUNTED = "状態の件数を数えません。"
USABLE = "確定済みのセクター状態のうち WARMING 1件 / INFLOW 1件。" + NO_RANKING
NOT_GENERATED = (
    "朝のデータが今日の分としてまだ作られていないか日付が正しくないため、"
    "前のセクター状態の件数を今日の値として数えません。"
)
DATE_MISMATCH = (
    "情報源の状態の日付とセクターのデータの日付が一致しないか無効、"
    "または朝のデータの前営業日の確定値ではないため、" + NOT_COUNTED + NO_RANKING
)
EMPTY_PAYLOAD = (
    "情報源の状態は OK / PARTIAL ですが、公開データのセクターの中身が欠けているか空のため、"
    + NOT_COUNTED + NO_RANKING
)
SOURCE_NOT_OK = "情報源が STALE / MISSING / UNKNOWN のため、" + NOT_COUNTED + NO_RANKING
CARD_REASON = "ホームに出す確定日とデータの中身の検証が済んでいないため、前営業日の確定値として表示できません。"
FRESHNESS_SECOND = "各情報源の状態は元のデータの値をそのまま表示し、ホームでは鮮度を判定しません。"
FRESHNESS_FIRST = "生成時刻と観測日は別の値です。基準日が一致していても、情報が新しいことの保証ではありません。"


def dataset() -> dict:
    return {
        "as_of": "2026-08-11",
        "data_quality": {"status": "PARTIAL", "completeness_label": "6 / 8"},
        "source_status": [
            {"name": "market", "status": "OK", "as_of": "2026-08-11"},
            {"name": "sector_rotation", "status": "OK", "as_of": "2026-08-10"},
        ],
        "sector_rotation": {
            "as_of": "2026-08-10",
            "taxonomy": "TOPIX-17",
            "sectors": [
                {"id": "sector:a", "name": "電機・精密", "previous_state": "COLD", "state": "WARMING", "flow_score": 55.0},
                {"id": "sector:b", "name": "機械", "previous_state": "WARMING", "state": "INFLOW", "flow_score": 61.0},
                {"id": "sector:c", "name": "銀行", "previous_state": "HOT", "state": "HOT", "flow_score": 72.0},
            ],
        },
        "warnings": [],
    }


def _no_old_text(rendered: str) -> None:
    for fragment in OLD_FRAGMENTS:
        assert fragment not in rendered, fragment


def _render(payload: dict, expected: date = CURRENT) -> str:
    before = deepcopy(payload)
    rendered = module.render_status_section(payload, expected_as_of=expected)
    assert payload == before
    return rendered


def test_usable_sector_counts_are_japanese_and_counts_unchanged():
    rendered = _render(dataset())
    assert USABLE in rendered
    assert "WARMING 1件 / INFLOW 1件" in rendered
    assert CARD_REASON not in rendered
    _no_old_text(rendered)


def test_not_generated_today_detail_and_card_reason_are_japanese():
    rendered = _render(dataset(), NEXT_DAY)
    assert NOT_GENERATED in rendered
    assert CARD_REASON in rendered
    assert "WARMING 1件" not in rendered
    assert "INFLOW 1件" not in rendered
    _no_old_text(rendered)


def test_invalid_dataset_date_uses_not_generated_detail():
    payload = dataset()
    payload["as_of"] = "invalid-date"
    rendered = _render(payload)
    assert NOT_GENERATED in rendered
    _no_old_text(rendered)


@pytest.mark.parametrize("status", ["OK", "PARTIAL"])
def test_date_mismatch_detail_and_card_reason_are_japanese(status):
    payload = dataset()
    payload["source_status"][1]["status"] = status
    payload["sector_rotation"]["as_of"] = "2026-08-07"
    rendered = _render(payload)
    assert DATE_MISMATCH in rendered
    assert CARD_REASON in rendered
    assert "WARMING 1件" not in rendered
    _no_old_text(rendered)


@pytest.mark.parametrize("mutate", ["missing", "empty"])
def test_empty_sector_payload_detail_and_card_reason_are_japanese(mutate):
    payload = dataset()
    if mutate == "missing":
        payload.pop("sector_rotation")
    else:
        payload["sector_rotation"]["sectors"] = []
    rendered = _render(payload)
    assert EMPTY_PAYLOAD in rendered
    assert CARD_REASON in rendered
    assert SOURCE_NOT_OK not in rendered
    _no_old_text(rendered)


@pytest.mark.parametrize("status", ["STALE", "MISSING", "UNKNOWN"])
def test_source_not_ok_detail_is_japanese_and_keeps_status_value(status):
    payload = dataset()
    payload["source_status"][1]["status"] = status
    rendered = _render(payload)
    assert SOURCE_NOT_OK in rendered
    assert CARD_REASON not in rendered
    assert "WARMING 1件" not in rendered
    _no_old_text(rendered)


def test_freshness_note_second_sentence_is_japanese_first_sentence_kept():
    assert module.FRESHNESS_NOTE == FRESHNESS_FIRST + FRESHNESS_SECOND
    rendered = module.render_freshness(dataset())
    assert FRESHNESS_FIRST in rendered
    assert FRESHNESS_SECOND in rendered
    _no_old_text(rendered)


def test_labels_outside_this_slice_are_unchanged():
    rendered = _render(dataset())
    assert "Sector Rotation" in rendered
    assert "Morning Dataset: " in rendered
    assert "Morning Datasetに明示warningはありません" in rendered
