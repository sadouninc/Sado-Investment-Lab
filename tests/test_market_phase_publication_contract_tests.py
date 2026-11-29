"""Market Phase ページ公開: placeholder と「実データ未取得」を区別する回帰テスト（#1099）。

背景:
    ``.github/pages/test_build_site.py::test_market_phase_report_is_published`` は、
    git-ignored の生成物 ``data/generated/public/market-phase/ai-semiconductor.json`` が
    無い素の checkout では placeholder ページになり失敗する（CI は先に
    ``scripts.market_phase.pipeline`` を実行するので通る）。

このテストで固定すること（既存コードの挙動のみ。build・pipeline・診断は変更しない）:
    1. 生成物が無いとき（未生成）だけ placeholder になり、分析セクションは出ない。
    2. 生成物はあるが価格を1件も取れなかったとき（実データ未取得）は placeholder ではない。
       見出しの有無では区別できず、区別の手がかりは ``data_quality.included == 0`` /
       除外理由 ``price_file_missing`` と画面の「0 分析対象」である。
    3. 一部だけ取れたときは、取れた件数がそのまま「分析対象」に出る。
    4. 履歴日数の境界（20行は除外、21行は採用）。

すべて合成 fixture（tmp_path）で実行し、リポジトリの価格・生成物には触れない。
"""
from __future__ import annotations

import csv
from datetime import date, timedelta
import importlib.util
import json
from pathlib import Path
import sys

import pytest

from scripts.market_phase import pipeline
from scripts.market_phase_publication_diagnostics import (
    EXPECTED_PAGE_MARKERS,
    PLACEHOLDER_MARKER,
    diagnose,
)

ROOT = Path(__file__).resolve().parents[1]
ANALYSIS_SECTIONS = tuple(m for m in EXPECTED_PAGE_MARKERS if m != "Sado Market Phase Analyzer")
PAGE_PARTS = ("research", "market-phase", "ai-semiconductor", "index.md")


def _metric(value: int, label: str) -> str:
    return f"<div><strong>{value}</strong><span>{label}</span></div>"


@pytest.fixture()
def build_site(tmp_path, monkeypatch):
    path = ROOT / ".github" / "pages" / "build_site.py"
    spec = importlib.util.spec_from_file_location("build_site", path)
    if spec is None or spec.loader is None:
        pytest.fail(f"build_site.py を読み込めない: {path}")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SITE", tmp_path / "site")
    monkeypatch.setattr(module, "MARKET_PHASE_DATA", tmp_path / "generated" / "ai-semiconductor.json")
    return module


def _universe(tmp_path: Path, codes: tuple[str, ...]) -> Path:
    path = tmp_path / "universe.json"
    path.write_text(json.dumps({
        "id": "synthetic",
        "name": "Synthetic",
        "symbols": [{"code": code, "group": f"G{i % 2}"} for i, code in enumerate(codes)],
    }), encoding="utf-8")
    return path


def _prices(tmp_path: Path, rows_by_code: dict[str, int]) -> Path:
    prices = tmp_path / "prices"
    prices.mkdir(exist_ok=True)
    start = date(2099, 1, 1)
    for n, (code, rows) in enumerate(rows_by_code.items()):
        with (prices / f"{code}.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Date", "Close"])
            for i in range(rows):
                # 決定的な合成値（銘柄ごとに異なる小さな周期変動）。
                writer.writerow([(start + timedelta(days=i)).isoformat(), 100 + i + ((i * (n + 3)) % 5)])
    return prices


def _publish(build_site, report: dict | None) -> str:
    if report is not None:
        build_site.MARKET_PHASE_DATA.parent.mkdir(parents=True, exist_ok=True)
        build_site.MARKET_PHASE_DATA.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    build_site.build_market_phase()
    return build_site.SITE.joinpath(*PAGE_PARTS).read_text(encoding="utf-8")


def test_artifact_absent_is_the_only_placeholder_case(build_site):
    page = _publish(build_site, None)

    assert PLACEHOLDER_MARKER in page
    for section in ANALYSIS_SECTIONS:
        assert section not in page
    # 未生成では「分析対象」の件数そのものが出ない（0件と表示しない）。
    assert "分析対象" not in page
    r = diagnose(artifact_text=None, page_text=page)
    assert (r["primary"], r["artifact_state"], r["page_state"]) == ("ARTIFACT_NOT_GENERATED", "absent", "placeholder")


def test_no_prices_fetched_is_not_a_placeholder_and_shows_zero(build_site, tmp_path):
    codes = ("AAA", "BBB", "CCC")
    prices = tmp_path / "prices"
    prices.mkdir()
    report = pipeline.build_report(_universe(tmp_path, codes), prices)

    # 実データ未取得の手がかりは生成物の data_quality にある。
    quality = report["data_quality"]
    assert quality["included"] == 0
    assert quality["symbols"] == {}
    assert [(row["code"], row["reason"]) for row in quality["excluded"]] == [
        (code, "price_file_missing") for code in codes
    ]
    assert report["symbols"] == [] and report["clusters"] == {}

    page = _publish(build_site, report)
    assert PLACEHOLDER_MARKER not in page
    # 見出しは揃う（= 見出しの有無だけでは実データ未取得を区別できない）。
    for marker in EXPECTED_PAGE_MARKERS:
        assert marker in page
    # 画面上の区別は「0 分析対象」と候補数。
    assert _metric(0, "分析対象") in page
    assert _metric(len(codes), "候補銘柄") in page
    assert _metric(0, "自動クラスタ") in page
    r = diagnose(artifact_text=build_site.MARKET_PHASE_DATA.read_text(encoding="utf-8"), page_text=page)
    assert r["page_state"] != "placeholder"
    assert r["artifact_state"] == "valid"


def test_partial_fetch_counts_only_symbols_with_prices(build_site, tmp_path):
    codes = ("AAA", "BBB", "CCC")
    prices = _prices(tmp_path, {"AAA": 30, "BBB": 30})
    report = pipeline.build_report(_universe(tmp_path, codes), prices)

    quality = report["data_quality"]
    assert quality["included"] == 2
    assert sorted(quality["symbols"]) == ["AAA", "BBB"]
    assert quality["excluded"] == [{"code": "CCC", "reason": "price_file_missing"}]

    page = _publish(build_site, report)
    assert PLACEHOLDER_MARKER not in page
    assert _metric(2, "分析対象") in page
    assert _metric(3, "候補銘柄") in page


@pytest.mark.parametrize("rows, included", [(20, 0), (21, 1)])
def test_history_length_boundary(build_site, tmp_path, rows, included):
    report = pipeline.build_report(_universe(tmp_path, ("AAA",)), _prices(tmp_path, {"AAA": rows}))

    quality = report["data_quality"]
    assert quality["included"] == included
    if included:
        assert quality["excluded"] == []
        assert quality["symbols"]["AAA"]["rows"] == rows
    else:
        assert quality["excluded"] == [{"code": "AAA", "reason": "insufficient_history", "rows": rows}]
    page = _publish(build_site, report)
    assert PLACEHOLDER_MARKER not in page
    assert _metric(included, "分析対象") in page


def test_regenerating_over_existing_artifact_replaces_the_placeholder(build_site, tmp_path):
    # 同じ出力先で「未生成 → 生成」の順に build すると placeholder が残らない。
    first = _publish(build_site, None)
    report = pipeline.build_report(_universe(tmp_path, ("AAA",)), _prices(tmp_path, {"AAA": 25}))
    second = _publish(build_site, report)

    assert PLACEHOLDER_MARKER in first
    assert PLACEHOLDER_MARKER not in second
    assert _metric(1, "分析対象") in second
