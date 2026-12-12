from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest

from scripts.money_flow_outcome_check import (
    NOTICE,
    REASON_LABELS,
    TOO_FEW,
    OutcomeCheckError,
    evaluate,
    load_rows,
    load_sessions,
    main,
    render_text,
)

# 2026-09-21..23 are holidays, so five sessions after 09-18 is 09-30, not 09-25 (five weekdays later).
SEPTEMBER = [
    "2026-09-14", "2026-09-15", "2026-09-16", "2026-09-17", "2026-09-18",
    "2026-09-24", "2026-09-25", "2026-09-28", "2026-09-29", "2026-09-30",
    "2026-10-01", "2026-10-02",
]
# Around 2026-12-02, whose row holds intraday values (#1237).
DECEMBER = [
    "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30",
    "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07",
    "2026-12-08", "2026-12-09", "2026-12-10",
]


def _numbered(count: int) -> list[str]:
    """``count`` made-up consecutive sessions, none of them 2026-12-02."""
    return [f"2027-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(count)]


def _row(day: str, *, sector: str = "a", state: str = "COLD", short=None, medium=None, **changes) -> dict:
    row = {
        "kind": "SECTOR", "id": f"sector:{sector}", "as_of": day, "state": state, "selection_signal": False,
        "data_completeness": "OK",
        "source_metrics": {"market_data_as_of": day, "relative_returns_pct": {"short": short, "medium": medium}},
    }
    row.update(changes)
    return row


def _days(days: list[str], *, sector: str = "a", states: dict[str, str] | None = None, short: dict | None = None,
          medium: dict | None = None) -> list[dict]:
    return [
        _row(day, sector=sector, state=(states or {}).get(day, "COLD"),
             short=(short or {}).get(day, 0.0), medium=(medium or {}).get(day, 0.0))
        for day in days
    ]


def _state(result: dict, state: str, horizon: int = 5) -> dict:
    return next(g for g in result["horizons"][str(horizon)]["by_state"] if g["state"] == state)


class PairingTest(unittest.TestCase):
    def test_five_sessions_are_counted_across_holidays(self) -> None:
        rows = _days(SEPTEMBER, states={"2026-09-18": "HOT"}, short={"2026-09-25": 7.0, "2026-09-29": 8.0, "2026-09-30": 1.5, "2026-10-01": 9.0})
        hot = _state(evaluate(rows, SEPTEMBER), "HOT")
        self.assertEqual(1, hot["pairs"])
        self.assertEqual(1.5, hot["vs_topix"]["mean_pct"])

    def test_a_missing_row_in_between_does_not_shift_the_target(self) -> None:
        rows = [r for r in _days(SEPTEMBER, states={"2026-09-14": "HOT"}, short={"2026-09-24": 2.0, "2026-09-25": 9.0})
                if r["as_of"] not in ("2026-09-16", "2026-09-17")]
        self.assertEqual(2.0, _state(evaluate(rows, SEPTEMBER), "HOT")["vs_topix"]["mean_pct"])

    def test_a_missing_target_row_is_counted_not_replaced(self) -> None:
        rows = [r for r in _days(SEPTEMBER) if r["as_of"] != "2026-09-24"]  # target of 09-14; also a base date
        item = evaluate(rows, SEPTEMBER)["horizons"]["5"]
        self.assertEqual(1, item["excluded"]["target_row_missing"])
        self.assertEqual(5, item["used"])

    def test_the_end_of_the_record(self) -> None:
        item = evaluate(_days(SEPTEMBER), SEPTEMBER)["horizons"]
        self.assertEqual((7, {"target_not_reached": 5}), (item["5"]["used"], item["5"]["excluded"]))
        self.assertEqual(["2026-09-14", "2026-09-25"], item["5"]["base_date_range"])
        self.assertEqual((0, {"target_not_reached": 12}), (item["20"]["used"], item["20"]["excluded"]))
        self.assertIsNone(item["20"]["base_date_range"])

    def test_a_session_after_the_last_record_is_not_reached_rather_than_missing(self) -> None:
        rows = _days(SEPTEMBER[:6])
        self.assertEqual({"target_not_reached": 5}, evaluate(rows, SEPTEMBER)["horizons"]["5"]["excluded"])

    def test_twenty_sessions_use_the_medium_window(self) -> None:
        days = _numbered(21)
        rows = _days(days, states={days[0]: "HOT"}, short={days[20]: 1.0, days[5]: 3.0}, medium={days[20]: 4.0, days[5]: 9.0})
        result = evaluate(rows, days)
        self.assertEqual(4.0, _state(result, "HOT", 20)["vs_topix"]["mean_pct"])
        self.assertEqual(3.0, _state(result, "HOT", 5)["vs_topix"]["mean_pct"])
        self.assertEqual(1, result["horizons"]["20"]["used"])

    def test_dates_before_the_calendar_or_not_on_it_are_counted(self) -> None:
        rows = _days(["2026-08-31", *SEPTEMBER, "2026-09-21"])
        excluded = evaluate(rows, SEPTEMBER)["horizons"]["5"]["excluded"]
        self.assertEqual(1, excluded["base_before_calendar"])
        self.assertEqual(1, excluded["base_not_a_session"])

    def test_intraday_day_is_neither_base_nor_target(self) -> None:
        rows = _days(DECEMBER, states={"2026-11-25": "HOT", "2026-12-02": "OVERHEATED"}, short={"2026-12-02": 99.0})
        result = evaluate(rows, DECEMBER)
        item = result["horizons"]["5"]
        self.assertEqual({"base_intraday": 1, "target_intraday": 1, "target_not_reached": 5}, item["excluded"])
        self.assertEqual(0, _state(result, "HOT")["pairs"])
        self.assertEqual(0, _state(result, "OVERHEATED")["pairs"])
        self.assertEqual(6, item["used"])

    def test_unusable_rows_are_counted_by_reason(self) -> None:
        metrics = {"market_data_as_of": "2026-09-11", "relative_returns_pct": {"short": 1.0}}
        cases = {
            "not_ok": {"data_completeness": "PARTIAL"},
            "market_date_differs": {"source_metrics": metrics},
        }
        for name, change in cases.items():
            for day, prefix in (("2026-09-14", "base"), ("2026-10-02", "target")):
                with self.subTest(name=name, prefix=prefix):
                    rows = _days(SEPTEMBER)
                    next(r for r in rows if r["as_of"] == day).update(change)
                    item = evaluate(rows, SEPTEMBER)["horizons"]["5"]
                    self.assertEqual(1, item["excluded"][f"{prefix}_{name}"])
                    self.assertEqual(6, item["used"])

    def test_missing_values_are_counted_not_read_as_zero(self) -> None:
        for value in (None, True, "1.0", float("nan"), float("inf")):
            with self.subTest(value=value):
                item = evaluate(_days(SEPTEMBER, short={"2026-10-02": value}), SEPTEMBER)["horizons"]["5"]
                self.assertEqual(1, item["excluded"]["target_value_missing"])
                self.assertEqual(6, item["used"])
        for returns in (None, [], {}):
            rows = _days(SEPTEMBER)
            rows[-1]["source_metrics"]["relative_returns_pct"] = returns
            self.assertEqual(1, evaluate(rows, SEPTEMBER)["horizons"]["5"]["excluded"]["target_value_missing"])

    def test_every_row_is_used_or_has_one_reason(self) -> None:
        rows = _days(["2026-08-31", *SEPTEMBER]) + _days(SEPTEMBER[3:], sector="b")
        rows[2]["data_completeness"] = "PARTIAL"
        for item in evaluate(rows, SEPTEMBER)["horizons"].values():
            self.assertEqual(len(rows), item["used"] + sum(item["excluded"].values()))
            self.assertEqual(item["used"], sum(g["pairs"] for g in item["by_state"]))

    def test_only_the_return_is_taken_from_the_later_row(self) -> None:
        """No information from the target date may reach the base date's group, and vice versa."""
        base_day, target_day = "2026-09-14", "2026-09-24"
        rows = _days(SEPTEMBER, states={base_day: "HOT"}, short={target_day: 2.5})
        expected = _state(evaluate(rows, SEPTEMBER), "HOT")
        changed = deepcopy(rows)
        for row in changed:
            if row["as_of"] == target_day:  # everything but its completed return
                row.update(state="OVERHEATED", target_state="OVERHEATED", previous_state="HOT", flow_score=99, selection_signal=True)
            if row["as_of"] == base_day:  # the base date's own (past) returns
                row["source_metrics"]["relative_returns_pct"] = {"short": -50.0, "medium": -50.0}
        self.assertEqual(expected, _state(evaluate(changed, SEPTEMBER), "HOT"))
        self.assertEqual(2.5, expected["vs_topix"]["mean_pct"])

    def test_a_state_after_the_base_date_does_not_change_the_group(self) -> None:
        rows = _days(SEPTEMBER, states={"2026-09-15": "HOT"})
        self.assertEqual(1, _state(evaluate(rows, SEPTEMBER), "HOT")["pairs"])
        self.assertEqual(6, _state(evaluate(rows, SEPTEMBER), "COLD")["pairs"])

    def test_rows_of_another_sector_are_not_used_as_the_target(self) -> None:
        rows = _days(SEPTEMBER[:1], sector="a") + _days(SEPTEMBER, sector="b")
        self.assertEqual(1, evaluate(rows, SEPTEMBER)["horizons"]["5"]["excluded"]["target_row_missing"])

    def test_base_rows_that_do_not_exist_are_counted(self) -> None:
        rows = _days(SEPTEMBER[:8]) + _days(SEPTEMBER[2:8], sector="b")
        self.assertEqual(2, evaluate(rows, SEPTEMBER)["history"]["base_rows_missing"])


class SummaryTest(unittest.TestCase):
    def test_against_the_same_day_average(self) -> None:
        # Base 09-14 → 09-24: a +4, b +1, c -2 (average +1). Base 09-15 → 09-25: a -1, b -3 (average -2).
        rows = (
            _days(SEPTEMBER[:7], sector="a", states={d: "HOT" for d in SEPTEMBER[:2]},
                  short={"2026-09-24": 4.0, "2026-09-25": -1.0})
            + _days(SEPTEMBER[:7], sector="b", short={"2026-09-24": 1.0, "2026-09-25": -3.0})
            + _days([d for d in SEPTEMBER[:7] if d != "2026-09-25"], sector="c", short={"2026-09-24": -2.0})
        )
        result = evaluate(rows, SEPTEMBER)
        hot, cold = _state(result, "HOT"), _state(result, "COLD")
        self.assertEqual({"mean_pct": 1.5, "median_pct": 1.5, "positive_count": 1, "positive_rate": 0.5}, hot["vs_topix"])
        # a: 4-1=+3, -1-(-2)=+1
        self.assertEqual({"mean_pct": 2.0, "median_pct": 2.0, "positive_count": 2, "positive_rate": 1.0}, hot["vs_same_day_average"])
        # b: 1, -3; c: -2
        self.assertEqual({"mean_pct": -1.333, "median_pct": -2.0, "positive_count": 1, "positive_rate": 0.3333}, cold["vs_topix"])
        # b: 0 (not positive), -1; c: -3
        self.assertEqual({"mean_pct": -1.333, "median_pct": -1.0, "positive_count": 0, "positive_rate": 0.0}, cold["vs_same_day_average"])
        self.assertEqual((2, 2, 1), (hot["pairs"], hot["base_dates"], hot["sectors"]))
        self.assertEqual((3, 2, 2), (cold["pairs"], cold["base_dates"], cold["sectors"]))
        self.assertEqual(1, result["horizons"]["5"]["base_dates_without_every_sector"])
        self.assertEqual(5, result["horizons"]["5"]["all_states"]["pairs"])

    def test_the_average_uses_the_same_base_date_not_the_same_target_window(self) -> None:
        rows = (_days(SEPTEMBER[:7], sector="a", short={"2026-09-24": 10.0, "2026-09-25": 0.0})
                + _days(SEPTEMBER[:7], sector="b", short={"2026-09-24": 10.0, "2026-09-25": 0.0}))
        group = evaluate(rows, SEPTEMBER)["horizons"]["5"]["all_states"]
        self.assertEqual(0.0, group["vs_same_day_average"]["mean_pct"])
        self.assertEqual(0, group["vs_same_day_average"]["positive_count"])

    def test_every_state_is_listed_even_without_pairs(self) -> None:
        groups = evaluate(_days(SEPTEMBER), SEPTEMBER)["horizons"]["5"]["by_state"]
        self.assertEqual(["COLD", "WARMING", "INFLOW", "HOT", "OVERHEATED"], [g["state"] for g in groups])
        self.assertEqual((0, 0, True, None, None), tuple(groups[3][k] for k in ("pairs", "base_dates", "too_few", "vs_topix", "vs_same_day_average")))

    def test_too_few_pairs_or_dates(self) -> None:
        for sectors, dates, expected in ((3, 10, False), (3, 9, True), (2, 14, True), (2, 15, False), (4, 9, True), (1, 29, True), (1, 30, False)):
            with self.subTest(sectors=sectors, dates=dates):
                days = _numbered(dates + 5)
                rows = [row for i in range(sectors) for row in _days(days, sector=str(i))]
                group = _state(evaluate(rows, days), "COLD")
                self.assertEqual((sectors * dates, dates), (group["pairs"], group["base_dates"]))
                self.assertIs(expected, group["too_few"])

    def test_periods_that_do_not_overlap(self) -> None:
        for count, expected in ((6, 1), (10, 1), (11, 2), (16, 3)):  # base dates = count - 5
            days = _numbered(count)
            self.assertEqual(expected, evaluate(_days(days), days)["horizons"]["5"]["non_overlapping_periods"])
        days = _numbered(20)
        rows = [r for r in _days(days) if r["as_of"] not in days[1:8]]
        # Bases days[8..14] only: days[0]'s target days[5] has no row.
        self.assertEqual(2, evaluate(rows, days)["horizons"]["5"]["non_overlapping_periods"])
        self.assertEqual(0, evaluate(rows, days)["horizons"]["20"]["non_overlapping_periods"])


class ColdExitTest(unittest.TestCase):
    def _exit(self, rows: list[dict], sessions: list[str] = SEPTEMBER) -> dict:
        return evaluate(rows, sessions)["horizons"]["5"]["cold_exit"]

    def _states(self, item: dict) -> dict:
        return {g["state"]: g["pairs"] for g in item["by_state"] if g["pairs"]}

    def test_only_the_day_it_rose_from_cold(self) -> None:
        item = self._exit(_days(SEPTEMBER, states={
            "2026-09-15": "WARMING", "2026-09-16": "WARMING", "2026-09-17": "INFLOW", "2026-09-18": "COLD", "2026-09-24": "OVERHEATED",
        }, short={"2026-09-25": 3.0}))
        self.assertEqual({"WARMING": 1, "OVERHEATED": 1}, self._states(item))
        self.assertEqual(2, item["all_states"]["pairs"])
        self.assertEqual(3.0, next(g for g in item["by_state"] if g["state"] == "WARMING")["vs_topix"]["mean_pct"])
        self.assertEqual({}, item["excluded"])
        self.assertNotIn("COLD", [g["state"] for g in item["by_state"]])

    def test_the_previous_session_is_found_across_holidays(self) -> None:
        item = self._exit(_days(SEPTEMBER, states={"2026-09-24": "WARMING"}))
        self.assertEqual({"WARMING": 1}, self._states(item))

    def test_without_the_previous_session_it_is_not_guessed(self) -> None:
        rows = [r for r in _days(SEPTEMBER, states={"2026-09-16": "WARMING"}) if r["as_of"] != "2026-09-15"]
        item = self._exit(rows)
        self.assertEqual((0, {"previous_row_missing": 1}), (item["all_states"]["pairs"], item["excluded"]))

    def test_the_first_session_of_the_calendar(self) -> None:
        rows = _days(["2026-08-31", *SEPTEMBER], states={"2026-09-14": "WARMING"})
        self.assertEqual({"previous_row_missing": 1}, self._exit(rows)["excluded"])
        # The first session must not look back to the last one.
        rows = _days(SEPTEMBER, states={"2026-09-14": "WARMING", "2026-10-02": "COLD"})
        self.assertEqual({"previous_row_missing": 1}, self._exit(rows)["excluded"])

    def test_after_the_intraday_day_it_is_not_guessed(self) -> None:
        rows = _days(DECEMBER, states={"2026-12-03": "WARMING"})
        item = self._exit(rows, DECEMBER)
        self.assertEqual((0, {"previous_intraday": 1}), (item["all_states"]["pairs"], item["excluded"]))

    def test_the_comparison_is_still_with_every_sector_that_day(self) -> None:
        rows = (_days(SEPTEMBER[:7], sector="a", states={"2026-09-15": "WARMING"}, short={"2026-09-25": 4.0})
                + _days(SEPTEMBER[:7], sector="b", short={"2026-09-25": 0.0}))
        group = self._exit(rows)["all_states"]
        self.assertEqual((4.0, 2.0), (group["vs_topix"]["mean_pct"], group["vs_same_day_average"]["mean_pct"]))


class InputTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def _history(self, rows: list) -> Path:
        path = self.folder / "history.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def _sessions(self, **changes) -> Path:
        path = self.folder / "sessions.json"
        path.write_text(json.dumps({"schema": "jpx_trading_sessions_v1", "coverage_confirmed": True, "sessions": SEPTEMBER, **changes}))
        return path

    def _run(self, *args) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_command_prints_and_writes_nothing(self) -> None:
        history, sessions = self._history(_days(SEPTEMBER)), self._sessions()
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        code, text, _ = self._run("--history", history, "--sessions", sessions)
        self.assertEqual(0, code)
        self.assertTrue(text.startswith(NOTICE))
        code, output, _ = self._run("--history", history, "--sessions", sessions, "--format", "json")
        self.assertEqual(0, code)
        result = json.loads(output)
        self.assertEqual(("money_flow_outcome_check_v1", NOTICE), (result["schema"], result["notice"]))
        self.assertEqual(NOTICE, next(v for k, v in result.items() if k != "schema"))
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.folder.iterdir()})

    def test_unusable_sessions_fail_with_a_message(self) -> None:
        history = self._history(_days(SEPTEMBER))
        for change in ({"schema": "x"}, {"coverage_confirmed": False}, {"coverage_confirmed": 1}, {"sessions": []}, {"sessions": None},
                       {"sessions": ["2026-09-31"]}, {"sessions": ["20260914"]}, {"sessions": [1]},
                       {"sessions": SEPTEMBER[::-1]}, {"sessions": [SEPTEMBER[0]] * 2}):
            with self.subTest(change=change):
                code, out, err = self._run("--history", history, "--sessions", self._sessions(**change))
                self.assertEqual((1, ""), (code, out))
                self.assertIn("集計できません", err)
        for text in ("{", "[]"):
            path = self.folder / "broken.json"
            path.write_text(text)
            with self.assertRaises(OutcomeCheckError):
                load_sessions(path)
        with self.assertRaises(OutcomeCheckError):
            load_sessions(self.folder / "none.json")

    def test_unusable_history_fails_with_a_message(self) -> None:
        theme = _row("2026-09-14", kind="THEME")
        for rows in ([], [theme], [{"kind": "SECTOR"}], [_row("2026-09-14", state="x")], _days(SEPTEMBER) + _days(SEPTEMBER[:1])):
            code, out, err = self._run("--history", self._history(rows), "--sessions", self._sessions())
            self.assertEqual((1, ""), (code, out))
            self.assertIn("集計できません", err)
        with self.assertRaises(OutcomeCheckError):
            load_rows(self.folder / "none.jsonl")

    def test_themes_are_left_out(self) -> None:
        rows = load_rows(self._history(_days(SEPTEMBER) + [_row("2026-09-14", kind="THEME", sector="t")]))
        self.assertEqual({"SECTOR"}, {row["kind"] for row in rows})


