from datetime import datetime, timezone

from scripts.rin_inbox import find_unacked, is_request, to_markdown


def c(cid, body, t, issue=1311):
    return {
        "id": cid,
        "body": body,
        "created_at": t,
        "issue_url": f"https://api.github.com/repos/x/y/issues/{issue}",
    }


NOW = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
REQ = "From: 🌙ルナ [LUNA_CHATGPT_DIALOG]\nTo: 🎐リン（CC: 👑Owner）\n種別: Owner指示 / 契約更新依頼\n本文"


def test_request_detected_and_unacked():
    rows = find_unacked([c(1, REQ, "2026-12-25T00:00:00Z")], now=NOW)
    assert [r["id"] for r in rows] == [1]
    assert rows[0]["from"] == "🌙ルナ"
    assert rows[0]["issue"] == "1311"
    assert rows[0]["age_hours"] == 72.0
    assert rows[0]["kind"].startswith("Owner指示")


def test_acked_by_later_rin_comment_citing_id():
    ack = "From: 🎐リン [RIN_CLAUDE_INTERACTIVE]\n受付: 1, 99\n"
    assert find_unacked([c(1, REQ, "2026-12-25T00:00:00Z"), c(2, ack, "2026-12-25T01:00:00Z", 1247)], now=NOW) == []


def test_rin_comment_before_request_does_not_ack():
    ack = "From: 🎐リン [RIN_CLAUDE_INTERACTIVE]\n受付: 1\n"
    rows = find_unacked([c(2, ack, "2026-12-24T00:00:00Z"), c(1, REQ, "2026-12-25T00:00:00Z")], now=NOW)
    assert [r["id"] for r in rows] == [1]


def test_not_request_without_to_rin_or_keyword():
    assert not is_request(c(1, "From: ❤️レイ\nTo: 🌸サクラ\n種別: 依頼\n", "t"))
    assert not is_request(c(1, "From: ❤️レイ\nTo: 🎐リン\n種別: 研究の記録\n", "t"))
    assert not is_request(c(1, "From: 🎐リン\nTo: 🎐リン\n種別: 依頼\n", "t"))


def test_negau_and_hoshii_count_as_request():
    luna = "From: 🌙ルナ [LUNA_CHATGPT_SCHEDULED]\nTo: 🎐リン・🍁カエデ\n12/30 独立検証。\n分母から漏れる例。除外なら理由を確認願います。"
    assert is_request(c(1, luna, "t"))
    assert is_request(c(1, "From: ❤️レイ\nTo: 🎐リン\n次の run で見てほしい\n", "t"))


def test_cc_only_is_not_request():
    body = "From: ❤️レイ\n種別: 回答\nTo: 🌸サクラ（CC: 🪷リャン、🎐リン、🌙ルナ）\n種を書いてほしいへの回答\n"
    assert not is_request(c(1, body, "t"))
    assert is_request(c(1, "From: ❤️レイ\nTo: 🎐リン（CC: 🌙ルナ）\n種別: 依頼\n", "t"))


def test_keyword_only_in_head_lines():
    body = "From: 🪷リャン\nTo: 🎐リン\n研究ID: x\na\nb\nc\nd\n承認の引き継ぎ"
    assert not is_request(c(1, body, "t"))


def test_markdown_counts_over_48h():
    rows = find_unacked([c(1, REQ, "2026-12-25T00:00:00Z"), c(3, REQ, "2026-12-27T12:00:00Z")], now=NOW)
    md = to_markdown(rows)
    assert "未処理の依頼: 2件（48時間超: 1件）" in md
    assert to_markdown([]) == "未処理の依頼: 0件"


def test_list_comment_with_marker_does_not_ack():
    lst = "From: 🎐リン [RIN_CLAUDE_INTERACTIVE]\n<!-- rin-inbox-list -->\n| 1 |\n"
    rows = find_unacked([c(1, REQ, "2026-12-25T00:00:00Z"), c(2, lst, "2026-12-26T00:00:00Z", 1247)], now=NOW)
    assert [r["id"] for r in rows] == [1]
    assert to_markdown(rows).startswith("<!-- rin-inbox-list -->")
