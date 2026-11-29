"""#1023: offline weekly rollup of Development Diary daily snapshots.

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json
from datetime import date, timedelta

import pytest

from scripts import weekly_development_rollup as wr
from scripts.weekly_merge_metrics import summarize_weeks

WEEK = "2026-W48"          # Monday 2026-11-23 .. Sunday 2026-11-29 (JST)
MONDAY = date(2026, 11, 23)


def snapshot(day: date, **overrides):
    nxt = day + timedelta(days=1)
    snap = {
        "schema_version": "1.0",
        "diary_date_jst": day.isoformat(),
        "closed_at_jst": f"{nxt.isoformat()}T00:10:00+09:00",
        "source_window_start_jst": f"{day.isoformat()}T00:00:00+09:00",
        "source_window_end_jst": f"{nxt.isoformat()}T00:00:00+09:00",
        "factory_output": {"ready_count": 1, "implementation_start_count": 1, "pr_opened": 2, "pr_merged": 1,
                           "pr_closed_unmerged": 0, "durable_output_count": 1, "productive_step_count": 3,
                           "lead_time_minutes": None},
        "executor_performance": [],
        "flow_health": {"active_implementation_wip": 2, "waiting_work_count": 1, "ready_nonconflicting_count": 0,
                        "queue_replenish_latency_minutes": None, "path_owner_conflict_count": 0,
                        "ci_stall_count": 1, "starvation_state": "NONE", "blocked_escape_count": 0,
                        "human_intervention_count": 0, "durable_output_interval_minutes": None},
        "economics": {"free_executor_ratio": None, "paid_fallback_count": 0, "copilot_usage_count": None,
                      "copilot_credits": None, "ai_cost_per_accepted_unit": None, "ai_cost_per_merge": None},
        "factory_capability_changes": [],
        "corrections": [],
    }
    for path, value in overrides.items():
        section, _, key = path.partition("__")
        if key:
            snap[section][key] = value
        else:
            snap[section] = value
    return snap


def full_week(**overrides):
    return [snapshot(MONDAY + timedelta(days=i), **overrides) for i in range(7)]


def merge_metrics(complete=True, prs=((101, "2026-11-24T03:00:00Z"), (102, "2026-11-29T14:59:59Z"))):
    records = [{"number": n, "merged": True, "merged_at": ts} for n, ts in prs]
    return summarize_weeks(records, first_week=MONDAY, weeks=1,
                           coverage={"complete": complete, "since": "2026-11-22T15:00:00Z",
                                     "until": "2026-11-29T15:00:00Z"})


def test_full_week_with_verified_merges_is_verified():
    r = wr.build_weekly_rollup(full_week(), iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["status"] == wr.STATUS_VERIFIED, r["unknown_reasons"]
    assert r["coverage"]["complete"] is True and r["coverage"]["ok_days"] == 7
    assert r["window_jst"] == {"start": "2026-11-23T00:00:00+09:00", "end": "2026-11-30T00:00:00+09:00"}
    assert r["factory_output"]["pr_opened"] == {"total": 14, "observed_sum": 14, "observed_days": 7,
                                                "lower_bound_only": False}
    assert r["flow_health_events"]["ci_stall_count"]["total"] == 7
    assert r["merges"]["count"] == 2 and r["merges"]["status"] == wr.STATUS_VERIFIED
    assert r["evidence"]["merged_prs"] == [101, 102]
    assert r["side_effects"].startswith("none")
    json.dumps(r)


def test_jst_week_boundary_from_1011_is_respected():
    # 2026-11-29T15:00:00Z is Monday 00:00 JST of the next week -> not in this week's merges
    m = merge_metrics(prs=((101, "2026-11-29T14:59:59Z"), (103, "2026-11-29T15:00:00Z")))
    r = wr.build_weekly_rollup(full_week(), iso_week=WEEK, merge_metrics=m)
    assert r["merges"]["prs"] == [101]


def test_missing_day_makes_totals_lower_bound_and_week_unknown():
    snaps = full_week()
    del snaps[3]
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["status"] == wr.STATUS_UNKNOWN
    assert r["coverage"]["days"][3]["status"] == wr.DAY_MISSING
    entry = r["factory_output"]["pr_opened"]
    assert entry["total"] is None and entry["observed_sum"] == 12 and entry["lower_bound_only"] is True
    assert any("2026-11-26" in reason for reason in r["unknown_reasons"])


def test_zero_vs_missing_is_preserved():
    zero = wr.build_weekly_rollup(full_week(factory_output__pr_merged=0), iso_week=WEEK,
                                  merge_metrics=merge_metrics())
    assert zero["factory_output"]["pr_merged"]["total"] == 0
    missing = wr.build_weekly_rollup([], iso_week=WEEK, merge_metrics=merge_metrics())
    assert missing["factory_output"]["pr_merged"] == {"total": None, "observed_sum": 0, "observed_days": 0,
                                                      "lower_bound_only": True}
    assert all(d["status"] == wr.DAY_MISSING for d in missing["coverage"]["days"])


def test_nullable_and_gauge_values_are_per_day_not_aggregated():
    snaps = full_week()
    snaps[0]["factory_output"]["lead_time_minutes"] = 0
    snaps[1]["factory_output"]["lead_time_minutes"] = 42.5
    del snaps[2]
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    lead = r["daily_values"]["factory_output"]["lead_time_minutes"]
    assert lead["2026-11-23"] == 0 and lead["2026-11-24"] == 42.5
    assert lead["2026-11-25"] is None  # missing day: unknown
    assert lead["2026-11-26"] is None  # observed unknown (null in snapshot)
    assert r["daily_values"]["flow_health"]["active_implementation_wip"]["2026-11-23"] == 2
    assert "active_implementation_wip" not in r["flow_health_events"]


def test_identical_duplicate_day_counts_once():
    snaps = full_week() + [snapshot(MONDAY)]
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["status"] == wr.STATUS_VERIFIED
    assert r["coverage"]["deduplicated_snapshots"] == 1
    assert r["factory_output"]["pr_opened"]["total"] == 14


def test_conflicting_duplicate_day_is_unknown():
    snaps = full_week() + [snapshot(MONDAY, factory_output__pr_opened=9)]
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["status"] == wr.STATUS_UNKNOWN
    assert r["coverage"]["days"][0]["status"] == wr.DAY_CONFLICT
    assert r["factory_output"]["pr_opened"]["total"] is None
    assert r["factory_output"]["pr_opened"]["observed_sum"] == 12  # conflicting day excluded


@pytest.mark.parametrize("mutate", [
    lambda s: s["factory_output"].__setitem__("pr_opened", -1),
    lambda s: s["factory_output"].pop("pr_merged"),
    lambda s: s.__setitem__("schema_version", "2.0"),
    lambda s: s["economics"].__setitem__("free_executor_ratio", 1.5),
    lambda s: s["factory_output"].__setitem__("lead_time_minutes", float("nan")),
    lambda s: s.__setitem__("source_window_start_jst", "2026-11-23T09:00:00+09:00"),  # not the JST day
    lambda s: s.__setitem__("source_window_end_jst", "2026-11-25T00:00:00+09:00"),
])
def test_malformed_snapshot_day_is_unknown(mutate):
    snaps = full_week()
    mutate(snaps[0])
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["status"] == wr.STATUS_UNKNOWN
    assert r["coverage"]["days"][0]["status"] == wr.DAY_MALFORMED
    assert any(a["code"] == "MALFORMED_SNAPSHOT" for a in r["anomalies"])


@pytest.mark.parametrize("bad", [None, "x", 3, {"diary_date_jst": "2026-02-30"}, {"diary_date_jst": 20261123}])
def test_unplaceable_snapshot_makes_coverage_incomplete(bad):
    r = wr.build_weekly_rollup(full_week() + [bad], iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["coverage"]["ok_days"] == 7
    assert r["coverage"]["complete"] is False
    assert r["status"] == wr.STATUS_UNKNOWN
    assert r["factory_output"]["pr_opened"]["total"] is None


def test_non_list_snapshots_is_unknown():
    r = wr.build_weekly_rollup({"snapshots": []}, iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["status"] == wr.STATUS_UNKNOWN
    assert any(a["code"] == "SNAPSHOTS_NOT_A_LIST" for a in r["anomalies"])


def test_snapshots_outside_the_week_are_ignored_and_counted():
    snaps = full_week() + [snapshot(MONDAY - timedelta(days=1)), snapshot(MONDAY + timedelta(days=7))]
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["status"] == wr.STATUS_VERIFIED
    assert r["coverage"]["outside_week_snapshots"] == 2


@pytest.mark.parametrize("metrics,needle", [
    (None, "not supplied"),
    ({"schema": "other"}, "not a weekly_merge_metrics_v1"),
    ({"schema": "weekly_merge_metrics_v1", "weeks": []}, "no row for this week"),
    ({"schema": "weekly_merge_metrics_v1", "weeks": "x"}, "no weeks list"),
    ({"schema": "weekly_merge_metrics_v1", "weeks": [
        {"week_start_jst": "2026-11-23", "count": -1, "prs": [], "status": "VERIFIED", "unknown_reasons": []}]},
     "malformed"),
    ({"schema": "weekly_merge_metrics_v1", "weeks": [
        {"week_start_jst": "2026-11-23", "count": 1, "prs": [1], "status": "VERIFIED", "unknown_reasons": []},
        {"week_start_jst": "2026-11-23", "count": 1, "prs": [1], "status": "VERIFIED", "unknown_reasons": []}]},
     "more than one row"),
])
def test_missing_or_bad_merge_metrics_is_unknown_never_recomputed(metrics, needle):
    r = wr.build_weekly_rollup(full_week(), iso_week=WEEK, merge_metrics=metrics)
    assert r["status"] == wr.STATUS_UNKNOWN
    assert r["merges"]["count"] is None and r["merges"]["status"] == wr.STATUS_UNKNOWN
    assert any(needle in reason for reason in r["unknown_reasons"])
    # daily pr_merged is still reported from snapshots, but not presented as the #1011 merge count
    assert r["factory_output"]["pr_merged"]["total"] == 7


def test_unknown_merge_metrics_week_keeps_rollup_unknown():
    r = wr.build_weekly_rollup(full_week(), iso_week=WEEK, merge_metrics=merge_metrics(complete=False))
    assert r["status"] == wr.STATUS_UNKNOWN
    assert r["merges"]["status"] == wr.STATUS_UNKNOWN
    assert r["merges"]["count"] == 2  # observed lower bound passed through from #1011


def test_evidence_links_are_preserved_with_source_day():
    change = {"type": "FACTORY_CAPABILITY_CHANGE", "effective_at": "2026-11-24T10:00:00+09:00",
              "capability": "pages preview publish", "before": "single push", "after": "bounded retry",
              "evidence_refs": ["https://github.com/sadouninc/Sado-Investment-Lab/pull/1006"],
              "validation_status": "PILOT"}
    corr = {"correction_id": "c-1", "reason": "late CI", "evidence_refs": ["run:46207862516"],
            "recorded_at": "2026-11-26T12:00:00+09:00"}
    snaps = full_week()
    snaps[1]["factory_capability_changes"] = [change]
    snaps[3]["corrections"] = [corr]
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["evidence"]["capability_changes"] == [{"diary_date_jst": "2026-11-24", **change}]
    assert r["evidence"]["corrections"] == [{"diary_date_jst": "2026-11-26", **corr}]


def test_executor_counts_are_summed_per_executor_and_task_class():
    rec = {"executor": "SORA", "task_class": "implementation", "dispatch_count": 1, "ack_count": 1,
           "execution_evidence_count": 1, "pr_count": 1, "merge_count": 1, "success_count": 1,
           "failure_count": 0, "terminal_noop_count": 0, "elapsed_minutes": None, "lead_time_minutes": None,
           "rework_count": 0, "duplicate_conflict_waste_count": 0}
    other = dict(rec, task_class="review")
    snaps = full_week()
    snaps[0]["executor_performance"] = [rec, other]
    snaps[1]["executor_performance"] = [rec]
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    rows = {(e["executor"], e["task_class"]): e for e in r["executor_performance"]}
    assert rows[("SORA", "implementation")]["merge_count"] == 2
    assert rows[("SORA", "review")]["merge_count"] == 1
    assert "elapsed_minutes" not in rows[("SORA", "review")]


@pytest.mark.parametrize("week", ["2026-48", "2026-W00", "2026-W54", "2021-W53", "2026-w48", "", None, "2026-W4"])
def test_invalid_iso_week_raises(week):
    with pytest.raises(ValueError):
        wr.build_weekly_rollup([], iso_week=week)


def test_iso_week_53_and_year_boundary():
    assert wr.parse_iso_week("2026-W53") == date(2026, 12, 28)
    assert wr.parse_iso_week("2027-W01") == date(2027, 1, 4)
    r = wr.build_weekly_rollup([], iso_week="2026-W53")
    assert [d["diary_date_jst"] for d in r["coverage"]["days"]][-1] == "2027-01-03"


def test_deterministic_and_input_not_mutated():
    snaps = full_week()
    before = copy.deepcopy(snaps)
    a = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    b = wr.build_weekly_rollup(list(reversed(snaps)), iso_week=WEEK, merge_metrics=merge_metrics())
    assert snaps == before
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_cli_exit_codes_and_strict_json(tmp_path, capsys):
    snaps = tmp_path / "s.json"
    snaps.write_text(json.dumps(full_week()), encoding="utf-8")
    metrics = tmp_path / "m.json"
    metrics.write_text(json.dumps(merge_metrics()), encoding="utf-8")
    assert wr.main(["--snapshots", str(snaps), "--iso-week", WEEK, "--merge-metrics", str(metrics)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == wr.STATUS_VERIFIED
    assert wr.main(["--snapshots", str(snaps), "--iso-week", WEEK]) == 1
    assert wr.main(["--snapshots", str(snaps), "--iso-week", "2026-W99"]) == 2
    for bad in ('[{"a": 1, "a": 2}]', "[NaN]", "[1e999]", "{not json"):
        snaps.write_text(bad, encoding="utf-8")
        assert wr.main(["--snapshots", str(snaps), "--iso-week", WEEK]) == 2


# --- Rei #1052 (cc3fb0f): merge-row consistency, week overflow, deep nesting ---

def _row(**kw):
    row = {"week_start_jst": "2026-11-23", "count": 2, "prs": [101, 102], "status": "VERIFIED", "unknown_reasons": []}
    row.update(kw)
    return {"schema": "weekly_merge_metrics_v1", "weeks": [row]}


@pytest.mark.parametrize("row,needle", [
    (dict(count=99), "internally inconsistent"),
    (dict(count=2, prs=[1, 1]), "internally inconsistent"),
    (dict(count=2, prs=[102, 101]), "internally inconsistent"),
    (dict(status="VERIFIED", unknown_reasons=["coverage does not reach week end"]), "internally inconsistent"),
    (dict(status="UNKNOWN", unknown_reasons=[]), "internally inconsistent"),
    (dict(unknown_reasons=1), "malformed"),
    (dict(unknown_reasons="abc"), "malformed"),
    (dict(unknown_reasons=[1]), "malformed"),
    (dict(unknown_reasons=None), "malformed"),
])
def test_inconsistent_or_malformed_merge_row_fails_closed(row, needle):
    r = wr.build_weekly_rollup(full_week(), iso_week=WEEK, merge_metrics=_row(**row))
    assert r["status"] == wr.STATUS_UNKNOWN
    assert r["merges"]["count"] is None
    assert any(needle in reason for reason in r["unknown_reasons"])


def test_consistent_upstream_row_is_accepted_as_is():
    r = wr.build_weekly_rollup(full_week(), iso_week=WEEK, merge_metrics=_row())
    assert r["status"] == wr.STATUS_VERIFIED
    assert r["merges"]["prs"] == [101, 102]


@pytest.mark.parametrize("week", ["9999-W52", "9999-W53"])
def test_week_whose_window_overflows_is_invalid(week, tmp_path):
    assert wr.parse_iso_week(week) is None
    with pytest.raises(ValueError):
        wr.build_weekly_rollup([], iso_week=week)
    path = tmp_path / "s.json"
    path.write_text("[]", encoding="utf-8")
    assert wr.main(["--snapshots", str(path), "--iso-week", week]) == 2


def test_last_representable_week_is_accepted():
    assert wr.parse_iso_week("9999-W51") == date(9999, 12, 20)


def test_deeply_nested_snapshot_is_malformed_not_raised():
    deep = current = {}
    for _ in range(100000):
        current["x"] = {}
        current = current["x"]
    snaps = full_week()
    snaps[0]["factory_capability_changes"] = [deep]
    r = wr.build_weekly_rollup(snaps, iso_week=WEEK, merge_metrics=merge_metrics())
    assert r["coverage"]["days"][0]["status"] == wr.DAY_MALFORMED
    assert r["status"] == wr.STATUS_UNKNOWN
