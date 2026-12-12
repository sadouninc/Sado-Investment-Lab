import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_risk_preflight_what_if as runner


class RiskPreflightPortfolioGuardTests(unittest.TestCase):
    def test_cash_only_canonical_snapshot_does_not_compute_zero_margin_risk(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "current.json"
            path.write_text(json.dumps({"positions": [{"position_type": "cash"}]}))
            with patch.object(runner, "DEFAULT_PORTFOLIO", path), patch.object(
                runner, "preview_what_if"
            ) as evaluate:
                result = runner.build_runtime_result(
                    security_code="9999", action="BUY", quantity=1, price=100,
                    portfolio_path=path, captured_at="2026-12-10T09:00:00+09:00",
                )
            evaluate.assert_not_called()
            self.assertEqual("UNKNOWN", result["state"])
            self.assertIsNone(result["risk_preflight"])
            self.assertFalse(result["is_order"])
