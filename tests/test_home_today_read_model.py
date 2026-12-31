from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
import html
import importlib.util
from pathlib import Path
import re
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / ".github" / "pages" / "enrich_home_today.py"
CSS_PATH = ROOT / "assets" / "images" / "home-os-map.css"
spec = importlib.util.spec_from_file_location("enrich_home_today", MODULE_PATH)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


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
                {
                    "id": "sector:a",
                    "name": "電機・精密",
                    "previous_state": "COLD",
                    "state": "WARMING",
                    "flow_score": 55.0,
                },
                {
                    "id": "sector:b",
                    "name": "機械",
                    "previous_state": "WARMING",
                    "state": "INFLOW",
                    "flow_score": 61.0,
                },
                {
                    "id": "sector:c",
                    "name": "銀行",
                    "previous_state": "HOT",
                    "state": "HOT",
                    "flow_score": 72.0,
                },
            ],
        },
        "warnings": ["portfolio source is stale: fixture"],
    }


def portfolio_dataset(*, status: str = "OK") -> dict:
    payload = dataset()
    payload["source_status"].append(
        {
            "name": "portfolio",
            "status": status,
            "as_of": "2026-08-12" if status != "STALE" else "2026-08-01",
            "source_reference": "data/canonical/portfolio-state.json",
            "reason": "fixture stale" if status == "STALE" else None,
        }
    )
    payload["portfolio"] = {
        "positions": [
            {"security_code": "6622", "name": "ダイヘン", "quantity": 100},
            {"security_code": "3110", "name": "日東紡", "quantity": 200},
        ]
    }
    return payload


def home_text() -> str:
    return (
        "before\n"
        + module.STATUS_SECTION_START
        + "\nold status\n  </section>\n\n"
        + module.STATUS_SECTION_END
        + "\nafter\n"
    )


def test_render_uses_existing_canonical_status_without_mutating_input():
    payload = dataset()
    before = deepcopy(payload)
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    assert "Morning Dataset: 一部情報不足 / PARTIAL" in rendered
    assert "市場データ" in rendered
    assert "Sector Rotation" in rendered
    assert "WARMING 1件 / INFLOW 1件" in rendered
    assert "portfolio source is stale: fixture" in rendered
    assert "ホームでは順位や推奨を出しません" in rendered
    assert payload == before


def test_heatmap_projects_canonical_state_and_transition_without_recalculation():
    payload = dataset()
    before = deepcopy(payload)
    rendered = module.render_sector_heatmap(payload)

    assert "市場・テーマの動き" in rendered
    assert "電機・精密" in rendered
    assert "COLD → WARMING" in rendered
    assert "↗ 初動" in rendered
    assert "WARMING → INFLOW" in rendered
    assert "⇧ 流入へ移行" in rendered
    assert "HOT → HOT" in rendered
    assert "→ 継続" in rendered
    assert "as of: <span style=\"white-space:nowrap;\">2026-08-10</span>" in rendered
    assert "/market-analysis/2026/sector-rotation/" in rendered
    assert 'data-sector-state="warming"' in rendered
    assert 'data-sector-state="inflow"' in rendered
    assert payload == before


def test_heatmap_missing_sector_source_fails_closed_without_invented_cells():
    payload = dataset()
    payload["sector_rotation"] = None
    payload["source_status"] = [
        {"name": "market", "status": "OK", "as_of": "2026-08-11"},
        {"name": "sector_rotation", "status": "MISSING", "reason": "fixture missing"},
    ]
    rendered = module.render_sector_heatmap(payload)
    assert "Sector Rotationは取得できません" in rendered
    assert "fixture missing" in rendered
    assert "home-heatmap-cell" not in rendered


def test_heatmap_stale_payload_is_not_presented_as_current_sector_signal():
    payload = dataset()
    payload["source_status"][1]["status"] = "STALE"
    payload["source_status"][1]["reason"] = "canonical history is old"
    before = deepcopy(payload)

    rendered = module.render_status_section(
        payload, expected_as_of=date(2026, 8, 11)
    )
    assert "Sector Rotationのデータは古いため表示しません" in rendered
    assert 'data-state="stale"' in rendered
    assert "canonical history is old" in rendered
    assert "状態の件数を数えません" in rendered
    assert "home-heatmap-cell" not in rendered
    assert "WARMING 1件" not in rendered
    assert payload == before


def test_heatmap_missing_source_with_leftover_payload_hides_old_cells():
    payload = dataset()
    payload["source_status"][1]["status"] = "MISSING"
    payload["source_status"][1]["reason"] = "source unavailable"

    rendered = module.render_status_section(
        payload, expected_as_of=date(2026, 8, 11)
    )
    assert "Sector Rotationは取得できません" in rendered
    assert "source unavailable" in rendered
    assert "状態の件数を数えません" in rendered
    assert "home-heatmap-cell" not in rendered
    assert "WARMING 1件" not in rendered


def test_sector_source_payload_date_mismatch_fails_closed_without_changing_metadata():
    payload = dataset()
    payload["source_status"][1]["as_of"] = "2026-08-07"
    before = deepcopy(payload)

    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    assert "Sector Rotationの日付が不一致・無効" in rendered
    assert "Sector Rotationの日付が一致しないため表示しません" in rendered
    assert "home-heatmap-cell" not in rendered
    assert "WARMING 1件" not in rendered
    assert "状態の件数を数えません" in rendered
    assert payload == before


def test_current_morning_rejects_matching_but_old_sector_source_and_payload_dates():
    payload = dataset()
    payload["source_status"][1]["as_of"] = "2026-08-10"
    payload["sector_rotation"]["as_of"] = "2026-08-07"
    before = deepcopy(payload)

    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    assert "Sector Rotationの日付が一致しないため表示しません" in rendered
    assert "朝のデータの前営業日の確定値ではない" in rendered
    assert "home-heatmap-cell" not in rendered
    assert "WARMING 1件" not in rendered
    assert "INFLOW 1件" not in rendered
    assert "状態の件数を数えません" in rendered
    assert payload == before


def test_sector_missing_or_invalid_source_date_does_not_publish_current_heatmap():
    for source_date in (None, "not-a-date"):
        payload = dataset()
        payload["source_status"][1]["as_of"] = source_date
        rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
        assert "Sector Rotationの日付が一致しないため表示しません" in rendered
        assert "home-heatmap-cell" not in rendered
        assert "WARMING 1件" not in rendered


def test_sector_payload_date_mismatch_fails_closed_even_when_status_is_partial():
    payload = dataset()
    payload["source_status"][1]["status"] = "PARTIAL"
    payload["sector_rotation"]["as_of"] = "2026-08-07"
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    assert "状態の件数を数えません" in rendered
    assert "home-heatmap-cell" not in rendered


def test_prior_confirmed_business_day_is_visible_and_not_intraday():
    payload = dataset()
    payload["as_of"] = "2026-11-20"
    payload["source_status"][1]["as_of"] = "2026-11-19"
    payload["sector_rotation"]["as_of"] = "2026-11-19"
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 11, 20))
    assert "WARMING 1件 / INFLOW 1件" in rendered
    assert 'data-sector-state="warming"' in rendered
    assert "基準日の前の営業日に確定した値です。当日のリアルタイムではありません。" in rendered


def test_sector_previous_business_day_weekend_and_holiday_cutoff():
    # 2026-11-23 is a JP national holiday, so 11/24 expects 11/20.
    payload = dataset()
    payload["as_of"] = "2026-11-24"
    payload["source_status"][1]["as_of"] = "2026-11-20"
    payload["sector_rotation"]["as_of"] = "2026-11-20"
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 11, 24))
    assert "WARMING 1件 / INFLOW 1件" in rendered

    payload["as_of"] = "2026-11-23"
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 11, 23))
    assert "WARMING 1件 / INFLOW 1件" in rendered


def test_sector_previous_business_day_old_and_future_fail_closed():
    for sector_as_of in ("2026-11-18", "2026-11-20", "not-a-date"):
        payload = dataset()
        payload["as_of"] = "2026-11-20"
        payload["source_status"][1]["as_of"] = sector_as_of
        payload["sector_rotation"]["as_of"] = sector_as_of
        rendered = module.render_status_section(payload, expected_as_of=date(2026, 11, 20))
        assert 'data-sector-state="warming"' not in rendered
        assert "WARMING 1件" not in rendered
        assert "一部情報不足 / PARTIAL" in rendered


def test_sector_missing_report_date_rejects_even_matching_source_and_payload():
    payload = dataset()
    payload.pop("as_of")
    rendered = module.render_sector_heatmap(payload)
    assert "home-heatmap-cell" not in rendered


def _cells(rendered: str) -> list[str]:
    return re.findall(r'<article class="home-heatmap-cell".*?</article>', rendered, flags=re.S)


