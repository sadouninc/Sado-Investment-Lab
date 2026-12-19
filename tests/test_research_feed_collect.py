"""#1658（#1647 S1）: Issue コメントからの research-feed-v1 抽出器。合成データのみ（実コメントは使わない）。"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from scripts import research_feed as rf
from scripts import research_feed_collect as rc

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=JST)
REPO = "https://github.com/sadouninc/Sado-Investment-Lab"
API = "https://api.github.com/repos/sadouninc/Sado-Investment-Lab"
ALLOW = {"issues": [1647], "from_markers": ["[TEST_SCHEDULED]"]}


def record(**overrides) -> dict:
    base = {
        "research_id": "RF-TEST-001",
        "revision": 1,
        "tickers": ["7011"],
        "theme": "防衛（合成）",
        "author": "テスト担当",
        "event_as_of": "2026-12-16T09:00:00+09:00",
        "recorded_at": "2026-12-16T10:00:00+09:00",
        "status": "flash",
        "importance": "normal",
        "summary": "合成の速報。",
        "hypothesis_impact": None,
        "open_questions": [],
        "formal_links": [],
    }
    base.update(overrides)
    return base


def block(data, info: str = "research-feed-v1") -> str:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)
    return f"```{info}\n{text}\n```"


def comment(cid: int, *blocks: str, issue: int = 1647, marker: str = "[TEST_SCHEDULED]",
            created: str = "2026-12-16T01:05:00Z", updated: str | None = None, head: str | None = None) -> dict:
    first = head if head is not None else f"From: 🧪テスト {marker}"
    body = "\n\n".join([first, "本文（合成）。", *blocks])
    return {
        "id": cid,
        "html_url": f"{REPO}/issues/{issue}#issuecomment-{cid}",
        "issue_url": f"{API}/issues/{issue}",
        "created_at": created,
        "updated_at": updated or created,
        "body": body,
    }


def reasons(feed: dict) -> list[str]:
    return [r["reason"] for r in feed["collect"]["blocks_rejected"]]


# --- 許可リスト ------------------------------------------------------------------------------


@pytest.mark.parametrize("allow", [None, {}, {"issues": [], "from_markers": []}, {"issues": [1647], "from_markers": []}])
def test_empty_allow_list_gives_zero_items(allow):
    feed = rc.collect([comment(1, block(record()))], allow, NOW)
    assert feed["counts"]["items"] == 0
    assert feed["collect"]["skipped_not_allowed"] == 1
    assert feed["collect"]["comments_seen"] == 1
    assert feed["collect"]["blocks_found"] == 0


def test_allowed_comment_is_collected_and_filled():
    c = comment(7, block(record()))
    feed = rc.collect([c], ALLOW, NOW)
    assert feed["counts"]["items"] == 1
    item = feed["items"][0]
    assert item["source_url"] == c["html_url"]
    assert item["feed_published_at"] == c["created_at"]
    assert feed["collect"] == {"comments_seen": 1, "skipped_not_allowed": 0, "blocks_found": 1, "blocks_rejected": []}


def test_other_issue_is_skipped_without_reading():
    feed = rc.collect([comment(1, block("{broken"), issue=99)], ALLOW, NOW)
    assert feed["collect"]["skipped_not_allowed"] == 1
    assert feed["collect"]["blocks_rejected"] == [] and feed["collect"]["blocks_found"] == 0


@pytest.mark.parametrize("head", [
    "From: 🧪テスト [OTHER_SCHEDULED]",        # 印違い
    "To: ALL [TEST_SCHEDULED]",                # From: で始まらない
    "本文 From: [TEST_SCHEDULED]",             # 最初の行が From: ではない
    "From:[TEST_SCHEDULED]",                   # "From: " ではない
])
def test_from_marker_mismatch_is_skipped(head):
    feed = rc.collect([comment(1, block("{broken"), head=head)], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    assert feed["collect"]["skipped_not_allowed"] == 1
    assert feed["collect"]["blocks_rejected"] == []


def test_from_line_after_blank_lines():
    c = comment(1, block(record()))
    c["body"] = "\n  \n" + c["body"]
    assert rc.collect([c], ALLOW, NOW)["counts"]["items"] == 1


@pytest.mark.parametrize("bad", [[], {"issues": ["1647"]}, {"issues": [0]}, {"from_markers": [""]}, {"x": []}])
def test_bad_allow_list_is_an_error(bad):
    with pytest.raises(rc.AllowListError):
        rc.collect([], bad, NOW)


# --- 取り出し --------------------------------------------------------------------------------


@pytest.mark.parametrize("info", ["json", "research-feed-v2", "research-feed-v1 extra", "Research-Feed-v1", ""])
def test_other_fence_info_is_not_picked(info):
    feed = rc.collect([comment(1, block(record(), info=info))], ALLOW, NOW)
    assert feed["collect"]["blocks_found"] == 0 and feed["counts"]["items"] == 0


def test_tilde_fence_is_not_picked():
    text = "~~~research-feed-v1\n" + json.dumps(record()) + "\n~~~"
    assert rc.collect([comment(1, text)], ALLOW, NOW)["collect"]["blocks_found"] == 0


def test_block_inside_another_fence_is_not_picked():
    inner = block(record())
    outer = "````markdown\n" + inner + "\n````"
    assert rc.collect([comment(1, outer)], ALLOW, NOW)["collect"]["blocks_found"] == 0


def test_longer_fence_and_trailing_spaces():
    text = "````research-feed-v1  \n" + json.dumps(record()) + "\n```` "
    assert rc.collect([comment(1, text)], ALLOW, NOW)["counts"]["items"] == 1


def test_crlf_body():
    c = comment(1, block(record()))
    c["body"] = c["body"].replace("\n", "\r\n")
    assert rc.collect([c], ALLOW, NOW)["counts"]["items"] == 1


def test_unclosed_block_is_rejected_but_earlier_blocks_kept():
    first = block(record(research_id="RF-A"))
    tail = "```research-feed-v1\n" + json.dumps(record(research_id="RF-B"))
    feed = rc.collect([comment(1, first, tail)], ALLOW, NOW)
    assert [i["research_id"] for i in feed["items"]] == ["RF-A"]
    assert rc.REASONS["unclosed"] in reasons(feed)


def test_multiple_blocks_up_to_five_and_sixth_rejected():
    blocks = [block(record(research_id=f"RF-{n}")) for n in range(6)]
    feed = rc.collect([comment(1, *blocks)], ALLOW, NOW)
    assert feed["collect"]["blocks_found"] == 6
    assert sorted(i["research_id"] for i in feed["items"]) == [f"RF-{n}" for n in range(5)]
    rows = feed["collect"]["blocks_rejected"]
    assert [(r["block"], r["reason"], r["research_id"]) for r in rows] == [(5, rc.REASONS["too_many"], "RF-5")]


def test_body_over_64kb_is_rejected():
    c = comment(1, block(record()))
    c["body"] += "\n" + "あ" * (rc.MAX_BODY_BYTES // 3 + 1)
    feed = rc.collect([c], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    assert reasons(feed) == [rc.REASONS["too_large"]]
    assert feed["collect"]["blocks_rejected"][0]["comment_url"] == c["html_url"]


@pytest.mark.parametrize("text, reason", [
    ("{broken", "bad_json"),
    ("[1, 2]", "not_object"),
    ('"text"', "not_object"),
    ("1" * 5000, "bad_json"),  # 桁の多すぎる整数（Python の上限で ValueError）
])
def test_broken_json_or_non_object_rejected(text, reason):
    feed = rc.collect([comment(1, block(text))], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    assert reasons(feed) == [rc.REASONS[reason]]


def test_deeply_nested_json_does_not_crash():
    text = "[" * 30000 + "]" * 30000
    feed = rc.collect([comment(1, block(text))], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    assert reasons(feed) in ([rc.REASONS["bad_json"]], [rc.REASONS["not_object"]])


@pytest.mark.parametrize("key, value", [("source_url", f"{REPO}/issues/1"), ("feed_published_at", "2026-12-16T10:05:00+09:00")])
def test_filled_fields_in_record_are_rejected(key, value):
    feed = rc.collect([comment(1, block(record(**{key: value})))], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    assert reasons(feed) == [rc.REASONS["filled_field"]]


def test_edited_comment_is_rejected_not_silently_used():
    c = comment(1, block(record()), updated="2026-12-16T02:00:00Z")
    feed = rc.collect([c], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    row = feed["collect"]["blocks_rejected"][0]
    assert row["reason"] == rc.REASONS["edited"]
    assert (row["research_id"], row["revision"]) == ("RF-TEST-001", 1)


def test_entry_errors_go_to_feed_rejected():
    feed = rc.collect([comment(1, block(record(status="confirmed")))], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    assert feed["rejected"] and any("status" in r for r in feed["rejected"][0]["reasons"])


def test_malformed_comment_in_allowed_issue_is_reported():
    c = comment(1, block(record()))
    c["created_at"] = "2026-12-16"
    feed = rc.collect([c], ALLOW, NOW)
    assert reasons(feed) == [rc.REASONS["malformed_comment"]]


def test_same_comment_twice_is_collected_once():
    c = comment(1, block(record()))
    feed = rc.collect([c, dict(c)], ALLOW, NOW)
    assert feed["collect"]["comments_seen"] == 1
    assert feed["counts"]["items"] == 1 and feed["counts"]["duplicates"] == 0


def test_same_comment_id_with_different_content_is_rejected():
    a = comment(1, block(record()))
    b = comment(1, block(record(summary="別の内容")))
    feed = rc.collect([a, b], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    assert reasons(feed) == [rc.REASONS["conflicting_comment"]]


# --- read model との接続 ----------------------------------------------------------------------


def test_revisions_across_comments_use_comment_time():
    c1 = comment(1, block(record()), created="2026-12-16T01:05:00Z")
    c2 = comment(2, block(record(revision=2, status="corrected", recorded_at="2026-12-17T10:00:00+09:00")),
                 created="2026-12-17T01:05:00Z")
    item = rc.collect([c1, c2], ALLOW, NOW)["items"][0]
    assert item["revision"] == 2 and item["supersedes"] == {"revision": 1, "status": "flash"}
    assert item["history"][0]["feed_published_at"] == "2026-12-16T01:05:00Z"


def test_collect_rejection_warns_on_shown_item():
    """抽出で落ちた新しい revision（編集されたコメント）があれば、表の古い版に注意を付ける。"""
    c1 = comment(1, block(record()))
    c2 = comment(2, block(record(revision=2, status="retracted")), created="2026-12-17T01:05:00Z",
                 updated="2026-12-17T02:00:00Z")
    item = rc.collect([c1, c2], ALLOW, NOW)["items"][0]
    assert item["revision"] == 1
    assert any("revision 2 が除外されている（collect.blocks_rejected を参照）" in w for w in item["warnings"])


def test_verified_uses_merged_prs():
    rec = record(status="verified", formal_links=[f"{REPO}/pull/1657"])
    feed = rc.collect([comment(1, block(rec))], ALLOW, NOW, merged_prs={1657})
    assert feed["counts"]["items"] == 1
    feed = rc.collect([comment(1, block(rec))], ALLOW, NOW, merged_prs={1})
    assert feed["counts"]["items"] == 0
    assert any("正式証跡" in r for r in feed["rejected"][0]["reasons"])
    assert rc.collect([comment(1, block(rec))], ALLOW, NOW)["counts"]["items"] == 1  # 渡さなければ形だけ


def test_output_does_not_depend_on_input_order():
    comments = [
        comment(1, block(record())),
        comment(2, block(record(revision=2, recorded_at="2026-12-17T10:00:00+09:00")), created="2026-12-17T01:05:00Z"),
        comment(3, block(record(research_id="RF-B")), block("{broken")),
        comment(4, block(record(research_id="RF-C")), issue=99),
        comment(5, block(record(research_id="RF-D")), updated="2026-12-18T00:00:00Z"),
        comment(6, *[block(record(research_id=f"RF-E{n}")) for n in range(6)]),
    ]
    expected = rc.collect(comments, ALLOW, NOW, merged_prs={1})
    for seed in range(5):
        shuffled = comments[:]
        random.Random(seed).shuffle(shuffled)
        assert rc.collect(shuffled, ALLOW, NOW, merged_prs={1}) == expected


def test_html_in_text_is_kept_as_plain_text_with_warning():
    feed = rc.collect([comment(1, block(record(summary="<script>x</script>")))], ALLOW, NOW)
    assert feed["items"][0]["summary"] == "<script>x</script>"
    assert any("HTML" in w for w in feed["items"][0]["warnings"])


# --- コマンドライン ----------------------------------------------------------------------------


def test_cli(tmp_path, capsys):
    page1 = tmp_path / "p1.json"
    page2 = tmp_path / "p2.json"
    page1.write_text(json.dumps([comment(1, block(record()))]), encoding="utf-8")
    page2.write_text(json.dumps([comment(2, block(record(research_id="RF-B")), issue=99)]), encoding="utf-8")
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps(ALLOW), encoding="utf-8")
    merged = tmp_path / "merged.json"
    merged.write_text("[1657]", encoding="utf-8")
    out = tmp_path / "out" / "feed.json"
    assert rc.main(["--comments", str(page1), str(page2), "--allow", str(allow), "--merged-prs", str(merged),
                    "--now", "2026-12-19T12:00:00+09:00", "--output", str(out)]) == 0
    feed = json.loads(out.read_text(encoding="utf-8"))
    assert feed["counts"]["items"] == 1 and feed["collect"]["skipped_not_allowed"] == 1

    assert rc.main(["--comments", str(page1), "--now", "2026-12-19T12:00:00+09:00"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["items"] == 0  # 許可リストなし → 0件

    assert rc.main(["--comments", str(page1), "--now", "2026-12-19"]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert rc.main(["--comments", str(bad), "--now", "2026-12-19T12:00:00+09:00"]) == 2
    assert rc.main(["--comments", str(page1), "--allow", str(bad), "--now", "2026-12-19T12:00:00+09:00"]) == 0
    bad_allow = tmp_path / "bad_allow.json"
    bad_allow.write_text('{"issues": ["x"]}', encoding="utf-8")
    assert rc.main(["--comments", str(page1), "--allow", str(bad_allow), "--now", "2026-12-19T12:00:00+09:00"]) == 2


# --- ❤️レイ P3（PR #1660 review 6423960234） --------------------------------------------------


def test_rejections_without_comment_id_do_not_depend_on_order():
    """P3-1: id の無いコメントの除外行も、入力の順番で並びが変わらない。"""
    a = comment(1, block(record()))
    b = comment(2, block(record()))
    for c in (a, b):
        del c["id"]
    first = rc.collect([a, b], ALLOW, NOW)
    assert first == rc.collect([b, a], ALLOW, NOW)
    assert [r["comment_url"] for r in first["collect"]["blocks_rejected"]] == sorted([a["html_url"], b["html_url"]])


@pytest.mark.parametrize("swap", [False, True])
def test_conflicting_comment_reason_kept_when_one_variant_is_targeted(swap):
    """P3-2: 同じ ID の版のどれか1つでも対象なら、食い違いの理由を残す（選ばれた版が対象外でも）。"""
    targeted = comment(10, block(record()))
    other = comment(10, block(record()), head="本文だけ（From 行なし）")
    feed = rc.collect([other, targeted] if swap else [targeted, other], ALLOW, NOW)
    assert feed["counts"]["items"] == 0
    assert reasons(feed) == [rc.REASONS["conflicting_comment"]]
    assert feed["collect"]["skipped_not_allowed"] == 0


def test_conflicting_comment_not_targeted_is_only_skipped():
    a = comment(10, block(record()), issue=99)
    b = comment(10, block(record(summary="別")), issue=99)
    feed = rc.collect([a, b], ALLOW, NOW)
    assert feed["collect"]["blocks_rejected"] == [] and feed["collect"]["skipped_not_allowed"] == 1


@pytest.mark.parametrize("indent", [" ", "  ", "   "])
def test_indented_outer_fence_hides_inner_block(indent):
    """P3-3: 3文字までの字下げをしたフェンスも外側のフェンスとして扱う（CommonMark と同じ）。"""
    text = f"{indent}```json\n{block(record())}\n{indent}```"
    assert rc.collect([comment(1, text)], ALLOW, NOW)["collect"]["blocks_found"] == 0


def test_indented_target_fence_is_picked_but_four_spaces_is_not():
    three = "   ```research-feed-v1\n" + json.dumps(record()) + "\n   ```"
    assert rc.collect([comment(1, three)], ALLOW, NOW)["counts"]["items"] == 1
    four = "    ```research-feed-v1\n" + json.dumps(record()) + "\n    ```"
    assert rc.collect([comment(1, four)], ALLOW, NOW)["collect"]["blocks_found"] == 0
