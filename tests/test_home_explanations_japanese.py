"""#1771: ホームの説明文とリンク文が日本語で読めることを確かめる。

対象は4か所（「市場・テーマの動き」のデータあり・取得不能時の説明文、
「では今日何を見る？」の説明文、保有の節の Portfolio Preflight へのリンク）。
描画結果に `score`・`ranking`・`BUY/SELL`・`Home` が残らないことを見る。
"""

from __future__ import annotations

import html
import importlib.util
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / ".github" / "pages"

FORBIDDEN = ("score", "ranking", "BUY/SELL", "Home")


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, PAGES / filename)
    assert spec and spec.loader
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = loaded
    spec.loader.exec_module(loaded)
    return loaded


today = _load("enrich_home_today_1771", "enrich_home_today.py")
focus = _load("enrich_home_focus_1771", "enrich_home_focus.py")


def _sector_dataset() -> dict:
    return {
        "as_of": "2026-08-11",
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


def _text(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def _lead_paragraph(rendered: str, heading_id: str) -> str:
    """見出しの直後にある最初の <p>（節の説明文）を返す。"""
    after = rendered[rendered.index(f'id="{heading_id}"'):]
    match = re.search(r"<p>(.*?)</p>", after, re.S)
    assert match, rendered
    return _text(match.group(1))


def _assert_japanese(text: str) -> None:
    for token in FORBIDDEN:
        assert token not in text, (token, text)


def test_heatmap_lead_with_data_is_japanese():
    rendered = today.render_sector_heatmap(_sector_dataset())
    assert "home-heatmap-cell" in rendered
    lead = _lead_paragraph(rendered, "heatmap-title")
    assert lead == (
        "TOPIX-17業種の資金の流れ（セクターローテーション）は、朝のデータの基準日の前の営業日に確定した値です。"
        "当日のリアルタイムではありません。ホームでは独自の点数・順位付けや売買の判断は出しません。"
    )
    _assert_japanese(lead)


def test_heatmap_lead_when_unavailable_is_japanese():
    payload = _sector_dataset()
    payload["sector_rotation"] = None
    payload["source_status"][1] = {"name": "sector_rotation", "status": "MISSING", "reason": "fixture"}
    rendered = today.render_sector_heatmap(payload)
    assert "home-heatmap-cell" not in rendered
    lead = _lead_paragraph(rendered, "heatmap-title")
    assert lead == "今日の判断に影響しそうな変化を、記録済みのデータだけで見渡します。"
    _assert_japanese(lead)
    assert "Canonical state" not in lead


def test_today_focus_lead_is_japanese():
    payload = {
        "as_of": "2026-11-30",
        "source_status": [{"name": "watchlist", "status": "OK", "as_of": "2026-11-30"}],
        "watchlist": {
            "items": [{"text": "ダイヘンの次決算を確認", "reason": "受注から利益への転換を見る", "priority": None}],
        },
    }
    rendered = focus.render_today_focus(payload)
    assert "codex-summary-card" in rendered
    lead = _lead_paragraph(rendered, "today-focus-title")
    assert lead == (
        "保有・信用建玉・朝の注目候補から組み立てた先頭最大3件を表示します。"
        "ホームでは独自の点数・順位付けや売買の判断は出しません。"
    )
    _assert_japanese(lead)


def test_portfolio_preflight_link_text_is_japanese_and_target_unchanged():
    payload = _sector_dataset()
    payload["source_status"].append(
        {
            "name": "portfolio",
            "status": "OK",
            "as_of": "2026-08-12",
            "source_reference": "data/canonical/portfolio-state.json",
        }
    )
    payload["portfolio"] = {
        "positions": [{"security_code": "6622", "name": "ダイヘン", "quantity": 100}]
    }
    rendered = today.render_portfolio_impact(payload)
    match = re.search(
        r'<div class="codex-evidence home-portfolio-evidence">\s*<a href="([^"]*)">(.*?)</a>',
        rendered,
        re.S,
    )
    assert match, rendered
    href, label = match.group(1), _text(match.group(2))
    assert today.PORTFOLIO_PREFLIGHT_ROUTE in href
    assert label == "保有とリスクの確認（Portfolio Preflight）を開く"
    _assert_japanese(label)
