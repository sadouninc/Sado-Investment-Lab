"""#1704（#1677 S5）: 日報用の「状態と異常」の要約 ``repo-health-digest-v1``。合成データのみ。

入力の fixture は S1〜S4 の計算関数に合成データを通して作る（出力の形を手書きで真似しない）。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from scripts import actions_usage as au
from scripts import issue_read_load as irl
from scripts import repo_health_digest as rhd
from scripts import repo_size_budget as rsb
from scripts import repo_tree_breakdown as rtb

JST = timezone(timedelta(hours=9))
AS_OF = datetime(2026, 12, 23, 21, 0, tzinfo=JST)
LAB = "sadouninc/Sado-Investment-Lab"
PRIVATE_REPO = "sadouninc/Hidden-Private-Repo-Q7"
SECRET_PATH = "secret-dir-Pp4/huge-file-Zz9.bin"
SECRET_USER = "hidden-user-Uu2"
SECRET_BODY = "ひみつのコメント本文Cc6"
SHA = "0123456789abcdef0123456789abcdef01234567"
MIB = 1024 * 1024


# --- fixture（S1〜S4 の本物の計算から作る） --------------------------------------------------------


def size_doc(as_of: datetime = AS_OF, *, sizes_kb: list[int] | None = None, previous=None, include_private: bool = True) -> dict:
    """1日ごとの観測。既定は 40日分で毎日少しずつ増える（警告なし）。"""
    sizes_kb = sizes_kb if sizes_kb is not None else [100_000 + 100 * i for i in range(40)]
    observations = []
    start = as_of - timedelta(days=len(sizes_kb) - 1, hours=1)
    for i, size in enumerate(sizes_kb):
        observations.append(
            {"repo": LAB, "observed_at": (start + timedelta(days=i)).isoformat(), "size_kb": size, "status": "OK", "source": "github_api_repos_size"}
        )
    if include_private:
        observations.append(
            {"repo": PRIVATE_REPO, "observed_at": start.isoformat(), "size_kb": 9_999_999, "status": "OK", "source": "github_api_repos_size"}
        )
    return rsb.evaluate({"schema": rsb.INPUT_SCHEMA, "observations": observations}, as_of, (LAB,), previous)


def tree_doc(*, big: bool = False, previous=None) -> dict:
    entries = [("blob", "data/a.json", 2 * MIB), ("blob", "README.md", 1000), ("blob", SECRET_PATH, (60 if big else 1) * MIB)]
    result = rtb.breakdown(entries, SHA)
    result["compare"] = rtb.compare(result, previous)
    return result


def read_load_doc(as_of: date = AS_OF.date()) -> dict:
    def issue(number: int, n_comments: int, *, head: bool = False) -> dict:
        comments = [
            {"id": number * 1000 + i, "body": SECRET_BODY * (i + 1), "created_at": "2026-12-20T00:00:00Z", "user": {"login": SECRET_USER}}
            for i in range(n_comments)
        ]
        body = "本文"
        if head:
            body += f"<!-- broadcast-head: comment_id={comments[1]['id']} comments=2 -->"
        return {"issue": {"number": number, "body": body, "comments": n_comments}, "comments": comments}

    sources = [("i99.json", issue(99, 3, head=True)), ("i738.json", issue(738, 5)), ("i1208.json", issue(1208, 1)), ("i5.json", issue(5, 2))]
    return irl.evaluate(sources, 100, as_of)


def actions_doc(as_of: datetime = AS_OF, *, conclusions=("success", "failure", "success", "cancelled"), artifacts: bool = True) -> dict:
    runs = []
    for i, conclusion in enumerate(conclusions, start=1):
        moment = (as_of - timedelta(hours=i)).astimezone(timezone.utc).isoformat()
        runs.append(
            {"id": i, "name": "Publish", "path": ".github/workflows/publish.yml", "status": "completed", "conclusion": conclusion,
             "created_at": moment, "run_started_at": moment, "updated_at": moment, "run_attempt": 1,
             "actor": {"login": SECRET_USER}}
        )
    run_sources = [("runs-1.json", {"total_count": len(runs), "workflow_runs": runs})]
    artifact_sources = []
    if artifacts:
        artifact_sources = [("artifacts-1.json", {"artifacts": [
            {"id": 1, "name": "site", "size_in_bytes": 3 * MIB, "expired": False, "expires_at": "2027-01-10T00:00:00Z"},
            {"id": 2, "name": "old", "size_in_bytes": 5 * MIB, "expired": True, "expires_at": "2026-12-01T00:00:00Z"},
        ]})]
    return au.evaluate(run_sources, artifact_sources, as_of)


def all_ok() -> dict:
    return {"size": size_doc(), "tree": tree_doc(), "read_load": read_load_doc(), "actions": actions_doc()}


def run(documents: dict, files: dict | None = None) -> tuple[str, dict]:
    result = rhd.digest(documents, AS_OF, files)
    return result["markdown"], result["json"]


def states(doc: dict) -> dict:
    return {key: value["state"] for key, value in doc["inputs"].items()}


def kinds(doc: dict) -> list[str]:
    return [a["kind"] for a in doc["anomalies"]]


# --- 4入力すべて OK ---------------------------------------------------------------------------------


def test_all_ok_is_short_and_has_no_anomaly():
    md, doc = run(all_ok())
    assert doc["schema"] == "repo-health-digest-v1"
    assert states(doc) == {"size": "OK", "tree": "OK", "read_load": "OK", "actions": "OK"}
    assert doc["anomalies"] == []
    assert doc["summary_line"] == "異常なし（4項目すべて計測済み）"
    lines = md.strip("\n").split("\n")
    assert len(lines) <= 6
    assert lines[0].endswith("異常なし（4項目すべて計測済み）")
    assert "2026-12-23 21:00 JST" in lines[0]


def test_all_ok_line_contents():
    md, _ = run(all_ok())
    size_line = next(l for l in md.splitlines() if l.startswith("- 容量:"))
    assert LAB in size_line and "NORMAL" in size_line and "7日 +" in size_line
    tree_line = next(l for l in md.splitlines() if l.startswith("- ツリー:"))
    assert "0123456（基準時刻なし）" in tree_line and "50MiB 超のファイル 0 件" in tree_line
    read_line = next(l for l in md.splitlines() if l.startswith("- 読込負荷:"))
    # 上位 3 件だけ（文字数の多い順に #738・#99・#5。#1208 は 4 番目なので出ない）
    assert "重い順 #738 " in read_line and "#1208" not in read_line
    assert read_line.count("字/") == 3
    assert "#99 の broadcast-head 以降 1 件" in read_line
    actions_line = next(l for l in md.splitlines() if l.startswith("- Actions:"))
    # success 2・failure 1・cancelled 1 → 分母は cancelled を除いた 3
    assert "直近7日の失敗 1/3" in actions_line
    assert "残っている artifact 3.0 MiB" in actions_line


def test_json_source_fields():
    files = {"size": "/home/someone/private-dir-Dd1/size.json", "tree": "tree.json"}
    md, doc = run(all_ok(), files)
    assert doc["inputs"]["size"]["source_file"] == "size.json"
    assert doc["inputs"]["tree"]["source_file"] == "tree.json"
    assert doc["inputs"]["read_load"]["source_file"] is None
    assert doc["inputs"]["size"]["source_as_of"] == AS_OF.isoformat()
    assert doc["inputs"]["tree"]["source_as_of"] is None
    assert doc["inputs"]["tree"]["reason"] == "no_source_as_of"
    text = md + json.dumps(doc, ensure_ascii=False)
    assert "private-dir-Dd1" not in text and "/home/" not in text


# --- NOT_PROVIDED -----------------------------------------------------------------------------------


def test_some_not_provided_is_unmeasured_not_zero():
    docs = all_ok()
    docs["read_load"] = None
    del docs["actions"]
    md, doc = run(docs)
    assert states(doc)["read_load"] == "NOT_PROVIDED"
    assert states(doc)["actions"] == "NOT_PROVIDED"
    assert doc["summary_line"] == "異常なし（未計測: 読込負荷・Actions）"
    assert "- 読込負荷: 未計測" in md
    assert "- Actions: 未計測" in md
    actions_line = next(l for l in md.splitlines() if l.startswith("- Actions:"))
    assert "0" not in actions_line and "正常" not in actions_line


def test_nothing_provided_never_says_only_no_anomaly():
    md, doc = run({})
    assert doc["summary_line"] == "異常なし（未計測: 容量・ツリー・読込負荷・Actions）"
    assert doc["summary_line"] != "異常なし"
    assert md.count("未計測") == 5  # 総括 + 4 行


def test_artifacts_missing_is_unmeasured():
    docs = all_ok()
    docs["actions"] = actions_doc(artifacts=False)
    md, _ = run(docs)
    assert "artifact 未計測" in md
    assert "artifact 0.0" not in md


def test_failure_rate_zero_denominator_is_not_zero_percent():
    docs = all_ok()
    docs["actions"] = actions_doc(conclusions=("cancelled", "skipped"))
    md, _ = run(docs)
    assert "直近7日の失敗 0/0（分母 0 のため率は不明）" in md
    assert "0%" not in md


# --- INVALID ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key, broken, reason",
    [
        ("size", {"schema": "repo-tree-breakdown-v1"}, "wrong_schema"),
        ("tree", ["not", "object"], "wrong_schema"),
        ("read_load", rhd.Invalid("invalid_json"), "invalid_json"),
        ("actions", rhd.Invalid("unreadable"), "unreadable"),
        ("size", {"schema": "repo-size-budget-v1", "as_of": AS_OF.isoformat()}, "missing_field"),
        ("tree", {"schema": "repo-tree-breakdown-v1", "ref": SHA}, "missing_field"),
        ("read_load", {"schema": "issue-read-load-v1", "as_of_jst": "2026-12-23"}, "missing_field"),
        ("actions", {"schema": "actions-usage-v1", "as_of": "2026-12-23T12:00:00"}, "missing_field"),
    ],
)
def test_invalid_input_is_reported_and_others_still_shown(key, broken, reason):
    docs = all_ok()
    docs[key] = broken
    md, doc = run(docs)
    assert doc["inputs"][key]["state"] == "INVALID"
    assert doc["inputs"][key]["reason"] == reason
    assert {"kind": "INPUT_INVALID", "source": key, "detail": reason} in doc["anomalies"]
    assert doc["summary_line"].startswith("要確認: ")
    assert f"INVALID（{reason}）" in md
    for other in ("size", "tree", "read_load", "actions"):
        if other != key:
            assert doc["inputs"][other]["state"] == "OK"


def test_cli_broken_json_and_missing_file(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    out = tmp_path / "out.md"
    out_json = tmp_path / "out.json"
    code = rhd.main(["--as-of", AS_OF.isoformat(), "--size", str(broken), "--tree", str(tmp_path / "nothing.json"),
                     "--output", str(out), "--json-output", str(out_json)])
    assert code == 0
    doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert doc["inputs"]["size"] == {"state": "INVALID", "reason": "invalid_json", "source_as_of": None, "source_file": "broken.json"}
    assert doc["inputs"]["tree"]["reason"] == "unreadable"
    text = out.read_text(encoding="utf-8") + out_json.read_text(encoding="utf-8")
    assert str(tmp_path) not in text


@pytest.mark.parametrize("value", ["2026-12-23T21:00:00", "not-a-time"])
def test_cli_as_of_needs_timezone(value, capsys):
    assert rhd.main(["--as-of", value]) == 2


def test_cli_as_of_is_required():
    with pytest.raises(SystemExit):
        rhd.main([])


# --- STALE・future_as_of・基準時刻なし --------------------------------------------------------------


def test_stale_input_is_flagged_but_values_shown():
    docs = all_ok()
    docs["size"] = size_doc(AS_OF - timedelta(hours=48))
    docs["actions"] = actions_doc(AS_OF - timedelta(hours=47, minutes=59))
    md, doc = run(docs)
    assert states(doc)["size"] == "STALE"
    assert states(doc)["actions"] == "OK"  # 48 時間未満は古くない
    assert {"kind": "INPUT_STALE", "source": "size"} in doc["anomalies"]
    size_line = next(l for l in md.splitlines() if l.startswith("- 容量:"))
    assert "【古い: 基準 2026-12-21 21:00 JST】" in size_line
    assert LAB in size_line  # 値は出す
    assert "容量の入力が古い" in doc["summary_line"]


def test_read_load_date_is_start_of_jst_day_for_staleness():
    docs = all_ok()
    docs["read_load"] = read_load_doc(date(2026, 12, 21))  # 12/21 00:00 JST → 69 時間前
    _, doc = run(docs)
    assert states(doc)["read_load"] == "STALE"
    docs["read_load"] = read_load_doc(date(2026, 12, 22))  # 12/22 00:00 JST → 45 時間前
    _, doc = run(docs)
    assert states(doc)["read_load"] == "OK"


@pytest.mark.parametrize("key", ["size", "actions", "read_load"])
def test_future_source_as_of_is_invalid(key):
    docs = all_ok()
    if key == "size":
        docs[key] = size_doc(AS_OF + timedelta(minutes=1))
    elif key == "actions":
        docs[key] = actions_doc(AS_OF + timedelta(minutes=1))
    else:
        docs[key] = read_load_doc(date(2026, 12, 24))
    _, doc = run(docs)
    assert doc["inputs"][key] == {"state": "INVALID", "reason": "future_as_of", "source_as_of": None, "source_file": None}


def test_tree_has_no_source_as_of_and_is_never_stale():
    _, doc = run({"tree": tree_doc()})
    assert doc["inputs"]["tree"]["state"] == "OK"
    assert doc["inputs"]["tree"]["reason"] == "no_source_as_of"


# --- 容量の警告と抑制 -------------------------------------------------------------------------------


def rapid_growth_sizes() -> list[int]:
    # 最後の 7 日で 60MiB 増える（RAPID_GROWTH_7D）。
    return [100_000] * 33 + [100_000 + 10 * 1024 * i for i in range(1, 8)]


def test_unsuppressed_size_warning_is_anomaly():
    docs = all_ok()
    docs["size"] = size_doc(sizes_kb=rapid_growth_sizes())
    md, doc = run(docs)
    assert {"kind": "SIZE_WARNING", "source": "size", "detail": "RAPID_GROWTH_7D", "repo": LAB} in doc["anomalies"]
    assert "要確認: 容量の警告 RAPID_GROWTH_7D" in doc["summary_line"]
    assert "警告 RAPID_GROWTH_7D" in md


def test_suppressed_size_warning_is_count_only_and_not_anomaly():
    first = size_doc(sizes_kb=rapid_growth_sizes())
    docs = all_ok()
    docs["size"] = size_doc(sizes_kb=rapid_growth_sizes(), previous=first)
    md, doc = run(docs)
    assert "SIZE_WARNING" not in kinds(doc)
    assert doc["summary_line"] == "異常なし（4項目すべて計測済み）"
    assert "抑制中の警告 1 件" in md
    assert "警告 RAPID_GROWTH_7D" not in md


def test_size_repo_no_data_and_unknown_delta_reason():
    docs = all_ok()
    docs["size"] = size_doc(sizes_kb=[])
    md, doc = run(docs)
    assert {"kind": "SIZE_REPO_NO_DATA", "source": "size", "repo": LAB} in doc["anomalies"]
    size_line = next(l for l in md.splitlines() if l.startswith("- 容量:"))
    assert "データなし" in size_line and "7日増分 不明（no_ok_observation）" in size_line
    assert "0.0 MiB" not in size_line


# --- ツリー -----------------------------------------------------------------------------------------


def test_tree_size_warning_is_count_only():
    docs = all_ok()
    docs["tree"] = tree_doc(big=True)
    md, doc = run(docs)
    assert {"kind": "TREE_SIZE_WARNING", "source": "tree", "count": 1} in doc["anomalies"]
    assert "ツリーの大きいファイル 1 件" in doc["summary_line"]
    assert "50MiB 超のファイル 1 件" in md


def test_tree_compare_used_shows_total_change():
    docs = all_ok()
    docs["tree"] = tree_doc(big=True, previous=tree_doc())
    md, _ = run(docs)
    assert "前回比 +59.0 MiB" in md


# --- 公開・非公開の分離 -----------------------------------------------------------------------------


def test_no_private_names_paths_bodies_or_users_leak():
    docs = all_ok()
    docs["tree"] = tree_doc(big=True)
    files = {"size": "/srv/private-dir-Dd1/size.json", "actions": "../actions.json"}
    md, doc = run(docs, files)
    text = md + json.dumps(doc, ensure_ascii=False)
    for secret in (PRIVATE_REPO, "Hidden-Private-Repo", SECRET_PATH, "secret-dir-Pp4", "huge-file-Zz9", SECRET_USER, SECRET_BODY, "private-dir-Dd1", "/srv/", "../"):
        assert secret not in text
    assert "非公開として除外 1 件" in md


def test_repo_names_come_only_from_size_repos():
    docs = all_ok()
    # 前回の出力に許可リスト外の repo の警告があっても、S1 はそれを使わない。要約にも出ない。
    previous = size_doc()
    previous["repos"][0]["warnings"].append({"kind": "ALERT_LEVEL", "level": "CAUTION", "repo": PRIVATE_REPO, "suppressed": False})
    docs["size"] = size_doc(previous=previous)
    md, doc = run(docs)
    assert PRIVATE_REPO not in md + json.dumps(doc, ensure_ascii=False)


def test_free_text_codes_are_not_echoed():
    docs = all_ok()
    docs["size"]["repos"][0]["level"] = "自由な文章 " + SECRET_BODY
    md, doc = run(docs)
    assert SECRET_BODY not in md + json.dumps(doc, ensure_ascii=False)
    assert " unknown " in md


# --- その他 -----------------------------------------------------------------------------------------


def test_partial_invalid_files_are_anomalies():
    docs = all_ok()
    docs["actions"] = au.evaluate([("runs-1.json", {"workflow_runs": []}), ("runs-2.json", {"nope": 1})], [], AS_OF)
    md, doc = run(docs)
    assert {"kind": "PARTIAL_INVALID", "source": "actions", "count": 1} in doc["anomalies"]
    assert "INVALID のファイル 1 件" in md


def test_markdown_and_json_agree():
    docs = all_ok()
    docs["tree"] = tree_doc(big=True)
    docs["read_load"] = None
    md, doc = run(docs)
    assert md.splitlines()[0].endswith(doc["summary_line"])
    assert doc["summary_line"] == "要確認: ツリーの大きいファイル 1 件（未計測: 読込負荷）"


def test_stale_threshold_is_single_constant():
    assert rhd.STALE_AFTER == timedelta(hours=48)


# --- #1707（S5-F）: 「測れなかった」状態を要確認に出す ---------------------------------------------


# 変更前（#1704 merge 時点 78bea31c）の 4 入力 OK・異常なしの Markdown。正常時の出力を変えないことの固定。
ALL_OK_MARKDOWN_BEFORE_1707 = (
    "**リポジトリの健全性（2026-12-23 21:00 JST）** 異常なし（4項目すべて計測済み）\n"
    "- 容量: sadouninc/Sado-Investment-Lab NORMAL 101.5 MiB、7日 +0.7 MiB（非公開として除外 1 件）\n"
    "- ツリー: 0123456（基準時刻なし） 合計 3.0 MiB、50MiB 超のファイル 0 件\n"
    "- 読込負荷: 重い順 #738 197字/5件、#99 132字/3件、#5 41字/2件；#99 の broadcast-head 以降 1 件\n"
    "- Actions: 直近7日の失敗 1/3、残っている artifact 3.0 MiB\n"
)


def read_load_with_heads(*, marker_id: int | None, extra: tuple[int, ...] = ()) -> dict:
    """#99 の本文に broadcast-head マーカーを置く。marker_id がコメントにない id なら NOT_FOUND。"""

    def issue(number: int, n_comments: int, body: str) -> dict:
        comments = [
            {"id": number * 1000 + i, "body": SECRET_BODY, "created_at": "2026-12-20T00:00:00Z", "user": {"login": SECRET_USER}}
            for i in range(n_comments)
        ]
        return {"issue": {"number": number, "body": body, "comments": n_comments}, "comments": comments}

    marker = "" if marker_id is None else f"{SECRET_BODY}<!-- broadcast-head: comment_id={marker_id} comments=2 -->"
    sources = [("i99.json", issue(99, 3, marker)), ("i738.json", issue(738, 2, "本文"))]
    for number in extra:
        sources.append((f"i{number}.json", issue(number, 1, "<!-- broadcast-head: comment_id=987654321 comments=1 -->")))
    return irl.evaluate(sources, 100, AS_OF.date())


