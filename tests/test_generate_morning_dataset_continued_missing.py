"""#1979 (#1962 B): market series missing in this AND the previous Morning dataset.

``market.coverage.continued_missing`` lists the series that are in this dataset's
``coverage.missing`` and were also in the to-be-overwritten dataset's. When the previous
dataset cannot be compared it is ``null`` (never ``[]``) with a reason in
``coverage.continued_missing_status``. Nothing else in the output changes.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import generate_morning_dataset as gen  # noqa: E402

TODAY = date(2027, 1, 2)
WTI = "wti(CL=F): ValueError: no close values for CL=F"
SOX = "sox(^SOX): HTTPError: HTTP Error 503: Service Unavailable"


def market(missing: list) -> dict:
    return {
        "phase": None,
        "indices": {"nikkei_225": {"symbol": "^N225", "value": 39000.0, "as_of": "2026-12-30"}},
        "macro": {},
        "coverage": {
            "available": 11 - len(missing),
            "requested": 11,
            "missing": list(missing),
            "failure_details": [],
        },
    }


def dataset(missing: list | None, *, as_of: str = "2027-01-02") -> dict:
    return {
        "as_of": as_of,
        "generated_at": f"{as_of}T07:00:00+09:00",
        "market": market(missing) if missing is not None else None,
        "candidates": [],
        "source_status": [{"name": "market", "status": "PARTIAL", "as_of": as_of, "reason": None}],
        "warnings": ["market: 1 of 11 market series unavailable"],
        "data_quality": {"status": "PARTIAL"},
    }


class ContinuedMissingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.output = Path(self.tmp.name) / "morning.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def previous(self, payload) -> None:
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        self.output.write_text(text, encoding="utf-8")

    def attach(self, current: dict) -> dict:
        return gen.attach_continued_missing(current, self.output, target_date=TODAY)

    # (a)
    def test_series_missing_twice_is_listed_with_previous_as_of(self) -> None:
        self.previous(dataset([WTI], as_of="2027-01-01"))
        coverage = self.attach(dataset([SOX, WTI]))["market"]["coverage"]
        self.assertEqual(coverage["continued_missing_status"], "OK")
        self.assertEqual(
            coverage["continued_missing"],
            [{"key": "wti", "symbol": "CL=F", "previous_as_of": "2027-01-01"}],
        )

    def test_order_follows_current_missing(self) -> None:
        self.previous(dataset([WTI, SOX], as_of="2026-12-31"))
        coverage = self.attach(dataset([SOX, WTI]))["market"]["coverage"]
        self.assertEqual([row["key"] for row in coverage["continued_missing"]], ["sox", "wti"])

    # (b)
    def test_nothing_missing_before_is_empty_list_ok(self) -> None:
        self.previous(dataset([], as_of="2027-01-01"))
        coverage = self.attach(dataset([WTI]))["market"]["coverage"]
        self.assertEqual(coverage["continued_missing"], [])
        self.assertEqual(coverage["continued_missing_status"], "OK")

    def test_nothing_missing_now_is_empty_list_ok(self) -> None:
        self.previous(dataset([WTI], as_of="2027-01-01"))
        coverage = self.attach(dataset([]))["market"]["coverage"]
        self.assertEqual(coverage["continued_missing"], [])
        self.assertEqual(coverage["continued_missing_status"], "OK")

    # (c)
    def test_unknown_previous_is_null_with_status(self) -> None:
        cases = {
            "PREVIOUS_MISSING": None,
            "PREVIOUS_INVALID": "{not json",
            "PREVIOUS_SAME_DAY": dataset([WTI], as_of="2027-01-02"),
        }
        for status, payload in cases.items():
            with self.subTest(status=status):
                if self.output.exists():
                    self.output.unlink()
                if payload is not None:
                    self.previous(payload)
                coverage = self.attach(dataset([WTI]))["market"]["coverage"]
                self.assertIsNone(coverage["continued_missing"])
                self.assertEqual(coverage["continued_missing_status"], status)

    def test_future_or_malformed_previous_date_is_invalid(self) -> None:
        for as_of in ("2027-01-03", "2027-1-1", "2027-01-01T00:00:00", "2027-02-30", None):
            with self.subTest(as_of=as_of):
                payload = dataset([WTI], as_of="2027-01-01")
                payload["as_of"] = as_of
                self.previous(payload)
                coverage = self.attach(dataset([WTI]))["market"]["coverage"]
                self.assertIsNone(coverage["continued_missing"])
                self.assertEqual(coverage["continued_missing_status"], "PREVIOUS_INVALID")

    def test_previous_not_an_object_is_invalid(self) -> None:
        self.previous([1, 2])
        coverage = self.attach(dataset([WTI]))["market"]["coverage"]
        self.assertIsNone(coverage["continued_missing"])
        self.assertEqual(coverage["continued_missing_status"], "PREVIOUS_INVALID")

    # (d)
    def test_previous_without_market_or_coverage_is_market_unavailable(self) -> None:
        no_market = dataset(None, as_of="2027-01-01")
        no_coverage = dataset([WTI], as_of="2027-01-01")
        del no_coverage["market"]["coverage"]
        missing_not_list = dataset([WTI], as_of="2027-01-01")
        missing_not_list["market"]["coverage"]["missing"] = WTI
        absent_key = dataset([WTI], as_of="2027-01-01")
        del absent_key["market"]
        for name, payload in {
            "market null": no_market,
            "market key absent": absent_key,
            "coverage absent": no_coverage,
            "missing not a list": missing_not_list,
        }.items():
            with self.subTest(name):
                self.previous(payload)
                coverage = self.attach(dataset([WTI]))["market"]["coverage"]
                self.assertIsNone(coverage["continued_missing"])
                self.assertEqual(coverage["continued_missing_status"], "PREVIOUS_MARKET_UNAVAILABLE")

    def test_current_market_null_adds_nothing(self) -> None:
        self.previous(dataset([WTI], as_of="2027-01-01"))
        current = dataset(None)
        before = copy.deepcopy(current)
        self.assertEqual(self.attach(current), before)

    # (e)
    def test_unknown_key_or_unreadable_line_is_not_counted(self) -> None:
        lines = [
            "gold(GC=F): ValueError: no close values",  # key not in MARKET_SYMBOLS
            "wti(BZ=F): ValueError: wrong symbol for the key",  # symbol not the key's
            "wti CL=F ValueError",  # unreadable head
            "  wti(CL=F): leading spaces",  # unreadable head
            42,
            None,
        ]
        self.previous(dataset(lines + [SOX], as_of="2027-01-01"))
        coverage = self.attach(dataset(lines + [SOX]))["market"]["coverage"]
        self.assertEqual(coverage["continued_missing"], [{"key": "sox", "symbol": "^SOX", "previous_as_of": "2027-01-01"}])
        self.assertEqual(gen.missing_series(lines), [])

    # (f)
    def test_elements_carry_only_key_symbol_previous_as_of(self) -> None:
        url_line = "wti(CL=F): HTTPError: https://query1.finance.yahoo.com/v8/finance/chart/CL=F 71.23"
        self.previous(dataset([url_line, SOX], as_of="2027-01-01"))
        coverage = self.attach(dataset([url_line, SOX]))["market"]["coverage"]
        self.assertEqual(len(coverage["continued_missing"]), 2)
        for element in coverage["continued_missing"]:
            self.assertEqual(set(element), {"key", "symbol", "previous_as_of"})
        text = json.dumps(coverage["continued_missing"])
        for forbidden in ("http", "71.23", "HTTPError", "ValueError", "503"):
            self.assertNotIn(forbidden, text)

    # #1981 (a): two lines for the same series now -> counted once
    def test_same_series_twice_now_is_listed_once(self) -> None:
        wti_key_error = "wti(CL=F): KeyError: 'close'"
        self.previous(dataset([WTI], as_of="2027-01-01"))
        coverage = self.attach(dataset([WTI, wti_key_error]))["market"]["coverage"]
        self.assertEqual(coverage["continued_missing_status"], "OK")
        self.assertEqual(
            coverage["continued_missing"],
            [{"key": "wti", "symbol": "CL=F", "previous_as_of": "2027-01-01"}],
        )

    # #1981 (b): two lines for the same series before -> still counted once
    def test_same_series_twice_before_is_listed_once(self) -> None:
        wti_key_error = "wti(CL=F): KeyError: 'close'"
        self.previous(dataset([WTI, wti_key_error], as_of="2027-01-01"))
        coverage = self.attach(dataset([WTI]))["market"]["coverage"]
        self.assertEqual(coverage["continued_missing_status"], "OK")
        self.assertEqual(
            coverage["continued_missing"],
            [{"key": "wti", "symbol": "CL=F", "previous_as_of": "2027-01-01"}],
        )

    # #1981 (c): missing_series keeps the first occurrence of each series, in order
    def test_missing_series_dedupes_in_first_seen_order(self) -> None:
        # wti comes first on purpose: the expected order is not alphabetical.
        lines = [
            WTI,
            SOX,
            "wti(CL=F): KeyError: 'close'",
            "sox(^SOX): ValueError: no close values for ^SOX",
            WTI,
        ]
        self.assertEqual(gen.missing_series(lines), [("wti", "CL=F"), ("sox", "^SOX")])

    # 4. / (g)
    def test_existing_output_is_unchanged(self) -> None:
        previous = dataset([WTI], as_of="2027-01-01")
        self.previous(previous)
        current = dataset([WTI])
        baseline = gen.attach_previous_snapshot(copy.deepcopy(current), self.output, target_date=TODAY)
        result = gen.attach_continued_missing(copy.deepcopy(baseline), self.output, target_date=TODAY)
        coverage = result["market"]["coverage"]
        self.assertEqual(coverage.pop("continued_missing")[0]["key"], "wti")
        self.assertEqual(coverage.pop("continued_missing_status"), "OK")
        self.assertEqual(result, baseline)
        self.assertEqual(result["previous_snapshot_status"], "OK")
        # The previous file itself is only read.
        self.assertEqual(json.loads(self.output.read_text(encoding="utf-8")), previous)

    def test_generator_cli_writes_the_fields(self) -> None:
        import subprocess

        self.previous(dataset([WTI], as_of="2027-01-01"))
        source = Path(self.tmp.name) / "market.json"
        source.write_text(json.dumps(market([WTI])), encoding="utf-8")
        subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "generate_morning_dataset.py"),
             "--as-of", "2027-01-02", "--market", str(source), "--output", str(self.output)],
            check=True, capture_output=True, text=True, cwd=ROOT,
        )
        written = json.loads(self.output.read_text(encoding="utf-8"))
        coverage = written["market"]["coverage"]
        self.assertEqual(coverage["continued_missing"], [{"key": "wti", "symbol": "CL=F", "previous_as_of": "2027-01-01"}])
        self.assertEqual(coverage["continued_missing_status"], "OK")
        self.assertEqual(coverage["missing"], [WTI])


MARKET_LINE = "market source is partial: 1 of 11 market series unavailable"
OTHER_WARNINGS = [
    "portfolio source is stale: portfolio snapshot is 146 days old (freshness limit 3)",
    "capital source is missing: capital_snapshots table not found in canonical history database",
    "investor_dna source is stale: investor_dna source is 148 days old (freshness limit 7)",
    "events source is partial: coverage is not explicitly complete",
    "watchlist source is stale: watchlist input is 146 days old (freshness limit 3)",
]


class ContinuedMissingWarningTest(unittest.TestCase):
    """#1987 (#1962 B): the market warning line carries the continuing series; no line is added."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.output = Path(self.tmp.name) / "morning.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_with(self, previous_missing: list, current_missing: list, warnings: list) -> list:
        previous = dataset(previous_missing, as_of="2026-12-31")
        self.output.write_text(json.dumps(previous, ensure_ascii=False), encoding="utf-8")
        current = dataset(current_missing)
        current["warnings"] = list(warnings)
        return gen.attach_continued_missing(current, self.output, target_date=TODAY)["warnings"]

    # (a)
    def test_one_continuing_series_is_written_after_the_market_line(self) -> None:
        warnings = self.run_with([WTI], [WTI], [MARKET_LINE] + OTHER_WARNINGS)
        self.assertEqual(
            warnings[0],
            MARKET_LINE + "（前回の朝データ 2026-12-31 から続けて欠け: wti(CL=F)）",
        )

    # (b)
    def test_two_continuing_series_are_joined(self) -> None:
        line = "market source is partial: 2 of 11 market series unavailable"
        warnings = self.run_with([WTI, SOX], [SOX, WTI], [line])
        self.assertEqual(
            warnings,
            [line + "（前回の朝データ 2026-12-31 から続けて欠け: sox(^SOX)、wti(CL=F)）"],
        )

    def test_different_previous_dates_do_not_break(self) -> None:
        rows = [
            {"key": "wti", "symbol": "CL=F", "previous_as_of": "2026-12-31"},
            {"key": "sox", "symbol": "^SOX", "previous_as_of": "2026-12-30"},
            {"key": "vix", "symbol": "^VIX", "previous_as_of": "2026-12-31"},
        ]
        self.assertEqual(
            gen.continued_missing_note(rows),
            "（前回の朝データ 2026-12-31 から続けて欠け: wti(CL=F)、vix(^VIX)；"
            "前回の朝データ 2026-12-30 から続けて欠け: sox(^SOX)）",
        )

    # (c)
    def test_null_or_empty_continued_missing_leaves_warnings(self) -> None:
        base = [MARKET_LINE] + OTHER_WARNINGS
        # empty: nothing continues
        self.assertEqual(self.run_with([], [WTI], base), base)
        # null: previous dataset missing
        self.output.unlink()
        current = dataset([WTI])
        current["warnings"] = list(base)
        result = gen.attach_continued_missing(current, self.output, target_date=TODAY)
        self.assertIsNone(result["market"]["coverage"]["continued_missing"])
        self.assertEqual(result["warnings"], base)
        # direct calls
        for rows in (None, [], "wti", [{"key": None, "symbol": "CL=F"}]):
            with self.subTest(rows=rows):
                payload = {"market": {"coverage": {"continued_missing": rows}}, "warnings": list(base)}
                self.assertEqual(gen.append_continued_missing_to_warning(payload)["warnings"], base)

    # (d)
    def test_no_market_line_or_two_market_lines_leave_warnings(self) -> None:
        for name, base in {
            "no market line": list(OTHER_WARNINGS),
            "two market lines": [MARKET_LINE, MARKET_LINE + " again"] + OTHER_WARNINGS,
            "market line not at the start": ["note: market source is partial"] + OTHER_WARNINGS,
        }.items():
            with self.subTest(name):
                self.assertEqual(self.run_with([WTI], [WTI], base), base)

    # (e)
    def test_count_and_order_of_other_lines_are_kept(self) -> None:
        base = [OTHER_WARNINGS[0], MARKET_LINE] + OTHER_WARNINGS[1:]
        warnings = self.run_with([WTI], [WTI], base)
        self.assertEqual(len(warnings), len(base))
        self.assertEqual(warnings[0], base[0])
        self.assertEqual(warnings[2:], base[2:])
        self.assertTrue(warnings[1].startswith(MARKET_LINE + "（"))

    def test_warning_built_by_build_dataset_gets_the_note(self) -> None:
        # Same order as main(): build_dataset makes the warnings, then attach_continued_missing.
        from scripts.morning_dataset.generator import build_dataset

        self.output.write_text(json.dumps(dataset([WTI], as_of="2027-01-01")), encoding="utf-8")
        built = build_dataset(
            as_of=TODAY,
            market=market([WTI]),
            source_metadata={"market": {"status": "PARTIAL", "reason": "1 of 11 market series unavailable"}},
        )
        before = list(built["warnings"])
        result = gen.attach_continued_missing(built, self.output, target_date=TODAY)
        self.assertEqual(len(result["warnings"]), len(before))
        index = before.index(MARKET_LINE)
        self.assertEqual(
            result["warnings"][index],
            MARKET_LINE + "（前回の朝データ 2027-01-01 から続けて欠け: wti(CL=F)）",
        )
        self.assertEqual(result["warnings"][:index] + result["warnings"][index + 1:], before[:index] + before[index + 1:])


