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


if __name__ == "__main__":
    unittest.main()
