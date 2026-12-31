"""Tests for the watch-log Web-fetch outcome tally (#1925, #1247 D6).

All inputs are synthetic comments written to a temporary directory.
No network access is used and input files must stay unchanged.
"""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

from scripts import watchlog_fetch_outcomes as wf

ASAHI = "From: 🌅アサヒ [ASAHI_SCHEDULED]"
KAEDE = "From: 🍁カエデ [KAEDE_SCHEDULED]"


def comment(cid: int, created_at: str, *lines: str) -> dict:
    return {"id": cid, "created_at": created_at, "user": {"login": "sadouninc"}, "body": "\n".join(lines)}


def fetch(n: int, m: int, k: int, e: int, bold: bool = True) -> str:
    text = f"取得: 試行 {n} 件／開けた {m} 件／許可の確認で拒否 {k} 件／サイト側エラー {e} 件"
    return f"**{text}**" if bold else text


class ParseTests(unittest.TestCase):
    def test_bold_and_plain(self) -> None:
        self.assertEqual(wf.parse_fetch_line(fetch(3, 0, 3, 0)), wf.FetchLine(3, 0, 3, 0))
        self.assertEqual(wf.parse_fetch_line(fetch(17, 4, 12, 1, bold=False)), wf.FetchLine(17, 4, 12, 1))

    def test_width_and_space_variation(self) -> None:
        line = "- **取得：試行17件/開けた ２件 ／ 許可の確認で拒否　15 件/サイト側エラー0件**（検索から開いた）"
        self.assertEqual(wf.parse_fetch_line(line), wf.FetchLine(17, 2, 15, 0))

    def test_first_line_only(self) -> None:
        body = "\n".join([ASAHI, "", fetch(5, 5, 0, 0), fetch(9, 0, 9, 0)])
        self.assertEqual(wf.parse_fetch_line(body), wf.FetchLine(5, 5, 0, 0))

    def test_quoted_line_not_counted(self) -> None:
        # P3-3 (PR #1926 review 6566771496): a quoted line ("> 取得: …") is the
        # previous run's value, so it is skipped; the author's own line counts.
        quoted_only = "\n".join([ASAHI, "", "> " + fetch(3, 0, 3, 0), "今回は取得していない"])
        self.assertIsNone(wf.parse_fetch_line(quoted_only))
        quoted_then_own = "\n".join([ASAHI, "", "> 前回: " + fetch(3, 0, 3, 0), ">" + fetch(5, 5, 0, 0), "", fetch(17, 4, 12, 1)])
        self.assertEqual(wf.parse_fetch_line(quoted_then_own), wf.FetchLine(17, 4, 12, 1))
        self.assertEqual(wf.parse_fetch_line("　＞ " + fetch(2, 2, 0, 0)), None)

    def test_quote_inside_list_item_not_counted(self) -> None:
        # P3-1 (PR #1929 review 6567872542): "- > 取得: …" is a quote inside a
        # list item (CommonMark allows it), not this run's record.
        for bullet in ("- ", "+ ", "* ", "－ ", "＋ "):
            quoted_only = "\n".join([KAEDE, "", bullet + "> " + fetch(3, 0, 3, 0), "- 今回は取得していない"])
            self.assertIsNone(wf.parse_fetch_line(quoted_only), bullet)
            quoted_then_own = "\n".join([KAEDE, "", bullet + "> 前回: " + fetch(3, 0, 3, 0), "- " + fetch(17, 4, 12, 1)])
            self.assertEqual(wf.parse_fetch_line(quoted_then_own), wf.FetchLine(17, 4, 12, 1), bullet)
        # A plain list item (no ">") is still the author's own line.
        self.assertEqual(wf.parse_fetch_line("- " + fetch(5, 5, 0, 0)), wf.FetchLine(5, 5, 0, 0))

    def test_lines_inside_code_fence_not_counted(self) -> None:
        for fence in ("```", "~~~", "````", "```text"):
            close = fence.rstrip("text")
            inside_only = "\n".join([KAEDE, "", fence, fetch(3, 0, 3, 0), close, "今回は取得していない"])
            self.assertIsNone(wf.parse_fetch_line(inside_only), fence)
            inside_then_own = "\n".join([KAEDE, "", fence, fetch(3, 0, 3, 0), close, "", fetch(17, 4, 12, 1)])
            self.assertEqual(wf.parse_fetch_line(inside_then_own), wf.FetchLine(17, 4, 12, 1), fence)
        # A different fence character or a shorter run does not close the fence.
        mixed = "\n".join(["````", "~~~", "```", fetch(3, 0, 3, 0), "````", fetch(9, 9, 0, 0)])
        self.assertEqual(wf.parse_fetch_line(mixed), wf.FetchLine(9, 9, 0, 0))

    def test_unclosed_code_fence_not_counted(self) -> None:
        # An unclosed fence runs to the end of the comment (counted as not measured).
        unclosed = "\n".join([KAEDE, "", "```", fetch(3, 0, 3, 0), "", fetch(17, 4, 12, 1)])
        self.assertIsNone(wf.parse_fetch_line(unclosed))
        logs = [("KAEDE", [comment(1, "2026-12-31T01:00:00Z", *unclosed.split("\n"))])]
        day = wf.aggregate(logs)["days"][0]
        self.assertEqual((day["measured_runs"], day["unmeasured_comments"], day["attempted"]), (0, 1, None))

    def test_no_line(self) -> None:
        self.assertIsNone(wf.parse_fetch_line("取得の制限で未確認。試行は書いていない"))

    def test_from_first_or_later_header_line(self) -> None:
        label = wf.WORKERS["ASAHI"]
        self.assertTrue(wf.is_worker_comment(ASAHI + "\n担当: x", label))
        self.assertTrue(wf.is_worker_comment("To: 🎐リン\n**From: 🌅アサヒ [ASAHI_SCHEDULED]**\n種別: x", label))
        self.assertTrue(wf.is_worker_comment("\n" + ASAHI, label))
        # From: outside the header block (after the first blank line) is quoted text.
        self.assertFalse(wf.is_worker_comment("From: 🎐リン [RIN_CLAUDE_SCHEDULED]\n\n" + ASAHI, label))
        self.assertFalse(wf.is_worker_comment("From: 🌅アサヒ [ASAHI_INTERACTIVE]", label))
        self.assertFalse(wf.is_worker_comment(KAEDE, label))


class AggregateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.asahi = [
            # 12/28 JST (UTC 08:41)
            comment(1, "2026-12-28T08:41:51Z", ASAHI, "", fetch(3, 0, 3, 0)),
            # UTC 14:59 on 12/28 is still 12/28 23:59 JST
            comment(2, "2026-12-28T14:59:59Z", ASAHI, "", fetch(2, 1, 1, 0, bold=False)),
            # UTC 15:00 on 12/28 is 12/29 00:00 JST
            comment(3, "2026-12-28T15:00:00Z", ASAHI, "", fetch(17, 2, 15, 0)),
            # worker comment without the line: unmeasured, not 0
            comment(4, "2026-12-29T12:06:31Z", ASAHI, "種別: 試験", "", "取得の記録なし"),
            # someone else's comment with a fetch line in the same log
            comment(5, "2026-12-29T13:00:00Z", "From: 🎐リン [RIN_CLAUDE_SCHEDULED]", "", fetch(99, 99, 0, 0)),
            # inconsistent line: kept, not totalled
            comment(6, "2026-12-30T08:44:30Z", ASAHI, "", fetch(17, 4, 12, 0)),
            comment(7, "2026-12-30T09:00:00Z", "To: 🎐リン", ASAHI, "", fetch(17, 4, 12, 1)),
        ]

    def day(self, result: dict, d: str, worker: str = "ASAHI") -> dict:
        rows = [x for x in result["days"] if x["date"] == d and x["worker"] == worker]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def test_totals_per_jst_day(self) -> None:
        r = wf.aggregate([("ASAHI", self.asahi)])
        self.assertEqual(r["schema"], wf.SCHEMA)
        self.assertEqual(r["note"], "自己申告の記録の集計。取得ツールの記録ではない。")
        d28 = self.day(r, "2026-12-28")
        self.assertEqual((d28["measured_runs"], d28["attempted"], d28["opened"], d28["rejected_permission"]), (2, 5, 1, 4))
        self.assertEqual(d28["open_rate"], {"numerator": 1, "denominator": 5, "rate": 0.2})
        d29 = self.day(r, "2026-12-29")
        self.assertEqual((d29["measured_runs"], d29["attempted"], d29["opened"]), (1, 17, 2))
        self.assertEqual(d29["unmeasured_comments"], 1)
        self.assertEqual(d29["reject_rate"]["numerator"], 15)
        d30 = self.day(r, "2026-12-30")
        self.assertEqual((d30["measured_runs"], d30["attempted"], d30["site_error"]), (1, 17, 1))
        self.assertEqual(
            d30["inconsistent"],
            [{"comment_id": 6, "attempted": 17, "opened": 4, "rejected_permission": 12, "site_error": 0}],
        )

    def test_unmeasured_only_day_is_not_zero(self) -> None:
        r = wf.aggregate([("ASAHI", [comment(1, "2026-12-24T08:44:09Z", ASAHI, "", "取得: 未記録")])])
        d = self.day(r, "2026-12-24")
        self.assertEqual(d["measured_runs"], 0)
        self.assertIsNone(d["attempted"])
        self.assertIsNone(d["open_rate"])
        self.assertEqual(d["unmeasured_comments"], 1)
        self.assertIn("| 2026-12-24 | 🌅アサヒ | 0 | 未計測 |", wf.render_table(r))

    def test_zero_attempts_rate_is_null(self) -> None:
        r = wf.aggregate([("ASAHI", [comment(1, "2026-12-24T08:00:00Z", ASAHI, "", fetch(0, 0, 0, 0))])])
        d = self.day(r, "2026-12-24")
        self.assertEqual(d["attempted"], 0)
        self.assertIsNone(d["open_rate"]["rate"])

    def test_other_worker_ignored_and_separate_logs(self) -> None:
        kaede = [comment(10, "2026-12-29T11:00:00Z", KAEDE, "", fetch(4, 4, 0, 0)), *self.asahi]
        r = wf.aggregate([("ASAHI", self.asahi), ("KAEDE", kaede)])
        k = self.day(r, "2026-12-29", "KAEDE")
        self.assertEqual((k["attempted"], k["opened"], k["unmeasured_comments"]), (4, 4, 0))
        self.assertEqual([x["worker"] for x in r["days"] if x["date"] == "2026-12-29"], ["ASAHI", "KAEDE"])

    def test_since_until(self) -> None:
        r = wf.aggregate([("ASAHI", self.asahi)], since=date(2026, 12, 29), until=date(2026, 12, 29))
        self.assertEqual([x["date"] for x in r["days"]], ["2026-12-29"])
        self.assertEqual(r["period"]["since"], "2026-12-29")

    def test_quoted_only_comment_is_unmeasured(self) -> None:
        r = wf.aggregate([("ASAHI", [comment(1, "2026-12-30T08:00:00Z", ASAHI, "", "> " + fetch(3, 0, 3, 0))])])
        d = self.day(r, "2026-12-30")
        self.assertEqual((d["measured_runs"], d["attempted"], d["unmeasured_comments"]), (0, None, 1))

    def test_no_rows_table_is_not_zero(self) -> None:
        # P3-1: no matching comment in the period -> one "no record" row, never 0.
        r = wf.aggregate([("ASAHI", self.asahi)], since=date(2027, 1, 1))
        self.assertEqual(r["days"], [])
        table = wf.render_table(r)
        self.assertIn("該当する記録なし（未計測）", table)
        rows = [line for line in table.splitlines() if line.startswith("| ") and not line.startswith("| 日付")]
        self.assertEqual(len(rows), 1, rows)
        self.assertNotRegex(rows[0], r"\b0\b")

    def test_duplicate_ids_counted_once(self) -> None:
        r = wf.aggregate([("ASAHI", self.asahi[:1] + self.asahi[:1])])
        self.assertEqual(self.day(r, "2026-12-28")["attempted"], 3)