class TextTest(unittest.TestCase):
    def test_table(self) -> None:
        rows = _days(SEPTEMBER[:6], states={"2026-09-14": "HOT"}, short={"2026-09-24": 1.25})
        text = render_text(evaluate(rows, SEPTEMBER))
        self.assertIn("記録: 2026-09-14〜2026-09-24、1業種、6行（営業日なのに行が無い: 0件）", text)
        self.assertIn("## 5営業日後（基準日 2026-09-14〜2026-09-14、1組。重ならない期間は1回分）", text)
        self.assertIn("## 20営業日後（使える組なし）", text)
        self.assertIn(f"| 高温（HOT） | 1 | 1 | 1 | +1.25% | +1.25% | 100%（1/1） | +0.00% | +0.00% | 0%（0/1） | {TOO_FEW} |", text)
        self.assertIn(f"| 資金流入（INFLOW） | 0 | 0 | 0 | — | — | — | — | — | — | {TOO_FEW} |", text)
        self.assertIn("- 目標の日がまだ来ていない: 5件", text)
        self.assertIn("- なし", text)
        self.assertNotIn("全業種がそろわない", text)

    def test_enough_pairs_have_no_note_and_small_negatives_show_no_minus_zero(self) -> None:
        days = _numbered(35)
        text = render_text(evaluate(_days(days, short={d: -0.001 for d in days}), days))
        self.assertIn("| 静穏（COLD） | 30 | 30 | 1 | +0.00% | +0.00% | 0%（0/30） |", text)
        self.assertNotIn("-0.00%", text)
        line = next(l for l in text.splitlines() if l.startswith("| 静穏"))
        self.assertTrue(line.endswith("|  |"))

    def test_missing_sectors_on_a_day_are_mentioned(self) -> None:
        rows = _days(SEPTEMBER[:6]) + _days(SEPTEMBER[1:6], sector="b")
        self.assertIn("全業種がそろわない基準日: 1日", render_text(evaluate(rows, SEPTEMBER)))

    def test_every_reason_has_a_japanese_label(self) -> None:
        names = {f"{p}_{r}" for p in ("base", "target") for r in ("not_ok", "market_date_differs", "intraday")}
        names |= {"base_before_calendar", "base_not_a_session", "target_not_reached", "target_row_missing",
                  "target_value_missing", "previous_row_missing", "previous_intraday"}
        self.assertEqual(names, set(REASON_LABELS))


if __name__ == "__main__":
    unittest.main()
