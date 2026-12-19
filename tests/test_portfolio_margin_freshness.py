import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.morning_dataset.providers.portfolio import PortfolioProvider


class PortfolioMarginFreshnessTests(unittest.TestCase):
    def test_fresh_cash_does_not_hide_stale_or_missing_margin(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "portfolio"
            folder.mkdir()
            cash = folder / "current.json"
            margin = folder / "margin-positions.json"
            row = dict(security_code="9999", security_name="Synthetic", quantity=10)
            cash.write_text(json.dumps(dict(as_of="2026-12-09",
                verification_status="VERIFIED", positions=[dict(row, position_type="cash")])))
            provider = PortfolioProvider(cash, today=date(2026, 12, 9))
            for observed_at, expected_status, expected_margin in (
                ("2026-12-01T09:00:00+09:00", "PARTIAL", "STALE"),
                ("2026-12-09T09:00:00+09:00", "OK", "CURRENT"),
            ):
                margin.write_text(json.dumps(dict(observed_at=observed_at,
                    positions=[dict(row, side="BUY", quantity_source="DERIVED")])))
                result = provider.collect()
                self.assertEqual(expected_status, result.status)
                observation = result.data["margin_observation"]
                self.assertEqual(expected_margin, observation["status"])
                self.assertEqual(observed_at[:10], observation["as_of"])
                self.assertEqual("DERIVED", observation["positions"][0]["quantity_source"])
            margin.unlink()
            result = provider.collect()
            self.assertEqual("PARTIAL", result.status)
            self.assertIsNone(result.data["margin_observation"]["positions"])

    def test_unverified_cash_is_reported_as_cash_problem(self):
        # Rei P3-1: a cash-side failure must not be reported only as a margin problem.
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "portfolio"
            folder.mkdir()
            cash = folder / "current.json"
            row = dict(security_code="9999", security_name="Synthetic", quantity=10)
            cash.write_text(json.dumps(dict(as_of="2026-12-09", verification_status="PROVISIONAL",
                                            positions=[dict(row, position_type="cash")])))
            (folder / "margin-positions.json").write_text(json.dumps(dict(
                observed_at="2026-12-09T09:00:00+09:00",
                positions=[dict(row, side="BUY", quantity_source="DERIVED")])))
            result = PortfolioProvider(cash, today=date(2026, 12, 9)).collect()
            self.assertIn("現物の観測", result.reason or "")
            self.assertNotIn("信用建玉の観測を確認できません", result.reason or "")
            self.assertEqual("CURRENT", result.data["margin_observation"]["status"])