def test_all_ok_output_is_unchanged_by_1707():
    md, doc = run(all_ok())
    assert md == ALL_OK_MARKDOWN_BEFORE_1707
    assert doc["anomalies"] == []
    assert set(doc) == {"schema", "doc", "as_of", "stale_after_hours", "inputs", "anomalies", "summary_line", "note"}


def test_tree_compare_invalid_is_anomaly():
    docs = all_ok()
    docs["tree"] = tree_doc(previous={"schema": "unreadable"})
    assert docs["tree"]["compare"]["status"] == "INVALID"
    md, doc = run(docs)
    assert doc["anomalies"] == [{"kind": rhd.ANOMALY_TREE_COMPARE_INVALID, "source": "tree"}]
    assert rhd.ANOMALY_TREE_COMPARE_INVALID == "TREE_COMPARE_INVALID"
    assert doc["summary_line"] == "要確認: ツリーの前回比 不明（INVALID）"
    assert "異常なし" not in doc["summary_line"]
    tree_line = next(l for l in md.splitlines() if l.startswith("- ツリー:"))
    assert tree_line.endswith("、前回比 不明（INVALID）")
    assert doc["inputs"]["tree"]["state"] == "OK"  # 本体は読めている


def test_tree_compare_invalid_and_big_file_are_both_reported():
    docs = all_ok()
    docs["tree"] = tree_doc(big=True, previous={"schema": "unreadable"})
    _, doc = run(docs)
    assert kinds(doc) == ["TREE_SIZE_WARNING", "TREE_COMPARE_INVALID"]