def _cell_text(cell: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", cell))


def test_heatmap_explains_cold_only_when_cells_are_shown():
    rendered = module.render_sector_heatmap(dataset())
    assert _cells(rendered)
    assert module.SECTOR_COLD_EXPLANATION in rendered
    assert "TOPIXより弱い業種も、同じ静穏に入ります" in rendered
    # ❤️レイ review 6214235276 B1: COLD also holds weaker sectors, so never deny decline.
    assert "意味しません" not in rendered

    missing = dataset()
    missing["source_status"][1] = {"name": "sector_rotation", "status": "MISSING"}
    stale = dataset()
    stale["source_status"][1]["status"] = "STALE"
    mismatch = dataset()
    mismatch["sector_rotation"]["as_of"] = "2026-08-07"
    for payload, freshness in (
        (missing, "CURRENT"),
        (stale, "CURRENT"),
        (mismatch, "CURRENT"),
        (dataset(), "NOT_GENERATED_TODAY"),
        (dataset(), "UNVERIFIED"),
    ):
        rendered = module.render_sector_heatmap(payload, dataset_freshness=freshness)
        assert not _cells(rendered)
        assert module.SECTOR_COLD_EXPLANATION not in rendered
        assert "TOPIX比" not in rendered


def test_heatmap_shows_canonical_topix_relative_returns_verbatim():
    payload = dataset()
    sectors = payload["sector_rotation"]["sectors"]
    sectors[0]["evidence"] = [
        "relative_return_5d=-3.53%",
        "relative_return_20d=6.63%",
        "relative_return_60d=7.45%",
        "flow_score=55.0",
    ]
    sectors[1]["evidence"] = ["relative_return_5d=0.00%", "activity_ratio=0.4"]
    sectors[2]["evidence"] = ["relative_return_5d=abc%", "relative_return_20d=1.2"]
    before = deepcopy(payload)

    cells = _cells(module.render_sector_heatmap(payload))
    assert len(cells) == 3
    assert "TOPIX比 5日 -3.53% / 20日 +6.63%" in _cell_text(cells[0])
    assert "60日" not in cells[0]
    assert "TOPIX比 5日 0.00% / 20日 不明" in _cell_text(cells[1])
    assert "TOPIX比 不明" in _cell_text(cells[2])
    assert payload == before


def test_heatmap_relative_period_and_value_stay_on_one_line():
    """⭐️ミナ review 6213965786 B1: 「20日」 and its value must not break apart."""
    payload = dataset()
    sectors = payload["sector_rotation"]["sectors"]
    sectors[0]["evidence"] = ["relative_return_5d=-3.53%", "relative_return_20d=6.63%"]
    sectors[1]["evidence"] = ["relative_return_5d=0.00%"]
    cells = _cells(module.render_sector_heatmap(payload))

    nowrap = '<span style="white-space:nowrap;">{}</span>'
    assert nowrap.format("5日 -3.53%") in cells[0]
    assert nowrap.format("20日 +6.63%") in cells[0]
    assert nowrap.format("5日 0.00%") in cells[1]
    assert nowrap.format("20日 不明") in cells[1]
    relative = re.search(r'<p class="home-heatmap-cell__relative">(.*?)</p>', cells[0]).group(1)
    outside = re.sub(r'<span style="white-space:nowrap;">.*?</span>', "", relative)
    assert re.search(r"\d|日", outside) is None
    assert "TOPIX比 不明" in cells[2] and "nowrap" not in re.search(
        r'<p class="home-heatmap-cell__relative">(.*?)</p>', cells[2]
    ).group(1)


def test_heatmap_relative_return_missing_or_conflicting_is_unknown_not_zero():
    payload = dataset()
    sectors = payload["sector_rotation"]["sectors"]
    sectors[0].pop("evidence", None)
    sectors[1]["evidence"] = "relative_return_5d=1.00%"
    sectors[2]["evidence"] = ["relative_return_5d=1.00%", "relative_return_5d=-1.00%"]
    cells = _cells(module.render_sector_heatmap(payload))
    for cell in cells:
        assert "TOPIX比 不明" in _cell_text(cell)
        assert "0.00%" not in cell


def test_heatmap_relative_return_sign_and_digits_match_production_dataset():
    path = ROOT / "data" / "generated" / "public" / "morning-dataset.json"
    if not path.exists():
        pytest.skip("production morning dataset not present")
    import json

    sector_rotation = json.loads(path.read_text(encoding="utf-8")).get("sector_rotation")
    sectors = sector_rotation.get("sectors") if isinstance(sector_rotation, dict) else None
    if not isinstance(sectors, list) or not sectors:
        pytest.skip("production morning dataset has no sector_rotation rows in this checkout")
    for row in sectors:
        values = module._sector_relative_returns(row)
        for horizon in ("5d", "20d"):
            raw = next(
                (e.split("=", 1)[1] for e in row.get("evidence", []) if e.startswith(f"relative_return_{horizon}=")),
                None,
            )
            if raw is None:
                assert horizon not in values
                continue
            shown = values[horizon]
            assert shown.lstrip("+") == raw
            assert (shown.startswith("-")) == raw.startswith("-")


def test_heatmap_all_topix17_ids_show_japanese_names_and_unknown_keeps_payload_name():
    config = ROOT / "data" / "config" / "money-flow-sector-v1.json"
    import json

    config_ids = [item["id"] for item in json.loads(config.read_text(encoding="utf-8"))["sectors"]]
    assert sorted(config_ids) == sorted(module.SECTOR_NAME_JA)
    assert len(module.SECTOR_NAME_JA) == 17

    payload = dataset()
    payload["sector_rotation"]["sectors"] = [
        {"id": sector_id, "name": f"EN {sector_id}", "previous_state": "COLD", "state": "COLD"}
        for sector_id in config_ids
    ] + [{"id": "sector:unknown-x", "name": "Unknown Sector X", "previous_state": "COLD", "state": "COLD"}]
    before = deepcopy(payload)
    cells = _cells(module.render_sector_heatmap(payload))
    assert len(cells) == 18
    for sector_id, cell in zip(config_ids, cells):
        assert f"<h3>{html.escape(module.SECTOR_NAME_JA[sector_id])}</h3>" in cell
        assert "EN sector:" not in cell
    assert "<h3>Unknown Sector X</h3>" in cells[-1]
    assert all('data-sector-state="cold"' in cell for cell in cells)
    assert payload == before


def test_heatmap_mobile_does_not_depend_on_horizontal_scroll():
    css = CSS_PATH.read_text(encoding="utf-8")
    assert ".home-heatmap-grid" in css
    assert "grid-template-columns: 1fr" in css
    heatmap_block = css.split(".home-heatmap-grid", 1)[1]
    assert "overflow-x: auto" not in heatmap_block


def test_portfolio_impact_renders_holdings_but_keeps_impact_unknown():
    payload = portfolio_dataset()
    before = deepcopy(payload)

    rendered = module.render_portfolio_impact(payload)

    assert "自分の保有銘柄にどう関係する？" in rendered
    assert "ダイヘン" in rendered
    assert "日東紡" in rendered
    assert "6622" in rendered
    assert "影響判定: 未接続 / UNKNOWN" in rendered
    assert "自分への影響: 未判定 / UNKNOWN" in rendered
    assert "/risk-preflight/" in rendered
    # #1766: 売買の判断を作らないという read-only の明示を、日本語の文で保つ。
    assert "独自の影響スコア・売買の判断・個別銘柄への導線は作りません" in rendered
    assert payload == before


def test_portfolio_impact_stale_is_freshness_problem_not_negative_signal():
    rendered = module.render_portfolio_impact(portfolio_dataset(status="STALE"))

    assert 'data-state="stale"' in rendered
    assert "保有情報が古いため、銘柄評価ではなく鮮度問題" in rendered
    assert "自分への影響: 未判定 / UNKNOWN" in rendered


def test_portfolio_impact_missing_fails_closed_without_fake_empty_holdings():
    payload = dataset()
    payload["source_status"].append(
        {"name": "portfolio", "status": "MISSING", "reason": "canonical missing"}
    )
    payload["portfolio"] = None

    rendered = module.render_portfolio_impact(payload)

    assert "自分への影響は判定できません / UNAVAILABLE" in rendered
    assert "home-portfolio-position" not in rendered
    assert "保有の取得元: 取得できません / MISSING" in rendered


def test_portfolio_mobile_uses_stack_grid_not_horizontal_table():
    css = CSS_PATH.read_text(encoding="utf-8")
    assert ".home-portfolio-grid" in css
    mobile = css.split("@media (max-width: 640px)", 1)[1]
    assert ".home-portfolio-grid" in mobile
    assert "grid-template-columns: 1fr" in mobile
    assert "overflow-x: auto" not in mobile


def test_missing_dataset_fails_closed_as_unavailable():
    rendered = module.render_status_section(None)
    assert "Morning Datasetを取得できません" in rendered
    assert "HeatMapを表示できません" in rendered
    assert "自分への影響は判定できません" in rendered
    assert 'data-state="unavailable"' in rendered
    assert "問題なし" in rendered


def test_previous_business_day_dataset_is_not_shown_as_normal_partial():
    payload = dataset()
    rendered = module.render_status_section(
        payload, expected_as_of=date(2026, 8, 12)
    )
    assert "NOT_GENERATED_TODAY" in rendered
    assert "今日のMorning Datasetはまだ生成されていません" in rendered
    assert "表示中: <span style=\"white-space:nowrap;\">2026-08-11</span>" in rendered
    assert "情報源の一部不足（PARTIAL）とは別" in rendered
    assert 'data-state="stale"' in rendered


def test_global_stale_morning_dataset_hides_internally_matching_sector_cells_and_counts():
    payload = dataset()
    before = deepcopy(payload)
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 12))
    assert "NOT_GENERATED_TODAY" in rendered
    assert "Morning Datasetが古いためSector Rotationを表示しません" in rendered
    assert "home-heatmap-cell" not in rendered
    assert "WARMING 1件" not in rendered
    assert "INFLOW 1件" not in rendered
    assert "前のセクター状態の件数を今日の値として数えません" in rendered
    assert payload == before


def test_invalid_global_morning_date_hides_current_sector_cells_and_counts():
    payload = dataset()
    payload["as_of"] = "invalid-date"
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    assert "DATASET_DATE_INVALID" in rendered
    assert "Morning Datasetの日付を検証できないためSector Rotationを表示しません" in rendered
    assert "home-heatmap-cell" not in rendered
    assert "WARMING 1件" not in rendered
    assert "INFLOW 1件" not in rendered


def test_expected_business_date_uses_jst_and_skips_weekend():
    saturday_utc = datetime.fromisoformat("2026-08-15T01:00:00+00:00")
    assert module.expected_jst_business_date(saturday_utc) == date(2026, 8, 14)


def test_expected_business_date_skips_japan_holiday_and_year_end():
    # 2026-11-23 is Labour Thanksgiving Day; 11/20 (Fri) is last trading day.
    holiday_jst = datetime.fromisoformat("2026-11-23T09:00:00+09:00")
    assert module.expected_jst_business_date(holiday_jst) == date(2026, 11, 20)

    # Market is closed on Dec 31 and Jan 1-3, with Jan 4 reopening.
    year_end_jst = datetime.fromisoformat("2026-12-31T09:00:00+09:00")
    new_year_jst = datetime.fromisoformat("2027-01-03T09:00:00+09:00")
    assert module.expected_jst_business_date(year_end_jst) == date(2026, 12, 30)
    assert module.expected_jst_business_date(new_year_jst) == date(2026, 12, 30)


def test_home_holiday_keeps_latest_verified_market_day_current():
    payload = dataset()
    payload["as_of"] = "2026-11-20"
    payload["source_status"][1]["as_of"] = "2026-11-19"
    payload["sector_rotation"]["as_of"] = "2026-11-19"
    holiday_jst = datetime.fromisoformat("2026-11-23T09:00:00+09:00")
    expected = module.expected_jst_business_date(holiday_jst)
    rendered = module.render_status_section(payload, expected_as_of=expected)
    assert "NOT_GENERATED_TODAY" not in rendered
    assert "WARMING 1件 / INFLOW 1件" in rendered
    assert 'data-sector-state="warming"' in rendered


def test_home_load_uses_published_read_model_without_home_only_sector_collection(tmp_path):
    import json

    payload = dataset()
    payload.pop("sector_rotation")
    path = tmp_path / "morning-dataset.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    loaded = module.load_dataset(path)
    assert loaded == payload
    assert loaded["source_status"][1]["status"] == "OK"
    rendered = module.render_status_section(loaded, expected_as_of=date(2026, 8, 11))
    assert "Sector Rotationは取得できません" in rendered
    assert "公開データのセクターの中身が欠けているか空" in rendered
    assert "情報源が STALE / MISSING / UNKNOWN のため" not in rendered
    assert "状態の件数を数えません" in rendered
    assert "WARMING 0件" not in rendered
    assert "home-heatmap-cell" not in rendered


def test_home_load_invalid_utf8_fails_closed(tmp_path):
    path = tmp_path / "morning-dataset.json"
    path.write_bytes(b"\xff\xfeinvalid")
    assert module.load_dataset(path) is None


def test_missing_source_status_is_not_promoted_to_ok():
    payload = dataset()
    payload["source_status"] = []
    rendered = module.render_status_section(payload)
    assert "取得できません / MISSING" in rendered
    assert "source status not available" in rendered


def test_enrich_replaces_status_area_adds_market_and_portfolio_sections():
    rendered = module.enrich_text(
        home_text(), portfolio_dataset(), expected_as_of=date(2026, 8, 11)
    )
    assert rendered.startswith("before\n")
    assert "old status" not in rendered
    assert "市場・テーマの動き" in rendered
    assert "自分の保有銘柄にどう関係する？" in rendered
    assert "ダイヘン" in rendered
    assert module.STATUS_SECTION_END in rendered
    assert rendered.endswith("after\n")
    assert "WARMING 1件 / INFLOW 1件" in rendered


def test_pages_build_restores_morning_dataset_before_home_status_enrichment():
    """A clean checkout must restore the canonical JSON before Home reads it."""
    workflow = (ROOT / ".github" / "workflows" / "publish-site.yml").read_text(
        encoding="utf-8"
    )
    morning = (
        "- name: Publish Morning Dataset diagnostics\n"
        "        run: python3 .github/pages/build_morning_dataset.py"
    )
    risk_preflight = (
        "- name: Publish risk preflight confirmation\n"
        "        run: python3 .github/pages/build_risk_preflight.py"
    )
    assert workflow.count(morning) == 1
    assert workflow.count(risk_preflight) == 1
    assert workflow.index(morning) < workflow.index(risk_preflight)
    # Home enrichment is called inside the risk-preflight build step, not
    # from a separate workflow step. Preserve that call as part of ordering.
    risk_builder = (ROOT / ".github" / "pages" / "build_risk_preflight.py").read_text(
        encoding="utf-8"
    )
    assert "from enrich_home_today import enrich_home_from_morning" in risk_builder
    assert "enrich_home_from_morning()" in risk_builder


# --- #1051 Stage A: freshness (generated_at vs observation date) -------------


def freshness_dataset(statuses: dict[str, str | None]) -> dict:
    payload = dataset()
    payload["generated_at"] = "2026-08-10T23:47:33+00:00"
    payload["source_status"] = [
        {
            "name": name,
            "status": status,
            "as_of": "2026-08-11" if status != "STALE" else "2026-08-01",
            "reason": f"{name} fixture reason" if status != "OK" else None,
        }
        for name, status in statuses.items()
    ]
    return payload


def test_freshness_separates_generated_time_and_observation_date():
    payload = freshness_dataset({"market": "OK", "sector_rotation": "OK"})
    before = deepcopy(payload)
    rendered = module.render_freshness(payload)
    # #1051 slice D: timezone-aware ISO 8601 is shown in JST with the original text
    assert "生成時刻: 2026-08-11 08:47 JST（2026-08-10T23:47:33+00:00）" in _visible(rendered)
    assert "観測日（基準日）: <strong><span style=\"white-space:nowrap;\">2026-08-11</span></strong>" in rendered
    assert "正常 / OK" in rendered
    # ALIGNED is not FRESH: a same-day base date is never labelled as latest
    assert "日付の一致であり、鮮度の保証ではありません" in rendered
    assert "最新" not in rendered
    assert payload == before


