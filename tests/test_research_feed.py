"""#1656（#1647 S0）: 研究速報の記録形式 research-feed-v1 の検証と read model。合成データのみ。"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from scripts import research_feed as rf

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=JST)


def entry(**overrides) -> dict:
    base = {
        "research_id": "RF-TEST-001",
        "revision": 1,
        "tickers": ["7011", "278A"],
        "theme": "防衛（合成）",
        "author": "テスト担当",
        "source_url": "https://github.com/sadouninc/Sado-Investment-Lab/issues/1",
        "event_as_of": "2026-12-16T09:00:00+09:00",
        "recorded_at": "2026-12-16T10:00:00+09:00",
        "feed_published_at": "2026-12-16T10:05:00+09:00",
        "status": "flash",
        "importance": "normal",
        "summary": "合成の速報。",
        "hypothesis_impact": None,
        "open_questions": [],
        "formal_links": [],
    }
    base.update(overrides)
    return base


# --- validate_entry ---------------------------------------------------------------------------


def test_valid_entry_passes():
    assert rf.validate_entry(entry()) == []


@pytest.mark.parametrize("status", rf.STATUSES)
def test_all_six_statuses(status):
    links = ["docs/platform/research-feed-v1.md"] if status == "verified" else []
    assert rf.validate_entry(entry(status=status, formal_links=links)) == []
    assert len(rf.STATUSES) == 6


def test_unknown_status_and_importance_rejected():
    errors = rf.validate_entry(entry(status="confirmed", importance="urgent"))
    assert any("status" in e for e in errors)
    assert any("importance" in e for e in errors)


def test_verified_needs_formal_evidence():
    errors = rf.validate_entry(entry(status="verified"))
    assert any("正式証跡" in e for e in errors)
    pr = "https://github.com/sadouninc/Sado-Investment-Lab/pull/1654"
    assert rf.validate_entry(entry(status="verified", formal_links=[pr])) == []
    assert rf.validate_entry(entry(status="verified", formal_links=["data/research/hypotheses/h.json"])) == []


def test_verified_pr_counts_only_when_merged_if_known():
    pr = "https://github.com/sadouninc/Sado-Investment-Lab/pull/1654"
    assert rf.validate_entry(entry(status="verified", formal_links=[pr]), merged_prs={1654}) == []
    errors = rf.validate_entry(entry(status="verified", formal_links=[pr]), merged_prs={1655})
    assert any("正式証跡" in e for e in errors)
    # merge されていない PR でも、正式証跡でない状態なら形が正しければ通る
    assert rf.validate_entry(entry(status="review_waiting", formal_links=[pr]), merged_prs=set()) == []


@pytest.mark.parametrize(
    "link",
    [
        "https://github.com/other/repo/pull/1",
        "https://example.com/report",
        "http://github.com/sadouninc/Sado-Investment-Lab/pull/1",
        "/etc/passwd",
        "../secret.json",
        "docs/../../x",
        "https://github.com/sadouninc/Sado-Investment-Lab/issues/1",
        "",
        3,
    ],
)
def test_bad_formal_links_rejected(link):
    errors = rf.validate_entry(entry(formal_links=[link]))
    assert any("formal_links" in e for e in errors)


@pytest.mark.parametrize("key", sorted(rf.FORBIDDEN_KEYS))
def test_personal_trade_keys_rejected(key):
    errors = rf.validate_entry(entry(**{key: 100}))
    assert any("個人の取引・保有" in e and key in e for e in errors)


def test_unknown_key_rejected():
    errors = rf.validate_entry(entry(score=95))
    assert any("形式にない項目" in e and "score" in e for e in errors)


def test_missing_field_rejected():
    data = entry()
    del data["summary"]
    assert any("必須項目が無い: summary" in e for e in rf.validate_entry(data))


@pytest.mark.parametrize("url", ["http://example.com/a", "ftp://example.com", "example.com", "https://", "https://a b", None])
def test_source_url_must_be_https(url):
    assert any("source_url" in e for e in rf.validate_entry(entry(source_url=url)))


@pytest.mark.parametrize(
    "value",
    ["2026-12-16T09:00:00", "2026-12-16", "2026/12/16 09:00+09:00", "not a date", 1734300000, None],
)
@pytest.mark.parametrize("key", rf.DATETIME_FIELDS)
def test_datetime_needs_timezone(key, value):
    assert any(key in e and "タイムゾーン" in e for e in rf.validate_entry(entry(**{key: value})))


def test_utc_z_suffix_accepted():
    assert rf.validate_entry(entry(event_as_of="2026-12-16T00:00:00Z")) == []


def test_published_before_recorded_rejected():
    errors = rf.validate_entry(entry(feed_published_at="2026-12-16T09:59:00+09:00"))
    assert any("recorded_at より前" in e for e in errors)


@pytest.mark.parametrize("revision", [0, -1, 1.0, "1", True, None])
def test_revision_must_be_positive_int(revision):
    assert any("revision" in e for e in rf.validate_entry(entry(revision=revision)))


@pytest.mark.parametrize("tickers", [["701"], ["7011a"], ["7011", "7011"], "7011", [7011]])
def test_bad_tickers_rejected(tickers):
    assert any("tickers" in e for e in rf.validate_entry(entry(tickers=tickers)))


# 末尾の改行（#1665）: re.match + "$" は末尾の改行の直前でも一致するため、照合は fullmatch にする


def test_research_id_with_trailing_newline_rejected():
    errors = rf.validate_entry(entry(research_id="RF-TEST-001\n"))
    assert any("research_id は英数字で始まり" in e for e in errors)


def test_ticker_with_trailing_newline_rejected():
    errors = rf.validate_entry(entry(tickers=["7011\n"]))
    assert any("tickers は4桁" in e for e in errors)


@pytest.mark.parametrize(
    "link",
    [
        "https://github.com/sadouninc/Sado-Investment-Lab/pull/1654\n",
        "data/research/hypotheses/h.json\n",
    ],
)
def test_formal_link_with_trailing_newline_rejected(link):
    assert rf._formal_link_kind(link) is None
    errors = rf.validate_entry(entry(status="review_waiting", formal_links=[link]))
    assert any("formal_links" in e for e in errors)


def test_pr_number_still_read_with_fullmatch():
    pr = "https://github.com/sadouninc/Sado-Investment-Lab/pull/1654"
    assert rf._formal_link_kind(pr) == "pr"
    assert rf._formal_link_kind("data/research/hypotheses/h.json") == "path"
    assert rf.validate_entry(entry(status="verified", formal_links=[pr]), merged_prs={1654}) == []
    errors = rf.validate_entry(entry(status="verified", formal_links=[pr]), merged_prs={165})
    assert any("正式証跡" in e for e in errors)


def test_empty_tickers_allowed():
    assert rf.validate_entry(entry(tickers=[])) == []


def test_length_limits():
    assert rf.validate_entry(entry(summary="あ" * 400)) == []
    assert any("summary が長すぎる" in e for e in rf.validate_entry(entry(summary="あ" * 401)))
    assert any("hypothesis_impact が長すぎる" in e for e in rf.validate_entry(entry(hypothesis_impact="あ" * 401)))
    assert any("open_questions" in e for e in rf.validate_entry(entry(open_questions=["あ" * 201])))
    assert any("open_questions" in e for e in rf.validate_entry(entry(open_questions=["q"] * 11)))


def test_empty_text_rejected():
    assert any("summary" in e for e in rf.validate_entry(entry(summary="  ")))
    assert any("hypothesis_impact" in e for e in rf.validate_entry(entry(hypothesis_impact="")))


def test_non_object_rejected():
    assert rf.validate_entry(["x"]) == ["記録は JSON オブジェクトにする"]


def test_html_in_text_is_warning_not_error():
    data = entry(summary="<script>alert(1)</script> 合成")
    assert rf.validate_entry(data) == []
    assert any("HTML" in w for w in rf.entry_warnings(data))
    assert rf.entry_warnings(entry(summary="1 < 2 かつ 3 > 2")) == []


# --- build_feed --------------------------------------------------------------------------------


def test_feed_orders_newest_first_and_counts():
    a = entry(research_id="A", feed_published_at="2026-12-16T10:05:00+09:00")
    b = entry(research_id="B", feed_published_at="2026-12-18T10:05:00+09:00", recorded_at="2026-12-18T10:00:00+09:00")
    c = entry(research_id="C", feed_published_at="2026-12-17T10:05:00+09:00", recorded_at="2026-12-17T10:00:00+09:00")
    bad = entry(research_id="D", source_url="http://x")
    feed = rf.build_feed([a, b, c, bad], NOW)
    assert [i["research_id"] for i in feed["items"]] == ["B", "C", "A"]
    assert feed["counts"] == {"input": 4, "items": 3, "rejected": 1, "duplicates": 0}
    assert feed["rejected"][0]["research_id"] == "D"
    assert feed["schema"] == "research-feed-read-model-v1"


def test_feed_does_not_depend_on_input_order():
    rows = [
        entry(research_id="A"),
        entry(research_id="A", revision=2, status="investigating", feed_published_at="2026-12-17T10:00:00+09:00"),
        entry(research_id="B", feed_published_at="2026-12-18T10:00:00+09:00"),
        entry(research_id="A", revision=3, status="corrected", feed_published_at="2026-12-18T11:00:00+09:00"),
        entry(research_id="C", source_url="http://x"),
    ]
    expected = rf.build_feed(rows, NOW)
    for seed in range(5):
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        assert rf.build_feed(shuffled, NOW) == expected


def test_latest_revision_shown_and_history_kept():
    v1 = entry()
    v2 = entry(revision=2, status="review_waiting", summary="版2", feed_published_at="2026-12-17T10:00:00+09:00")
    feed = rf.build_feed([v2, v1], NOW)
    (item,) = feed["items"]
    assert item["revision"] == 2 and item["summary"] == "版2"
    assert item["history"] == [
        {"revision": 1, "status": "flash", "feed_published_at": "2026-12-16T10:05:00+09:00", "summary": "合成の速報。"}
    ]
    assert item["supersedes"] is None


@pytest.mark.parametrize("status", ["corrected", "retracted"])
def test_correction_and_retraction_replace_previous(status):
    v1 = entry(status="review_waiting")
    v2 = entry(revision=2, status=status, summary="訂正後", feed_published_at="2026-12-18T10:00:00+09:00")
    (item,) = rf.build_feed([v1, v2], NOW)["items"]
    assert item["status"] == status
    assert item["summary"] == "訂正後"
    assert item["supersedes"] == {"revision": 1, "status": "review_waiting"}
    assert [h["revision"] for h in item["history"]] == [1]


def test_supersedes_points_to_immediately_preceding_revision():
    """置き換えが続くときも supersedes は直前の版。最初の版は history でたどる（doc §5）。"""
    v1 = entry(status="flash")
    v2 = entry(revision=2, status="corrected", feed_published_at="2026-12-17T10:00:00+09:00")
    v3 = entry(revision=3, status="retracted", feed_published_at="2026-12-18T10:00:00+09:00")
    (item,) = rf.build_feed([v3, v1, v2], NOW)["items"]
    assert item["supersedes"] == {"revision": 2, "status": "corrected"}
    assert [(h["revision"], h["status"]) for h in item["history"]] == [(2, "corrected"), (1, "flash")]


def test_correction_without_previous_has_no_supersedes():
    (item,) = rf.build_feed([entry(status="corrected")], NOW)["items"]
    assert item["supersedes"] is None


def test_identical_duplicate_is_merged():
    feed = rf.build_feed([entry(), entry()], NOW)
    assert feed["counts"]["items"] == 1
    assert feed["counts"]["duplicates"] == 1
    assert feed["rejected"] == []


def test_conflicting_same_revision_rejected():
    v1 = entry(revision=1)
    v2a = entry(revision=2, summary="A", feed_published_at="2026-12-17T10:00:00+09:00")
    v2b = entry(revision=2, summary="B", feed_published_at="2026-12-17T10:00:00+09:00")
    feed = rf.build_feed([v1, v2a, v2b], NOW)
    (item,) = feed["items"]
    assert item["revision"] == 1  # 決められない版は出さず、確かな版を出す
    assert len(feed["rejected"]) == 2
    assert all("同じ revision 2" in r["reasons"][0] for r in feed["rejected"])


@pytest.mark.parametrize("order", [(0, 1, 2), (0, 2, 1), (2, 0, 1), (1, 2, 0)])
def test_conflict_counts_do_not_depend_on_order(order):
    """❤️レイ P3-2: 内容 A が2件と B が1件 → 重複1件・除外2件（どの順番でも同じ）。"""
    a = entry(revision=1, summary="A")
    b = entry(revision=1, summary="B")
    rows = [a, dict(a), b]
    feed = rf.build_feed([rows[i] for i in order], NOW)
    assert feed["items"] == []
    assert feed["counts"] == {"input": 3, "items": 0, "rejected": 2, "duplicates": 1}
    assert feed == rf.build_feed(rows, NOW)


@pytest.mark.parametrize(
    "newer",
    [
        entry(revision=2, status="retracted", score=1, feed_published_at="2026-12-17T10:00:00+09:00"),
        entry(revision=2, status="corrected", feed_published_at="2026-12-16T09:00:00+09:00"),
    ],
    ids=["invalid", "rollback"],
)
def test_older_revision_warns_when_newer_one_rejected(newer):
    """❤️レイ P3-1: 新しい版が除外されたら、表に出る古い版に注意を付ける。"""
    v1 = entry(revision=1, status="flash", feed_published_at="2026-12-16T10:05:00+09:00")
    feed = rf.build_feed([v1, newer], NOW)
    (item,) = feed["items"]
    assert item["revision"] == 1
    assert any("revision 2 が除外されている" in w for w in item["warnings"])
    assert [r["revision"] for r in feed["rejected"]] == [2]


def test_older_revision_warns_when_newer_conflicts():
    v1 = entry(revision=1)
    v2a = entry(revision=2, summary="A", feed_published_at="2026-12-17T10:00:00+09:00")
    v2b = entry(revision=2, summary="B", feed_published_at="2026-12-17T10:00:00+09:00")
    (item,) = rf.build_feed([v1, v2a, v2b], NOW)["items"]
    assert any("revision 2 が除外されている" in w for w in item["warnings"])


def test_no_warning_when_only_older_revision_rejected():
    v1 = entry(revision=1, score=1)
    v2 = entry(revision=2, feed_published_at="2026-12-17T10:00:00+09:00")
    (item,) = rf.build_feed([v1, v2], NOW)["items"]
    assert item["revision"] == 2 and item["warnings"] == []


# --- #1658 仕様7（❤️レイ P3-1'）: 同じ revision・revision を読めない除外にも注意 -----------------


def test_same_revision_rejected_warns():
    shown = entry(revision=1)
    broken = entry(revision=1, status="confirmed")
    (item,) = rf.build_feed([shown, broken], NOW)["items"]
    assert any("同じ revision 1 の別の記録が除外されている" in w for w in item["warnings"])


@pytest.mark.parametrize("revision", ["2", None, 1.5, True])
def test_unreadable_revision_rejected_warns(revision):
    shown = entry(revision=1)
    broken = entry(revision=revision)
    feed = rf.build_feed([shown, broken], NOW)
    (item,) = feed["items"]
    assert feed["rejected"][0]["revision"] is None
    assert any("revision を読めない記録が除外されている" in w for w in item["warnings"])


def test_rejection_of_other_research_id_does_not_warn():
    (item,) = rf.build_feed([entry(), entry(research_id="RF-OTHER", revision="x")], NOW)["items"]
    assert item["warnings"] == []


def test_rejection_warnings_helper_order_and_where():
    item = {"research_id": "R", "revision": 2}
    rows = [{"research_id": "R", "revision": r} for r in (None, 3, 2, 1)]
    warnings = rf.rejection_warnings(item, rows, where="collect.blocks_rejected")
    assert len(warnings) == 3
    assert warnings[0].startswith("revision 3 が除外されている（collect.blocks_rejected")
    assert "同じ revision 2" in warnings[1] and "revision を読めない" in warnings[2]


def test_revision_rollback_rejected():
    v1 = entry(revision=1, feed_published_at="2026-12-17T10:00:00+09:00")
    v2 = entry(revision=2, summary="古い時刻の版2", feed_published_at="2026-12-16T11:00:00+09:00")
    feed = rf.build_feed([v1, v2], NOW)
    (item,) = feed["items"]
    assert item["revision"] == 1
    (rej,) = feed["rejected"]
    assert rej["revision"] == 2 and "巻き戻り" in rej["reasons"][0]


def test_age_days():
    (item,) = rf.build_feed([entry(event_as_of="2026-12-16T09:00:00+09:00")], NOW)["items"]
    assert item["age_days"] == 3
    (item,) = rf.build_feed([entry(event_as_of="2026-12-19T11:59:00+09:00")], NOW)["items"]
    assert item["age_days"] == 0
    # タイムゾーンが違っても同じ時点で計算する
    (item,) = rf.build_feed([entry(event_as_of="2026-12-15T23:00:00Z")], NOW)["items"]
    assert item["age_days"] == 3


def test_future_event_has_no_age_and_warns():
    (item,) = rf.build_feed([entry(event_as_of="2026-12-20T09:00:00+09:00")], NOW)["items"]
    assert item["age_days"] is None
    assert any("event_as_of が現在時刻より未来" in w for w in item["warnings"])


def test_now_needs_timezone():
    with pytest.raises(ValueError):
        rf.build_feed([], datetime(2026, 12, 19, 12, 0))  # noqa: DTZ001  タイムゾーンなしを拒否することの確認


def test_rejected_entry_keeps_reason_without_guessing():
    feed = rf.build_feed([{"summary": "id なし"}, "not an object"], NOW)
    assert feed["items"] == []
    assert [r["research_id"] for r in feed["rejected"]] == [None, None]
    assert all(r["reasons"] for r in feed["rejected"])


def test_no_score_or_trade_words_in_output():
    feed = rf.build_feed([entry(), entry(research_id="B", status="verified", formal_links=["docs/x.md"])], NOW)
    keys = set(feed) | {k for item in feed["items"] for k in item}
    assert not keys & {"score", "rating", "buy", "sell", "recommendation", "target_price"}


def test_cli(tmp_path, capsys):
    source = tmp_path / "entries.json"
    source.write_text(json.dumps([entry(), entry(research_id="B", source_url="http://x")]), encoding="utf-8")
    single = tmp_path / "single.json"
    single.write_text(json.dumps(entry(research_id="C")), encoding="utf-8")
    out = tmp_path / "feed.json"
    assert rf.main([str(source), str(single), "--now", "2026-12-19T12:00:00+09:00", "--output", str(out)]) == 0
    feed = json.loads(out.read_text(encoding="utf-8"))
    assert feed["counts"] == {"input": 3, "items": 2, "rejected": 1, "duplicates": 0}
    assert rf.main([str(source), "--now", "2026-12-19T12:00:00"]) == 2
    assert rf.main([str(tmp_path / "missing.json"), "--now", "2026-12-19T12:00:00+09:00"]) == 2