class CliTests(unittest.TestCase):
    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = wf.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_json_and_table_and_input_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "1204.json"
            pages = [[comment(1, "2026-12-28T08:41:51Z", ASAHI, "", fetch(3, 0, 3, 0))],
                     [comment(2, "2026-12-29T08:41:46Z", ASAHI, "", fetch(17, 2, 15, 0))]]
            path.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            code, out, _ = self.run_cli("--log", f"asahi={path}", "--format", "json", "--until", "2026-12-28")
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual([d["date"] for d in data["days"]], ["2026-12-28"])
            code, out, _ = self.run_cli("--log", f"ASAHI={path}")
            self.assertEqual(code, 0)
            self.assertTrue(out.startswith("自己申告の記録の集計。取得ツールの記録ではない。"))
            self.assertIn("2/17（12%）", out)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["1204.json"])

    def test_bad_inputs_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            obj = Path(tmp) / "obj.json"
            obj.write_text("{}", encoding="utf-8")
            self.assertEqual(self.run_cli("--log", f"ASAHI={bad}")[0], 2)
            self.assertEqual(self.run_cli("--log", f"ASAHI={obj}")[0], 2)
            self.assertEqual(self.run_cli("--log", f"ASAHI={Path(tmp) / 'missing.json'}")[0], 2)
            self.assertEqual(self.run_cli("--log", f"NAGI={obj}")[0], 2)
            # Deep nesting (Amazon Q, PR #1926 5103170570): exit 2, not RecursionError.
            deep = Path(tmp) / "deep.json"
            deep.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
            self.assertEqual(self.run_cli("--log", f"ASAHI={deep}")[0], 2)
            nested = Path(tmp) / "nested.json"
            nested.write_text("[[[]]]", encoding="utf-8")
            self.assertEqual(self.run_cli("--log", f"ASAHI={nested}")[0], 2)
            self.assertEqual(self.run_cli("--log", f"ASAHI={obj}", "--since", "2026-12-31", "--until", "2026-12-30")[0], 2)

    def test_non_integer_id_or_bad_created_at_exit_2(self) -> None:
        # P3-2 (PR #1926 review 6566771496): malformed input -> exit 2, not a traceback.
        with tempfile.TemporaryDirectory() as tmp:
            for c in (
                {"id": "abc", "created_at": "2026-12-28T08:41:51Z", "body": ASAHI},
                {"id": "1", "created_at": "2026-12-28T08:41:51Z", "body": ASAHI},
                {"id": True, "created_at": "2026-12-28T08:41:51Z", "body": ASAHI},
                {"id": 1.5, "created_at": "2026-12-28T08:41:51Z", "body": ASAHI},
                {"id": 1, "created_at": 20261228, "body": ASAHI},
            ):
                p = Path(tmp) / "bad_field.json"
                p.write_text(json.dumps([c], ensure_ascii=False), encoding="utf-8")
                code, _, err = self.run_cli("--log", f"ASAHI={p}")
                self.assertEqual(code, 2, c)
                self.assertIn("入力エラー", err)

    def test_aggregate_rejects_non_integer_id(self) -> None:
        with self.assertRaises(wf.InputError):
            wf.aggregate([("ASAHI", [{"id": "abc", "created_at": "2026-12-28T08:41:51Z", "body": ASAHI}])])


if __name__ == "__main__":
    unittest.main()
