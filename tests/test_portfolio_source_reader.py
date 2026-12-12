import json
import tempfile
import unittest
from pathlib import Path

from scripts.portfolio_source_reader import read_portfolio_sources


class PortfolioSourceReaderTests(unittest.TestCase):
    def test_missing_or_naive_margin_timestamp_is_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            cash = Path(directory) / "current.json"
            margin = Path(directory) / "margin-positions.json"
            cash.write_text(json.dumps(dict(as_of="2026-12-04",
                verification_status="VERIFIED", positions=[])))
            for fields in ({}, {"observed_at": "2026-12-01T09:00:00"}):
                with self.subTest(fields=fields):
                    margin.write_text(json.dumps(dict(positions=[], **fields)))
                    with self.assertRaises(ValueError):
                        read_portfolio_sources(cash, margin)

    def test_sources_keep_independent_dates_and_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            cash = Path(directory) / "current.json"
            margin = Path(directory) / "margin-positions.json"
            row = dict(security_code="9999", security_name="Synthetic", quantity=10)
            cash.write_text(json.dumps(dict(as_of="2026-12-04", verification_status="VERIFIED",
                positions=[dict(row, position_type="cash"), dict(row, position_type="margin_long")])))
            margin.write_text(json.dumps(dict(observed_at="2026-12-01T09:00:00+09:00",
                positions=[dict(row, side="SELL", quantity_source="DERIVED")])))
            result = read_portfolio_sources(cash, margin)
            self.assertEqual(1, len(result["cash"]["positions"]))
            self.assertEqual(["VERIFIED"], [p["quantity_source"] for p in result["cash"]["positions"]])
            position, = result["margin"]["positions"]
            self.assertEqual(("DERIVED", "2026-12-01", "margin_short"),
                             (position["quantity_source"], position["as_of"], position["position_type"]))
            self.assertEqual("2026-12-04", result["cash"]["as_of"])
            margin.unlink()
            with self.assertRaises(FileNotFoundError):
                read_portfolio_sources(cash, margin)
