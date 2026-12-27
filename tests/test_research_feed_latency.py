"""#1842（#1647 D5）: 研究速報の投稿→配備の時間の集計。合成のコメントと run のみ（実データは使わない）。"""
from __future__ import annotations

import json
import random

import pytest

from scripts import research_feed_latency as rl

REPO = "https://github.com/sadouninc/Sado-Investment-Lab"
API = "https://api.github.com/repos/sadouninc/Sado-Investment-Lab"
ALLOW = {"issues": [1815], "from_markers": ["[TEST_SCHEDULED]"]}


def record(**overrides) -> dict:
    base = {
        "research_id": "RF-TEST-001",
        "revision": 1,
        "tickers": ["7011"],
        "theme": "防衛（合成）",
        "author": "テスト担当",
        "event_as_of": "2026-12-27T09:00:00+09:00",
        "recorded_at": "2026-12-27T10:00:00+09:00",
        "status": "flash",
        "importance": "normal",
        "summary": "合成の速報。",
        "hypothesis_impact": None,
        "open_questions": [],
        "formal_links": [],
    }
    base.update(overrides)
    return base


def block(data) -> str:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return f"```research-feed-v1\n{text}\n```"


def comment(cid: int, *blocks: str, created: str = "2026-12-27T01:00:00Z", kind: str = "研究速報",
            updated: str | None = None) -> dict:
    body = "\n".join([f"From: 🧪テスト [TEST_SCHEDULED]", f"種別: {kind}", "", *blocks])
    return {
        "id": cid,
        "html_url": f"{REPO}/issues/1815#issuecomment-{cid}",
        "issue_url": f"{API}/issues/1815",
        "created_at": created,
        "updated_at": updated or created,
        "body": body,
    }


def run(rid: int, created: str, updated: str, *, event: str = "issue_comment", conclusion: str | None = "success") -> dict:
    return {
        "id": rid,
        "event": event,
        "conclusion": conclusion,
        "created_at": created,
        "updated_at": updated,
        "html_url": f"{REPO}/actions/runs/{rid}",
    }


def rows_by(report: dict, status: str) -> list[dict]:
    return [r for r in report["rows"] if r["status"] == status]


# --- 行の分類 ---------------------------------------------------------------------------------


def test_accepted_row_has_latency_from_first_success_after_posting():
    c = comment(10, block(record()), created="2026-12-27T01:00:30Z")
    runs = [
        run(1, "2026-12-27T00:59:00Z", "2026-12-27T01:02:00Z"),  # 投稿より前に作成 → 数えない
        run(2, "2026-12-27T01:00:40Z", "2026-12-27T01:03:10Z"),
        run(3, "2026-12-27T01:05:00Z", "2026-12-27T01:07:00Z"),
    ]
    report = rl.build_report([c], runs, ALLOW)
    (row,) = report["rows"]
    assert row["status"] == "accepted"
    assert row["comment_id"] == 10
    assert row["posted_at"] == "2026-12-27T01:00:30Z"
    assert row["deployed_at"] == "2026-12-27T01:03:10Z"
    assert row["deploy_run_id"] == 2
    assert row["deploy_run_event"] == "issue_comment"
    assert row["latency_seconds"] == 160
    assert row["recorded_at"] == "2026-12-27T10:00:00+09:00"
    assert row["event_as_of"] == "2026-12-27T09:00:00+09:00"
    assert row["repost"] is False


def test_failed_cancelled_skipped_and_pull_request_runs_are_skipped():
    c = comment(10, block(record()), created="2026-12-27T01:00:30Z")
    runs = [
        run(1, "2026-12-27T01:01:00Z", "2026-12-27T01:02:00Z", conclusion="failure"),
        run(2, "2026-12-27T01:01:10Z", "2026-12-27T01:02:10Z", conclusion="cancelled"),
        run(3, "2026-12-27T01:01:20Z", "2026-12-27T01:01:30Z", conclusion="skipped"),
        run(4, "2026-12-27T01:01:30Z", "2026-12-27T01:03:00Z", conclusion=None),  # 実行中
        run(5, "2026-12-27T01:01:40Z", "2026-12-27T01:03:30Z", event="pull_request"),
        {"id": "bad", "event": "push", "conclusion": "success"},
        run(6, "2026-12-27T01:10:00Z", "2026-12-27T01:14:00Z", event="push"),
    ]
    report = rl.build_report([c], runs, ALLOW)
    (row,) = report["rows"]
    assert row["deploy_run_id"] == 6
    assert row["deploy_run_event"] == "push"
    assert row["latency_seconds"] == 810
    assert report["inputs"]["runs_malformed"] == 1
    assert report["inputs"]["runs_counted_as_deploy"] == 1


