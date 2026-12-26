"""#1780: ホーム「重要な変化・状態」節の説明文が日本語で読めることを確かめる。

対象は3つの文（データの時点・そろった情報源の行、当日未生成の説明、
市場データのカードの説明）。通常と NOT_GENERATED_TODAY の2状態で、
旧い英語混じりの文が残らず新しい文があり、日付と件数の値が変わらないことを見る。
状態値（英大文字）・eyebrow・「Morning Dataset」の呼び名は本 slice では変えない。
"""

from __future__ import annotations

from datetime import date
import html
import importlib.util
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / ".github" / "pages"

OLD_TEXTS = (
    "Dataset as of:",
    "completeness:",
    "source completenessのPARTIALとは別の、当日pipeline未生成状態です。",
    "Morning Datasetの既存market source状態を表示します。",
)
MARKET_CARD_TEXT = "朝のデータのうち、市場の情報源の状態を表示します。"
NOT_GENERATED_TEXT = "情報源の一部不足（PARTIAL）とは別で、今日の朝のデータがまだ作られていない状態です。"
DATE_UNIT = '<span style="white-space:nowrap;">'


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, PAGES / filename)
    assert spec and spec.loader
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = loaded
    spec.loader.exec_module(loaded)
    return loaded


today = _load("enrich_home_today_1780", "enrich_home_today.py")


def _dataset() -> dict:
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
                {"id": "sector:a", "name": "電機・精密", "previous_state": "COLD", "state": "WARMING"},
            ],
        },
    }


def _visible(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def _assert_no_old_text(rendered: str) -> None:
    visible = _visible(rendered)
    for old in OLD_TEXTS:
        assert old not in visible, old
        assert old not in rendered, old


def test_current_dataset_line_and_market_card_are_japanese():
    rendered = today.render_status_section(_dataset(), expected_as_of=date(2026, 8, 11))
    _assert_no_old_text(rendered)
    visible = _visible(rendered)
    # 日付と件数の値・順はそのまま、ラベルだけが日本語になる。
    assert "データの時点: 2026-08-11 / そろった情報源: 6 / 8" in visible
    assert f"データの時点: {DATE_UNIT}2026-08-11</span> / そろった情報源: 6 / 8" in rendered
    assert MARKET_CARD_TEXT in visible
    # 見出しの呼び名・状態値・eyebrow は変えない。
    assert "Morning Dataset: 一部情報不足 / PARTIAL" in visible
    assert '<p class="eyebrow">STATUS</p>' in rendered
    assert "Sector Rotation" in visible


def test_not_generated_today_explanation_is_japanese():
    rendered = today.render_status_section(_dataset(), expected_as_of=date(2026, 8, 12))
    _assert_no_old_text(rendered)
    visible = _visible(rendered)
    assert "NOT_GENERATED_TODAY" in visible
    assert "今日のMorning Datasetはまだ生成されていません / NOT_GENERATED_TODAY" in visible
    assert NOT_GENERATED_TEXT in visible
    # 表示中の日付と期待営業日の値は変わらない。
    assert f"表示中: {DATE_UNIT}2026-08-11</span> / 期待営業日: {DATE_UNIT}2026-08-12</span>" in rendered
    assert MARKET_CARD_TEXT in visible
