from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / ".github" / "pages" / "scenario_delta.py"
spec = importlib.util.spec_from_file_location("scenario_delta", MODULE_PATH)
assert spec and spec.loader
scenario_delta = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = scenario_delta
spec.loader.exec_module(scenario_delta)

ScenarioSnapshot = scenario_delta.ScenarioSnapshot
build_scenario_delta = scenario_delta.build_scenario_delta


def test_previous_snapshot_is_not_mutated() -> None:
    previous = ScenarioSnapshot("Base", eps=100.0, price=1000.0, forward_per=10.0, premise="前回前提")
    current = ScenarioSnapshot("Bull", eps=120.0, price=1500.0, forward_per=12.5, premise="現在前提")
    before = copy.deepcopy(previous)

    result = build_scenario_delta(previous, current)

    assert previous == before
    assert result.previous == before
    assert result.current == current


def test_business_improves_but_price_runs_ahead() -> None:
    previous = ScenarioSnapshot("Base", eps=100.0, price=1000.0, forward_per=10.0)
    current = ScenarioSnapshot("Bull", eps=120.0, price=1500.0, forward_per=12.5)

    result = build_scenario_delta(previous, current)

    assert result.earnings_direction == "IMPROVED"
    assert result.price_direction == "IMPROVED"
    assert result.valuation_direction == "NARROWED"
    assert result.scenario_transition == "Base→Bull"
    assert "業績見通しは改善" in result.summary_ja
    assert "割安余地は縮小" in result.summary_ja


def test_lower_forward_per_expands_valuation_headroom() -> None:
    previous = ScenarioSnapshot("Base", eps=100.0, price=1200.0, forward_per=12.0)
    current = ScenarioSnapshot("Base", eps=120.0, price=1200.0, forward_per=10.0)

    result = build_scenario_delta(previous, current)

    assert result.earnings_direction == "IMPROVED"
    assert result.price_direction == "UNCHANGED"
    assert result.valuation_direction == "EXPANDED"
    assert result.scenario_transition == "Base維持"


def test_missing_values_fail_closed_as_unknown() -> None:
    previous = ScenarioSnapshot("Base", eps=100.0, price=1000.0, forward_per=10.0)
    current = ScenarioSnapshot("UNKNOWN", eps=None, price=1100.0, forward_per=None)

    result = build_scenario_delta(previous, current)

    assert result.earnings_direction == "UNKNOWN"
    assert result.price_direction == "IMPROVED"
    assert result.valuation_direction == "UNKNOWN"
    assert result.scenario_transition == "UNKNOWN"
    assert result.summary_ja == "前回との差分を確定するための情報が不足しています。"


def test_summary_ja_branches_are_japanese_without_english_terms() -> None:
    # #1616 (#1336 D5, ❤️レイ PR #1615 P3-1, ⭐️ミナ D-P4-1 / D-P3-2): the four
    # non-UNKNOWN summaries use 割安余地 / 割安度 instead of "valuation". The
    # branch conditions themselves are unchanged.
    summary = scenario_delta._summary_ja
    cases = {
        ("IMPROVED", "IMPROVED", "NARROWED"): "業績見通しは改善しましたが、株価上昇が大きく、割安余地は縮小しています。",
        ("IMPROVED", "UNCHANGED", "EXPANDED"): "業績見通しが改善し、割安余地も拡大しています。",
        ("DETERIORATED", "UNCHANGED", "NARROWED"): "業績見通しが悪化し、割安余地も縮小しています。",
        ("UNCHANGED", "UNCHANGED", "UNCHANGED"): "前回判断からの業績・株価・割安度の変化を確認してください。",
    }
    for (earnings, price, valuation), expected in cases.items():
        text = summary(earnings, price, valuation)
        assert text == expected
        assert not any("a" <= ch.lower() <= "z" for ch in text), text
        assert "valuation" not in text


def test_real_snapshot_branches_still_select_the_same_summary() -> None:
    # The branch chosen for a given snapshot pair is unchanged; only the wording moved.
    narrowed = build_scenario_delta(
        ScenarioSnapshot("Base", eps=100.0, price=1000.0, forward_per=10.0),
        ScenarioSnapshot("Bull", eps=120.0, price=1500.0, forward_per=12.5),
    )
    assert narrowed.summary_ja == "業績見通しは改善しましたが、株価上昇が大きく、割安余地は縮小しています。"
    expanded = build_scenario_delta(
        ScenarioSnapshot("Base", eps=100.0, price=1200.0, forward_per=12.0),
        ScenarioSnapshot("Base", eps=120.0, price=1200.0, forward_per=10.0),
    )
    assert expanded.summary_ja == "業績見通しが改善し、割安余地も拡大しています。"
