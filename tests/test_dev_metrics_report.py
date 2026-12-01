"""Tests for the dev_metrics_v1 -> daily-report table renderer (#1207 M4, #1221).

Inputs are synthetic (tests/fixtures/dev_metrics_report).  Error cases mutate
copies in a temporary directory.  No network access is used.
"""

from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scripts import dev_metrics_report as dr

FIX = Path(__file__).parent / "fixtures" / "dev_metrics_report"
M2 = FIX / "m2_2026-12-01.json"
M3 = FIX / "m3_2026-12-01.json"
HISTORY = FIX / "history"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def rows(text: str) -> dict[str, list[str]]:
    """Map metric ID -> table cells (層, 指標, 値, 前日比, 7日, 出所)."""

    out: dict[str, list[str]] = {}
    for line in text.splitlines():
        if not line.startswith("| ") or line.startswith("| 層 "):
            continue
        cells = [c.strip() for c in line.strip("|").split(" | ")]
        out[cells[1].split(" ", 1)[0]] = cells
    return out


def render_paths(inputs, history=()) -> str:
    return dr.render(
        [dr.load_snapshot(p) for p in inputs],
        [dr.load_snapshot(p) for p in dr.expand_history([str(h) for h in history])],
    )


class TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def write(self, name: str, data: dict) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path


class LayoutTest(unittest.TestCase):
    def setUp(self) -> None:
        self.text = render_paths([M2, M3], [HISTORY])
        self.rows = rows(self.text)

    def test_layer_order_and_v1_last(self) -> None:
        self.assertEqual(list(self.rows), list(dr.METRIC_IDS))
        self.assertEqual(
            list(self.rows),
            ["U1", "U2", "U3", "U4", "U5", "R1", "R2", "Q1", "Q2", "Q3", "Q4", "F1", "F2", "V1"],
        )
        self.assertEqual(self.rows["V1"][0], "5 量（参考）")

    def test_columns(self) -> None:
        self.assertIn("| 層 | 指標 | 値 | 前日比 | 7日（n/7） | 出所 |", self.text)
        for cells in self.rows.values():
            self.assertEqual(len(cells), 6, cells)

    def test_header_has_no_volume_and_no_score(self) -> None:
        header = self.text.split("\n\n", 1)[0]
        self.assertNotIn("V1", header)
        self.assertNotIn("マージ", header)
        self.assertNotIn("スコア:", self.text)
        self.assertIn("合算スコアは出さない", header)

    def test_header_lines(self) -> None:
        header = self.text.split("\n\n", 1)[0].splitlines()
        self.assertTrue(1 <= len(header) <= 3, header)
        self.assertIn("対象日 2026-12-01（確定）", header[0])
        self.assertIn("github_api（coverage complete、as_of 2026-12-02T00:00:00+09:00）", header[1])
        self.assertIn("earnings_events（coverage partial、as_of 2026-12-01）", header[1])
        self.assertIn("履歴 2/6 日分", header[2])

    def test_no_detail_leaks(self) -> None:
        # Only values and counts: no evidence URLs, breakdown keys or security codes.
        self.assertNotIn("9999", self.text)
        self.assertNotIn("9001", self.text)
        self.assertNotIn("example.invalid", self.text)
        self.assertNotIn("margin_deadline", self.text)
        self.assertNotIn("feat", self.text)

    def test_source_column(self) -> None:
        self.assertEqual(self.rows["Q1"][5], "github_api")
        self.assertEqual(self.rows["U1"][5], "morning_dataset ほか1")
        self.assertEqual(self.rows["R2"][5], "—")


class NotMeasuredTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = rows(render_paths([M2, M3], [HISTORY]))

    def test_labels(self) -> None:
        self.assertEqual(self.rows["U3"][2], "未計測（site を検査していない）")
        self.assertEqual(self.rows["U4"][2], "観測中（前日の候補がまだない）")
        self.assertEqual(self.rows["Q3"][2], "対象外（対象日の merge が0件）")

    def test_missing_input_keeps_row(self) -> None:
        self.assertEqual(self.rows["R2"][2], "未計測（入力なし）")

    def test_not_counted_as_zero(self) -> None:
        for key in ("U3", "U4", "Q3", "R2", "R1", "Q4"):
            self.assertEqual(self.rows[key][3], "—", key)
            self.assertEqual(self.rows[key][4], "—（0/7）", key)
            self.assertNotIn("0 /", self.rows[key][2])

    def test_unknown_yesterday_gives_no_diff(self) -> None:
        # F2 is MEASURED today but UNKNOWN on 11-30: no diff, and n counts only today.
        self.assertEqual(self.rows["F2"][3], "—")
        self.assertEqual(self.rows["F2"][4], "平均 120 worker分（1/7）")

    def test_pipe_in_reason_is_escaped(self) -> None:
        text = render_paths([M2, M3])
        self.assertIn("未計測（block なし \\| 合成）", text)
        self.assertEqual(len(rows(text)["R1"]), 6)


