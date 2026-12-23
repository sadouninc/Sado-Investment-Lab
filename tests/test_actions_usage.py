"""#1699（#1677 S4）: Actions の実行記録・artifact の計算 ``actions-usage-v1``。合成データのみ。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from scripts import actions_usage as au

JST = timezone(timedelta(hours=9))
# 2026-12-23 16:00 JST = 07:00 UTC
AS_OF = datetime(2026, 12, 23, 16, 0, tzinfo=JST)

SECRET_ACTOR = "hidden-actor-Qx1"
SECRET_MESSAGE = "ひみつのコミットメッセージZz8"
SECRET_TITLE = "ひみつのタイトルTt3"
SECRET_BRANCH = "secret-branch-Bb5"


def run(
    rid: int,
    *,
    name: str = "Publish",
    path: str = ".github/workflows/publish.yml",
    status: str = "completed",
    conclusion: str | None = "success",
    created: str | None = "2026-12-23T01:00:00Z",
    started: str | None = "2026-12-23T01:00:00Z",
    updated: str | None = "2026-12-23T01:05:00Z",
    attempt: int | None = 1,
) -> dict:
    record = {
        "id": rid,
        "name": name,
        "path": path,
        "status": status,
        "conclusion": conclusion,
        "created_at": created,
        "run_started_at": started,
        "updated_at": updated,
        "run_attempt": attempt,
        "actor": {"login": SECRET_ACTOR},
        "triggering_actor": {"login": SECRET_ACTOR},
        "head_commit": {"message": SECRET_MESSAGE, "author": {"name": SECRET_ACTOR}},
        "display_title": SECRET_TITLE,
        "head_branch": SECRET_BRANCH,
    }
    return record


def runs_doc(*runs: dict) -> dict:
    return {"total_count": len(runs), "workflow_runs": list(runs)}


def artifact(aid: int, size: int = 100, *, expired: bool = False, expires: str | None = "2027-01-10T00:00:00Z", name: str = "site", run_id: int | None = 1) -> dict:
    record = {"id": aid, "name": name, "size_in_bytes": size, "expired": expired, "expires_at": expires}
    if run_id is not None:
        record["workflow_run"] = {"id": run_id, "head_branch": SECRET_BRANCH}
    return record


def artifacts_doc(*items: dict) -> dict:
    return {"total_count": len(items), "artifacts": list(items)}


def evaluate(*run_docs, artifact_docs=(), as_of: datetime = AS_OF, top: int = 10) -> dict:
    return au.evaluate(
        [(f"runs{i}.json", d) for i, d in enumerate(run_docs)],
        [(f"art{i}.json", d) for i, d in enumerate(artifact_docs)],
        as_of,
        top,
    )


def only_workflow(result: dict) -> dict:
    assert len(result["workflows"]) == 1
    return result["workflows"][0]


# --- 7/30 日の境界（JST 日付） -------------------------------------------------------------------


def test_window_boundaries_use_jst_dates():
    result = evaluate(
        runs_doc(
            # 7日窓の初日 12/17 JST の 00:00（UTC では 12/16 15:00）→ 7日窓に入る
            run(1, created="2026-12-16T15:00:00Z"),
            # 12/16 JST 23:59（UTC 12/16 14:59）→ 7日窓の外、30日窓の中
            run(2, created="2026-12-16T14:59:00Z"),
            # 30日窓の初日 11/24 JST の 00:00 → 30日窓に入る
            run(3, created="2026-11-23T15:00:00Z"),
            # 11/23 JST 23:59 → 窓の外（before_window）
            run(4, created="2026-11-23T14:59:00Z"),
        )
    )
    w = only_workflow(result)
    assert w["last_7d"]["from_jst"] == "2026-12-17"
    assert w["last_7d"]["to_jst"] == "2026-12-23"
    assert w["last_30d"]["from_jst"] == "2026-11-24"
    assert w["last_7d"]["runs"] == 1
    assert w["last_30d"]["runs"] == 3
    assert w["before_window"] == 1
    assert w["runs_in_input"] == 4


def test_runs_after_as_of_are_not_in_any_window():
    result = evaluate(
        runs_doc(
            run(1, created="2026-12-23T06:59:59Z"),  # 15:59:59 JST、as_of より前
            run(2, created="2026-12-23T07:00:01Z"),  # as_of より後（同じ JST 日付）
            run(3, created="2026-12-24T01:00:00Z"),
        )
    )
    w = only_workflow(result)
    assert w["last_7d"]["runs"] == 1
    assert w["last_30d"]["runs"] == 1
    assert w["after_as_of"] == 2


def test_created_at_missing_falls_back_to_run_started_at_then_undated():
    result = evaluate(
        runs_doc(
            run(1, created=None, started="2026-12-22T01:00:00Z", updated="2026-12-22T01:01:00Z"),
            run(2, created="壊れた時刻", started=None, updated=None),
        )
    )
    w = only_workflow(result)
    assert w["last_7d"]["runs"] == 1
    assert w["undated"] == 1
    assert w["runs_in_input"] == 2


# --- conclusion 別の件数と未完了 -----------------------------------------------------------------


def test_conclusion_buckets_and_incomplete():
    result = evaluate(
        runs_doc(
            run(1, conclusion="success"),
            run(2, conclusion="failure"),
            run(3, conclusion="cancelled"),
            run(4, conclusion="skipped"),
            run(5, conclusion="timed_out"),
            run(6, conclusion="action_required"),
            run(7, status="in_progress", conclusion=None),
            run(8, status="queued", conclusion=None),
            run(9, conclusion=None),  # completed なのに conclusion が null
        )
    )
    s = only_workflow(result)["last_7d"]
    assert s["runs"] == 9
    assert s["conclusions"] == {
        "success": 1,
        "failure": 1,
        "cancelled": 1,
        "skipped": 1,
        "other": 3,
        "incomplete": 2,
    }
    assert s["other_breakdown"] == {"action_required": 1, "null": 1, "timed_out": 1}


# --- 失敗率 ---------------------------------------------------------------------------------------


def test_failure_rate_numerator_and_denominator():
    result = evaluate(
        runs_doc(
            run(1, conclusion="success"),
            run(2, conclusion="success"),
            run(3, conclusion="failure"),
            run(4, conclusion="timed_out"),
            run(5, conclusion="cancelled"),  # 分母に入れない
            run(6, conclusion="skipped"),  # 分母に入れない
            run(7, status="in_progress", conclusion=None),  # 未完了は分母に入れない
        )
    )
    fr = only_workflow(result)["last_7d"]["failure_rate"]
    assert fr == {"numerator": 2, "denominator": 4, "rate": 0.5}


def test_failure_rate_zero_denominator_is_unknown_not_zero():
    result = evaluate(runs_doc(run(1, conclusion="cancelled"), run(2, status="queued", conclusion=None)))
    fr = only_workflow(result)["last_7d"]["failure_rate"]
    assert fr == {"numerator": 0, "denominator": 0, "rate": "UNKNOWN"}
    assert fr["rate"] != 0


def test_failure_rate_empty_window_is_unknown():
    result = evaluate(runs_doc(run(1, created="2026-12-01T01:00:00Z")))
    w = only_workflow(result)
    assert w["last_7d"]["runs"] == 0
    assert w["last_7d"]["failure_rate"]["rate"] == "UNKNOWN"
    assert w["last_30d"]["failure_rate"]["rate"] == 0.0


# --- 所要時間 -------------------------------------------------------------------------------------


def test_wall_clock_total_median_max():
    result = evaluate(
        runs_doc(
            run(1, started="2026-12-23T01:00:00Z", updated="2026-12-23T01:01:00Z"),  # 60
            run(2, started="2026-12-23T01:00:00Z", updated="2026-12-23T01:03:00Z"),  # 180
            run(3, started="2026-12-23T01:00:00Z", updated="2026-12-23T01:10:00Z"),  # 600
            run(4, started="2026-12-23T01:00:00Z", updated="2026-12-23T01:00:30Z", conclusion="failure"),  # 30
        )
    )
    d = only_workflow(result)["last_7d"]["wall_clock_seconds_approx"]
    assert d == {"runs_measured": 4, "runs_excluded": 0, "total": 870, "median": 120, "max": 600}


def test_wall_clock_excludes_unreadable_times_and_incomplete_runs():
    result = evaluate(
        runs_doc(
            run(1, started="2026-12-23T01:00:00Z", updated="2026-12-23T01:02:00Z"),
            run(2, started=None),  # 開始が読めない
            run(3, updated="not-a-time"),  # 終了が読めない
            run(4, started="2026-12-23T01:05:00Z", updated="2026-12-23T01:00:00Z"),  # 逆順
            run(5, status="in_progress", conclusion=None),  # 未完了は計算しない（除外数にも入れない）
        )
    )
    s = only_workflow(result)["last_7d"]
    assert s["runs"] == 5  # 件数は出す
    assert s["wall_clock_seconds_approx"] == {
        "runs_measured": 1,
        "runs_excluded": 3,
        "total": 120,
        "median": 120,
        "max": 120,
    }


def test_wall_clock_empty_is_null_not_zero_for_median_and_max():
    result = evaluate(runs_doc(run(1, status="queued", conclusion=None)))
    d = only_workflow(result)["last_7d"]["wall_clock_seconds_approx"]
    assert d["median"] is None and d["max"] is None and d["runs_measured"] == 0


# --- run_attempt と id の重複 --------------------------------------------------------------------


def test_duplicate_ids_across_pages_are_merged():
    page1 = runs_doc(run(1), run(2))
    page2 = runs_doc(run(2), run(3))
    result = evaluate(page1, page2)
    assert only_workflow(result)["last_7d"]["runs"] == 3
    assert result["totals"]["duplicates_merged"] == 1


def test_duplicate_keeps_newer_snapshot():
    old = run(1, status="in_progress", conclusion=None, updated="2026-12-23T01:01:00Z")
    new = run(1, status="completed", conclusion="failure", updated="2026-12-23T01:09:00Z")
    result = evaluate(runs_doc(new), runs_doc(old))
    s = only_workflow(result)["last_7d"]
    assert s["runs"] == 1
    assert s["conclusions"]["failure"] == 1
    assert s["conclusions"]["incomplete"] == 0


def test_run_attempts_are_counted_as_separate_tries():
    result = evaluate(
        runs_doc(
            run(1, attempt=1, conclusion="failure"),
            run(1, attempt=2, conclusion="success"),
            run(1, attempt=2, conclusion="success"),  # 同じ試行の重複は1件
            run(2, attempt=None),  # null は 1 とみなす
        )
    )
    s = only_workflow(result)["last_7d"]
    assert s["runs"] == 3
    assert s["retry_attempts"] == 1
    assert s["failure_rate"] == {"numerator": 1, "denominator": 3, "rate": 0.3333}
    assert result["totals"]["duplicates_merged"] == 1


# --- workflow ごと・全体 --------------------------------------------------------------------------


def test_grouped_by_workflow_and_totals():
    result = evaluate(
        runs_doc(
            run(1),
            run(2, conclusion="failure"),
            run(3, name="yume-daily", path=".github/workflows/yume-daily.yml"),
            run(4, name="yume-daily", path=".github/workflows/yume-daily.yml", created="2026-12-01T01:00:00Z"),
            run(5, name="monitor", path=".github/workflows/monitor.yml"),
        )
    )
    names = [(w["name"], w["path"]) for w in result["workflows"]]
    assert names[0] == ("Publish", ".github/workflows/publish.yml")  # 30日の実行数の多い順
    assert len(names) == 3
    totals = result["totals"]
    assert totals["workflows"] == 3
    assert totals["runs_in_input"] == 5
    assert totals["last_7d"]["runs"] == 4
    assert totals["last_30d"]["runs"] == 5
    assert totals["last_30d"]["failure_rate"] == {"numerator": 1, "denominator": 5, "rate": 0.2}


def test_workflow_with_only_path_or_only_name():
    result = evaluate(runs_doc(run(1, name=None), run(2, path=None)))
    keys = sorted(((w["name"], w["path"]) for w in result["workflows"]), key=str)
    assert (None, ".github/workflows/publish.yml") in keys
    assert ("Publish", None) in keys


# --- artifact -----------------------------------------------------------------------------------


def test_artifacts_counts_sizes_remaining_and_top():
    result = evaluate(
        runs_doc(run(1)),
        artifact_docs=[
            artifacts_doc(
                artifact(1, 500, expires="2026-12-25T00:00:00Z"),  # 残り約1.4日 → within_7d
                artifact(2, 300, expires="2027-01-10T00:00:00Z"),  # 約17日 → within_30d
                artifact(3, 900, expires="2027-03-01T00:00:00Z"),  # over_30d
                artifact(4, 50, expires=None),  # unknown
                artifact(5, 1000, expired=True, expires="2026-12-01T00:00:00Z"),
            ),
            artifacts_doc(artifact(2, 300, expires="2027-01-10T00:00:00Z")),  # 重複
        ],
        top=3,
    )
    a = result["artifacts"]
    assert a["artifacts"] == 5
    assert a["duplicates_merged"] == 1
    assert a["expired"] == {"false": 4, "true": 1}
    assert a["size_in_bytes"] == {"total": 2750, "not_expired": 1750, "expired": 1000}
    assert a["remaining_days_not_expired"] == {"within_7d": 1, "within_30d": 1, "over_30d": 1, "unknown": 1}
    assert [x["size_in_bytes"] for x in a["largest_first"]] == [1000, 900, 500]
    assert set(a["largest_first"][0]) == {"name", "size_in_bytes", "workflow_run_id", "expired"}


def test_artifact_remaining_boundaries():
    # as_of = 2026-12-23T07:00:00Z。ちょうど 7 日後は within_7d、ちょうど 30 日後は within_30d
    result = evaluate(
        runs_doc(run(1)),
        artifact_docs=[
            artifacts_doc(
                artifact(1, expires="2026-12-30T07:00:00Z"),
                artifact(2, expires="2026-12-30T07:00:01Z"),
                artifact(3, expires="2027-01-22T07:00:00Z"),
                artifact(4, expires="2027-01-22T07:00:01Z"),
                artifact(5, expires="2026-12-20T00:00:00Z"),  # 期限切れなのに expired=false → within_7d
            )
        ],
    )
    assert result["artifacts"]["remaining_days_not_expired"] == {
        "within_7d": 2,
        "within_30d": 2,
        "over_30d": 1,
        "unknown": 0,
    }


def test_no_artifact_files_gives_null():
    assert evaluate(runs_doc(run(1)))["artifacts"] is None


# --- 壊れた入力 ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("document", "code"),
    [
        ([], au.INVALID_NOT_OBJECT),
        ({"runs": []}, au.INVALID_MISSING_WORKFLOW_RUNS),
        ({"workflow_runs": "x"}, au.INVALID_MISSING_WORKFLOW_RUNS),
        ({"workflow_runs": ["x"]}, au.INVALID_BAD_RUN),
        ({"workflow_runs": [{"name": "Publish"}]}, au.INVALID_BAD_RUN),  # id なし
        ({"workflow_runs": [{"id": "1", "name": "Publish"}]}, au.INVALID_BAD_RUN),
        ({"workflow_runs": [{"id": 1}]}, au.INVALID_BAD_RUN),  # name も path も無い
        ({"workflow_runs": [{"id": 1, "name": "P", "run_attempt": 0}]}, au.INVALID_BAD_RUN),
    ],
)
def test_invalid_run_file_is_isolated(document, code):
    result = evaluate(document, runs_doc(run(1)))
    assert result["invalid"] == [{"source": "runs0.json", "kind": "runs", "status": "INVALID", "reason": code}]
    assert only_workflow(result)["last_7d"]["runs"] == 1
    assert result["counts"] == {"run_files": 2, "artifact_files": 0, "valid": 1, "invalid": 1}


@pytest.mark.parametrize(
    ("document", "code"),
    [
        ({"workflow_runs": []}, au.INVALID_MISSING_ARTIFACTS),
        ({"artifacts": [{"id": 1, "size_in_bytes": 1}]}, au.INVALID_BAD_ARTIFACT),  # expired なし
        ({"artifacts": [{"id": 1, "size_in_bytes": -1, "expired": False}]}, au.INVALID_BAD_ARTIFACT),
        ({"artifacts": [{"id": 1, "size_in_bytes": True, "expired": False}]}, au.INVALID_BAD_ARTIFACT),
    ],
)
def test_invalid_artifact_file_is_isolated(document, code):
    result = evaluate(runs_doc(run(1)), artifact_docs=[document, artifacts_doc(artifact(9, 10))])
    assert result["invalid"][0]["reason"] == code
    assert result["invalid"][0]["kind"] == "artifacts"
    assert result["artifacts"]["artifacts"] == 1


def test_cli_broken_json_is_invalid_and_others_continue(tmp_path, capsys):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(runs_doc(run(1))), encoding="utf-8")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    out = tmp_path / "out.json"
    code = au.main(["--runs", str(broken), "--runs", str(good), "--as-of", "2026-12-23T16:00:00+09:00", "--output", str(out)])
    assert code == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["invalid"] == [{"source": "broken.json", "kind": "runs", "status": "INVALID", "reason": "INVALID_JSON"}]
    assert result["totals"]["last_7d"]["runs"] == 1
    assert str(tmp_path) not in out.read_text(encoding="utf-8")


def test_cli_all_invalid_exits_2(tmp_path, capsys):
    broken = tmp_path / "broken.json"
    broken.write_text("[]", encoding="utf-8")
    missing = tmp_path / "missing.json"
    code = au.main(["--runs", str(broken), "--artifacts", str(missing), "--as-of", "2026-12-23T07:00:00Z"])
    assert code == 2
    result = json.loads(capsys.readouterr().out)
    assert {x["reason"] for x in result["invalid"]} == {"NOT_OBJECT", "UNREADABLE"}


# --- --as-of 必須 ---------------------------------------------------------------------------------


def test_cli_as_of_is_required(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(runs_doc(run(1))), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        au.main(["--runs", str(good)])
    assert exc.value.code == 2


@pytest.mark.parametrize("value", ["2026-12-23", "2026-12-23T16:00:00", "yesterday"])
def test_cli_as_of_must_have_timezone(tmp_path, capsys, value):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(runs_doc(run(1))), encoding="utf-8")
    assert au.main(["--runs", str(good), "--as-of", value]) == 2
    assert "--as-of" in capsys.readouterr().err


def test_evaluate_rejects_naive_as_of():
    with pytest.raises(au.InputError):
        au.evaluate([("r.json", runs_doc(run(1)))], [], datetime(2026, 12, 23, 16, 0))


def test_as_of_offset_does_not_change_result():
    utc = AS_OF.astimezone(timezone.utc)
    a = evaluate(runs_doc(run(1), run(2, created="2026-12-16T15:00:00Z")))
    b = evaluate(runs_doc(run(1), run(2, created="2026-12-16T15:00:00Z")), as_of=utc)
    assert a["workflows"] == b["workflows"]
    assert a["as_of_jst_date"] == b["as_of_jst_date"] == "2026-12-23"


# --- 出さない項目 -----------------------------------------------------------------------------------


def test_output_does_not_leak_actor_message_title_or_branch():
    result = evaluate(
        runs_doc(run(1), run(2, conclusion="failure"), run(3, status="in_progress", conclusion=None)),
        artifact_docs=[artifacts_doc(artifact(1))],
    )
    text = json.dumps(result, ensure_ascii=False)
    for secret in (SECRET_ACTOR, SECRET_MESSAGE, SECRET_TITLE, SECRET_BRANCH):
        assert secret not in text
    for key in ("actor", "triggering_actor", "head_commit", "display_title", "head_branch"):
        assert f'"{key}"' not in text


def test_schema_and_note():
    result = evaluate(runs_doc(run(1)))
    assert result["schema"] == "actions-usage-v1"
    assert "概算" in result["note"]
    assert "課金" in result["note"]
    assert "wall_clock_seconds_approx" in result["totals"]["last_7d"]