def test_undeployed_row_is_null_not_zero():
    c = comment(10, block(record()), created="2026-12-27T01:00:30Z")
    report = rl.build_report([c], [run(1, "2026-12-27T00:00:00Z", "2026-12-27T00:03:00Z")], ALLOW)
    (row,) = report["rows"]
    assert row["deployed_at"] is None
    assert row["deploy_run_id"] is None
    assert row["latency_seconds"] is None
    s = report["summary"]
    assert s["main"]["candidates"] == 1
    assert s["main"]["n"] == 0
    assert s["main"]["p50_seconds"] is None
    assert s["main"]["max_seconds"] is None
    assert s["undeployed_main"] == 1


def test_superseded_revision_keeps_its_own_comment_and_latency():
    v1 = comment(10, block(record()), created="2026-12-27T01:00:00Z")
    v2 = comment(20, block(record(revision=2, status="corrected", recorded_at="2026-12-27T11:00:00+09:00")),
                 created="2026-12-27T02:00:00Z")
    runs = [run(1, "2026-12-27T01:00:10Z", "2026-12-27T01:02:00Z"), run(2, "2026-12-27T02:00:20Z", "2026-12-27T02:04:00Z")]
    report = rl.build_report([v2, v1], runs, ALLOW)
    (old,) = rows_by(report, "superseded")
    (new,) = rows_by(report, "accepted")
    assert (old["revision"], old["comment_id"], old["latency_seconds"]) == (1, 10, 120)
    assert (new["revision"], new["comment_id"], new["latency_seconds"]) == (2, 20, 240)
    s = report["summary"]
    assert s["superseded"] == 1
    assert s["main"]["n"] == 1  # superseded は主な分母に入らない


def test_collect_stage_rejection_stays_as_row_with_reason():
    bad = record(revision=2)
    bad["source_url"] = "https://example.com/x"  # 抽出器が埋める項目を書いた → collect で除外
    c1 = comment(10, block(record()), created="2026-12-27T01:00:00Z")
    c2 = comment(20, block(bad), created="2026-12-27T02:00:00Z")
    runs = [run(1, "2026-12-27T02:00:20Z", "2026-12-27T02:03:00Z")]
    report = rl.build_report([c1, c2], runs, ALLOW)
    (rej,) = rows_by(report, "rejected")
    assert rej["comment_id"] == 20
    assert rej["block"] == 0
    assert rej["revision"] == 2
    assert rej["rejected_stage"] == "collect"
    assert "source_url" in rej["reasons"][0]
    assert rej["latency_seconds"] == 180  # 除外でも投稿と配備の時刻は出す
    assert report["summary"]["rejected"] == 1
    assert report["summary"]["main"]["candidates"] == 1  # 除外は主な分母に入らない


def test_build_feed_stage_rejection_links_to_its_comment():
    # recorded_at が投稿より後 → build_feed の検査で除外（実データの ECMA 版2 と同じ形）。
    c1 = comment(10, block(record()), created="2026-12-27T01:00:00Z")
    c2 = comment(20, block(record(revision=2, recorded_at="2026-12-27T12:00:00+09:00")), created="2026-12-27T02:00:00Z")
    report = rl.build_report([c1, c2], [], ALLOW)
    (rej,) = rows_by(report, "rejected")
    assert rej["rejected_stage"] == "build_feed"
    assert rej["comment_id"] == 20
    assert rej["revision"] == 2
    assert rej["reasons"]
    assert rows_by(report, "accepted")[0]["revision"] == 1