def test_freshness_shows_upstream_status_verbatim_for_all_states():
    payload = freshness_dataset(
        {"market": "OK", "candidates": "PARTIAL", "watchlist": "STALE", "capital": "MISSING"}
    )
    rendered = module.render_freshness(payload)
    assert 'data-state="normal">正常 / OK' in rendered
    assert 'data-state="challenging">一部欠損 / PARTIAL' in rendered
    assert 'data-state="stale">鮮度不足 / STALE' in rendered
    assert 'data-state="unknown">未確認 / MISSING' in rendered
    assert "監視リスト（watchlist）: watchlist fixture reason" in rendered
    assert 'データの日付: <span style="white-space:nowrap;">2026-08-01</span>' in rendered
    # #1051 slice D: STATUS_NOT_OK alone repeats the chip, so no comparison is shown
    assert "基準日と比較できません" not in rendered
    assert "最新" not in rendered


def test_freshness_unknown_source_status_is_not_zero_or_ok():
    payload = freshness_dataset({})
    rendered = module.render_freshness(payload)
    assert "未確認 / UNKNOWN" in rendered
    assert "0件ではありません" in rendered
    assert "正常 / OK" not in rendered
    unconfirmed = module.render_freshness(None)
    assert "生成時刻: <strong>未確認</strong>" in unconfirmed
    assert "観測日（基準日）: <strong>未確認</strong>" in unconfirmed
    weird = freshness_dataset({"market": "FRESH"})
    assert "状態不明 / FRESH" in module.render_freshness(weird)  # unknown code: verbatim, never OK


def test_freshness_coverage_not_connected_is_unconfirmed_not_zero_missing():
    rendered = module.render_freshness(freshness_dataset({"market": "OK"}))
    assert "未接続のため未確認です。欠損0件とは扱いません" in rendered


def test_freshness_escapes_upstream_text():
    payload = freshness_dataset({"<b>x</b>": "PARTIAL"})
    payload["source_status"][0]["reason"] = "<script>alert(1)</script>"
    rendered = module.render_freshness(payload)
    assert "<script>" not in rendered
    assert "<b>x</b>" not in rendered
    assert "&lt;script&gt;" in rendered


def test_status_section_includes_freshness_in_every_state():
    payload = freshness_dataset({"market": "OK", "sector_rotation": "OK"})
    current = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    old = module.render_status_section(payload, expected_as_of=date(2026, 8, 12))
    missing = module.render_status_section(None)
    for rendered in (current, old, missing):
        assert "鮮度と基準日" in rendered
        assert rendered.count('id="home-freshness-title"') == 1
    assert "NOT_GENERATED_TODAY" in old
    assert "観測日（基準日）: <strong><span style=\"white-space:nowrap;\">2026-08-11</span></strong>" in old


def test_freshness_behind_shows_lag_and_never_prints_none():
    payload = freshness_dataset({"market": "OK", "sector_rotation": "OK"})
    payload["source_status"][1]["as_of"] = "2026-08-08"
    assert "基準日より3日前の日付" in module.render_freshness(payload)
    assert module._alignment_text({"alignment_state": "BEHIND", "lag_days": None}) == "基準日との比較: 未確認"
    assert module._alignment_text({"alignment_state": "BEHIND", "lag_days": True}) == "基準日との比較: 未確認"


# --- #1051 slice B: freshness card display (U1-U3, state tokens) -------------


DEFINED_STATE_TOKENS = {"supportive", "challenging", "critical", "stale", "unavailable", "unknown", "normal"}


def _summary_counts(rendered: str) -> dict[str, int]:
    block = rendered.split('class="home-freshness-summary"', 1)[1].split("</ul>", 1)[0]
    return {label: int(n) for label, n in re.findall(r'">([^<]+?) (\d+)</span>', block)}


def test_summary_chip_counts_add_up_to_the_number_of_sources():
    statuses = {"market": "OK", "portfolio": "STALE", "capital": "MISSING", "candidates": "PARTIAL",
                "investor_dna": "OK", "events": "MISSING", "watchlist": "STALE", "sector_rotation": "OK",
                "mystery": "FRESH", "blank": None}
    rendered = module.render_freshness(freshness_dataset(statuses))
    counts = _summary_counts(rendered)
    assert counts == {"未確認": 3, "その他・状態不明": 1, "鮮度不足": 2, "一部欠損": 1, "正常": 3}
    assert sum(counts.values()) == len(statuses)
    assert f"合計 {len(statuses)} 件" in rendered


def test_problems_are_listed_first_and_ok_sources_are_folded():
    statuses = {"market": "OK", "portfolio": "STALE", "capital": "MISSING", "candidates": "PARTIAL",
                "sector_rotation": "OK"}
    rendered = module.render_freshness(freshness_dataset(statuses))
    problems, folded = rendered.split("正常なデータ（2件）を見る", 1)
    assert "確認が必要なデータ（3件）" in problems
    # problem order: 未確認 -> 鮮度不足 -> 一部欠損, regardless of upstream order
    assert problems.index("<strong>資金</strong>") < problems.index("<strong>保有</strong>") < problems.index("<strong>注目候補</strong>")
    assert "<strong>市場</strong>" not in problems and "<strong>市場</strong>" in folded
    assert "<details" in problems[-200:]  # the OK list sits inside a <details> (no JS)


def test_all_ok_has_no_problem_list_but_keeps_counts():
    rendered = module.render_freshness(freshness_dataset({"market": "OK", "sector_rotation": "OK"}))
    assert "確認が必要なデータはありません" in rendered
    assert _summary_counts(rendered) == {"正常": 2}


def test_japanese_name_is_primary_and_unknown_names_show_the_code():
    statuses = {"portfolio": "STALE", "brand_new_source": "STALE"}
    payload = freshness_dataset(statuses)
    payload["source_status"].append({"status": "PARTIAL", "reason": "no name here"})
    rendered = module.render_freshness(payload)
    assert '<strong>保有</strong> <span class="codex-evidence__meta">portfolio</span>' in rendered
    assert "<strong>brand_new_source</strong>" in rendered
    assert "brand_new_source: brand_new_source fixture reason" in rendered
    assert "<strong>名称不明</strong>" in rendered
    for bad in ("undefined", "None", "<strong></strong>", "null"):
        assert bad not in rendered


def test_not_comparable_reason_codes_are_shown_in_japanese():
    row = {"alignment_state": "NOT_COMPARABLE", "not_comparable_reasons": ["AS_OF_INVALID"]}
    assert module._alignment_text(row) == "基準日との比較: 基準日と比較できません（日付の形式が読めないため比較できません）"


def test_unknown_or_missing_reason_codes_never_disappear():
    row = {"alignment_state": "NOT_COMPARABLE", "not_comparable_reasons": ["BRAND_NEW_CODE", "AS_OF_MISSING"]}
    assert module._alignment_text(row) == (
        "基準日との比較: 基準日と比較できません（理由不明（BRAND_NEW_CODE）、日付がないため比較できません）"
    )
    empty = {"alignment_state": "NOT_COMPARABLE", "not_comparable_reasons": []}
    assert module._alignment_text(empty) == "基準日との比較: 基準日と比較できません（理由不明）"


def test_english_reason_is_never_translated_only_flagged_and_shown_verbatim():
    payload = freshness_dataset({"portfolio": "STALE"})
    payload["source_status"][0]["reason"] = "portfolio snapshot is 115 days old (freshness limit 3)"
    rendered = module.render_freshness(payload)
    assert "上流の理由あり（原文を確認してください）" in rendered
    assert "保有（portfolio）: portfolio snapshot is 115 days old (freshness limit 3)" in rendered
    assert "115日前" not in rendered and "上限 3日" not in rendered


def test_values_and_upstream_codes_are_unchanged():
    payload = freshness_dataset({"market": "OK", "candidates": "PARTIAL", "watchlist": "STALE"})
    projection = module.project_freshness(deepcopy(payload))
    assert [(r["name"], r["status"], r["as_of"]) for r in projection["sources"]] == [
        (r["name"], r["status"], r["as_of"]) for r in payload["source_status"]
    ]
    rendered = module.render_freshness(payload)
    for code in ("OK", "PARTIAL", "STALE"):
        assert f"/ {code}</span>" in rendered


def test_only_design_system_state_tokens_are_emitted():
    source = MODULE_PATH.read_text(encoding="utf-8")
    assert "caution" not in source
    statuses = {"a": "OK", "b": "PARTIAL", "c": "STALE", "d": "MISSING", "e": "FRESH"}
    payload = freshness_dataset(statuses)
    payload["warnings"] = ["fixture warning"]
    payload["source_status"] = payload["source_status"] + [
        {"name": "portfolio", "status": "PARTIAL", "as_of": "2026-08-11"},
    ]
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    tokens = set(re.findall(r'data-state="([^"]+)"', rendered))
    assert tokens <= DEFINED_STATE_TOKENS, tokens - DEFINED_STATE_TOKENS
    assert "challenging" in tokens


def test_no_unformatted_placeholders_leak_into_html():
    statuses = {"market": "OK", "portfolio": "STALE", "capital": "MISSING"}
    rendered = module.render_status_section(freshness_dataset(statuses), expected_as_of=date(2026, 8, 11))
    assert "{_" not in rendered and "_STYLE}" not in rendered


# --- #1051 slice D: fewer lines, age in Japanese numbers, JST generated time ---


def _row_meta_lines(rendered: str, name_ja: str) -> list[str]:
    li = rendered.split(f"<strong>{name_ja}</strong>", 1)[1].split("</li>", 1)[0]
    lines = re.findall(r'<p class="codex-evidence__meta"[^>]*>(.*?)</p>', li)
    return [re.sub(r"<[^>]+>", "", line) for line in lines]


def test_status_not_ok_alone_hides_the_comparison_line():
    row = {"alignment_state": "NOT_COMPARABLE", "not_comparable_reasons": ["STATUS_NOT_OK"]}
    assert module._alignment_phrase(row) is None
    assert module._alignment_text(row) is None
    rendered = module.render_freshness(freshness_dataset({"portfolio": "STALE"}))
    assert _row_meta_lines(rendered, "保有") == [
        # #1143 A-2a: coverage not supplied -> 取得状況: 未確認
        "データの日付: 2026-08-01 ・ 上流の理由あり（原文を確認してください） ・ 取得状況: 未確認"
    ]
    assert "基準日との比較" not in rendered.split("正常なデータ", 1)[0]


def test_other_codes_keep_the_comparison_and_drop_status_not_ok():
    row = {"alignment_state": "NOT_COMPARABLE", "not_comparable_reasons": ["STATUS_NOT_OK", "AS_OF_MISSING"]}
    assert module._alignment_phrase(row) == "基準日と比較できません（日付がないため比較できません）"
    unknown = {"alignment_state": "NOT_COMPARABLE", "not_comparable_reasons": ["STATUS_NOT_OK", "NEW_CODE"]}
    assert module._alignment_phrase(unknown) == "基準日と比較できません（理由不明（NEW_CODE））"
    assert module._alignment_phrase({"alignment_state": "NOT_COMPARABLE", "not_comparable_reasons": []}) == (
        "基準日と比較できません（理由不明）"
    )
    payload = freshness_dataset({"capital": "MISSING"})
    payload["source_status"][0]["as_of"] = None
    assert _row_meta_lines(module.render_freshness(payload), "資金") == [
        "データの日付: 未確認 ・ 基準日と比較できません（日付がないため比較できません）"
        " ・ 上流の理由あり（原文を確認してください） ・ 取得状況: 未確認"
    ]


def test_behind_and_same_day_rows_keep_comparison_on_the_date_line():
    payload = freshness_dataset({"market": "OK", "sector_rotation": "OK"})
    payload["source_status"][1]["as_of"] = "2026-08-08"
    rendered = module.render_freshness(payload)
    assert _row_meta_lines(rendered, "セクター循環") == [
        "データの日付: 2026-08-08 ・ 基準日より3日前の日付 ・ 取得状況: 未確認"
    ]
    assert _row_meta_lines(rendered, "市場") == [
        (
            "データの日付: 2026-08-11 ・ 基準日と同じ日付（日付の一致であり、鮮度の保証ではありません）"
            " ・ 取得状況: 未確認"
        )
    ]
    no_state = {"alignment_state": None}
    assert module._alignment_phrase(no_state) == "基準日との比較: 未確認"