class ContinuedMissingNoteEdgeTest(unittest.TestCase):
    """#1989 (#1987 review P3-1): unreadable rows are skipped; a missing date shows as ``?``.

    These paths do not occur from today's caller; the tests pin the current behaviour only.
    """

    WTI_ROW = {"key": "wti", "symbol": "CL=F", "previous_as_of": "2026-12-31"}

    # (a)
    def test_unreadable_rows_are_skipped_and_the_readable_one_is_kept(self) -> None:
        rows = [
            {"symbol": "^SOX", "previous_as_of": "2026-12-31"},  # key missing
            {"key": "sox", "symbol": "", "previous_as_of": "2026-12-31"},  # symbol empty
            {"key": 7, "symbol": "^VIX", "previous_as_of": "2026-12-31"},  # key not a string
            "vix(^VIX)",  # not a dict
            None,
            dict(self.WTI_ROW),
        ]
        self.assertEqual(
            gen.continued_missing_note(rows),
            "（前回の朝データ 2026-12-31 から続けて欠け: wti(CL=F)）",
        )

    # (b)
    def test_all_rows_unreadable_is_none_and_warnings_are_unchanged(self) -> None:
        rows = [
            {"symbol": "CL=F", "previous_as_of": "2026-12-31"},
            {"key": "wti", "symbol": "", "previous_as_of": "2026-12-31"},
            {"key": ["wti"], "symbol": "CL=F"},
            {"key": "", "symbol": "CL=F"},
            "wti(CL=F)",
            42,
        ]
        self.assertIsNone(gen.continued_missing_note(rows))
        base = [MARKET_LINE] + OTHER_WARNINGS
        payload = {"market": {"coverage": {"continued_missing": rows}}, "warnings": list(base)}
        self.assertEqual(gen.append_continued_missing_to_warning(payload)["warnings"], base)

    # (c)
    def test_missing_empty_or_non_string_date_shows_question_mark(self) -> None:
        for name, row in {
            "previous_as_of missing": {"key": "wti", "symbol": "CL=F"},
            "previous_as_of empty": {"key": "wti", "symbol": "CL=F", "previous_as_of": ""},
            "previous_as_of a number": {"key": "wti", "symbol": "CL=F", "previous_as_of": 20261231},
        }.items():
            with self.subTest(name):
                self.assertEqual(
                    gen.continued_missing_note([row]),
                    "（前回の朝データ ? から続けて欠け: wti(CL=F)）",
                )

    def test_question_mark_group_and_dated_group_are_joined(self) -> None:
        rows = [
            dict(self.WTI_ROW),
            {"key": "sox", "symbol": "^SOX"},
            {"key": "vix", "symbol": "^VIX", "previous_as_of": ""},
        ]
        self.assertEqual(
            gen.continued_missing_note(rows),
            "（前回の朝データ 2026-12-31 から続けて欠け: wti(CL=F)；"
            "前回の朝データ ? から続けて欠け: sox(^SOX)、vix(^VIX)）",
        )


if __name__ == "__main__":
    unittest.main()