class RateTest(TmpCase):
    def test_rate_display(self) -> None:
        r = rows(render_paths([M2, M3], [HISTORY]))
        self.assertEqual(r["Q1"][2], "1 / 4（25.0%）")
        self.assertEqual(r["U1"][2], "1 / 8（12.5%）")
        # value differs from both numerator and rate -> shown separately.
        self.assertEqual(r["Q2"][2], "2 / 10（20.0%）・値 3")

    def test_window_is_sum_over_sum_not_mean_of_rates(self) -> None:
        r = rows(render_paths([M2, M3], [HISTORY]))
        # 11-30: 1/1 (100%), 12-01: 1/4 (25%).  Mean of rates = 62.5%; Σ/Σ = 2/5 = 40%.
        self.assertEqual(r["Q1"][4], "Σ 2 / 5（40.0%、2/7）")
        self.assertNotIn("62.5", r["Q1"][4])

    def test_zero_denominator(self) -> None:
        data = load(M2)
        data["metrics"]["Q1"] = {"status": "MEASURED", "value": 0, "numerator": 0, "denominator": 0}
        r = rows(render_paths([self.write("m2.json", data), M3]))
        self.assertEqual(r["Q1"][2], "0 / 0（—）")
        self.assertEqual(r["Q1"][4], "Σ 0 / 0（—、1/7）")

    def test_non_rate_mean_and_median_range(self) -> None:
        r = rows(render_paths([M2, M3], [HISTORY]))
        self.assertEqual(r["U5"][4], "平均 5（2/7）")
        self.assertEqual(r["F1"][2], "中央値 5 時間")
        self.assertEqual(r["F1"][4], "日別中央値 3〜5 時間（2/7）")


class DiffTest(TmpCase):
    def test_diffs(self) -> None:
        r = rows(render_paths([M2, M3], [HISTORY]))
        self.assertEqual(r["U1"][3], "−12.5pt")
        self.assertEqual(r["Q1"][3], "−75pt")
        self.assertEqual(r["V1"][3], "+4")
        self.assertEqual(r["U5"][3], "−2")
        self.assertEqual(r["F1"][3], "+2 時間")

    def test_no_history_no_diff(self) -> None:
        r = rows(render_paths([M2, M3]))
        for cells in r.values():
            self.assertEqual(cells[3], "—")
        self.assertEqual(r["V1"][4], "平均 10（1/7）")

    def test_only_day_before_counts_for_diff(self) -> None:
        # Only 11-29 history (two days before): no diff, but it is in the 7-day window.
        r = rows(render_paths([M2, M3], [HISTORY / "m2_2026-11-29_final.json"]))
        self.assertEqual(r["V1"][3], "—")
        self.assertEqual(r["V1"][4], "平均 9（2/7）")

    def test_final_beats_provisional_in_history(self) -> None:
        r = rows(render_paths([M2, M3], [HISTORY]))
        # 12-01=10, 11-30=6, 11-29 final=8 (provisional 100 is ignored).
        self.assertEqual(r["V1"][4], "平均 8（3/7）")

    def test_history_outside_window_ignored(self) -> None:
        old = load(HISTORY / "m2_2026-11-30.json")
        old["date"] = "2026-11-24"  # 7 days before -> outside [11-25, 12-01]
        same = load(HISTORY / "m2_2026-11-30.json")
        same["date"] = "2026-12-01"  # target day itself -> inputs win
        text = render_paths([M2, M3], [self.write("h1.json", old), self.write("h2.json", same)])
        r = rows(text)
        self.assertEqual(r["V1"][4], "平均 10（1/7）")
        self.assertIn("7日の範囲外（対象日以降を含む）の履歴 2 件は使わない", text)


class StatusTest(TmpCase):
    def test_status_mismatch_falls_to_provisional(self) -> None:
        data = load(M3)
        data["status"] = "provisional"
        text = render_paths([M2, self.write("m3.json", data)])
        self.assertIn("対象日 2026-12-01（暫定）", text)
        self.assertIn("暫定側に倒した", text)

    def test_all_provisional(self) -> None:
        a, b = load(M2), load(M3)
        a["status"] = b["status"] = "provisional"
        text = render_paths([self.write("a.json", a), self.write("b.json", b)])
        self.assertIn("（暫定）", text)
        self.assertNotIn("倒した", text)