def _stale_row(**fields):
    payload = freshness_dataset({"portfolio": "STALE"})
    payload["source_status"][0].update(fields)
    return payload


def test_age_summary_uses_structured_fields_only():
    payload = _stale_row(
        reason="portfolio snapshot is 116 days old (freshness limit 3)",
        age_days=116, freshness_limit_days=3, reason_code="age_exceeds_limit",
    )
    before = deepcopy(payload)
    projection = module.project_freshness(payload)
    assert (projection["sources"][0]["age_days"], projection["sources"][0]["freshness_limit_days"],
            projection["sources"][0]["reason_code"]) == (116, 3, "age_exceeds_limit")
    rendered = module.render_freshness(payload)
    assert _row_meta_lines(rendered, "保有") == ["データの日付: 2026-08-01 ・ 116日前のデータです（上限 3日） ・ 取得状況: 未確認"]
    # the English original stays available in the disclosure, untranslated
    assert "保有（portfolio）: portfolio snapshot is 116 days old (freshness limit 3)" in rendered
    assert payload == before


@pytest.mark.parametrize(
    "fields",
    [
        {"age_days": None, "freshness_limit_days": None, "reason_code": None},
        {"age_days": None, "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
        {"age_days": "116", "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
        {"age_days": 116.0, "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
        {"age_days": True, "freshness_limit_days": 0, "reason_code": "age_exceeds_limit"},
        {"age_days": -1, "freshness_limit_days": -5, "reason_code": "age_exceeds_limit"},
        {"age_days": 2, "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
        {"age_days": 3, "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
        {"age_days": 116, "freshness_limit_days": 3, "reason_code": "brand_new_code"},
        {"age_days": 116, "freshness_limit_days": 3},
    ],
)
def test_age_summary_falls_back_when_fields_are_missing_or_inconsistent(fields):
    payload = _stale_row(reason="portfolio snapshot is 116 days old (freshness limit 3)", **fields)
    rendered = module.render_freshness(payload)
    assert _row_meta_lines(rendered, "保有") == [
        "データの日付: 2026-08-01 ・ 上流の理由あり（原文を確認してください） ・ 取得状況: 未確認"
    ]
    assert "日前のデータです" not in rendered and "116日" not in rendered


def test_row_without_reason_or_age_shows_only_the_date():
    payload = _stale_row(reason=None)
    assert _row_meta_lines(module.render_freshness(payload), "保有") == ["データの日付: 2026-08-01 ・ 取得状況: 未確認"]


def test_problem_rows_have_one_meta_line_on_real_shaped_data():
    statuses = {"market": "OK", "portfolio": "STALE", "capital": "MISSING", "events": "PARTIAL",
                "watchlist": "STALE"}
    payload = freshness_dataset(statuses)
    for row in payload["source_status"]:
        if row["status"] == "STALE":
            row.update(age_days=116, freshness_limit_days=3, reason_code="age_exceeds_limit")
    rendered = module.render_freshness(payload)
    for name in ("保有", "資金", "イベント予定", "監視リスト"):
        assert len(_row_meta_lines(rendered, name)) == 1, name


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2026-12-01T23:47:45+00:00", "2026-12-02 08:47 JST（2026-12-01T23:47:45+00:00）"),
        ("2026-12-01T23:47:45Z", "2026-12-02 08:47 JST（2026-12-01T23:47:45Z）"),
        ("2026-12-02T08:47:45+09:00", "2026-12-02 08:47 JST（2026-12-02T08:47:45+09:00）"),
        ("2026-12-01T23:47:45", "2026-12-01T23:47:45"),  # no timezone: never assumed JST
        ("2026-12-01", "2026-12-01"),
        ("yesterday morning", "yesterday morning"),
        (None, "未確認"),
        ("", "未確認"),
    ],
)
def test_generated_at_is_jst_only_when_timezone_is_known(raw, expected):
    assert module.format_generated_at(raw) == expected
    payload = freshness_dataset({"market": "OK"})
    payload["generated_at"] = raw
    rendered = module.render_freshness(payload)
    assert f"生成時刻: <strong>{module._date_html(expected)}</strong>" in rendered


def test_generated_at_original_text_is_escaped():
    payload = freshness_dataset({"market": "OK"})
    payload["generated_at"] = "<b>2026</b>"
    rendered = module.render_freshness(payload)
    assert "<b>2026</b>" not in rendered and "&lt;b&gt;2026&lt;/b&gt;" in rendered


def test_each_fact_is_an_escaped_unit_on_the_single_row_line():
    payload = _stale_row(reason="<i>x</i>", age_days=116, freshness_limit_days=3, reason_code="age_exceeds_limit")
    payload["source_status"][0]["as_of"] = "<b>d</b>"
    rendered = module.render_freshness(payload)
    li = rendered.split("<strong>保有</strong>", 1)[1].split("</li>", 1)[0]
    assert li.count('<span style="display:inline-block;">') == 4  # date, AS_OF_INVALID, age, coverage (#1143 A-2a)
    assert "<b>d</b>" not in li and "&lt;b&gt;d&lt;/b&gt;" in li


# --- #1143 slice B1: coverage_by_source from the dataset is wired to Home -----


def _sector_coverage(as_of: str, sessions: list[str], missing: set[str]) -> dict:
    from scripts.market_session_coverage import compute_session_coverage

    observations = [{"date": day, "rows": 17} for day in sessions if day not in missing]
    return compute_session_coverage(as_of=as_of, expected_sessions=sessions, observations=observations)


def test_enrich_passes_dataset_coverage_to_the_status_section():
    payload = freshness_dataset({"market": "OK", "sector_rotation": "OK"})
    payload["coverage_by_source"] = {
        "sector_rotation": _sector_coverage("2026-08-11", ["2026-08-07", "2026-08-10"], set())
    }
    rendered = module.enrich_text(home_text(), payload, expected_as_of=date(2026, 8, 11))
    # #1143 A-2a replaces the B1 placeholder: gaps are now drawn on each row.
    assert "この画面にはまだ表示していません" not in rendered
    assert "欠けた営業日は各行に表示しています。取得状況が未確認の行は欠けがないことを意味しません。" in rendered
    assert "そのまま参照しています" not in rendered
    assert "未接続のため未確認です" not in rendered
    direct = module.render_status_section(
        payload,
        expected_as_of=date(2026, 8, 11),
        coverage_by_source=payload["coverage_by_source"],
    )
    start = rendered.index(module.STATUS_SECTION_START)
    assert rendered[start:].startswith(direct)


def test_enrich_without_coverage_keeps_unconfirmed_for_old_datasets():
    payload = freshness_dataset({"market": "OK", "sector_rotation": "OK"})
    assert "coverage_by_source" not in payload
    rendered = module.enrich_text(home_text(), payload, expected_as_of=date(2026, 8, 11))
    assert "未接続のため未確認です。欠損0件とは扱いません" in rendered
    for broken in (None, [], "x", 1):
        payload["coverage_by_source"] = broken
        rendered = module.enrich_text(home_text(), payload, expected_as_of=date(2026, 8, 11))
        assert "未接続のため未確認です。欠損0件とは扱いません" in rendered


def test_projection_reads_sector_coverage_from_dataset_mapping():
    payload = freshness_dataset({"market": "OK", "sector_rotation": "OK"})
    coverage = {
        "sector_rotation": _sector_coverage("2026-08-11", ["2026-08-07", "2026-08-10"], {"2026-08-07"})
    }
    projection = module.project_freshness(payload, coverage_by_source=coverage)
    rows = {row["name"]: row for row in projection["sources"]}
    assert rows["sector_rotation"]["coverage_state"] == "INCOMPLETE"
    assert rows["market"]["coverage_state"] == "NOT_SUPPLIED"
    assert projection["coverage_supplied"] is True


# --- #1143 slice A-2a: missing business days on the Home freshness rows -------


def _coverage_payload(missing: set[str], sessions: list[str] | None = None, *, sector_status: str = "OK"):
    sessions = sessions or ["2026-08-05", "2026-08-06", "2026-08-07", "2026-08-10", "2026-08-11"]
    payload = freshness_dataset({"market": "OK", "sector_rotation": sector_status})
    payload["source_status"][1]["as_of"] = "2026-08-11"
    payload["coverage_by_source"] = {"sector_rotation": _sector_coverage("2026-08-11", sessions, missing)}
    return payload


# #1619 (A-2g): each name on a count line is one keep-all unit (same style as a row name).
_CN = '<span style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;">'


def _render_with_coverage(payload):
    return module.render_freshness(payload, coverage_by_source=payload["coverage_by_source"])


def _sector_line(rendered: str) -> str:
    lines = _row_meta_lines(rendered, "セクター循環")
    assert len(lines) == 1
    return lines[0]


def test_incomplete_row_lists_missing_days_on_the_row_line():
    payload = _coverage_payload({"2026-08-06", "2026-08-10"})
    before = deepcopy(payload)
    rendered = _render_with_coverage(payload)
    assert _sector_line(rendered).endswith(" ・ 欠けた営業日 2日（8/6・8/10）")
    # the status chip stays the upstream one (Home does not judge)
    assert 'data-state="normal">正常 / OK</span> <span class="home-freshness-name" style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;"><strong>セクター循環</strong>' in rendered
    assert payload == before


def test_more_than_three_missing_days_are_summarised_with_hoka():
    payload = _coverage_payload({"2026-08-05", "2026-08-06", "2026-08-07", "2026-08-10"})
    rendered = _render_with_coverage(payload)
    assert _sector_line(rendered).endswith(" ・ 欠けた営業日 4日（8/5・8/6・8/7 ほか 1日）")
    # the disclosure keeps every date verbatim
    assert "欠けた営業日: 2026-08-05、2026-08-06、2026-08-07、2026-08-10" in _visible(rendered)


def test_complete_row_adds_nothing():
    rendered = _render_with_coverage(_coverage_payload(set()))
    assert _sector_line(rendered) == (
        "データの日付: 2026-08-11 ・ 基準日と同じ日付（日付の一致であり、鮮度の保証ではありません）"
    )
    assert "欠けた営業日" not in rendered.split("上流の理由（原文）を見る", 1)[0]
    assert "取得状況に欠けがあるもの" not in rendered


@pytest.mark.parametrize(
    "coverage",
    [
        None,
        {},
        {"sector_rotation": {"schema": "market_session_coverage_v1", "status": "UNKNOWN", "unknown_reason": "X"}},
        {"sector_rotation": {"schema": "broken"}},
    ],
)
def test_unknown_or_missing_coverage_is_unconfirmed_never_zero_days(coverage):
    payload = _coverage_payload(set())
    rendered = module.render_freshness(payload, coverage_by_source=coverage)
    assert _sector_line(rendered).endswith(" ・ 取得状況: 未確認")
    assert "0日" not in rendered
    assert "取得状況に欠けがあるもの" not in rendered


def test_coverage_as_of_mismatch_is_unconfirmed():
    payload = _coverage_payload(set())
    coverage = {"sector_rotation": _sector_coverage("2026-08-10", ["2026-08-07", "2026-08-10"], {"2026-08-07"})}
    rendered = module.render_freshness(payload, coverage_by_source=coverage)
    assert _sector_line(rendered).endswith(" ・ 取得状況: 未確認")
    assert "欠けた営業日" not in rendered.split("上流の理由（原文）を見る", 1)[0]


def test_not_yet_due_sessions_are_not_counted_as_missing():
    sessions = ["2026-08-07", "2026-08-10", "2026-08-11", "2026-08-12", "2026-08-13"]
    payload = _coverage_payload({"2026-08-07", "2026-08-12", "2026-08-13"}, sessions)
    coverage = payload["coverage_by_source"]["sector_rotation"]
    assert [s["session"] for s in coverage["sessions"] if s["state"] == "NOT_YET_DUE"] == ["2026-08-12", "2026-08-13"]
    rendered = _render_with_coverage(payload)
    assert _sector_line(rendered).endswith(" ・ 欠けた営業日 1日（8/7）")
    assert "2026-08-12" not in rendered and "8/12" not in rendered


def test_incomplete_source_in_the_ok_group_gets_a_count_line_next_to_the_chips():
    payload = _coverage_payload({"2026-08-06"})
    rendered = _render_with_coverage(payload)
    count = f"取得状況に欠けがあるもの: 1件（{_CN}セクター循環）</span>"
    assert count in rendered
    chips_end = rendered.index("</ul>", rendered.index("home-freshness-summary"))
    count_at = rendered.index(count)
    assert chips_end < count_at < rendered.index("正常なデータ（")
    # #1619: the gap row is no longer folded; it is listed outside under its own heading
    outside, healthy = rendered.split("正常なデータ（1件）を見る", 1)
    # #1621: the heading is split into keep-all phrases; its visible text is unchanged
    assert "上流は正常（OK）だが、営業日に欠けがあるデータ（1件）" in _visible(outside)
    assert "欠けた営業日 1日（8/6）" in outside
    assert "<strong>セクター循環</strong>" not in healthy


def test_duplicate_and_extra_observations_are_disclosed_not_counted_as_missing():
    from scripts.market_session_coverage import compute_session_coverage

    sessions = ["2026-08-07", "2026-08-10", "2026-08-11"]
    observations = [
        {"date": "2026-08-07", "rows": 17},
        {"date": "2026-08-07", "rows": 17},
        {"date": "2026-08-10", "rows": 17},
        {"date": "2026-08-10", "rows": 18},
        {"date": "2026-08-11", "rows": 17},
        {"date": "2026-08-08", "rows": 17},
    ]
    coverage = compute_session_coverage(as_of="2026-08-11", expected_sessions=sessions, observations=observations)
    assert coverage["status"] == "INCOMPLETE"
    payload = _coverage_payload(set())
    payload["coverage_by_source"] = {"sector_rotation": coverage}
    rendered = _render_with_coverage(payload)
    assert _sector_line(rendered).endswith(
        " ・ 欠けた営業日 0日（ほかの取得の問題は「上流の理由（原文）」に記載）"
    )
    assert f"取得状況に欠けがあるもの: 1件（{_CN}セクター循環）</span>" in rendered
    disclosure = rendered.split("上流の理由（原文）を見る", 1)[1]
    assert "同じ営業日に同じ内容の観測が複数: 2026-08-07" in _visible(disclosure)
    assert "同じ営業日に内容の異なる観測: 2026-08-10" in _visible(disclosure)
    assert "休場日の日付の観測: 2026-08-08" in _visible(disclosure)


def test_real_shaped_sector_coverage_with_out_of_range_extra():
    """Shape of the current main data: 11/11 and 11/19 missing, one OUT_OF_RANGE row."""
    from scripts.market_session_coverage import compute_session_coverage

    sessions = ["2026-11-10", "2026-11-11", "2026-11-12", "2026-11-18", "2026-11-19", "2026-11-20"]
    observations = [{"date": d, "rows": 17} for d in sessions if d not in {"2026-11-11", "2026-11-19"}]
    observations.append({"date": "2026-11-02", "rows": 17})  # before the expected range
    coverage = compute_session_coverage(as_of="2026-11-20", expected_sessions=sessions, observations=observations)
    assert [e["kind"] for e in coverage["extra_observations"]] == ["OUT_OF_RANGE"]
    payload = freshness_dataset({"market": "OK", "sector_rotation": "OK"})
    payload["as_of"] = "2026-11-20"
    payload["source_status"][0]["as_of"] = "2026-11-20"
    payload["source_status"][1]["as_of"] = "2026-11-20"
    rendered = module.render_freshness(payload, coverage_by_source={"sector_rotation": coverage})
    assert "欠けた営業日 2日（11/11・11/19）" in _sector_line(rendered)
    assert "欠けた営業日: 2026-11-11、2026-11-19 / 対象期間の外の日付の観測: 1件" in _visible(rendered)


def test_disclosure_and_count_text_are_escaped():
    row = {"coverage_state": "INCOMPLETE", "missing_sessions": ["<b>x</b>"]}
    assert module._coverage_phrase(row) == "欠けた営業日 1日（<b>x</b>）"  # escaped by _freshness_row
    html_row = module._freshness_row({**row, "name": "sector_rotation", "token": "normal", "label": "正常",
                                      "status": "OK", "as_of": "2026-08-11", "alignment_state": "SAME_DAY",
                                      "lag_days": 0, "reason": None})
    assert "<b>x</b>" not in html_row and "&lt;b&gt;x&lt;/b&gt;" in html_row


def test_missing_days_phrase_is_one_inline_block_unit():
    rendered = _render_with_coverage(_coverage_payload({"2026-08-06", "2026-08-10"}))
    li = rendered.split("<strong>セクター循環</strong>", 1)[1].split("</li>", 1)[0]
    assert '<span style="display:inline-block;">欠けた営業日 2日（8/6・8/10）</span>' in li


# --- #1143 slice A-2b: Money Flow theme coverage on the Home freshness card ----

_AI = "theme:ai-data-center-power-infrastructure"
_DRONE = "theme:defense-drone-small-mass-domestic"
_ROBOT = "theme:physical-ai-robotics-core"
_THEME_SESSIONS = ["2026-08-05", "2026-08-06", "2026-08-07", "2026-08-10", "2026-08-11"]
_CONFIG_NAMES = {_AI: "AI Data Center / Power Infrastructure", "theme:gaming": "Gaming"}


def _theme_payload(themes, *, coverage_missing: set[str] | None = None):
    payload = _coverage_payload(coverage_missing or set())
    if themes is not _ABSENT:
        payload["theme_coverage_by_id"] = themes
    return payload


_ABSENT = object()


def _theme_cov(missing: set[str], *, as_of: str = "2026-08-11") -> dict:
    return _sector_coverage(as_of, _THEME_SESSIONS, missing)


def _render_themes(payload, monkeypatch):
    monkeypatch.setattr(module, "_theme_config_names", lambda path=None: dict(_CONFIG_NAMES))
    return _render_with_coverage(payload)


def _theme_section(rendered: str) -> str:
    start = rendered.index("テーマ別の取得状況（Money Flow）")
    end = rendered.index("上流の理由（原文）を見る")
    return rendered[start:end]


def _theme_li(rendered: str, name: str) -> str:
    section = _theme_section(rendered)
    return section.split(f"<strong>{name}</strong>", 1)[1].split("</li>", 1)[0]


def _visible(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def test_theme_rows_follow_upstream_order_below_the_problem_list(monkeypatch):
    payload = _theme_payload({
        _ROBOT: _theme_cov({"2026-08-06"}),
        _AI: _theme_cov({"2026-08-06", "2026-08-10"}),
        _DRONE: _theme_cov(set()),
    })
    before = deepcopy(payload)
    rendered = _render_themes(payload, monkeypatch)
    assert payload == before
    section = _theme_section(rendered)
    # below the A-2a problem list, above the folded 正常 sources
    assert rendered.index("確認が必要なデータ") < rendered.index("テーマ別の取得状況（Money Flow）")
    assert rendered.index("テーマ別の取得状況（Money Flow）") < rendered.index("正常なデータ（")
    open_part = section.split("欠けのないテーマ（", 1)[0]
    assert open_part.index("フィジカルAI・ロボット中核") < open_part.index("AIデータセンター・電力インフラ")
    # COMPLETE only is folded
    assert "防衛ドローン・小型量産の国内調達" not in open_part
    assert "欠けのないテーマ（1件）を見る" in section
    assert (
        'data-state="challenging">一部欠損 / INCOMPLETE</span> <span class="home-freshness-name" style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;"><strong>AIデータセンター・電力インフラ</strong>'
        f' <span class="codex-evidence__meta">{_AI}</span>'
    ) in section
    assert 'data-state="normal">欠けなし / COMPLETE</span> <span class="home-freshness-name" style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;"><strong>防衛ドローン・小型量産の国内調達</strong>' in section


def test_theme_incomplete_row_lists_missing_days_like_a2a(monkeypatch):
    payload = _theme_payload({
        _AI: _theme_cov({"2026-08-06", "2026-08-10"}),
        _DRONE: _theme_cov({"2026-08-05", "2026-08-06", "2026-08-07", "2026-08-10"}),
    })
    rendered = _render_themes(payload, monkeypatch)
    assert _visible(_theme_li(rendered, "AIデータセンター・電力インフラ")).endswith(
        "データの日付: 2026-08-11 ・ 欠けた営業日 2日（8/6・8/10）"
    )
    drone = _theme_li(rendered, "防衛ドローン・小型量産の国内調達")
    # the parenthetical is its own unit, so it never wraps inside (320px)
    assert (
        '<span style="display:inline-block;">欠けた営業日 4日'
        '<span style="display:inline-block;">（8/5・8/6・8/7 ほか 1日）</span></span>'
    ) in drone
    # disclosure: same form as A-2a, dates never abbreviated
    disclosure = rendered.split("上流の理由（原文）を見る", 1)[1]
    assert f"AIデータセンター・電力インフラ（{_AI}）: 欠けた営業日: 2026-08-06、2026-08-10" in _visible(disclosure)
    assert (
        f"防衛ドローン・小型量産の国内調達（{_DRONE}）: 欠けた営業日: "
        "2026-08-05、2026-08-06、2026-08-07、2026-08-10"
    ) in _visible(disclosure)


def test_theme_complete_row_has_no_missing_phrase(monkeypatch):
    rendered = _render_themes(_theme_payload({_AI: _theme_cov(set())}), monkeypatch)
    li = _theme_li(rendered, "AIデータセンター・電力インフラ")
    assert _visible(li).endswith("データの日付: 2026-08-11")
    assert "欠けた営業日" not in _theme_section(rendered)
    assert f"（{_AI}）" not in rendered.split("上流の理由（原文）を見る", 1)[1]


def test_theme_unknown_shows_reason_verbatim_and_is_not_a_gap(monkeypatch):
    unknown = {"schema": "market_session_coverage_v1", "status": "UNKNOWN", "as_of": "2026-08-11",
               "unknown_reason": "expected sessions <not> supplied", "input_problem": "SESSIONS_FILE_MISSING"}
    rendered = _render_themes(_theme_payload({_AI: unknown}), monkeypatch)
    li = _theme_li(rendered, "AIデータセンター・電力インフラ")
    assert _visible(li).endswith("取得状況: 未確認（理由: expected sessions <not> supplied）")
    assert "&lt;not&gt;" in li and "<not>" not in li
    section = _theme_section(rendered)
    assert 'data-state="unknown">未確認 / UNKNOWN</span> <span class="home-freshness-name" style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;"><strong>AIデータセンター・電力インフラ</strong>' in section
    assert "欠けのないテーマ" not in section  # never folded
    assert "0日" not in rendered and "欠けなし" not in rendered
    assert "取得状況に欠けがあるもの" not in rendered


def test_theme_all_themes_entry_is_one_unconfirmed_line(monkeypatch):
    star = {"schema": "market_session_coverage_v1", "status": "UNKNOWN", "as_of": "2026-08-11",
            "unknown_reason": "theme history unreadable", "input_problem": "HISTORY_FILE_UNREADABLE"}
    rendered = _render_themes(_theme_payload({"*": star}), monkeypatch)
    section = _theme_section(rendered)
    assert (
        '<li><span class="codex-status-chip" data-state="unknown">未確認 / UNKNOWN</span> '
        "全テーマ: 取得状況を確認できません（理由: theme history unreadable）</li>"
    ) in section
    assert "0日" not in rendered and "欠けなし" not in rendered
    assert "取得状況が未確認のもの:" in rendered


def test_theme_all_themes_incomplete_without_reason_uses_input_problem(monkeypatch):
    # #1143 A-1: history unreadable but sessions known -> every session MISSING
    star = _theme_cov(set(_THEME_SESSIONS))
    star["input_problem"] = "HISTORY_FILE_UNREADABLE"
    rendered = _render_themes(_theme_payload({"*": star}), monkeypatch)
    section = _theme_section(rendered)
    assert "未確認 / INCOMPLETE</span> 全テーマ: 取得状況を確認できません（理由: HISTORY_FILE_UNREADABLE）" in section
    assert "取得状況に欠けがあるもの" not in rendered  # unreadable is not counted as a gap


@pytest.mark.parametrize("themes", [_ABSENT, {}, None, [], "x"])
def test_theme_coverage_absent_or_empty_is_unconfirmed_not_zero(themes, monkeypatch):
    rendered = _render_themes(_theme_payload(themes), monkeypatch)
    section = _theme_section(rendered)
    assert (
        '<span class="codex-status-chip" data-state="unknown">未確認 / UNKNOWN</span> '
        "テーマ別の取得状況: Morning Dataset に記録がありません。欠けがないことを意味しません。"
    ) in section
    assert "0日" not in section and "欠けなし" not in section


def test_theme_incomplete_without_session_list_is_unconfirmed_and_not_counted(monkeypatch):
    broken = _theme_cov({"2026-08-06"})
    del broken["sessions"]
    rendered = _render_themes(_theme_payload({_AI: broken}), monkeypatch)
    li = _theme_li(rendered, "AIデータセンター・電力インフラ")
    assert _visible(li).endswith("取得状況: 未確認")
    assert '未確認 / INVALID</span> <span class="home-freshness-name" style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;"><strong>AIデータセンター・電力インフラ</strong>' in _theme_section(rendered)
    assert "取得状況に欠けがあるもの" not in rendered
    assert "0日" not in rendered


def test_theme_as_of_mismatch_is_unconfirmed(monkeypatch):
    rendered = _render_themes(_theme_payload({_AI: _theme_cov({"2026-08-06"}, as_of="2026-08-10")}), monkeypatch)
    li = _theme_li(rendered, "AIデータセンター・電力インフラ")
    assert _visible(li) == (
        f" {_AI}データの日付: 2026-08-10 ・ 取得状況: 未確認（理由: データの日付が基準日（2026-08-11）と異なるため）"
    )
    assert "未確認 / INCOMPLETE</span>" in _theme_section(rendered)
    assert "取得状況に欠けがあるもの" not in rendered


def test_theme_as_of_mismatch_reason_projection_and_precedence():
    # #1305 (A-2c): the 未確認 row says why; the state stays UNKNOWN (never summed, never "0日").
    behind = _theme_cov({"2026-08-06"}, as_of="2026-08-10")
    same = _theme_cov({"2026-08-06"})
    upstream = {"schema": "market_session_coverage_v1", "status": "UNKNOWN", "as_of": "2026-08-10",
                "unknown_reason": "expected sessions not supplied"}
    dataset = {"as_of": "2026-08-11", "theme_coverage_by_id": {_AI: behind, _ROBOT: same, _DRONE: upstream}}
    themes = {t["id"]: t for t in module.project_theme_coverage(dataset, config_names={})["themes"]}
    assert themes[_AI]["coverage_state"] == "UNKNOWN"
    assert themes[_AI]["missing_sessions"] is None
    assert themes[_AI]["unknown_reason"] == "データの日付が基準日（2026-08-11）と異なるため"
    assert themes[_ROBOT]["unknown_reason"] is None  # a matching row has no reason
    assert themes[_ROBOT]["coverage_state"] == "INCOMPLETE"
    # an upstream UNKNOWN keeps its own reason even when its date differs too
    assert themes[_DRONE]["unknown_reason"] == "expected sessions not supplied"


@pytest.mark.parametrize("dataset_as_of", [None, "", "  "])
def test_theme_as_of_mismatch_without_base_date_says_base_date_unconfirmed(dataset_as_of):
    dataset = {"as_of": dataset_as_of, "theme_coverage_by_id": {_AI: _theme_cov(set())}}
    (theme,) = module.project_theme_coverage(dataset, config_names={})["themes"]
    assert theme["coverage_state"] == "UNKNOWN"
    assert theme["unknown_reason"] == "基準日が未確認のため"


def test_theme_as_of_mismatch_reason_is_on_the_row_and_matching_rows_are_unchanged(monkeypatch):
    payload = _theme_payload({_AI: _theme_cov(set(), as_of="2026-08-10"), _ROBOT: _theme_cov({"2026-08-06"})})
    rendered = _render_themes(payload, monkeypatch)
    ai = _visible(_theme_li(rendered, "AIデータセンター・電力インフラ"))
    assert ai.endswith("取得状況: 未確認（理由: データの日付が基準日（2026-08-11）と異なるため）")
    robot = _visible(_theme_li(rendered, "フィジカルAI・ロボット中核"))
    assert robot.endswith("欠けた営業日 1日（8/6）")
    assert "理由" not in robot
    # the source rows' wording is not touched by the theme reason
    assert "データの日付が基準日" not in rendered.split("テーマ別の取得状況（Money Flow）", 1)[0]
    assert "取得状況に欠けがあるもの" in rendered  # only the matching INCOMPLETE theme is counted


_NAME_UNIT = '<span class="home-freshness-name" style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;">'


def test_source_row_name_and_code_are_one_unit():
    # #1305 (A-2c, ⭐️ミナ PR #1287 P3-1): at 320px the name moves after the chip as a whole.
    payload = freshness_dataset({"portfolio": "STALE", "brand_new_source": "STALE"})
    rendered = module.render_freshness(payload)
    assert (
        f'</span> {_NAME_UNIT}<strong>保有</strong> <span class="codex-evidence__meta">portfolio</span></span>'
        '<p class="codex-evidence__meta"'
    ) in rendered
    assert f"{_NAME_UNIT}<strong>brand_new_source</strong></span><p" in rendered
    # every row name is wrapped: no bare <strong> name right after a chip
    assert "</span> <strong>" not in rendered.split("テーマ別の取得状況", 1)[0]


def test_theme_row_name_and_id_are_one_unit(monkeypatch):
    rendered = _render_themes(_theme_payload({_AI: _theme_cov({"2026-08-06"}), "theme:new-x": _theme_cov(set())}), monkeypatch)
    section = _theme_section(rendered)
    assert (
        f'{_NAME_UNIT}<strong>AIデータセンター・電力インフラ</strong>'
        f' <span class="codex-evidence__meta">{_AI}</span></span><p'
    ) in section
    assert f"{_NAME_UNIT}<strong>theme:new-x</strong></span><p" in section
    assert "</span> <strong>" not in section


def test_theme_without_japanese_name_uses_config_name_then_id(monkeypatch):
    rendered = _render_themes(
        _theme_payload({"theme:gaming": _theme_cov({"2026-08-06"}), "theme:new-x": _theme_cov({"2026-08-06"})}),
        monkeypatch,
    )
    section = _theme_section(rendered)
    assert '<strong>Gaming</strong> <span class="codex-evidence__meta">theme:gaming</span>' in section
    assert "<strong>theme:new-x</strong></span><p" in section  # never blank


def test_theme_config_names_read_only_and_fail_safe(tmp_path):
    names = module._theme_config_names()
    assert names[_AI] == "AI Data Center / Power Infrastructure"
    assert module._theme_config_names(tmp_path / "missing.json") == {}
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    assert module._theme_config_names(bad) == {}


def test_theme_not_yet_due_is_not_counted_as_missing(monkeypatch):
    sessions = ["2026-08-07", "2026-08-10", "2026-08-11", "2026-08-12"]
    cov = _sector_coverage("2026-08-11", sessions, {"2026-08-07", "2026-08-12"})
    assert [s["session"] for s in cov["sessions"] if s["state"] == "NOT_YET_DUE"] == ["2026-08-12"]
    rendered = _render_themes(_theme_payload({_AI: cov}), monkeypatch)
    assert _visible(_theme_li(rendered, "AIデータセンター・電力インフラ")).endswith("欠けた営業日 1日（8/7）")
    assert "8/12" not in rendered and "2026-08-12" not in rendered


def test_count_lines_name_sources_then_themes_with_hoka_and_separate_unconfirmed(monkeypatch):
    unknown = {"schema": "market_session_coverage_v1", "status": "UNKNOWN", "unknown_reason": "r"}
    payload = _theme_payload(
        {_AI: _theme_cov({"2026-08-06"}), _DRONE: _theme_cov({"2026-08-06"}),
         _ROBOT: _theme_cov({"2026-08-07"}), "theme:z": unknown},
        coverage_missing={"2026-08-06"},
    )
    rendered = _render_themes(payload, monkeypatch)
    assert (
        '<p class="home-freshness-coverage-count">取得状況に欠けがあるもの: 4件'
        f"（{_CN}セクター循環、</span>{_CN}AIデータセンター・電力インフラ、</span>"
        f"{_CN}防衛ドローン・小型量産の国内調達</span> {_CN}ほか 1件）</span></p>"
    ) in rendered
    # market has no coverage (NOT_SUPPLIED) + theme:z UNKNOWN
    assert '<p class="home-freshness-coverage-count">取得状況が未確認のもの: 2件</p>' in rendered
    assert "<strong>取得状況" not in rendered  # body weight, not bold
    chips_end = rendered.index("</ul>", rendered.index("home-freshness-summary"))
    assert chips_end < rendered.index("取得状況に欠けがあるもの") < rendered.index("確認が必要なデータ")


def test_count_line_without_hoka_when_three_or_fewer(monkeypatch):
    rendered = _render_themes(_theme_payload({_AI: _theme_cov({"2026-08-06"})}), monkeypatch)
    assert f"取得状況に欠けがあるもの: 1件（{_CN}AIデータセンター・電力インフラ）</span></p>" in rendered


def test_source_incomplete_without_list_is_unconfirmed_not_a_gap():
    """❤️レイ P3-3 (#1272): the row says 未確認, so the count line must agree."""
    rows = [
        {"name": "sector_rotation", "coverage_state": "INCOMPLETE", "missing_sessions": None},
        {"name": "market", "coverage_state": "NOT_SUPPLIED", "missing_sessions": None},
        {"name": "capital", "coverage_state": "COMPLETE", "missing_sessions": []},
        {"name": "events", "coverage_state": "INCOMPLETE", "missing_sessions": ["2026-08-06"]},
    ]
    assert [module._source_coverage_kind(r) for r in rows] == ["UNCONFIRMED", "UNCONFIRMED", "COMPLETE", "GAP"]
    for row in rows[:2]:
        assert module._coverage_phrase(row) == "取得状況: 未確認"


def test_theme_names_and_reasons_are_escaped(monkeypatch):
    monkeypatch.setitem(module.THEME_NAMES_JA, "theme:<x>", "<b>名前</b>")
    unknown = {"schema": "market_session_coverage_v1", "status": "UNKNOWN", "unknown_reason": "<i>r</i>"}
    rendered = _render_themes(_theme_payload({"theme:<x>": _theme_cov({"2026-08-06"}), "theme:y": unknown}), monkeypatch)
    assert "<b>" not in rendered and "<i>" not in rendered
    assert "&lt;b&gt;名前&lt;/b&gt;" in rendered and "&lt;i&gt;r&lt;/i&gt;" in rendered


def test_theme_section_uses_only_existing_state_tokens(monkeypatch):
    unknown = {"schema": "market_session_coverage_v1", "status": "UNKNOWN"}
    rendered = _render_themes(
        _theme_payload({_AI: _theme_cov(set()), _DRONE: _theme_cov({"2026-08-06"}), _ROBOT: unknown}), monkeypatch
    )
    tokens = set(re.findall(r'data-state="([^"]+)"', _theme_section(rendered)))
    assert tokens == {"normal", "challenging", "unknown"}


def test_existing_source_rows_are_unchanged_by_theme_section(monkeypatch):
    payload = _coverage_payload({"2026-08-06"})
    without = _render_with_coverage(payload)
    payload["theme_coverage_by_id"] = {_AI: _theme_cov({"2026-08-06"})}
    with_themes = _render_themes(payload, monkeypatch)
    assert _row_meta_lines(without, "セクター循環") == _row_meta_lines(with_themes, "セクター循環")
    assert _row_meta_lines(without, "市場") == _row_meta_lines(with_themes, "市場")


def test_fact_html_splits_only_a_trailing_parenthetical():
    assert module._fact_html("欠けた営業日 2日（8/6・8/10）") == (
        '欠けた営業日 2日<span style="display:inline-block;">（8/6・8/10）</span>'
    )
    assert module._fact_html("データの日付: 2026-08-11") == (
        'データの日付: <span style="white-space:nowrap;">2026-08-11</span>'
    )
    assert module._fact_html("<b>（x）</b>") == "&lt;b&gt;（x）&lt;/b&gt;"


# #1309 (A-2d, ⭐️ミナ PR #1307 review 6171058472 P3-1): dates never break mid-date at 320px.
_DATE_UNIT = '<span style="white-space:nowrap;">'


def test_date_html_wraps_only_full_dates_and_escapes():
    assert module._date_html("データの日付: 2026-08-11") == f"データの日付: {_DATE_UNIT}2026-08-11</span>"
    assert module._date_html("<b>2026-08-11</b>") == f"&lt;b&gt;{_DATE_UNIT}2026-08-11</span>&lt;/b&gt;"
    # not a YYYY-MM-DD date: left as plain escaped text
    assert module._date_html("12026-08-111 ・ 8/6 ・ 2026-8-1 ・ 未確認") == "12026-08-111 ・ 8/6 ・ 2026-8-1 ・ 未確認"
    assert module._date_html("a & b") == "a &amp; b"


def test_theme_mismatch_reason_date_and_data_date_are_unbroken_units(monkeypatch):
    payload = _theme_payload({_AI: _theme_cov(set(), as_of="2026-08-10"), _ROBOT: _theme_cov({"2026-08-06"})})
    rendered = _render_themes(payload, monkeypatch)
    ai_li = _theme_li(rendered, "AIデータセンター・電力インフラ")
    assert f"データの日付: {_DATE_UNIT}2026-08-10</span>" in ai_li
    assert (
        '取得状況: 未確認<span style="display:inline-block;">'
        f"（理由: データの日付が基準日（{_DATE_UNIT}2026-08-11</span>）と異なるため）</span>"
    ) in ai_li
    # visible wording is unchanged (#1305 text)
    assert _visible(ai_li).endswith("取得状況: 未確認（理由: データの日付が基準日（2026-08-11）と異なるため）")
    robot_li = _theme_li(rendered, "フィジカルAI・ロボット中核")
    assert f"データの日付: {_DATE_UNIT}2026-08-11</span>" in robot_li
    assert _visible(robot_li).endswith("欠けた営業日 1日（8/6）")
    # the read model keeps plain text (no markup in the data)
    themes = {t["id"]: t for t in module.project_theme_coverage(payload, config_names={})["themes"]}
    assert "<" not in themes[_AI]["unknown_reason"]


def test_source_row_data_date_is_an_unbroken_unit_and_wording_unchanged():
    rendered = module.render_freshness(freshness_dataset({"market": "OK", "portfolio": "STALE"}))
    sources = rendered.split("テーマ別の取得状況", 1)[0]
    assert f"データの日付: {_DATE_UNIT}2026-08-01</span>" in sources
    assert "データの日付: 2026-08-01" in _visible(sources)
    # every date in a row's fact line is inside a no-wrap unit (none left bare)
    fact_lines = re.findall(r'<p class="codex-evidence__meta" style="margin:\.15rem 0 0;">(.*?)</p>', sources)
    assert fact_lines
    for line in fact_lines:
        assert re.search(r"(?<![>\d])\d{4}-\d{2}-\d{2}(?!\d)", line) is None, line


def test_all_themes_row_reason_date_is_a_unit_and_stays_escaped():
    theme = {"all_themes": True, "coverage_state": "UNKNOWN", "raw_status": "UNKNOWN",
             "unknown_reason": "<script>x</script> 2026-08-11 時点"}
    row = module._theme_row(theme)
    assert "<script>" not in row
    assert f"&lt;script&gt;x&lt;/script&gt; {_DATE_UNIT}2026-08-11</span> 時点" in row
    assert _visible(row).endswith("全テーマ: 取得状況を確認できません（理由: <script>x</script> 2026-08-11 時点）")


def test_disclosure_dates_are_units_and_wording_unchanged(monkeypatch):
    payload = _theme_payload({_AI: _theme_cov({"2026-08-06", "2026-08-10"})})
    rendered = _render_themes(payload, monkeypatch)
    disclosure = rendered.split("上流の理由（原文）を見る", 1)[1]
    assert (
        f"欠けた営業日: {_DATE_UNIT}2026-08-06</span>、{_DATE_UNIT}2026-08-10</span>"
    ) in disclosure
    assert f"AIデータセンター・電力インフラ（{_AI}）: 欠けた営業日: 2026-08-06、2026-08-10" in _visible(disclosure)


def test_generated_at_dates_are_unbroken_units_including_the_utc_original():
    # #1309 follow-up (⭐️ミナ PR #1310 review 6180745716 P3-1, 🎐リン 7397332739):
    # the 生成時刻 line also keeps each YYYY-MM-DD (JST and the UTC original in
    # parentheses) as one no-wrap unit at 390px; wording is unchanged.
    rendered = module.render_freshness(freshness_dataset({"market": "OK"}))
    assert (
        f"生成時刻: <strong>{_DATE_UNIT}2026-08-11</span> 08:47 JST"
        f"（{_DATE_UNIT}2026-08-10</span>T23:47:33+00:00）</strong>"
    ) in rendered
    assert "生成時刻: 2026-08-11 08:47 JST（2026-08-10T23:47:33+00:00）" in _visible(rendered)
    line = rendered.split("生成時刻: <strong>", 1)[1].split("</strong>", 1)[0]
    assert re.search(r"(?<![>\d])\d{4}-\d{2}-\d{2}(?!\d)", line) is None, line


# #1321 (#1143 A-2e, ⭐️ミナ PR #1310 review 6180745716 P3-2, ❤️レイ review
# 6171829875 P3-1): every other Home date line (as of:, 表示中:, Dataset as of:,
# Portfolio as of:, 期待営業日, market reasons) keeps each YYYY-MM-DD as one
# no-wrap unit. Wording, counts, states and order are unchanged.
_BARE_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")


def _bare_dates(rendered: str) -> list[str]:
    """Dates left in visible text after removing the no-wrap units."""
    without_units = re.sub(
        r'<span style="white-space:nowrap;">\d{4}-\d{2}-\d{2}</span>', "", rendered
    )
    return _BARE_DATE.findall(html.unescape(re.sub(r"<[^>]+>", "", without_units)))


def _dated_home_dataset(*, portfolio_status: str = "OK") -> dict:
    payload = portfolio_dataset(status=portfolio_status)
    payload["generated_at"] = "2026-08-10T23:47:33+00:00"
    payload["source_status"][0] = {
        "name": "market", "status": "PARTIAL", "as_of": "2026-08-11",
        "reason": "stale series: nikkei225 (2026-08-10 < expected 2026-08-11)",
    }
    payload["warnings"] = ["market partial: nikkei225 (2026-08-10 < expected 2026-08-11)"]
    return payload


@pytest.mark.parametrize("portfolio_status", ["OK", "STALE"])
def test_home_status_section_has_no_bare_date_when_current(portfolio_status):
    rendered = module.render_status_section(
        _dated_home_dataset(portfolio_status=portfolio_status), expected_as_of=date(2026, 8, 11)
    )
    assert _bare_dates(rendered) == []
    visible = _visible(rendered)
    assert "データの時点: 2026-08-11 / そろった情報源: 6 / 8" in visible
    assert "as of: 2026-08-11" in visible
    assert "stale series: nikkei225 (2026-08-10 < expected 2026-08-11)" in visible
    assert "market partial: nikkei225 (2026-08-10 < expected 2026-08-11)" in visible
    assert "as of: 2026-08-10 / source: canonical sector-history.jsonl" in visible
    assert "観測日（基準日）: 2026-08-11" in visible
    assert (
        f"データの時点: {_DATE_UNIT}2026-08-11</span> / そろった情報源: 6 / 8"
    ) in rendered
    assert (
        f"nikkei225 ({_DATE_UNIT}2026-08-10</span> &lt; expected {_DATE_UNIT}2026-08-11</span>)"
    ) in rendered
    portfolio_as_of = "2026-08-12" if portfolio_status == "OK" else "2026-08-01"
    assert f"保有の基準日: {_DATE_UNIT}{portfolio_as_of}</span>" in rendered
    assert f"保有の基準日: {portfolio_as_of}" in visible


def test_home_status_section_has_no_bare_date_when_not_generated_today():
    rendered = module.render_status_section(
        _dated_home_dataset(), expected_as_of=date(2026, 8, 12)
    )
    assert "NOT_GENERATED_TODAY" in rendered
    assert _bare_dates(rendered) == []
    assert (
        f"表示中: {_DATE_UNIT}2026-08-11</span> / 期待営業日: {_DATE_UNIT}2026-08-12</span>"
    ) in rendered
    assert "表示中: 2026-08-11 / 期待営業日: 2026-08-12" in _visible(rendered)


def test_home_status_section_invalid_dataset_date_keeps_expected_date_unit():
    payload = _dated_home_dataset()
    payload["as_of"] = "2026-8-11"
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 12))
    assert "DATASET_DATE_INVALID" in rendered
    assert _bare_dates(rendered) == []
    # the invalid value is shown verbatim (not a full date, so not wrapped)
    assert f"表示値: 2026-8-11 / 期待営業日: {_DATE_UNIT}2026-08-12</span>" in rendered


def test_home_unavailable_sector_and_portfolio_reasons_keep_dates_as_units():
    payload = _dated_home_dataset()
    payload["source_status"][1] = {
        "name": "sector_rotation", "status": "MISSING", "as_of": None,
        "reason": "<b>no snapshot</b> after 2026-08-09",
    }
    payload["source_status"] = [s for s in payload["source_status"] if s["name"] != "portfolio"]
    payload.pop("portfolio")
    rendered = module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    assert _bare_dates(rendered) == []
    assert "<b>no snapshot</b>" not in rendered
    assert f"&lt;b&gt;no snapshot&lt;/b&gt; after {_DATE_UNIT}2026-08-09</span>" in rendered
    assert "保有の取得元: 取得できません / MISSING / 基準日: 時点不明" in rendered


def test_home_date_lines_keep_read_model_plain():
    payload = _dated_home_dataset()
    before = deepcopy(payload)
    module.render_status_section(payload, expected_as_of=date(2026, 8, 11))
    assert payload == before


def _caveat_paragraphs(rendered: str) -> list[str]:
    return re.findall(r'<p class="home-heatmap-note home-heatmap-caveat">(.*?)</p>', rendered, flags=re.DOTALL)


def test_heatmap_states_sector_state_predictive_validity_is_unverified():
    # #1538 (#1466 S2): say that the link between the state and later price moves
    # is still under verification, right after the COLD explanation.
    assert module.SECTOR_STATE_CAVEAT == (
        "業種の状態は、いまの資金の動きを示す指標です。"
        "その後の値動きとの関係は検証中で、まだ判断できません（記録の集計と限界: #1466）。"
    )
    rendered = module.render_sector_heatmap(dataset())
    assert _cells(rendered)
    paragraphs = _caveat_paragraphs(rendered)
    assert len(paragraphs) == 1
    assert html.unescape(re.sub(r"<[^>]+>", "", paragraphs[0])) == module.SECTOR_STATE_CAVEAT
    assert (
        '<a href="https://github.com/sadouninc/Sado-Investment-Lab/issues/1466">#1466</a>'
        in paragraphs[0]
    )
    # Placed directly after the COLD explanation note and before the status alert.
    note_at = rendered.index('<p class="home-heatmap-note">')
    caveat_at = rendered.index('<p class="home-heatmap-note home-heatmap-caveat">')
    alert_at = rendered.index('<div class="codex-alert"')
    assert note_at < caveat_at < alert_at
    between = rendered[note_at:caveat_at]
    assert between.count("<p") == 1
    # Existing wording stays.
    assert module.SECTOR_COLD_EXPLANATION in rendered
    assert "ホームでは独自の点数・順位付けや売買の判断は出しません。" in rendered


def test_heatmap_caveat_is_hidden_when_sector_states_are_not_shown():
    missing = dataset()
    missing["source_status"][1] = {"name": "sector_rotation", "status": "MISSING"}
    stale = dataset()
    stale["source_status"][1]["status"] = "STALE"
    mismatch = dataset()
    mismatch["sector_rotation"]["as_of"] = "2026-08-07"
    for payload, freshness in (
        (missing, "CURRENT"),
        (stale, "CURRENT"),
        (mismatch, "CURRENT"),
        (dataset(), "NOT_GENERATED_TODAY"),
        (dataset(), "UNVERIFIED"),
    ):
        rendered = module.render_sector_heatmap(payload, dataset_freshness=freshness)
        assert not _cells(rendered)
        assert not _caveat_paragraphs(rendered)
        assert module.SECTOR_STATE_CAVEAT_LEAD not in rendered
        assert "issues/1466" not in rendered


# --- #1619 (A-2g): upstream-OK rows with missing business days stay outside the fold ---

_OK_GAP_HEADING = "上流は正常（OK）だが、営業日に欠けがあるデータ"
# #1621 (A-2h): the heading is rendered as two keep-all phrases (⭐️ミナ D-P4-4)
_OK_GAP_LEAD, _OK_GAP_TAIL = "上流は正常（OK）だが、", "営業日に欠けがあるデータ"


def _ok_gap_heading_html(count: int) -> str:
    return f"<p><strong>{_CN}{_OK_GAP_LEAD}</span>{_CN}{_OK_GAP_TAIL}（{count}件）</span></strong></p>"


def _ok_gap_payload():
    """market OK (coverage not supplied), portfolio STALE, sector_rotation OK + GAP, investor_dna OK + COMPLETE."""
    sessions = ["2026-08-05", "2026-08-06", "2026-08-07", "2026-08-10", "2026-08-11"]
    payload = freshness_dataset(
        {"market": "OK", "portfolio": "STALE", "sector_rotation": "OK", "investor_dna": "OK"}
    )
    payload["coverage_by_source"] = {
        "sector_rotation": _sector_coverage("2026-08-11", sessions, {"2026-08-06"}),
        "investor_dna": _sector_coverage("2026-08-11", sessions, set()),
    }
    return payload


def _split_fold(rendered: str) -> tuple[str, str]:
    outside, folded = re.split(r"正常なデータ（\d+件）を見る", rendered, maxsplit=1)
    return outside, folded


def test_ok_row_with_missing_days_is_listed_outside_the_fold():
    rendered = _render_with_coverage(_ok_gap_payload())
    outside, folded = _split_fold(rendered)
    # (a) the OK + GAP row is outside the fold, under its own heading, and not inside it
    assert _ok_gap_heading_html(1) in outside
    gap_list = outside.split(_ok_gap_heading_html(1), 1)[1]
    assert "<strong>セクター循環</strong>" in gap_list
    assert "欠けた営業日 1日（8/6）" in gap_list
    assert "<strong>セクター循環</strong>" not in folded
    # placed after 確認が必要なデータ and before the theme section / fold
    assert outside.index("確認が必要なデータ（1件）") < outside.index(_ok_gap_heading_html(1))
    # the row keeps its upstream OK chip (status is not rewritten)
    assert '<span class="codex-status-chip" data-state="normal">正常 / OK</span>' in gap_list.split("</li>", 1)[0]


def test_fold_count_excludes_rows_moved_outside_but_chips_do_not_change():
    rendered = _render_with_coverage(_ok_gap_payload())
    # (b) 3 upstream-OK rows, 1 moved outside -> the fold says 2
    assert "正常なデータ（2件）を見る" in rendered
    # (c) chip counts still follow upstream source_status
    assert _summary_counts(rendered) == {"鮮度不足": 1, "正常": 3}


def test_ok_rows_with_unconfirmed_coverage_stay_in_the_fold(monkeypatch):
    original = module.project_freshness

    def projection_with_unlisted_incomplete(dataset, **kwargs):
        projected = original(dataset, **kwargs)
        for row in projected["sources"]:
            if row["name"] == "sector_rotation":
                row["coverage_state"] = "INCOMPLETE"
                row["missing_sessions"] = None  # INCOMPLETE without a list = 未確認, not a gap
        return projected

    monkeypatch.setattr(module, "project_freshness", projection_with_unlisted_incomplete)
    rendered = _render_with_coverage(_ok_gap_payload())
    outside, folded = _split_fold(rendered)
    # (d) NOT_SUPPLIED (market) and INCOMPLETE-without-list (sector_rotation) stay folded
    assert "<strong>市場</strong>" in folded and "<strong>市場</strong>" not in outside
    assert "<strong>セクター循環</strong>" in folded and "<strong>セクター循環</strong>" not in outside
    assert "正常なデータ（3件）を見る" in rendered
    # (e) no OK + GAP row -> no new heading
    assert _OK_GAP_HEADING not in _visible(rendered) and _OK_GAP_TAIL not in rendered


def test_no_ok_gap_rows_means_no_new_heading():
    payload = _coverage_payload(set())
    rendered = _render_with_coverage(payload)
    # (e)
    assert _OK_GAP_HEADING not in _visible(rendered) and _OK_GAP_TAIL not in rendered
    assert "正常なデータ（2件）を見る" in rendered


def test_ok_gap_heading_phrases_are_keep_all_units_and_text_is_unchanged():
    rendered = _render_with_coverage(_ok_gap_payload())
    outside, _ = _split_fold(rendered)
    heading = _ok_gap_heading_html(1)
    # (a) each of the two phrases is its own keep-all unit, inside the unchanged <strong>
    assert heading in outside
    assert outside.count(heading) == 1
    # (b) read as text, the heading is exactly what it was before #1621 (count included)
    paragraphs = [p for p in re.findall(r"<p>(.*?)</p>", outside) if _OK_GAP_TAIL in p]
    assert len(paragraphs) == 1
    assert _visible(paragraphs[0]) == f"{_OK_GAP_HEADING}（1件）"
    # the other headings are untouched (no keep-all wrapper on 確認が必要なデータ)
    assert "<p><strong>確認が必要なデータ（1件）</strong></p>" in outside


def test_count_line_names_are_keep_all_units_and_stay_escaped(monkeypatch):
    monkeypatch.setitem(module.THEME_NAMES_JA, "theme:<x>", "<b>名前</b>&")
    rendered = _render_themes(
        _theme_payload({"theme:<x>": _theme_cov({"2026-08-06"}), _AI: _theme_cov({"2026-08-06"})},
                       coverage_missing={"2026-08-06"}),
        monkeypatch,
    )
    line = rendered.split('<p class="home-freshness-coverage-count">', 1)[1].split("</p>", 1)[0]
    # (f) every name is wrapped; wording, order (sources, then themes) and count are unchanged
    assert line.startswith(f"取得状況に欠けがあるもの: 3件（{_CN}セクター循環、</span>")
    assert f"{_CN}&lt;b&gt;名前&lt;/b&gt;&amp;、</span>" in line
    assert f"{_CN}AIデータセンター・電力インフラ）</span>" in line
    assert line.count(_CN) == 3 and line.endswith("）</span>")
    assert "<b>" not in rendered


def test_named_count_wraps_each_shown_name_and_keeps_the_hoka_rule():
    html_text = module._named_count("取得状況に欠けがあるもの", ["a<b", "c", "d", "e", "f"])
    assert html_text == (
        f"取得状況に欠けがあるもの: 5件（{_CN}a&lt;b、</span>{_CN}c、</span>{_CN}d</span> {_CN}ほか 2件）</span>"
    )
    assert module._named_count("取得状況に欠けがあるもの", []) == "取得状況に欠けがあるもの: 0件"


# #1932: on a JST market holiday the morning generator still stamps the
# calendar date, so the window [latest business day, today] is today's data.
@pytest.mark.parametrize(
    ("today", "as_of", "expected_freshness"),
    [
        (date(2026, 12, 31), "2026-12-31", "CURRENT"),
        (date(2027, 1, 3), "2027-01-03", "CURRENT"),
        (date(2027, 1, 3), "2026-12-30", "CURRENT"),
        (date(2026, 12, 31), "2027-01-01", "DATASET_DATE_INVALID"),
        (date(2027, 1, 4), "2026-12-31", "NOT_GENERATED_TODAY"),
        (date(2027, 1, 4), "2027-01-05", "DATASET_DATE_INVALID"),
        (date(2026, 12, 31), "2026-12-29", "NOT_GENERATED_TODAY"),
        (date(2026, 12, 31), "not-a-date", "DATASET_DATE_INVALID"),
    ],
)
def test_morning_freshness_accepts_calendar_date_on_market_holiday(today, as_of, expected_freshness):
    expected = module.expected_jst_business_date(
        datetime.combine(today, datetime.min.time()).replace(tzinfo=module.ZoneInfo("Asia/Tokyo"))
    )
    assert module.morning_freshness(as_of, expected_as_of=expected, today=today) == expected_freshness


def test_morning_freshness_without_today_keeps_business_day_rule():
    assert module.morning_freshness("2026-12-31", expected_as_of=date(2026, 12, 30)) == "DATASET_DATE_INVALID"


def _year_end_payload(as_of: str) -> dict:
    payload = dataset()
    payload["as_of"] = as_of
    payload["source_status"][0]["as_of"] = "2026-12-30"
    payload["source_status"][1]["as_of"] = "2026-12-30"
    payload["sector_rotation"]["as_of"] = "2026-12-30"
    return payload


def test_home_status_on_year_end_holiday_treats_calendar_date_as_current():
    rendered = module.render_status_section(_year_end_payload("2026-12-31"), today=date(2026, 12, 31))
    assert "DATASET_DATE_INVALID" not in rendered
    assert "NOT_GENERATED_TODAY" not in rendered
    assert "Morning Dataset: " in rendered
    # Sector date check is unchanged: 12/30 is the prior business day of 12/31.
    assert "WARMING 1件 / INFLOW 1件" in rendered


def test_home_status_on_holiday_rejects_future_as_of():
    rendered = module.render_status_section(_year_end_payload("2027-01-01"), today=date(2026, 12, 31))
    assert "DATASET_DATE_INVALID" in rendered
    assert "期待営業日: " in rendered


def test_home_status_on_business_day_after_holiday_needs_new_dataset():
    rendered = module.render_status_section(_year_end_payload("2026-12-31"), today=date(2027, 1, 4))
    assert "NOT_GENERATED_TODAY" in rendered


# #1937: on a holiday / weekend the CURRENT card says so in one Japanese line,
# with the prior business day, and states the morning data date when it is
# older than today. Business days and strict calls (no ``today``) are unchanged.
_HOLIDAY_NOTE = "今日は東証の休場日です。市場のデータは前の営業日（"


def _weekend_payload(as_of: str) -> dict:
    payload = dataset()
    payload["as_of"] = as_of
    payload["source_status"][0]["as_of"] = "2027-01-08"
    payload["source_status"][1]["as_of"] = "2027-01-07"
    payload["sector_rotation"]["as_of"] = "2027-01-07"
    return payload


def test_home_status_on_saturday_is_current_with_holiday_note():
    rendered = module.render_status_section(_weekend_payload("2027-01-09"), today=date(2027, 1, 9))
    visible = _visible(rendered)
    assert "Morning Dataset: " in rendered
    assert "DATASET_DATE_INVALID" not in rendered
    assert "今日は東証の休場日です。市場のデータは前の営業日（2027-01-08）の確定値です。" in visible
    assert f"前の営業日（{_DATE_UNIT}2027-01-08</span>）" in rendered
    assert "時点のものです" not in visible
    assert _bare_dates(rendered) == []


def test_home_status_on_sunday_with_older_morning_data_states_its_date():
    rendered = module.render_status_section(_weekend_payload("2027-01-08"), today=date(2027, 1, 10))
    visible = _visible(rendered)
    assert "Morning Dataset: " in rendered
    assert "今日は東証の休場日です。市場のデータは前の営業日（2027-01-08）の確定値です。" in visible
    assert "朝のデータは 2027-01-08 時点のものです。" in visible
    assert _bare_dates(rendered) == []


def test_home_status_on_year_end_holiday_has_note_and_keeps_state():
    rendered = module.render_status_section(_year_end_payload("2026-12-31"), today=date(2026, 12, 31))
    visible = _visible(rendered)
    assert "今日は東証の休場日です。市場のデータは前の営業日（2026-12-30）の確定値です。" in visible
    assert "時点のものです" not in visible
    assert "WARMING 1件 / INFLOW 1件" in rendered


def test_home_status_on_business_day_has_no_holiday_note():
    rendered = module.render_status_section(_weekend_payload("2027-01-08"), today=date(2027, 1, 8))
    assert "Morning Dataset: " in rendered
    assert _HOLIDAY_NOTE not in _visible(rendered)
    assert "時点のものです" not in _visible(rendered)


def test_home_status_without_today_has_no_holiday_note():
    rendered = module.render_status_section(dataset(), expected_as_of=date(2026, 8, 11))
    assert "Morning Dataset: " in rendered
    assert _HOLIDAY_NOTE not in _visible(rendered)


def test_home_status_on_holiday_future_as_of_stays_invalid_without_note():
    rendered = module.render_status_section(_weekend_payload("2027-01-10"), today=date(2027, 1, 9))
    assert "DATASET_DATE_INVALID" in rendered
    assert _HOLIDAY_NOTE not in _visible(rendered)


def test_home_status_after_weekend_on_business_day_without_new_data_has_no_note():
    rendered = module.render_status_section(_weekend_payload("2027-01-09"), today=date(2027, 1, 12))
    assert "NOT_GENERATED_TODAY" in rendered
    assert _HOLIDAY_NOTE not in _visible(rendered)
