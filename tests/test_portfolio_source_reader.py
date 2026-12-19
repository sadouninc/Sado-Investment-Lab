import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.portfolio_source_reader import (
    combined_positions,
    margin_label,
    observation_status,
    read_cash_source,
    read_portfolio_sources,
)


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


class PortfolioSourceReaderHelperTests(unittest.TestCase):
    def test_missing_cash_date_is_value_error(self):
        # Rei P3-2: every validation failure of the shared reader is a ValueError.
        with tempfile.TemporaryDirectory() as directory:
            cash = Path(directory) / "current.json"
            cash.write_text(json.dumps(dict(verification_status="VERIFIED", positions=[])))
            with self.assertRaises(ValueError):
                read_cash_source(cash)

    def test_combined_positions_keep_provenance_for_existing_readers(self):
        from scripts.portfolio_risk_membership_exposure import _position_notionals

        row = dict(security_code="9999", security_name="Synthetic", quantity=10)
        sources = dict(
            cash=dict(as_of="2026-12-04", positions=[dict(row, position_type="cash",
                      quantity_source="VERIFIED", as_of="2026-12-04")]),
            margin=dict(as_of="2026-12-01", positions=[dict(row, position_type="margin_long",
                        quantity_source="DERIVED", as_of="2026-12-01")]),
        )
        rows = combined_positions(sources)
        self.assertEqual([("cash", "VERIFIED"), ("margin_long", "DERIVED")],
                         [(r["position_type"], r["quantity_source"]) for r in rows])
        valued, missing = _position_notionals({"positions": rows}, {"9999": 100})
        self.assertEqual([], missing)
        self.assertEqual({"cash", "margin_long"}, {v["position_type"] for v in valued})
        self.assertEqual("信用建玉：推定（基準日 2026-12-01、1銘柄）", margin_label(sources))
        sources["margin"]["positions"] = []
        self.assertEqual("信用建玉：なし（基準日 2026-12-01 の観測）", margin_label(sources))

    def test_observation_status(self):
        today = date(2026, 12, 9)
        self.assertEqual("CURRENT", observation_status("2026-12-06", today, 3))
        self.assertEqual("STALE", observation_status("2026-12-05", today, 3))
        self.assertEqual("UNKNOWN", observation_status("2026-12-10", today, 3))
