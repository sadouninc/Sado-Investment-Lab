"""#1687（#1677 S3）: Issue の読込負荷 ``issue-read-load-v1``。合成データのみ。"""
from __future__ import annotations

import json
from datetime import date

import pytest

from scripts import issue_read_load as irl

AS_OF = date(2026, 12, 23)
SECRET_TEXT = "ひみつの本文Zq9"
SECRET_USER = "hidden-user-Xy7"


def comment(cid: int, body="x", created="2026-12-23T01:00:00Z", user: str = SECRET_USER) -> dict:
    return {"id": cid, "body": body, "created_at": created, "user": {"login": user}}


def issue_doc(number: int = 99, body="本文", comments=(), comments_field=None) -> dict:
    issue = {"number": number, "body": body, "user": {"login": SECRET_USER}}
    if comments_field is not None:
        issue["comments"] = comments_field
    return {"issue": issue, "comments": list(comments)}


def run(*docs, per_page: int = 100, as_of: date = AS_OF) -> dict:
    return irl.evaluate([(f"f{i}.json", d) for i, d in enumerate(docs)], per_page, as_of)


def only(result: dict) -> dict:
    assert len(result["issues"]) == 1
    return result["issues"][0]


def many(n: int) -> list[dict]:
    return [comment(i + 1) for i in range(n)]


# --- 件数・ページ数 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "expected_pages", "expected_calls"),
    [(0, 0, 2), (1, 1, 2), (100, 1, 2), (101, 2, 3), (200, 2, 3), (300, 3, 4)],
)
def test_pages_and_api_calls(count, expected_pages, expected_calls):
    r = only(run(issue_doc(comments=many(count))))
    assert r["comments"] == count
    assert r["pages_at_per_page"] == expected_pages
    assert r["api_calls_with_body"] == expected_calls


def test_per_page_changes_pages():
    r = only(run(issue_doc(comments=many(101)), per_page=50))
    assert r["pages_at_per_page"] == 3
    assert r["api_calls_with_body"] == 4


@pytest.mark.parametrize("bad", [0, -1, 101, True])
def test_per_page_out_of_range(bad):
    with pytest.raises(irl.InputError):
        run(issue_doc(), per_page=bad)


def test_issue_comments_field_check():
    assert only(run(issue_doc(comments=many(2), comments_field=2)))["issue_comments_field_check"] == "MATCH"
    assert only(run(issue_doc(comments=many(2), comments_field=3)))["issue_comments_field_check"] == "MISMATCH"
    assert only(run(issue_doc(comments=many(2))))["issue_comments_field_check"] == "UNKNOWN"


# --- 文字数とバイト数 -------------------------------------------------------------------------------


def test_chars_and_bytes_with_japanese_and_emoji():
    # "日本" = 2文字 6バイト、"👑" = 1文字 4バイト、"♦️" = 2文字（U+2666 U+FE0F）6バイト、"ab" = 2文字 2バイト
    r = only(run(issue_doc(body="日本👑", comments=[comment(1, "♦️ab")])))
    assert r["body_chars"] == 3
    assert r["comments_chars"] == 4
    assert r["total_chars"] == 7
    assert r["total_bytes_utf8"] == 6 + 4 + 6 + 2


def test_null_bodies_count_as_empty():
    r = only(run(issue_doc(body=None, comments=[comment(1, None)])))
    assert r["body_chars"] == 0
    assert r["total_chars"] == 0
    assert r["comment_length"]["max_chars"] == 0


# --- 中央値と最大 ----------------------------------------------------------------------------------


def test_median_and_max_odd():
    r = only(run(issue_doc(comments=[comment(1, "a"), comment(2, "abcde"), comment(3, "abc")])))
    assert r["comment_length"] == {"max_chars": 5, "max_comment_id": 2, "median_chars": 3}


def test_median_even_is_average():
    r = only(run(issue_doc(comments=[comment(1, "a"), comment(2, "ab"), comment(3, "abc"), comment(4, "abcdef")])))
    assert r["comment_length"]["median_chars"] == 2.5
    assert r["comment_length"]["max_chars"] == 6


def test_median_even_integer_is_int():
    r = only(run(issue_doc(comments=[comment(1, "a"), comment(2, "abc")])))
    assert r["comment_length"]["median_chars"] == 2
    assert isinstance(r["comment_length"]["median_chars"], int)


def test_no_comments_stats_are_null():
    assert only(run(issue_doc()))["comment_length"] == {"max_chars": None, "max_comment_id": None, "median_chars": None}


def test_max_tie_takes_smaller_id():
    r = only(run(issue_doc(comments=[comment(5, "ab"), comment(3, "cd", created="2026-12-23T02:00:00Z")])))
    assert r["comment_length"]["max_comment_id"] == 3


# --- 直近 7/30 日（JST 日付の境界） ---------------------------------------------------------------------