def test_ambiguous_build_feed_rejections_are_not_guessed():
    # 同じ revision で内容の違う2件 → 両方除外。どちらのコメントかは決めずに候補を残す。
    c1 = comment(10, block(record(summary="A")), created="2026-12-27T01:00:00Z")
    c2 = comment(20, block(record(summary="B")), created="2026-12-27T02:00:00Z")
    report = rl.build_report([c1, c2], [], ALLOW)
    rejected = rows_by(report, "rejected")
    assert len(rejected) == 2
    for row in rejected:
        assert row["comment_id"] is None
        assert row["posted_at"] is None
        assert row["latency_seconds"] is None
        assert row["comment_candidates"] == [10, 20]
    assert report["summary"]["rejected_unlinked"] == 2


def test_edited_comment_rejection_is_a_row():
    c = comment(10, block(record()), created="2026-12-27T01:00:00Z", updated="2026-12-27T01:30:00Z")
    report = rl.build_report([c], [], ALLOW)
    (row,) = report["rows"]
    assert row["status"] == "rejected"
    assert row["research_id"] == "RF-TEST-001"
    assert row["comment_id"] == 10


# --- 再掲 -------------------------------------------------------------------------------------


def test_repost_by_header_word():
    c = comment(10, block(record()), created="2026-12-27T01:00:30Z", kind="研究速報（再掲 1件）")
    report = rl.build_report([c], [], ALLOW)
    assert report["rows"][0]["repost"] is True
    assert report["summary"]["reposts"] == 1
    assert report["summary"]["main"]["candidates"] == 0


def test_repost_by_recorded_at_gap():
    old = record(recorded_at="2026-12-27T09:50:00+09:00")  # 投稿 10:00:30 JST の10分30秒前
    report = rl.build_report([comment(10, block(old), created="2026-12-27T01:00:30Z")], [], ALLOW)
    assert report["rows"][0]["repost"] is True
    near = record(recorded_at="2026-12-27T09:51:00+09:00")  # 9分30秒前
    report = rl.build_report([comment(10, block(near), created="2026-12-27T01:00:30Z")], [], ALLOW)
    assert report["rows"][0]["repost"] is False


def test_repost_word_inside_record_json_is_ignored():
    # 記録の JSON を1行で書くと先頭6行に入る。その中の「再掲」（資料の注記など）は再掲の印ではない。
    c = comment(10, block(record(summary="予算資料 p.20 再掲の数字")), created="2026-12-27T01:00:30Z")
    report = rl.build_report([c], [], ALLOW)
    assert report["rows"][0]["repost"] is False


# --- 要約 -------------------------------------------------------------------------------------


def test_summary_denominator_and_percentiles():
    comments, runs = [], []
    for i, latency in enumerate([100, 200, 300, 400, 600]):
        minute = 10 * i
        posted = f"2026-12-27T01:{minute:02d}:00Z"
        rec = record(research_id=f"RF-{i}", recorded_at=posted)
        comments.append(comment(100 + i, block(rec), created=posted))
        runs.append(run(500 + i, f"2026-12-27T01:{minute:02d}:01Z",
                        f"2026-12-27T01:{minute + latency // 60:02d}:{latency % 60:02d}Z"))
    comments.append(comment(200, block(record(research_id="RF-old")), created="2026-12-27T02:00:00Z", kind="再掲"))
    report = rl.build_report(comments, runs, ALLOW)
    m = report["summary"]["main"]
    assert m["n"] == 5
    assert m["p50_seconds"] == 300
    assert m["p95_seconds"] == 600
    assert m["p95_note"] == "参考（n<20）"
    assert m["max_seconds"] == 600
    assert m["within_target"] == {"target_seconds": 300, "count": 3, "of": 5}
    assert report["summary"]["reposts"] == 1
    assert report["summary"]["rows"] == 6


def test_percentile_nearest_rank():
    assert rl.percentile([], 0.5) is None
    assert rl.percentile([7], 0.95) == 7
    values = list(range(1, 21))
    assert rl.percentile(values, 0.5) == 10
    assert rl.percentile(values, 0.95) == 19