class FailClosedTest(TmpCase):
    def assert_error(self, inputs, history=(), match: str = "") -> None:
        with self.assertRaises(dr.ReportError) as ctx:
            render_paths(inputs, history)
        self.assertIn(match, str(ctx.exception))

    def test_schema_mismatch(self) -> None:
        data = load(M2)
        data["schema"] = "dev_metrics_v2"
        self.assert_error([self.write("x.json", data), M3], match="schema")

    def test_schema_version_mismatch(self) -> None:
        data = load(M2)
        data["schema_version"] = 2
        self.assert_error([self.write("x.json", data), M3], match="schema")

    def test_history_schema_mismatch(self) -> None:
        data = load(HISTORY / "m2_2026-11-30.json")
        data["schema_version"] = "1"
        self.assert_error([M2, M3], [self.write("h.json", data)], match="schema")

    def test_date_mismatch(self) -> None:
        data = load(M3)
        data["date"] = "2026-11-30"
        self.assert_error([M2, self.write("x.json", data)], match="date が一致しない")

    def test_duplicate_metric_id(self) -> None:
        data = load(M3)
        data["metrics"]["V1"] = copy.deepcopy(load(M2)["metrics"]["V1"])
        self.assert_error([M2, self.write("x.json", data)], match="V1 が対象日の入力に2回")

    def test_same_input_twice(self) -> None:
        self.assert_error([M2, M2], match="2回")

    def test_unknown_metric_status(self) -> None:
        data = load(M2)
        data["metrics"]["V1"]["status"] = "OK"
        self.assert_error([self.write("x.json", data), M3], match="status が不正")

    def test_unknown_report_status(self) -> None:
        data = load(M2)
        data["status"] = "draft"
        self.assert_error([self.write("x.json", data), M3], match="provisional / final")

    def test_ambiguous_history(self) -> None:
        dup = load(HISTORY / "m2_2026-11-30.json")
        self.assert_error(
            [M2, M3],
            [HISTORY / "m2_2026-11-30.json", self.write("dup.json", dup)],
            match="同じ status",
        )

    def test_broken_json(self) -> None:
        path = self.tmp / "broken.json"
        path.write_text("{", encoding="utf-8")
        self.assert_error([path], match="JSON を読めない")


class EdgeTest(TmpCase):
    def test_measured_without_number_is_not_zero(self) -> None:
        data = load(M2)
        data["metrics"]["V1"] = {"status": "MEASURED", "value": None}
        r = rows(render_paths([self.write("x.json", data), M3], [HISTORY]))
        self.assertEqual(r["V1"][2], "未計測（MEASURED だが値が数値でない）")
        self.assertEqual(r["V1"][3], "—")
        self.assertEqual(r["V1"][4], "平均 7（2/7）")

    def test_extra_metric_id_noted_not_shown(self) -> None:
        data = load(M3)
        data["metrics"]["U9"] = {"status": "MEASURED", "value": 1}
        text = render_paths([M2, self.write("x.json", data)])
        self.assertNotIn("| U9", text)
        self.assertIn("表に定義のない指標 ID は表示しない: U9", text)

    def test_single_input_shows_other_rows_as_missing(self) -> None:
        r = rows(render_paths([M3]))
        self.assertEqual(r["V1"][2], "未計測（入力なし）")
        self.assertEqual(r["U1"][2], "1 / 8（12.5%）")


class CliTest(TmpCase):
    def test_stdout_and_output(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = dr.main(["--input", str(M2), "--input", str(M3), "--history", str(HISTORY)])
        self.assertEqual(code, 0)
        self.assertIn("| 5 量（参考） | V1 マージ数 | 10 | +4 | 平均 8（3/7） | github_api |", out.getvalue())
        target = self.tmp / "table.md"
        self.assertEqual(dr.main(["--input", str(M2), "--input", str(M3), "--output", str(target)]), 0)
        self.assertIn("対象日 2026-12-01", target.read_text(encoding="utf-8"))

    def test_error_exit_code(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            code = dr.main(["--input", str(M2), "--input", str(M2)])
        self.assertEqual(code, 2)
        self.assertIn("2回", err.getvalue())


if __name__ == "__main__":
    unittest.main()