def test_recent_windows_use_jst_date_boundaries():
    comments = [
        # 2026-12-16 23:59 JST = 7日窓（12/17〜12/23）の外
        comment(1, "a", "2026-12-16T14:59:00Z"),
        # 2026-12-17 00:00 JST = 7日窓の最初の日
        comment(2, "bb", "2026-12-16T15:00:00Z"),
        # 2026-12-23 23:59 JST = as_of の日の最後
        comment(3, "ccc", "2026-12-23T14:59:00Z"),
        # 2026-12-24 00:00 JST = as_of より後
        comment(4, "dddd", "2026-12-23T15:00:00Z"),
        # 2026-11-24 00:00 JST = 30日窓（11/24〜12/23）の最初の日
        comment(5, "eeeee", "2026-11-23T15:00:00Z"),
        # 2026-11-23 23:59 JST = 30日窓の外
        comment(6, "ffffff", "2026-11-23T14:59:00Z"),
    ]
    recent = only(run(issue_doc(comments=comments)))["recent"]
    assert recent["last_7d"] == {"from_jst": "2026-12-17", "to_jst": "2026-12-23", "comments": 2, "chars": 5}
    assert recent["last_30d"] == {"from_jst": "2026-11-24", "to_jst": "2026-12-23", "comments": 4, "chars": 1 + 2 + 3 + 5}
    assert recent["after_as_of"] == 1


def test_recent_accepts_offset_timestamps():
    recent = only(run(issue_doc(comments=[comment(1, "a", "2026-12-23T00:30:00+09:00")])))["recent"]
    assert recent["last_7d"]["comments"] == 1


# --- broadcast-head ----------------------------------------------------------------------------------


def head_body(cid: int, count: int) -> str:
    return f"# Board\n<!-- broadcast-head: comment_id={cid} comments={count} -->\n本文"


def test_broadcast_head_found_and_match():
    comments = [comment(10, "a"), comment(20, "bb"), comment(30, "ccc")]
    bh = only(run(issue_doc(body=head_body(20, 3), comments=comments)))["broadcast_head"]
    assert bh["status"] == "FOUND"
    assert bh["position"] == 2
    assert bh["after_head"] == {"comments": 1, "chars": 3}
    assert bh["count_check"] == "MATCH"
    assert bh["comment_id"] == 20


def test_broadcast_head_at_tail_has_nothing_after():
    bh = only(run(issue_doc(body=head_body(30, 2), comments=[comment(10), comment(30)])))["broadcast_head"]
    assert bh["position"] == 2
    assert bh["after_head"] == {"comments": 0, "chars": 0}
    assert bh["count_check"] == "MATCH"


def test_broadcast_head_mismatch():
    bh = only(run(issue_doc(body=head_body(10, 5), comments=[comment(10), comment(30)])))["broadcast_head"]
    assert bh["status"] == "FOUND"
    assert bh["count_check"] == "MISMATCH"
    assert bh["declared_comments"] == 5
    assert bh["actual_comments"] == 2


def test_broadcast_head_not_found():
    bh = only(run(issue_doc(body=head_body(999, 2), comments=[comment(10), comment(30)])))["broadcast_head"]
    assert bh["status"] == "NOT_FOUND"
    assert bh["position"] is None
    assert bh["after_head"] is None
    assert bh["count_check"] == "MATCH"


def test_broadcast_head_absent():
    assert only(run(issue_doc(body="no marker")))["broadcast_head"] == {"status": "ABSENT"}


def test_broadcast_head_position_uses_creation_order():
    # 保存時に順序が崩れていても、作成時刻の順で数える。
    comments = [
        comment(30, "c", "2026-12-23T03:00:00Z"),
        comment(10, "a", "2026-12-23T01:00:00Z"),
        comment(20, "b", "2026-12-23T02:00:00Z"),
    ]
    bh = only(run(issue_doc(body=head_body(20, 3), comments=comments)))["broadcast_head"]
    assert bh["position"] == 2
    assert bh["after_head"]["comments"] == 1


# --- 概算トークン ----------------------------------------------------------------------------------


def test_estimated_tokens_coefficient_and_label():
    assert irl.CHARS_PER_ESTIMATED_TOKEN == 2
    r = run(issue_doc(body="abc", comments=[comment(1, "de")]))  # 5文字
    assert only(r)["estimated_tokens_approx"] == 3  # ceil(5 / 2)
    assert r["estimate"]["chars_per_estimated_token"] == 2
    assert "概算" in r["estimate"]["note"]
    assert "実測" in r["estimate"]["note"]


def test_estimated_tokens_follows_constant(monkeypatch):
    monkeypatch.setattr(irl, "CHARS_PER_ESTIMATED_TOKEN", 4)
    assert irl.estimated_tokens(9) == 3


# --- 合計と並び ------------------------------------------------------------------------------------


def test_totals_and_heaviest_first():
    light = issue_doc(number=738, body="a", comments=many(1))
    heavy = issue_doc(number=99, body="a" * 50, comments=many(101))
    r = run(light, heavy)
    assert [x["number"] for x in r["heaviest_first"]] == [99, 738]
    assert [x["number"] for x in r["issues"]] == [99, 738]
    assert r["totals"]["issues"] == 2
    assert r["totals"]["comments"] == 102
    assert r["totals"]["pages_at_per_page"] == 2 + 1
    assert r["totals"]["api_calls_with_body"] == 3 + 2
    assert r["totals"]["total_chars"] == (50 + 101) + (1 + 1)
    assert r["totals"]["estimated_tokens_approx"] == irl.estimated_tokens(153)