def test_tree_compare_not_provided_is_not_anomaly():
    docs = all_ok()
    docs["tree"] = tree_doc(previous=None)
    assert docs["tree"]["compare"]["status"] == "NOT_PROVIDED"
    md, doc = run(docs)
    assert doc["anomalies"] == []
    assert "前回比" not in md


def test_broadcast_head_not_found_is_anomaly():
    docs = all_ok()
    docs["read_load"] = read_load_with_heads(marker_id=424242)
    assert [i["broadcast_head"]["status"] for i in docs["read_load"]["issues"] if i["number"] == 99] == ["NOT_FOUND"]
    md, doc = run(docs)
    assert doc["anomalies"] == [{"kind": rhd.ANOMALY_BROADCAST_HEAD_NOT_FOUND, "source": "read_load", "issue": 99}]
    assert rhd.ANOMALY_BROADCAST_HEAD_NOT_FOUND == "BROADCAST_HEAD_NOT_FOUND"
    assert doc["summary_line"] == "要確認: #99 の broadcast-head 未検出"
    read_line = next(l for l in md.splitlines() if l.startswith("- 読込負荷:"))
    assert read_line.endswith("；#99 の broadcast-head 未検出")
    assert "broadcast-head 以降" not in read_line
    # 出るのは識別子と整数だけ。マーカーの id・本文・ユーザー名は出さない。
    text = md + json.dumps(doc, ensure_ascii=False)
    for secret in ("424242", SECRET_BODY, SECRET_USER):
        assert secret not in text
    assert isinstance(doc["anomalies"][0]["issue"], int)