def test_since_filters_by_posted_at():
    c1 = comment(10, block(record(research_id="RF-A")), created="2026-12-27T01:00:00Z")
    c2 = comment(20, block(record(research_id="RF-B", recorded_at="2026-12-27T11:00:00+09:00")), created="2026-12-27T02:00:00Z")
    report = rl.build_report([c1, c2], [], ALLOW, since=rl.rf.parse_datetime("2026-12-27T10:30:00+09:00"))
    assert [r["research_id"] for r in report["rows"]] == ["RF-B"]
    assert report["since"] == "2026-12-27T01:30:00Z"


def test_not_allowed_comments_are_ignored():
    c = comment(10, block(record()))
    c["body"] = c["body"].replace("[TEST_SCHEDULED]", "[OTHER]")
    assert rl.build_report([c], [], ALLOW)["rows"] == []


# --- 再現性・CLI -------------------------------------------------------------------------------


def _fixture():
    comments = [
        comment(10, block(record()), created="2026-12-27T01:00:00Z"),
        comment(20, block(record(revision=2, status="corrected", recorded_at="2026-12-27T11:00:00+09:00")),
                created="2026-12-27T02:00:00Z"),
        comment(30, block(record(research_id="RF-X", recorded_at="2026-12-27T12:30:00+09:00")), created="2026-12-27T03:00:00Z"),
        comment(40, block(record(research_id="RF-Y", summary="A")), block(record(research_id="RF-Y", summary="B")),
                created="2026-12-27T04:00:00Z", kind="再掲"),
    ]
    runs = [
        run(1, "2026-12-27T01:00:10Z", "2026-12-27T01:02:00Z"),
        run(2, "2026-12-27T02:00:10Z", "2026-12-27T02:05:00Z", event="push"),
        run(3, "2026-12-27T03:00:10Z", "2026-12-27T03:03:00Z", conclusion="failure"),
        run(4, "2026-12-27T03:30:00Z", "2026-12-27T03:33:00Z", event="schedule"),
    ]
    return comments, runs


def test_output_does_not_depend_on_input_order():
    comments, runs = _fixture()
    expected = rl.build_report(comments, runs, ALLOW)
    rng = random.Random(1842)
    for _ in range(10):
        c, r = comments[:], runs[:]
        rng.shuffle(c)
        rng.shuffle(r)
        assert rl.build_report(c + c[:1], r, ALLOW) == expected  # ページの重なり（同じコメント）も同じ結果


def test_cli_writes_json_and_markdown(tmp_path):
    comments, runs = _fixture()
    (tmp_path / "c.json").write_text(json.dumps(comments), encoding="utf-8")
    (tmp_path / "r.json").write_text(json.dumps({"total_count": 4, "workflow_runs": runs}), encoding="utf-8")
    (tmp_path / "a.json").write_text(json.dumps(ALLOW), encoding="utf-8")
    code = rl.main([
        "--comments", str(tmp_path / "c.json"), "--runs", str(tmp_path / "r.json"),
        "--allow", str(tmp_path / "a.json"), "--output", str(tmp_path / "out.json"), "--markdown", str(tmp_path / "out.md"),
    ])
    assert code == 0
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["schema"] == "research-feed-latency-v1"
    md = (tmp_path / "out.md").read_text(encoding="utf-8")
    assert "発見時刻" in md and "未計測" in md
    assert "CDN" in md
    assert "参考（n<20）" in md


def test_cli_rejects_bad_since(tmp_path):
    (tmp_path / "c.json").write_text("[]", encoding="utf-8")
    (tmp_path / "a.json").write_text(json.dumps(ALLOW), encoding="utf-8")
    assert rl.main(["--comments", str(tmp_path / "c.json"), "--runs", str(tmp_path / "c.json"),
                    "--allow", str(tmp_path / "a.json"), "--since", "2026-12-27"]) == 2


def test_default_allow_list_is_the_published_one():
    assert str(rl.DEFAULT_ALLOW) == "data/config/research-feed-allow.json"