# --- 異常な入力 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        ([], irl.INVALID_NOT_OBJECT),
        ({"comments": []}, irl.INVALID_MISSING_ISSUE),
        ({"issue": {"body": "x"}, "comments": []}, irl.INVALID_MISSING_NUMBER),
        ({"issue": {"number": True}, "comments": []}, irl.INVALID_MISSING_NUMBER),
        ({"issue": {"number": 1, "body": 5}, "comments": []}, irl.INVALID_BAD_BODY),
        ({"issue": {"number": 1}}, irl.INVALID_MISSING_COMMENTS),
        ({"issue": {"number": 1}, "comments": [{"id": 1, "body": "x"}]}, irl.INVALID_BAD_COMMENT),
        ({"issue": {"number": 1}, "comments": [comment(1, created="2026-12-23T01:00:00")]}, irl.INVALID_BAD_COMMENT),
        ({"issue": {"number": 1}, "comments": [comment(1), comment(1)]}, irl.INVALID_BAD_COMMENT),
        ({"issue": {"number": 1}, "comments": [comment(1, body=3)]}, irl.INVALID_BAD_COMMENT),
        ({"issue": {"number": 1}, "comments": ["x"]}, irl.INVALID_BAD_COMMENT),
    ],
)
def test_invalid_file_is_reported_and_others_continue(document, reason):
    r = run(document, issue_doc(number=99, comments=many(3)))
    assert r["invalid"] == [{"source": "f0.json", "status": "INVALID", "reason": reason}]
    assert [x["number"] for x in r["issues"]] == [99]
    assert r["counts"] == {"input_files": 2, "valid": 1, "invalid": 1}


def test_duplicate_issue_number_is_invalid():
    r = run(issue_doc(number=99), issue_doc(number=99))
    assert r["counts"]["valid"] == 1
    assert r["invalid"][0]["reason"] == irl.INVALID_DUPLICATE_NUMBER


def write(tmp_path, name: str, content) -> str:
    path = tmp_path / name
    path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return str(path)


def test_cli_broken_json_continues(tmp_path, capsys):
    broken = write(tmp_path, "broken.json", "{not json")
    good = write(tmp_path, "i99.json", issue_doc(comments=many(2)))
    out = tmp_path / "out.json"
    code = irl.main(["--input", broken, "--input", good, "--as-of", "2026-12-23", "--output", str(out)])
    assert code == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["invalid"] == [{"source": "broken.json", "status": "INVALID", "reason": irl.INVALID_JSON}]
    assert result["issues"][0]["source"] == "i99.json"
    # 出力にはファイル名だけ（手元のディレクトリを出さない）
    assert str(tmp_path) not in out.read_text(encoding="utf-8")
    assert capsys.readouterr().out == ""


def test_cli_all_invalid_exit_2(tmp_path, capsys):
    broken = write(tmp_path, "broken.json", "{not json")
    missing = str(tmp_path / "missing.json")
    code = irl.main(["--input", broken, "--input", missing, "--as-of", "2026-12-23"])
    assert code == 2
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert {x["reason"] for x in result["invalid"]} == {irl.INVALID_JSON, irl.INVALID_UNREADABLE}
    assert "INVALID" in captured.err


def test_cli_bad_as_of_exit_2(tmp_path, capsys):
    good = write(tmp_path, "i99.json", issue_doc())
    assert irl.main(["--input", good, "--as-of", "2026/12/23"]) == 2
    assert "--as-of" in capsys.readouterr().err


def test_cli_bad_per_page_exit_2(tmp_path, capsys):
    good = write(tmp_path, "i99.json", issue_doc())
    assert irl.main(["--input", good, "--per-page", "0"]) == 2


def test_cli_requires_input():
    with pytest.raises(SystemExit) as exc:
        irl.main([])
    assert exc.value.code == 2


# --- 本文・ユーザー名を出さない ----------------------------------------------------------------------


def test_output_has_no_bodies_or_user_names(tmp_path):
    doc = issue_doc(
        body=SECRET_TEXT + head_body(2, 2),
        comments=[comment(1, SECRET_TEXT + "1"), comment(2, SECRET_TEXT + "2")],
    )
    path = write(tmp_path, "i99.json", doc)
    out = tmp_path / "out.json"
    assert irl.main(["--input", path, "--as-of", "2026-12-23", "--output", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert SECRET_TEXT not in text
    assert SECRET_USER not in text
    assert "login" not in text


def test_no_network_imports():
    from pathlib import Path

    source = Path(irl.__file__).read_text(encoding="utf-8")
    for name in ("urllib", "requests", "http.client", "socket", "subprocess"):
        assert f"import {name}" not in source
