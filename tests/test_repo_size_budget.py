"""#1681（#1677 S1）: リポジトリ容量の計算 ``repo-size-budget-v1``。合成データのみ。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from scripts import repo_size_budget as rsb

JST = timezone(timedelta(hours=9))
LAB = "sadouninc/Sado-Investment-Lab"
SECRET_REPO = "sadouninc/Hidden-Data-Zz9"
SECRET_SIZE = 777_777_123
AS_OF = datetime(2026, 12, 23, 12, 0, tzinfo=JST)
MIB = 1024
GIB = 1024 * 1024


def obs(day_offset: float, size_kb, status: str = "OK", repo: str = LAB, hour: int = 9) -> dict:
    """AS_OF の日（JST）から day_offset 日前の hour 時の観測。"""
    moment = datetime(2026, 12, 23, hour, 0, tzinfo=JST) - timedelta(days=day_offset)
    return {
        "repo": repo,
        "observed_at": moment.isoformat(),
        "size_kb": size_kb,
        "status": status,
        "source": "github_api_repos_size",
    }


def doc(*observations) -> dict:
    return {"schema": rsb.INPUT_SCHEMA, "observations": list(observations)}


def run(*observations, as_of=AS_OF, previous=None, allowed=(LAB,)) -> dict:
    return rsb.evaluate(doc(*observations), as_of, allowed, previous)


def only(result: dict) -> dict:
    assert len(result["repos"]) == 1
    return result["repos"][0]


def daily(days: int, start_kb: int, per_day_kb: int) -> list[dict]:
    """days 日前から今日まで毎日 1 件、per_day_kb ずつ増える履歴。"""
    return [obs(days - i, start_kb + per_day_kb * i) for i in range(days + 1)]


# --- 2. 単位 -------------------------------------------------------------------------------------


def test_units_kib_and_mib_and_gib_constant():
    assert rsb.KIB_PER_GIB == 1_048_576
    assert rsb.mib(1536) == 1.5
    assert rsb.size_view(10 * MIB + 103) == {"kib": 10 * MIB + 103, "mib": 10.1}
    latest = only(run(obs(0, 2048)))["latest"]
    assert latest["size"] == {"kib": 2048, "mib": 2.0}


def test_level_thresholds_are_one_constant_and_named():
    assert rsb.level_for(GIB // 2 - 1) == "NORMAL"
    assert rsb.level_for(GIB // 2) == "CAUTION"
    assert rsb.level_for(GIB) == "ANALYZE"
    assert rsb.level_for(4 * GIB - 1) == "ANALYZE"
    assert rsb.level_for(4 * GIB) == "REDESIGN_SOON"
    result = run(obs(0, 100))
    assert "GitHub の強制上限ではない" in result["thresholds"]["note"]
    assert "GitHub の強制上限ではない" in result["note"]


# --- 1. 入力の検査 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad, reason",
    [
        ("not a dict", "not_an_object"),
        ({**obs(0, 1), "repo": "no-slash"}, "invalid_repo"),
        ({**obs(0, 1), "observed_at": "2026-12-23T09:00:00"}, "invalid_observed_at"),
        ({**obs(0, 1), "observed_at": "yesterday"}, "invalid_observed_at"),
        ({**obs(0, 1), "status": "MAYBE"}, "invalid_status"),
        ({k: v for k, v in obs(0, 1).items() if k != "size_kb"}, "missing_size_kb"),
        ({**obs(0, 1), "size_kb": -5}, "invalid_size_kb"),
        ({**obs(0, 1), "size_kb": 1.5}, "invalid_size_kb"),
        ({**obs(0, 1), "size_kb": True}, "invalid_size_kb"),
        ({**obs(0, 1), "size_kb": "100"}, "invalid_size_kb"),
        ({**obs(0, 1), "source": ""}, "invalid_source"),
    ],
)
def test_invalid_entries_go_to_rejected_with_reason(bad, reason):
    result = run(obs(1, 100), bad)
    assert result["counts"]["rejected"] == 1
    assert result["rejected"] == [{"index": 1, "reason": reason}]
    assert only(result)["latest"]["size"]["kib"] == 100


def test_wrong_schema_is_input_error():
    with pytest.raises(rsb.InputError):
        rsb.evaluate({"schema": "other", "observations": []}, AS_OF)
    with pytest.raises(rsb.InputError):
        rsb.evaluate({"schema": rsb.INPUT_SCHEMA, "observations": {}}, AS_OF)
    with pytest.raises(rsb.InputError):
        rsb.evaluate(doc(), datetime(2026, 12, 23, 12, 0))


def test_z_suffix_is_accepted():
    item = {**obs(0, 10), "observed_at": "2026-12-23T00:00:00Z"}
    assert run(item)["counts"]["rejected"] == 0


# --- 3. 同日重複 -----------------------------------------------------------------------------------


def test_same_jst_day_keeps_last_ok_and_counts_duplicates():
    result = only(
        run(
            obs(1, 100, hour=8),
            obs(1, 300, hour=20),
            obs(1, None, status="FETCH_FAILED", hour=22),
            obs(1, 200, hour=10),
        )
    )
    assert result["duplicates_dropped"] == 3
    # JST 日付で同じ日。最後の OK（20時の 300）を採用する。
    assert result["latest"]["size"]["kib"] == 300
    assert result["missing_days"] == [{"jst_date": "2026-12-23", "reason": "NO_OBSERVATION"}]


def test_jst_day_boundary_uses_jst_not_utc():
    # 2026-12-22T16:00Z は JST 12/23 01:00、2026-12-22T14:00Z は JST 12/22 23:00
    a = {**obs(0, 100), "observed_at": "2026-12-22T14:00:00Z"}
    b = {**obs(0, 200), "observed_at": "2026-12-22T16:00:00Z"}
    result = only(run(a, b))
    assert result["duplicates_dropped"] == 0
    assert result["latest"]["jst_date"] == "2026-12-23"


# --- 4. 欠測と変化なし -----------------------------------------------------------------------------


def test_fetch_failure_is_missing_not_zero_or_unchanged():
    result = only(
        run(
            obs(3, 1000),
            obs(2, None, status="FETCH_FAILED"),
            obs(1, None, status="FORBIDDEN"),
            obs(0, None),  # OK だが size_kb が null
        )
    )
    assert result["missing_days"] == [
        {"jst_date": "2026-12-21", "reason": "FETCH_FAILED"},
        {"jst_date": "2026-12-22", "reason": "FORBIDDEN"},
        {"jst_date": "2026-12-23", "reason": "NULL_SIZE"},
    ]
    assert result["unchanged_days"] == []
    # 最新の OK は 3 日前の 1000 のまま。0 にしない。
    assert result["latest"]["size"]["kib"] == 1000
    assert result["state"] == "STALE"


def test_unchanged_ok_is_distinguished_from_failure():
    result = only(run(obs(2, 500), obs(1, 500), obs(0, 500)))
    assert result["missing_days"] == []
    assert result["unchanged_days"] == ["2026-12-22", "2026-12-23"]


def test_failure_size_value_is_ignored():
    result = only(run(obs(1, 100), obs(0, 999_999, status="FETCH_FAILED")))
    assert result["latest"]["size"]["kib"] == 100
    assert result["missing_days"] == [{"jst_date": "2026-12-23", "reason": "FETCH_FAILED"}]


def test_no_ok_at_all_is_no_data_unknown():
    result = only(run(obs(0, None, status="FETCH_FAILED")))
    assert result["state"] == "NO_DATA"
    assert result["level"] == "UNKNOWN"
    assert result["latest"] is None
    assert result["delta_7d"]["status"] == "UNKNOWN"
    assert result["projection_1gib"]["status"] == "UNKNOWN"
    assert result["warnings"] == []


def test_allowed_repo_without_observations_is_no_data():
    result = only(run())
    assert result["state"] == "NO_DATA"
    assert result["missing_days"] == []


# --- 5. 未来の観測 ---------------------------------------------------------------------------------


def test_future_observations_are_excluded_and_counted():
    result = run(obs(1, 100), {**obs(0, 999), "observed_at": (AS_OF + timedelta(minutes=1)).isoformat()})
    assert result["counts"]["future_excluded"] == 1
    assert only(result)["latest"]["size"]["kib"] == 100


# --- 6. 増分と STALE ------------------------------------------------------------------------------


def test_insufficient_history_is_unknown():
    result = only(run(obs(3, 100), obs(0, 200)))
    assert result["delta_7d"] == {"status": "UNKNOWN", "reason": "insufficient_history", "window_days": 7}
    assert result["delta_30d"]["status"] == "UNKNOWN"
    assert result["projection_1gib"] == {
        "status": "UNKNOWN",
        "reason": "insufficient_history",
        "target": {"kib": GIB, "mib": 1024.0},
    }


def test_delta_uses_nearest_ok_on_or_before_target_day():
    # 7日前は欠測、9日前の OK を基準にする（その日以前で最も近い OK）。
    result = only(run(obs(9, 1000), obs(7, None, status="FETCH_FAILED"), obs(5, 1500), obs(0, 3048)))
    delta = result["delta_7d"]
    assert delta["status"] == "OK"
    assert delta["base"]["jst_date"] == "2026-12-14"
    assert delta["change"] == {"kib": 2048, "mib": 2.0}
    assert delta["span_days"] == 9.0


def test_stale_when_latest_ok_older_than_two_days():
    assert only(run(obs(2, 100, hour=13)))["state"] == "OK"
    assert only(run(obs(3, 100)))["state"] == "STALE"


# --- 7. 1GiB 到達予測 -----------------------------------------------------------------------------


def test_projection_requires_30_days():
    result = only(run(*daily(29, 100_000, 1000)))
    assert result["delta_7d"]["status"] == "OK"
    assert result["projection_1gib"]["status"] == "UNKNOWN"


def test_projection_linear_on_recent_30_days():
    result = only(run(*daily(40, 100_000, 1000)))
    proj = result["projection_1gib"]
    assert proj["status"] == "PROJECTED"
    latest = 100_000 + 40 * 1000
    assert proj["days_to_target"] == -(-(GIB - latest) // 1000)
    assert proj["slope_per_day"] == {"kib": 1000.0, "mib": 1.0}


@pytest.mark.parametrize("per_day", [0, -500])
def test_zero_or_negative_growth_is_not_applicable(per_day):
    result = only(run(*daily(35, 500_000, per_day)))
    assert result["projection_1gib"]["status"] == "NOT_APPLICABLE"
    assert result["projection_1gib"]["reason"] == "non_positive_growth"
    assert not [w for w in result["warnings"] if w["kind"] == rsb.WARNING_PROJECTED_1GIB_90D]


def test_already_over_1gib_is_already_reached():
    result = only(run(obs(0, GIB + 1)))
    assert result["projection_1gib"]["status"] == "ALREADY_REACHED"
    assert result["level"] == "ANALYZE"


# --- #1684 P3-1: 到達予測の基準期間 ------------------------------------------------------------------


def on(month: int, day: int, size_kb, status: str = "OK", hour: int = 9) -> dict:
    """2026 年の month/day hour 時（JST）の観測。"""
    moment = datetime(2026, month, day, hour, 0, tzinfo=JST)
    return {**obs(0, size_kb, status=status), "observed_at": moment.isoformat()}


def test_projection_base_too_old_is_unknown_and_shows_base():
    # 6/1 と 12/22 だけ。30日前以前で最も近い OK は 6/1（204 日前）で、直近の増え方を表さない。
    result = only(run(on(6, 1, 100 * MIB), on(12, 22, 800 * MIB)))
    proj = result["projection_1gib"]
    assert proj["status"] == "UNKNOWN"
    assert proj["reason"] == "base_too_old"
    assert proj["base"]["jst_date"] == "2026-06-01"
    assert proj["span_days"] == 204.0
    assert proj["method"] == rsb.PROJECTION_METHOD
    assert "days_to_target" not in proj
    assert rsb.WARNING_PROJECTED_1GIB_90D not in kinds(run(on(6, 1, 100 * MIB), on(12, 22, 800 * MIB)))


@pytest.mark.parametrize("gap, status", [(45, "PROJECTED"), (46, "UNKNOWN")])
def test_projection_base_gap_boundary_45_days(gap, status):
    assert rsb.PROJECTION_MAX_BASE_GAP_DAYS == 45
    proj = only(run(obs(gap, 100 * MIB), obs(0, 200 * MIB)))["projection_1gib"]
    assert proj["status"] == status
    assert proj["span_days"] == float(gap)
    assert proj["base"]["jst_date"] == (AS_OF - timedelta(days=gap)).date().isoformat()
    if status == "UNKNOWN":
        assert proj["reason"] == "base_too_old"
    else:
        assert proj["method"] == "linear_base_30d_or_earlier"


def test_projection_reports_base_and_span_when_projected():
    proj = only(run(*daily(40, 100_000, 1000)))["projection_1gib"]
    assert proj["status"] == "PROJECTED"
    assert proj["base"]["jst_date"] == "2026-11-23"
    assert proj["span_days"] == 30.0


def test_thresholds_expose_projection_max_base_gap():
    assert run(obs(0, 100))["thresholds"]["projection_max_base_gap_days"] == 45


# --- #1684 P3-2: 欠測日の理由は observed_at 順で最後の失敗 -------------------------------------------


@pytest.mark.parametrize("reverse", [False, True])
def test_missing_reason_uses_last_failure_by_time_not_input_order(reverse):
    failures = [obs(1, None, status="FETCH_FAILED", hour=9), obs(1, None, status="FORBIDDEN", hour=15)]
    if reverse:
        failures.reverse()
    result = only(run(obs(2, 100), *failures, obs(0, 100)))
    assert result["missing_days"] == [{"jst_date": "2026-12-22", "reason": "FORBIDDEN"}]


def test_missing_reason_same_time_keeps_input_order():
    a = obs(1, None, status="FORBIDDEN")
    b = obs(1, None, status="FETCH_FAILED")
    assert only(run(obs(2, 100), a, b, obs(0, 100)))["missing_days"][0]["reason"] == "FETCH_FAILED"
    assert only(run(obs(2, 100), b, a, obs(0, 100)))["missing_days"][0]["reason"] == "FORBIDDEN"


# --- #1684 P3-3: 最新が古いときの理由 stale_latest -----------------------------------------------------


def test_stale_latest_reason_is_distinct_from_insufficient_history():
    # 最新の OK が 10 日前。7日窓の中に OK が無いのは履歴不足ではなく最新が古いため。
    result = only(run(obs(40, 100), obs(10, 200)))
    assert result["state"] == "STALE"
    assert result["delta_7d"] == {"status": "UNKNOWN", "reason": "stale_latest", "window_days": 7}
    assert result["delta_30d"]["status"] == "OK"  # 30日窓には 40 日前の基準がある


def test_stale_latest_only_one_observation():
    result = only(run(obs(10, 200)))
    assert result["delta_7d"]["reason"] == "stale_latest"
    assert result["delta_30d"]["reason"] == "insufficient_history"  # 30日前以前の OK が無い


def test_stale_latest_also_for_30d_and_projection():
    result = only(run(obs(80, 100), obs(35, 200)))
    assert result["delta_30d"] == {"status": "UNKNOWN", "reason": "stale_latest", "window_days": 30}
    assert result["projection_1gib"]["status"] == "UNKNOWN"
    assert result["projection_1gib"]["reason"] == "stale_latest"


def test_short_but_fresh_history_stays_insufficient_history():
    result = only(run(obs(3, 100), obs(0, 200)))
    assert result["state"] == "OK"
    assert result["delta_7d"]["reason"] == "insufficient_history"


# --- 9. 早期警告 ----------------------------------------------------------------------------------


def kinds(result: dict) -> set[str]:
    return {w["kind"] for w in only(result)["warnings"]}


def test_rapid_growth_7d_warning_at_50mib():
    assert rsb.WARNING_RAPID_GROWTH_7D in kinds(run(obs(7, 10_000), obs(0, 10_000 + 50 * MIB)))
    assert rsb.WARNING_RAPID_GROWTH_7D not in kinds(run(obs(7, 10_000), obs(0, 10_000 + 50 * MIB - 1)))


def test_projection_within_90_days_warning():
    # 30 日で 300MiB 増え、残りは 90 日未満で 1GiB に届く。
    near = run(*daily(30, 400 * MIB, 10 * MIB))
    assert only(near)["projection_1gib"]["days_to_target"] <= 90
    assert rsb.WARNING_PROJECTED_1GIB_90D in kinds(near)
    far = run(*daily(30, 100 * MIB, 1 * MIB))
    assert only(far)["projection_1gib"]["days_to_target"] > 90
    assert rsb.WARNING_PROJECTED_1GIB_90D not in kinds(far)


def test_normal_small_repo_has_no_warning():
    result = run(*daily(30, 100 * MIB, 10))
    assert only(result)["warnings"] == []
    assert result["active_warning_count"] == 0


# --- 10. 再通知の抑制 -----------------------------------------------------------------------------


def test_same_warning_is_suppressed_with_previous():
    observations = [obs(7, 600 * MIB), obs(0, 700 * MIB)]
    first = run(*observations)
    assert first["active_warning_count"] == 2
    assert all(not w["suppressed"] for w in only(first)["warnings"])
    second = run(*observations, previous=json.loads(json.dumps(first)))
    assert all(w["suppressed"] for w in only(second)["warnings"])
    assert second["active_warning_count"] == 0
    assert second["previous"] == "USED"


def test_level_up_and_new_kind_are_not_suppressed():
    first = run(obs(0, 600 * MIB))  # CAUTION のみ
    assert kinds(first) == {rsb.WARNING_ALERT_LEVEL}
    second = run(obs(7, 1000 * MIB), obs(0, 1100 * MIB), previous=first)  # ANALYZE + 急増
    warnings = {w["kind"]: w for w in only(second)["warnings"]}
    assert warnings[rsb.WARNING_ALERT_LEVEL]["level"] == "ANALYZE"
    assert not warnings[rsb.WARNING_ALERT_LEVEL]["suppressed"]
    assert not warnings[rsb.WARNING_RAPID_GROWTH_7D]["suppressed"]


def test_invalid_previous_does_not_suppress():
    result = run(obs(0, 600 * MIB), previous={"schema": "something-else"})
    assert result["previous"] == "INVALID"
    assert result["active_warning_count"] == 1


# --- 11. 公開・非公開の分離 ------------------------------------------------------------------------


def test_non_allowlisted_repo_never_appears_in_output():
    hidden = [
        obs(7, 1, repo=SECRET_REPO),
        obs(0, SECRET_SIZE, repo=SECRET_REPO),
        obs(0, None, status="FORBIDDEN", repo=SECRET_REPO.upper()),
    ]
    previous = {
        "schema": rsb.OUTPUT_SCHEMA,
        "repos": [{"warnings": [{"repo": SECRET_REPO, "kind": "ALERT_LEVEL", "level": "REDESIGN_SOON"}]}],
    }
    result = run(obs(0, 100), *hidden, previous=previous)
    assert result["counts"]["excluded_non_public"] == 3
    text = json.dumps(result, ensure_ascii=False)
    for needle in (SECRET_REPO, SECRET_REPO.lower(), SECRET_REPO.upper(), "Hidden-Data", str(SECRET_SIZE), "759548"):
        assert needle.lower() not in text.lower()
    assert [r["repo"] for r in result["repos"]] == [LAB]


def test_rejected_entries_do_not_echo_values():
    bad = {**obs(0, SECRET_SIZE, repo=SECRET_REPO), "status": "WEIRD"}
    result = run(obs(0, 100), bad)
    text = json.dumps(result, ensure_ascii=False)
    assert "Hidden-Data" not in text and str(SECRET_SIZE) not in text
    assert result["rejected"] == [{"index": 1, "reason": "invalid_status"}]


def test_allowlist_match_is_case_insensitive_and_uses_allowlist_spelling():
    result = run(obs(0, 100, repo=LAB.lower()))
    assert only(result)["repo"] == LAB
    assert result["counts"]["excluded_non_public"] == 0


# --- 12. CLI（読み取り専用、--output のときだけ1ファイル） --------------------------------------------


def test_cli_stdout_and_output_file(tmp_path, capsys):
    src = tmp_path / "obs.json"
    src.write_text(json.dumps(doc(obs(0, 600 * MIB))), encoding="utf-8")
    assert rsb.main([str(src), "--as-of", AS_OF.isoformat()]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["schema"] == rsb.OUTPUT_SCHEMA

    out = tmp_path / "out.json"
    before = set(tmp_path.iterdir())
    assert rsb.main([str(src), "--as-of", AS_OF.isoformat(), "--output", str(out)]) == 0
    assert capsys.readouterr().out == ""
    assert set(tmp_path.iterdir()) - before == {out}
    written = json.loads(out.read_text(encoding="utf-8"))

    assert rsb.main([str(src), "--as-of", AS_OF.isoformat(), "--previous", str(out)]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["active_warning_count"] == 0
    assert written["active_warning_count"] == 1


def test_cli_errors_return_2(tmp_path, capsys):
    src = tmp_path / "obs.json"
    src.write_text("{not json", encoding="utf-8")
    assert rsb.main([str(src), "--as-of", AS_OF.isoformat()]) == 2
    assert "ERROR" in capsys.readouterr().err
    src.write_text(json.dumps(doc()), encoding="utf-8")
    assert rsb.main([str(src), "--as-of", "2026-12-23T12:00:00"]) == 2
    assert "ERROR" in capsys.readouterr().err
    assert rsb.main([str(src), "--as-of", AS_OF.isoformat(), "--allow-repo", "bad"]) == 2
    assert "ERROR" in capsys.readouterr().err


def test_cli_broken_previous_does_not_block_or_suppress(tmp_path, capsys):
    src = tmp_path / "obs.json"
    src.write_text(json.dumps(doc(obs(0, 600 * MIB))), encoding="utf-8")
    prev = tmp_path / "prev.json"
    prev.write_text("garbage", encoding="utf-8")
    assert rsb.main([str(src), "--as-of", AS_OF.isoformat(), "--previous", str(prev)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["previous"] == "INVALID"
    assert result["active_warning_count"] == 1


def test_module_has_no_network_imports():
    source = open(rsb.__file__, encoding="utf-8").read()
    for name in ("urllib", "requests", "http.client", "socket", "subprocess"):
        assert f"import {name}" not in source