def test_broadcast_head_not_found_on_several_issues_is_sorted():
    docs = all_ok()
    docs["read_load"] = read_load_with_heads(marker_id=424242, extra=(1208,))
    md, doc = run(docs)
    assert [a["issue"] for a in doc["anomalies"]] == [99, 1208]
    assert "；#99 の broadcast-head 未検出、#1208 の broadcast-head 未検出" in md
    assert "987654321" not in md + json.dumps(doc, ensure_ascii=False)


@pytest.mark.parametrize("marker_id, expected", [(None, "ABSENT"), (99001, "FOUND")])
def test_broadcast_head_absent_or_found_is_not_anomaly(marker_id, expected):
    docs = all_ok()
    docs["read_load"] = read_load_with_heads(marker_id=marker_id)
    assert [i["broadcast_head"]["status"] for i in docs["read_load"]["issues"] if i["number"] == 99] == [expected]
    md, doc = run(docs)
    assert doc["anomalies"] == []
    assert "未検出" not in md


def test_broadcast_head_status_with_non_integer_number_is_invalid():
    docs = all_ok()
    docs["read_load"] = read_load_with_heads(marker_id=424242)
    docs["read_load"]["issues"][0]["number"] = "99 " + SECRET_BODY
    md, doc = run(docs)
    assert doc["inputs"]["read_load"]["state"] == "INVALID"
    assert SECRET_BODY not in md + json.dumps(doc, ensure_ascii=False)
