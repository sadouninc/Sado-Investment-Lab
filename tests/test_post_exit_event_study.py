"""#1421: 売却後の値動きの記述（合成データのみ。銘柄・日付・価格はすべて架空）。"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts import corporate_actions as ca
from scripts import post_exit_event_study as study

FIXTURES = Path(__file__).parent / "fixtures" / "post_exit_event_study"
EMPTY_TABLE = ca.load_corporate_actions({"schema_version": 1, "actions": []})
START = date(2020, 1, 1)


def day(n: int) -> date:
    return START + timedelta(days=n)


def series(closes) -> study.PriceSeries:
    return study.build_series([(day(i).isoformat(), str(c)) for i, c in enumerate(closes)])


def event(n: int, event_id: str = "e", code: str = "0001") -> study.Event:
    return study.Event(event_id, code, day(n))


def run(closes, events, *, horizons=(5,), table=EMPTY_TABLE, **kwargs):
    return study.build_study(
        events=events, prices={"0001": series(closes)}, corporate_actions=table,
        horizons=horizons, **kwargs,
    )


def first(result, index=0, horizon=0):
    return result["events"][index]["horizons"][horizon]


def table(*rows):
    return ca.load_corporate_actions({"schema_version": 1, "actions": list(rows)})


def split(n: int, **override):
    return {
        "security_code": "0001", "action_type": "SPLIT", "effective_date": day(n).isoformat(),
        "ex_rights_date": day(n).isoformat(), "ratio_from": 1, "ratio_to": 2,
        "evidence_type": "BROKER_RECONCILED", "evidence_checked_at": "2020-02-01",
        "recorded_by": "synthetic", **override,
    }


# --- 指標 -------------------------------------------------------------------

def test_decline_then_recovery_counts_from_first_bottom_day():
    # 底 80 は2日ある。最初の日（2日目）を底とし、起点 100 へ戻るのは底から3日後。
    item = first(run([100, 90, 80, 80, 95, 100], [event(0)]))
    assert item["status"] == "COMPLETE"
    assert item["end_date"] == day(5).isoformat()
    assert item["hindsight"] is True
    assert item["metrics"] == {
        "end_return_pct": 0.0,
        "max_decline_pct": -20.0,
        "sessions_to_bottom": 2,
        "sessions_bottom_to_recovery": 3,
        "recovery_status": "RECOVERED",
        "recovery_label": "起点の終値以上に回復",
        "max_gain_pct": 0.0,
    }


def test_not_recovered_within_window_even_if_it_recovers_later():
    metrics = first(run([100, 110, 90, 95, 99, 98, 120], [event(0)]))["metrics"]
    assert metrics["sessions_bottom_to_recovery"] is None
    assert metrics["recovery_label"] == "期間内に未回復"
    assert metrics["end_return_pct"] == -2.0
    assert metrics["max_gain_pct"] == 10.0  # 底より前の高値も期間内の最大上昇


def test_never_below_base_keeps_non_negative_decline():
    metrics = first(run([100, 103, 102, 104, 105, 106], [event(0)]))["metrics"]
    assert metrics["max_decline_pct"] == 2.0
    assert metrics["sessions_to_bottom"] == 2
    assert metrics["sessions_bottom_to_recovery"] is None
    assert metrics["recovery_label"] == "下回らず"


def test_touching_base_is_not_below():
    metrics = first(run([100, 100, 100, 101, 101, 101], [event(0)]))["metrics"]
    assert metrics["max_decline_pct"] == 0.0
    assert metrics["recovery_status"] == "NEVER_BELOW_BASE"


def test_incomplete_window_shows_no_partial_values():
    result = run([100, 90, 80, 85, 90], [event(0)])
    item = first(result)
    assert (item["status"], item["available_sessions"]) == ("INCOMPLETE", 4)
    assert item["metrics"] is None and item["end_date"] is None
    assert item["baseline_percentile"] is None and item["benchmark"] is None
    assert result["summary"]["5"]["incomplete"] == 1
    assert result["summary"]["5"]["all_events"]["medians"]["end_return_pct"] is None


def test_default_horizons():
    result = run([100 + i for i in range(62)], [event(0)], horizons=study.HORIZONS)
    assert [h["sessions"] for h in result["events"][0]["horizons"]] == [5, 10, 20, 60]
    assert {h["status"] for h in result["events"][0]["horizons"]} == {"COMPLETE"}


# --- 価格の品質 ---------------------------------------------------------------

def test_exit_date_row_missing_is_unknown_for_that_event_only():
    result = run([100, 101, 102, 103, 104, 105], [event(0, "a"), event(50, "b")])
    assert result["events"][0]["status"] == "OK"
    assert result["events"][1]["reason"] == "EXIT_DATE_ROW_MISSING"
    assert first(result, 1)["status"] == "UNKNOWN"
    assert result["summary"]["5"]["unknown_by_reason"] == {"EXIT_DATE_ROW_MISSING": 1}


@pytest.mark.parametrize("bad", ["", "abc", "0", "-5", "nan", "inf", "1_000", None])
def test_invalid_close_makes_security_unknown(bad):
    made = study.build_series([("2020-01-01", "100"), ("2020-01-02", bad)])
    assert made.reason == "INVALID_CLOSE"


def test_conflicting_same_date_is_unknown_but_identical_duplicate_is_merged():
    assert study.build_series([("2020-01-01", "100"), ("2020-01-01", "101")]).reason == "CONFLICTING_CLOSE"
    merged = study.build_series([("2020-01-02", "101"), ("2020-01-01", "100"), ("2020-01-01", "100.0")])
    assert merged.reason is None and merged.closes == (100.0, 101.0)
    result = study.build_study(
        events=[event(0)], prices={"0001": study.PriceSeries(reason="CONFLICTING_CLOSE")},
        corporate_actions=EMPTY_TABLE, horizons=(5,),
    )
    assert result["summary"]["5"]["unknown_by_reason"] == {"CONFLICTING_CLOSE": 1}
    assert result["baselines"] == {}


@pytest.mark.parametrize(("text", "reason"), [
    ("Date,Open\n2020-01-01,1\n", "PRICE_FILE_INVALID"),
    ("Date,Close\n", "PRICE_FILE_INVALID"),
    ("Date,Close\n2020-1-1,100\n", "INVALID_DATE"),
    ("Date,Close\n2020-01-01\n", "INVALID_CLOSE"),
])
def test_price_csv_problems(tmp_path, text, reason):
    path = tmp_path / "0001.csv"
    path.write_text(text, encoding="utf-8")
    assert study.read_price_csv(path).reason == reason
    assert study.read_price_csv(tmp_path / "none.csv").reason == "PRICE_FILE_MISSING"


# --- 企業行動 -----------------------------------------------------------------

def test_split_inside_window_is_unknown_and_removed_from_baseline():
    closes = [100, 101, 102, 103, 104, 105, 106, 107]
    result = run(closes, [event(0)], table=table(split(3)))
    item = first(result)
    assert (item["status"], item["reason"]) == ("UNKNOWN", "SPLIT_IN_WINDOW")
    assert item["metrics"] is None
    # 起点 0〜2 の期間は 3 日目の権利落ちをまたぐ。任意の日は 8-5=3 日すべて除かれる。
    baseline = result["baselines"]["0001"]["5"]
    assert baseline["starts"] == 0
    assert baseline["excluded"] == {"SPLIT_IN_WINDOW": 3}


@pytest.mark.parametrize(("split_day", "status"), [(0, "COMPLETE"), (5, "UNKNOWN"), (6, "COMPLETE")])
def test_split_window_boundaries(split_day, status):
    # 起点の日の権利落ちは起点の終値に反映済み。期末の日は期間に含む。
    assert first(run([100] * 7, [event(0)], table=table(split(split_day))))["status"] == status


@pytest.mark.parametrize("bad_table", [
    table({"broken": True}),
    table(split(3, ex_rights_date=None)),
    ca.load_corporate_actions("not an object"),
])
def test_unreadable_corporate_actions_are_unknown(bad_table):
    item = first(run([100] * 7, [event(0)], table=bad_table))
    assert (item["status"], item["reason"]) == ("UNKNOWN", "CORPORATE_ACTION_UNKNOWN")


def test_unregistered_split_like_gap_is_unknown_not_a_decline():
    # 企業行動表は空。5:1 の分割に見える段差（100→20）を -80% の完了値として出さない。
    closes = [100, 100, 100, 100, 100, 100, 20, 20, 20]
    result = run(closes, [event(0, "a"), event(1, "b")])
    assert first(result, 0)["status"] == "COMPLETE"  # 段差の前日に終わる期間
    assert (first(result, 1)["status"], first(result, 1)["reason"]) == (
        "UNKNOWN", "SUSPECTED_PRICE_DISCONTINUITY")
    baseline = result["baselines"]["0001"]["5"]
    assert baseline["starts"] == 1
    assert baseline["excluded"] == {"SUSPECTED_PRICE_DISCONTINUITY": 3}


@pytest.mark.parametrize(("after", "status"), [(60, "COMPLETE"), (59.9, "UNKNOWN"), (166, "COMPLETE"), (167, "UNKNOWN")])
def test_discontinuity_threshold(after, status):
    assert first(run([100, after], [event(0)], horizons=(1,)))["status"] == status
    # 起点の日に入った段差は起点に反映済みなので影響しない。
    assert first(run([100, after, after], [event(1)], horizons=(1,)))["status"] == "COMPLETE"


# --- 任意の日との比較 ----------------------------------------------------------

def test_baseline_distribution_by_hand():
    # 期間1日の騰落: +10%, -10%, +10%, 0%（起点 100, 110, 99, 108.9）。
    result = run([100, 110, 99, 108.9, 108.9], [event(1)], horizons=(1,))
    baseline = result["baselines"]["0001"]["1"]
    assert baseline["starts"] == 4
    assert baseline["metrics"]["end_return_pct"] == {
        "count": 4, "p25": -2.5, "median": 5.0, "p75": 10.0,
    }
    assert baseline["independent"] is False and baseline["hindsight"] is True
    item = first(result)
    assert item["metrics"]["end_return_pct"] == -10.0
    # 小さい件数0 + 同値1件の半分 = 0.5 / 4
    assert item["baseline_percentile"]["end_return_pct"] == 12.5
    assert item["baseline_percentile"]["sessions_bottom_to_recovery"] is None


def test_baseline_uses_every_eligible_day_regardless_of_exit_dates():
    closes = [100, 90, 80, 120, 75, 110, 70, 105, 65, 100]
    windows, excluded = study.baseline_windows(series(closes), "0001", 3, EMPTY_TABLE)
    # 売却日や結果で選ばず、期間が完了する全ての日（前から順に 10-3=7 日）を使う。
    assert [w["start_date"] for w in windows] == [day(i).isoformat() for i in range(7)]
    assert excluded == {}
    early = run(closes, [event(0)], horizons=(3,))["baselines"]
    late = run(closes, [event(6)], horizons=(3,))["baselines"]
    both = run(closes, [event(0, "a"), event(6, "b")], horizons=(3,))["baselines"]
    assert early == late == both


# --- 重なりと集計 ---------------------------------------------------------------

def test_overlap_and_greedy_non_overlapping_selection():
    closes = [100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110]
    # 起点 0 と 3 は重なる。0 と 5 は間隔がちょうど 5 なので重ならない。3 と 5 は重なる。
    result = run(closes, [event(5, "c"), event(3, "b"), event(0, "a")])
    overlaps = {r["event_id"]: r["horizons"][0]["overlaps_with"] for r in result["events"]}
    assert overlaps == {"a": ["b"], "b": ["a", "c"], "c": ["b"]}
    summary = result["summary"]["5"]
    assert summary["events"] == 3
    assert summary["all_events"]["complete"] == 3
    assert summary["non_overlapping"]["complete"] == 2
    assert summary["non_overlapping"]["medians"]["end_return_pct"] == pytest.approx((5 + 500 / 105) / 2, abs=1e-6)


def test_same_day_events_overlap_but_other_securities_do_not():
    prices = {"0001": series([100] * 6), "0002": series([100] * 6)}
    result = study.build_study(
        events=[event(0, "a"), event(0, "b"), event(0, "c", "0002")],
        prices=prices, corporate_actions=EMPTY_TABLE, horizons=(5,),
    )
    overlaps = {r["event_id"]: r["horizons"][0]["overlaps_with"] for r in result["events"]}
    assert overlaps == {"a": ["b"], "b": ["a"], "c": []}
    assert result["summary"]["5"]["non_overlapping"]["complete"] == 2


def test_small_sample_note_switches_at_twenty():
    closes = [100 + i for i in range(30)]
    few = run(closes, [event(i, f"e{i}") for i in range(19)], horizons=(1,))["summary"]["1"]
    enough = run(closes, [event(i, f"e{i}") for i in range(20)], horizons=(1,))["summary"]["1"]
    assert few["all_events"]["sample_note"] == "件数が少なく結論に使えない"
    assert enough["all_events"]["sample_note"] is None
    assert run(closes, [], horizons=(1,))["summary"]["1"]["all_events"]["complete"] == 0


# --- 市場との比較 --------------------------------------------------------------

def test_benchmark_difference_and_missing_cases():
    closes = [100, 101, 102, 103, 104, 110]
    missing = first(run(closes, [event(0)]))["benchmark"]
    assert (missing["reason"], missing["diff_pct_points"]) == ("BENCHMARK_SERIES_MISSING", None)

    good = first(run(closes, [event(0)], benchmark=series([200, 190, 200, 210, 220, 206])))["benchmark"]
    assert (good["status"], good["benchmark_return_pct"], good["diff_pct_points"]) == ("OK", 3.0, 7.0)

    short = first(run(closes, [event(0)], benchmark=series([200, 201])))["benchmark"]
    assert (short["reason"], short["diff_pct_points"]) == ("BENCHMARK_DATE_MISSING", None)

    broken = first(run(closes, [event(0)], benchmark=study.PriceSeries(reason="INVALID_CLOSE")))["benchmark"]
    assert broken["reason"] == "BENCHMARK_INVALID_CLOSE"

    divided = first(run(
        closes, [event(0)], benchmark=series([200] * 6), benchmark_code="0009",
        table=table(split(3, security_code="0009")),
    ))["benchmark"]
    assert divided["reason"] == "BENCHMARK_SPLIT_IN_WINDOW"


# --- 入力の検証 ---------------------------------------------------------------

GOOD = {"event_id": "a", "security_code": "0001", "exit_date": "2020-01-06"}


@pytest.mark.parametrize("field", ["quantity", "price", "profit", "account", "memo"])
def test_extra_field_is_rejected_without_echoing_its_value(field):
    with pytest.raises(study.PostExitStudyError) as caught:
        study.parse_events([{**GOOD, field: "secret-value"}])
    assert field in str(caught.value) and "secret-value" not in str(caught.value)


@pytest.mark.parametrize("document", [
    {"events": [GOOD]},
    ["not an object"],
    [{"event_id": "a", "security_code": "0001"}],
    [{**GOOD, "event_id": " "}],
    [{**GOOD, "security_code": "../x"}],
    [{**GOOD, "security_code": 1}],
    [{**GOOD, "exit_date": "20200106"}],
    [{**GOOD, "exit_date": "2020-02-30"}],
    [GOOD, GOOD],
])
def test_bad_events_are_rejected(document):
    with pytest.raises(study.PostExitStudyError):
        study.parse_events(document)


def test_duplicate_json_key_is_rejected(tmp_path):
    path = tmp_path / "events.json"
    path.write_text('[{"event_id":"a","security_code":"0001","exit_date":"2020-01-06","exit_date":"2020-01-07"}]')
    with pytest.raises(study.PostExitStudyError):
        study.load_events(path)


# --- CLI ----------------------------------------------------------------------

def cli(*extra):
    return study.main([
        "--events", str(FIXTURES / "events.json"), "--prices-dir", str(FIXTURES / "prices"),
        *map(str, extra),
    ])


def test_cli_stdout(capsys):
    assert cli() == 0
    text = capsys.readouterr().out
    result = json.loads(text)
    by_id = {r["event_id"]: r for r in result["events"]}
    assert first({"events": [by_id["synthetic-a"]]})["metrics"]["max_decline_pct"] == -20.0
    assert first({"events": [by_id["synthetic-b"]]})["status"] == "INCOMPLETE"
    assert by_id["synthetic-d"]["reason"] == "PRICE_FILE_MISSING"
    assert result["base_price"] == "EXIT_DATE_CLOSE"
    assert any("約定価格ではない" in note for note in result["notes"])
    assert any("独立ではない" in note for note in result["notes"])
    for word in ("買い戻", "推奨", "有意", "p値", "BUY", "SELL", "スコア"):
        assert word not in text


def test_cli_writes_outside_repo(tmp_path):
    target = tmp_path / "out.json"
    assert cli("--output", target, "--benchmark", FIXTURES / "prices" / "0002.csv") == 0
    result = json.loads(target.read_text(encoding="utf-8"))
    assert result["benchmark"] == {"provided": True, "corporate_actions_checked": True}


def test_cli_refuses_output_inside_repo(tmp_path, capsys, monkeypatch):
    inside = FIXTURES / "must-not-exist.json"
    assert cli("--output", inside) == 2
    link = tmp_path / "link"
    link.symlink_to(FIXTURES, target_is_directory=True)
    assert cli("--output", link / inside.name) == 2
    file_link = tmp_path / "out.json"
    file_link.symlink_to(inside)
    assert cli("--output", file_link) == 2
    monkeypatch.chdir(FIXTURES)
    assert cli("--output", inside.name) == 2
    assert cli("--output", FIXTURES / "prices" / ".." / inside.name) == 2
    assert not inside.exists()
    captured = capsys.readouterr()
    assert captured.out == "" and "作業ツリー" in captured.err


def test_output_in_another_clone_is_refused(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "post_exit_event_study.py").touch()
    with pytest.raises(study.PostExitStudyError):
        study.check_output_path(tmp_path / "private" / "out.json")


def test_cli_input_errors(tmp_path, capsys):
    events = tmp_path / "events.json"
    events.write_text(json.dumps([GOOD]), encoding="utf-8")
    prices = str(FIXTURES / "prices")
    before = events.read_text(encoding="utf-8")
    assert study.main(["--events", str(events), "--prices-dir", prices, "--output", str(events)]) == 2
    assert events.read_text(encoding="utf-8") == before
    assert study.main(["--events", str(tmp_path / "none"), "--prices-dir", prices]) == 2
    assert study.main(["--events", str(events), "--prices-dir", str(tmp_path / "none")]) == 2
    assert cli("--benchmark", tmp_path / "none.csv") == 2
    assert cli("--output", tmp_path / "none" / "out.json") == 2
    assert capsys.readouterr().out == ""
