"""#1244: morning watchlist derived from holdings, margin positions and candidates.

担当: ♦️ソラ

Synthetic fixtures only. Rows = holdings ∪ margin positions ∪ candidates (Owner Picks
included), one row per security with every reason and the observation date of each input.
The source as_of is the oldest input; old inputs give STALE (age_days / limit), missing
inputs give PARTIAL, no input gives MISSING. No money fields are published.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from scripts.morning_dataset.providers.watchlist import DerivedWatchlistProvider

TODAY = date(2026, 12, 2)
MONEY_KEYS = {"avg_open_price", "unrealized_pnl", "cash", "buying_power", "margin_deposit", "market_value",
              "maintenance_ratio", "restraints", "price", "amount"}


def holdings(as_of="2026-12-01", positions=None) -> dict:
    return {"schema_version": "1", "as_of": as_of, "positions": positions if positions is not None else [
        {"security_code": "6622", "security_name": "ダイヘン", "position_type": "cash", "quantity": "200",
         "avg_open_price": "5000", "unrealized_pnl": "12345"},
        {"security_code": "1321", "security_name": "日経225連動型上場投信", "position_type": "cash", "quantity": "5"},
        {"security_code": "7011", "security_name": "三菱重工業", "position_type": "margin_long", "quantity": "100"},
    ]}


def margin(observed_at="2026-12-01T08:03:00+09:00", positions=None) -> dict:
    return {"kind": "margin_positions_public_projection", "observed_at": observed_at,
            "positions": positions if positions is not None else [
                {"security_code": "6622", "security_name": "ダイヘン", "side": "BUY", "quantity": 100,
                 "repayment_deadline": "2027-01-14", "avg_open_price": "5100", "unrealized_pnl": "-300"},
                {"security_code": "5803", "security_name": "フジクラ", "side": "SELL", "quantity": 100},
            ]}


def candidates(as_of="2026-12-02", ranked=None, picks=None) -> dict:
    return {"as_of": as_of,
            "owner_picks": picks if picks is not None else [
                {"security_code": "6232", "company_name": "ACSL", "owner_pick": True}],
            "ranked_candidates": ranked if ranked is not None else [
                {"security_code": "6232", "company_name": "ACSL", "owner_pick": True,
                 "candidate_sources": ["OWNER_PICK", "NEWS_THEME"], "total_priority": 92.1},
                {"security_code": "6622", "company_name": "ダイヘン", "candidate_sources": ["EARNINGS_CHANGE", "PORTFOLIO"]},
                {"security_code": "9999", "company_name": "手書きのみ", "candidate_sources": ["WATCHLIST"]},
                {"security_code": None, "company_name": "コード不明", "candidate_sources": ["RESEARCH_INDEX"]},
                {"security_code": "7806", "company_name": "7806", "candidate_sources": ["EARNINGS_CHANGE"]},
            ]}


def write(root: Path, *, h=None, m=None, c=None, skip=()):
    paths = {"holdings": root / "current.json", "margin": root / "margin-positions.json",
             "candidates": root / "candidate-selector.json"}
    for key, payload in (("holdings", h or holdings()), ("margin", m or margin()), ("candidates", c or candidates())):
        if key not in skip:
            paths[key].write_text(payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
                                  encoding="utf-8")
    return paths


def collect(root: Path, today: date = TODAY, **kwargs):
    paths = write(root, **kwargs)
    return DerivedWatchlistProvider(paths["holdings"], paths["margin"], paths["candidates"], today=today).collect()


def by_code(result) -> dict:
    return {item["security_code"]: item for item in result.data["items"]}


def all_keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in all_keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in all_keys(v)}
    return set()


def test_all_inputs_current_is_ok_with_oldest_as_of(tmp_path):
    result = collect(tmp_path)
    assert result.status == "OK" and result.reason is None
    assert result.as_of == "2026-12-01"  # oldest input, not the candidate date
    assert result.data["inputs"] == {"holdings": {"as_of": "2026-12-01"}, "margin_positions": {"as_of": "2026-12-01"},
                                     "candidates": {"as_of": "2026-12-02"}}


def test_duplicates_become_one_row_with_every_reason_and_input_date(tmp_path):
    rows = by_code(collect(tmp_path))
    daihen = rows["6622"]
    assert daihen["reasons"] == ["CANDIDATE", "MARGIN", "HOLDING"]
    assert daihen["as_of"] == {"CANDIDATE": "2026-12-02", "MARGIN": "2026-12-01", "HOLDING": "2026-12-01"}
    assert daihen["name"] == "ダイヘン"
    assert daihen["holding_quantity"] == "200"
    assert daihen["margin"] == [{"side": "BUY", "quantity": "100"}]
    assert rows["6232"]["reasons"] == ["OWNER_PICK"]  # Owner Pick list and ranked row merge
    assert rows["5803"]["reasons"] == ["MARGIN"] and rows["5803"]["margin"] == [{"side": "SELL", "quantity": "100"}]
    assert rows["7806"]["name"] is None  # code-only name is not repeated as a name


def test_rows_are_the_union_and_exclude_hand_written_only_and_codeless_candidates(tmp_path):
    rows = by_code(collect(tmp_path))
    assert set(rows) == {"1321", "5803", "6232", "6622", "7806"}
    assert "9999" not in rows  # candidate only from the hand-written Current_Status.md watchlist
    assert "7011" not in rows  # margin rows come from the margin snapshot, not the cash holdings file


def test_rows_follow_candidate_rank_then_margin_then_holdings(tmp_path):
    codes = [item["security_code"] for item in collect(tmp_path).data["items"]]
    assert codes == ["6232", "6622", "7806", "5803", "1321"]


def test_rows_carry_the_text_and_reason_home_reads(tmp_path):
    rows = by_code(collect(tmp_path))
    assert (rows["6622"]["text"], rows["6622"]["reason"]) == ("6622 ダイヘン", "注目候補・信用建玉（買）・保有")
    assert (rows["6232"]["text"], rows["6232"]["reason"]) == ("6232 ACSL", "オーナー指定（Owner Pick）")
    assert (rows["5803"]["text"], rows["5803"]["reason"]) == ("5803 フジクラ", "信用建玉（売）")
    assert rows["7806"]["text"] == "7806"  # no name: code only


def test_home_today_focus_shows_derived_rows(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "enrich_home_focus", Path(__file__).resolve().parents[1] / ".github" / "pages" / "enrich_home_focus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = collect(tmp_path)
    dataset = {"watchlist": result.data,
               "source_status": [{"name": "watchlist", "status": result.status, "as_of": result.as_of,
                                  "reason": result.reason}]}
    projection = module.project_today_focus(dataset)
    assert projection["status"] == "OK"
    assert [item["text"] for item in projection["items"]] == ["6232 ACSL", "6622 ダイヘン", "7806"]
    assert projection["items"][1]["reason"] == "注目候補・信用建玉（買）・保有"


def test_no_money_fields_are_published(tmp_path):
    result = collect(tmp_path)
    assert not (all_keys(result.data) & MONEY_KEYS)
    assert "12345" not in json.dumps(result.data) and "5100" not in json.dumps(result.data)


def test_candidate_limit_applies_to_ranked_rows_but_not_owner_picks(tmp_path):
    ranked = [{"security_code": f"{1000 + i}", "company_name": f"c{i}", "candidate_sources": ["NEWS_THEME"]}
              for i in range(15)]
    paths = write(tmp_path, c=candidates(ranked=ranked))
    result = DerivedWatchlistProvider(paths["holdings"], paths["margin"], paths["candidates"], candidate_limit=3,
                                      today=TODAY).collect()
    codes = {code for code, item in by_code(result).items() if "CANDIDATE" in item["reasons"]}
    assert codes == {"1000", "1001", "1002"}
    assert "OWNER_PICK" in by_code(result)["6232"]["reasons"]


def test_ranked_owner_picks_do_not_use_up_the_candidate_limit(tmp_path):
    ranked = [{"security_code": "6232", "company_name": "ACSL", "owner_pick": True, "candidate_sources": ["OWNER_PICK"]},
              {"security_code": "8001", "company_name": "pick2", "owner_pick": True, "candidate_sources": ["OWNER_PICK"]},
              {"security_code": "1000", "company_name": "c0", "candidate_sources": ["NEWS_THEME"]},
              {"security_code": "1001", "company_name": "c1", "candidate_sources": ["NEWS_THEME"]}]
    paths = write(tmp_path, c=candidates(ranked=ranked))
    result = DerivedWatchlistProvider(paths["holdings"], paths["margin"], paths["candidates"], candidate_limit=1,
                                      today=TODAY).collect()
    rows = by_code(result)
    assert {code for code, item in rows.items() if "CANDIDATE" in item["reasons"]} == {"1000"}
    assert rows["6232"]["reasons"] == ["OWNER_PICK"] and rows["8001"]["reasons"] == ["OWNER_PICK"]


@pytest.mark.parametrize("missing,input_name", [("holdings", "holdings"), ("margin", "margin_positions"),
                                                ("candidates", "candidates")])
def test_missing_input_is_partial_and_named(tmp_path, missing, input_name):
    result = collect(tmp_path, skip={missing})
    assert result.status == "PARTIAL"
    assert f"{input_name} unavailable (not found)" in result.reason
    assert result.data["items"]  # the other inputs are kept
    assert input_name not in result.data["inputs"]


def test_unreadable_and_malformed_inputs_are_partial(tmp_path):
    result = collect(tmp_path, h="{not json", c=candidates(ranked={"not": "a list"}))
    assert result.status == "PARTIAL"
    assert "holdings unavailable (could not be read as JSON)" in result.reason
    assert "candidates unavailable (unexpected structure (TypeError))" in result.reason
    assert set(by_code(result)) == {"5803", "6622"}


def test_input_without_observation_date_is_partial(tmp_path):
    result = collect(tmp_path, h=holdings(as_of="2026-13-01"))
    assert result.status == "PARTIAL" and "holdings unavailable (has no valid observation date)" in result.reason


def test_all_inputs_missing_is_missing(tmp_path):
    result = collect(tmp_path, skip={"holdings", "margin", "candidates"})
    assert result.status == "MISSING" and result.data is None
    assert "no watchlist input is available" in result.reason


def test_zero_items_is_not_ok(tmp_path):
    result = collect(tmp_path, h=holdings(positions=[]), m=margin(positions=[]),
                     c=candidates(ranked=[], picks=[]))
    assert result.status == "PARTIAL"
    assert "no watch items could be derived" in result.reason


def test_old_input_makes_the_source_stale_with_age_fields(tmp_path):
    # Holdings still on the 8/8 verified snapshot (before #1232): the holdings input is named as old.
    result = collect(tmp_path, h=holdings(as_of="2026-08-08"))
    assert result.status == "STALE"
    assert (result.age_days, result.freshness_limit_days, result.as_of) == (116, 3, "2026-08-08")
    assert "old input(s): holdings 2026-08-08 (116 days)" in result.reason
    assert result.data["items"]  # items kept


def test_freshness_boundary(tmp_path):
    assert collect(tmp_path, h=holdings(as_of="2026-11-29")).status == "OK"  # 3 days
    result = collect(tmp_path, h=holdings(as_of="2026-11-28"))  # 4 days
    assert result.status == "STALE" and result.age_days == 4


def test_future_dated_input_is_partial(tmp_path):
    result = collect(tmp_path, c=candidates(as_of="2026-12-03"))
    assert result.status == "PARTIAL"
    assert "candidates is dated in the future (2026-12-03)" in result.reason


def test_missing_and_old_inputs_are_both_reported(tmp_path):
    result = collect(tmp_path, h=holdings(as_of="2026-08-08"), skip={"candidates"})
    assert result.status == "PARTIAL"
    assert "candidates unavailable (not found)" in result.reason
    assert "old input(s): holdings 2026-08-08 (116 days)" in result.reason


def test_margin_observation_uses_the_jst_date(tmp_path):
    # 2026-12-01 23:30 UTC is 2026-12-02 08:30 JST.
    result = collect(tmp_path, m=margin(observed_at="2026-12-01T23:30:00Z"))
    assert result.data["inputs"]["margin_positions"] == {"as_of": "2026-12-02"}
    naive = collect(tmp_path, m=margin(observed_at="2026-12-01T08:03:00"))
    assert naive.status == "PARTIAL" and "margin_positions unavailable (has no valid observation date)" in naive.reason


def test_current_status_is_not_read(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Current_Status.md").write_text("## Current Focus\n> as_of: 2026-08-11\n- 手書きの銘柄\n", encoding="utf-8")
    result = collect(tmp_path)
    assert "手書き" not in json.dumps(result.data, ensure_ascii=False)
    assert "Current_Status.md" not in (result.source_reference or "")


def test_repo_watchlist_cli_uses_the_derived_provider(tmp_path, monkeypatch):
    """`generate_morning_dataset.py --repo-watchlist` reads the derived inputs, not Current_Status.md."""
    import sys

    from scripts import generate_morning_dataset as gmd

    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "portfolio").mkdir(parents=True)
    (tmp_path / "data" / "generated" / "public").mkdir(parents=True)
    (tmp_path / "data" / "portfolio" / "current.json").write_text(json.dumps(holdings(as_of="2026-08-08")),
                                                                   encoding="utf-8")
    (tmp_path / "data" / "portfolio" / "margin-positions.json").write_text(json.dumps(margin()), encoding="utf-8")
    (tmp_path / "data" / "generated" / "public" / "candidate-selector.json").write_text(json.dumps(candidates()),
                                                                                       encoding="utf-8")
    (tmp_path / "Current_Status.md").write_text("## Current Focus\n> as_of: 2026-08-11\n- 手書き\n", encoding="utf-8")
    output = tmp_path / "out" / "morning-dataset.json"
    monkeypatch.setattr(sys, "argv", ["generate_morning_dataset.py", "--as-of", TODAY.isoformat(), "--repo-watchlist",
                                      "--output", str(output)])
    gmd.main()
    dataset = json.loads(output.read_text(encoding="utf-8"))
    row = next(r for r in dataset["source_status"] if r["name"] == "watchlist")
    assert (row["status"], row["as_of"], row["age_days"], row["freshness_limit_days"]) == ("STALE", "2026-08-08", 116, 3)
    assert "old input(s): holdings 2026-08-08 (116 days)" in row["reason"]
    assert [item["text"] for item in dataset["watchlist"]["items"]][:2] == ["6232 ACSL", "6622 ダイヘン"]
