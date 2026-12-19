import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_risk_preflight_what_if as runner

CASH = dict(security_code="9999", security_name="Synthetic", quantity=10, position_type="cash")
LEGACY_MARGIN = dict(security_code="8888", security_name="Legacy", quantity=900, position_type="margin_long")
MARGIN = dict(security_code="8888", security_name="Legacy", quantity=100, side="BUY", quantity_source="DERIVED")


class RiskPreflightPortfolioGuardTests(unittest.TestCase):
    def _run(self, directory, current, margin):
        path = Path(directory) / "current.json"
        path.write_text(json.dumps(current))
        if margin is not None:
            path.with_name("margin-positions.json").write_text(json.dumps(margin))
        with patch.object(runner, "DEFAULT_PORTFOLIO", path), patch.object(
            runner, "preview_what_if", return_value={"state": "OK"}
        ) as evaluate:
            result = runner.build_runtime_result(
                security_code="9999", action="BUY", quantity=1, price=100,
                portfolio_path=path, captured_at="2026-12-10T09:00:00+09:00",
            )
        return result, evaluate

    def test_cash_only_canonical_snapshot_does_not_compute_zero_margin_risk(self):
        with tempfile.TemporaryDirectory() as directory:
            result, evaluate = self._run(directory, {"positions": [{"position_type": "cash"}]}, None)
        evaluate.assert_not_called()
        self.assertEqual("UNKNOWN", result["state"])
        self.assertIsNone(result["risk_preflight"])
        self.assertFalse(result["is_order"])

    def test_derived_margin_is_unknown_even_when_legacy_rows_remain(self):
        # Rei P2-1 (b): legacy margin rows in current.json must not let the calculation through.
        current = dict(as_of="2026-12-09", verification_status="VERIFIED", positions=[CASH, LEGACY_MARGIN])
        margin = dict(observed_at="2026-12-01T08:03:00+09:00", positions=[MARGIN])
        with tempfile.TemporaryDirectory() as directory:
            result, evaluate = self._run(directory, current, margin)
        evaluate.assert_not_called()
        self.assertEqual("UNKNOWN", result["state"])
        self.assertIn("推定", result["message"])
        self.assertIn("基準日 2026-12-01", result["message"])
        self.assertIn("ゼロとはみなしません", result["message"])

    def test_observed_zero_margin_computes_with_verified_cash_only(self):
        # Rei P2-1 (a): a margin observation with no positions is a real state, not UNKNOWN.
        current = dict(as_of="2026-12-09", verification_status="VERIFIED", positions=[CASH, LEGACY_MARGIN])
        margin = dict(observed_at="2026-12-09T08:00:00+09:00", positions=[])
        with tempfile.TemporaryDirectory() as directory:
            result, evaluate = self._run(directory, current, margin)
        evaluate.assert_called_once()
        portfolio = evaluate.call_args.args[0]
        self.assertEqual(["cash"], [row["position_type"] for row in portfolio["positions"]])
        self.assertEqual("VERIFIED", portfolio["verification_status"])
        self.assertEqual("OK", result["state"])

    def test_stale_zero_margin_observation_is_unknown(self):
        # Rei P3-2: an old "no margin" observation does not prove there is no margin now.
        current = dict(as_of="2026-12-09", verification_status="VERIFIED", positions=[CASH])
        for observed_at in ("2026-12-01T08:00:00+09:00", "2026-12-11T08:00:00+09:00"):
            margin = dict(observed_at=observed_at, positions=[])
            with self.subTest(observed_at=observed_at), tempfile.TemporaryDirectory() as directory:
                result, evaluate = self._run(directory, current, margin)
                evaluate.assert_not_called()
                self.assertEqual("UNKNOWN", result["state"])
                self.assertIn("今も信用建玉がないとは確認できません", result["message"])

    def test_missing_or_invalid_margin_observation_is_unknown(self):
        current = dict(as_of="2026-12-09", verification_status="VERIFIED", positions=[CASH])
        for margin in (None, {"positions": []}, {"observed_at": "2026-12-09T08:00:00", "positions": []}):
            with self.subTest(margin=margin), tempfile.TemporaryDirectory() as directory:
                result, evaluate = self._run(directory, current, margin)
                evaluate.assert_not_called()
                self.assertEqual("UNKNOWN", result["state"])
                self.assertIn("ゼロとはみなしません", result["message"])

    def test_explicit_portfolio_path_is_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "explicit.json"
            path.write_text(json.dumps({"positions": [LEGACY_MARGIN]}))
            with patch.object(runner, "preview_what_if", return_value={"state": "OK"}) as evaluate:
                runner.build_runtime_result(
                    security_code="9999", action="BUY", quantity=1, price=100,
                    portfolio_path=path, captured_at="2026-12-10T09:00:00+09:00",
                )
        evaluate.assert_called_once()
