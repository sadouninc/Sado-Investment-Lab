from __future__ import annotations

import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from investor_dna_v2 import build_report, daily_fit, environment_fit  # noqa: E402


class InvestorDnaV2Test(unittest.TestCase):
    def _trade(self, code: str, pnl: float, open_date: str, direction: str = "LONG", hold: int = 1) -> dict:
        return {
            "security_code": code,
            "security_name": f"SEC-{code}",
            "net_pnl": pnl,
            "return_rate": pnl / 1_000_000,
            "holding_days": hold,
            "open_date": open_date,
            "close_date": open_date,
            "average_close_price": 1000,
            "direction": direction,
        }

    def test_current_environment_is_separate_from_native_skill(self) -> None:
        high = {
            "environment_key": "old",
            "expected_check_interval_minutes": 60,
            "market_open_monitoring": "HIGH",
            "morning_execution_availability": "HIGH",
            "network_reliability": "HIGH",
            "fast_reaction_capability": "HIGH",
            "premarket_analysis_availability": "HIGH",
        }
        low = {
            "environment_key": "current",
            "expected_check_interval_minutes": 180,
            "market_open_monitoring": "LOW",
            "morning_execution_availability": "LOW",
            "network_reliability": "LOW",
            "fast_reaction_capability": "LOW",
            "premarket_analysis_availability": "HIGH",
        }
        self.assertGreater(environment_fit(high)["score"], environment_fit(low)["score"])
        self.assertEqual(environment_fit(low)["confidence"], 1.0)

    def test_tail_loss_warning_detects_high_win_rate_but_bad_pf(self) -> None:
        trades = [self._trade("5801", 20_000, "2026-03-01") for _ in range(9)]
        trades.append(self._trade("5801", -900_000, "2026-04-10", direction="SHORT"))
        payload = {"updated_date": "2026-08-07", "trades": trades}
        environments = {
            "environments": [
                {
                    "environment_key": "current",
                    "effective_from": "2026-04-01",
                    "effective_to": None,
                    "expected_check_interval_minutes": 180,
                    "market_open_monitoring": "LOW",
                    "morning_execution_availability": "LOW",
                    "network_reliability": "LOW",
                    "fast_reaction_capability": "LOW",
                    "premarket_analysis_availability": "HIGH",
                    "drift_reason": "WORK_ENVIRONMENT_CHANGE",
                }
            ]
        }
        report = build_report(payload, {}, environments)
        row = report["security_lifetime_contributions"][0]
        self.assertEqual(row["classification"], "CHALLENGE")
        self.assertTrue(row["tail_risk_warning"])
        self.assertLess(row["profit_factor"], 1.0)
        self.assertGreaterEqual(row["win_rate"], 0.8)
        self.assertLess(row["short_pnl"], 0)
        self.assertEqual(report["risk_patterns"][0]["pattern_code"], "TAIL_LOSS_DESTROYS_SMALL_WINS")

    def test_lifetime_profit_contribution_creates_hero(self) -> None:
        trades = []
        for _ in range(8):
            trades.append(self._trade("285A", 50_000, "2026-02-01"))
        for _ in range(5):
            trades.append(self._trade("9984", 10_000, "2026-02-02"))
        payload = {"updated_date": "2026-08-07", "trades": trades}
        report = build_report(payload, {}, {"environments": []})
        top = report["security_lifetime_contributions"][0]
        self.assertEqual(top["security_code"], "285A")
        self.assertEqual(top["classification"], "HERO")
        self.assertGreater(top["profit_share"], 0.8)

    def test_style_drift_uses_environment_periods(self) -> None:
        trades = [
            self._trade("A", 10_000, "2026-03-10", hold=1),
            self._trade("A", 10_000, "2026-03-11", hold=1),
            self._trade("A", 10_000, "2026-04-10", hold=7),
        ]
        environments = {
            "environments": [
                {"environment_key": "old", "effective_from": "2024-01-01", "effective_to": "2026-03-31", "expected_check_interval_minutes": 60, "market_open_monitoring": "HIGH", "morning_execution_availability": "HIGH", "network_reliability": "HIGH", "fast_reaction_capability": "HIGH", "premarket_analysis_availability": "HIGH", "drift_reason": "BASELINE"},
                {"environment_key": "new", "effective_from": "2026-04-01", "effective_to": None, "expected_check_interval_minutes": 180, "market_open_monitoring": "LOW", "morning_execution_availability": "LOW", "network_reliability": "LOW", "fast_reaction_capability": "LOW", "premarket_analysis_availability": "HIGH", "drift_reason": "WORK_ENVIRONMENT_CHANGE"},
            ]
        }
        report = build_report({"trades": trades}, {}, environments)
        old, new = report["style_periods"]
        self.assertEqual(old["sample_count"], 2)
        self.assertEqual(new["sample_count"], 1)
        self.assertEqual(new["drift_reason"], "WORK_ENVIRONMENT_CHANGE")
        self.assertGreater(new["median_holding_days"], old["median_holding_days"])

    # --- #1148 slice A: open/close basis and carryover split (synthetic only) ---

    ENVS = {
        "environments": [
            {"environment_key": "old", "effective_from": "2024-01-01", "effective_to": "2026-03-31", "drift_reason": "BASELINE"},
            {"environment_key": "new", "effective_from": "2026-04-01", "effective_to": None, "drift_reason": "WORK_ENVIRONMENT_CHANGE"},
        ]
    }

    def _t(self, pnl: float, open_date, close_date, direction: str = "LONG", hold: int = 1) -> dict:
        row = self._trade("A", pnl, open_date or "", direction=direction, hold=hold)
        row["open_date"] = open_date
        row["close_date"] = close_date
        return row

    def _basis_trades(self) -> list[dict]:
        return [
            self._t(10_000, "2026-03-10", "2026-03-12", hold=2),                    # within old
            self._t(-5_000, "2026-03-11", "2026-03-11", direction="SHORT"),         # within old
            self._t(30_000, "2026-03-30", "2026-04-02", hold=3),                    # carryover old->new
            self._t(-8_000, "2026-03-31", "2026-04-15", direction="SHORT", hold=15),  # carryover old->new
            self._t(7_000, "2026-04-10", "2026-04-11"),                             # within new
            self._t(1_000, "2026-04-12", None),                                     # close date missing
            self._t(2_000, None, "2026-04-20"),                                     # open date missing
            self._t(3_000, "2026-04-20", "2026-04-18"),                             # close before open
        ]

    def test_open_basis_matches_existing_style_periods(self) -> None:
        report = build_report({"trades": self._basis_trades()}, {}, self.ENVS)
        basis = report["style_periods_by_basis"]["open_basis"]
        for legacy, view in zip(report["style_periods"], basis["periods"]):
            self.assertEqual(legacy["period_key"], view["period_key"])
            for key in ("sample_count", "win_rate", "profit_factor", "median_holding_days", "confidence"):
                self.assertEqual(legacy[key], view[key], key)
            self.assertEqual(legacy["long_pnl"], view["sides"]["long"]["net_pnl"])
            self.assertEqual(legacy["short_pnl"], view["sides"]["short"]["net_pnl"])
        self.assertEqual(basis["unknown"]["sample_count"], 1)  # open date missing

    def test_existing_style_periods_schema_and_values_unchanged(self) -> None:
        report = build_report({"trades": self._basis_trades()}, {}, self.ENVS)
        old, new = report["style_periods"]
        self.assertEqual(set(old), {
            "period_key", "effective_from", "effective_to", "sample_count", "win_rate", "profit_factor",
            "median_holding_days", "average_holding_days", "long_pnl", "short_pnl", "drift_reason",
            "confidence", "evidence",
        })
        # open-date assignment (unchanged): old has 4 trades, new has 3 (open missing is excluded)
        self.assertEqual((old["sample_count"], new["sample_count"]), (4, 3))
        self.assertEqual(old["long_pnl"], 40_000)
        self.assertEqual(old["short_pnl"], -13_000)

    def test_close_basis_assigns_by_close_date(self) -> None:
        basis = build_report({"trades": self._basis_trades()}, {}, self.ENVS)["style_periods_by_basis"]["close_basis"]
        old, new = basis["periods"]
        self.assertEqual(old["sample_count"], 2)
        # carryovers + within new + open-missing + close-before-open (close date 2026-04-18 is in new)
        self.assertEqual(new["sample_count"], 5)
        self.assertEqual(basis["unknown"]["sample_count"], 1)

    def test_carryover_is_separate_and_not_mixed_into_either_period(self) -> None:
        split = build_report({"trades": self._basis_trades()}, {}, self.ENVS)["style_periods_by_basis"]["split_by_carryover"]
        old, new = split["within"]
        self.assertEqual((old["sample_count"], new["sample_count"]), (2, 1))
        self.assertEqual(len(split["carryover"]), 1)
        carry = split["carryover"][0]
        self.assertEqual((carry["open_period_key"], carry["close_period_key"]), ("old", "new"))
        self.assertEqual(carry["sample_count"], 2)
        self.assertEqual(carry["net_pnl"], 22_000)
        self.assertEqual(carry["sides"]["long"]["net_pnl"], 30_000)
        self.assertEqual(carry["sides"]["short"]["net_pnl"], -8_000)
        self.assertEqual(carry["median_holding_days"], 9.0)

    def test_missing_or_inconsistent_dates_are_unknown_not_guessed(self) -> None:
        split = build_report({"trades": self._basis_trades()}, {}, self.ENVS)["style_periods_by_basis"]["split_by_carryover"]
        self.assertEqual(split["unknown"]["sample_count"], 3)
        self.assertEqual(split["unknown"]["net_pnl"], 6_000)

    def test_every_view_counts_each_trade_exactly_once(self) -> None:
        trades = self._basis_trades()
        rec = build_report({"trades": trades}, {}, self.ENVS)["style_periods_by_basis"]["reconciliation"]
        self.assertEqual(rec, {
            "total_trades": len(trades),
            "open_basis_total": len(trades),
            "close_basis_total": len(trades),
            "split_by_carryover_total": len(trades),
        })

    def test_long_short_are_separated_within_each_bucket(self) -> None:
        within_old = build_report({"trades": self._basis_trades()}, {}, self.ENVS)["style_periods_by_basis"]["split_by_carryover"]["within"][0]
        long = within_old["sides"]["long"]
        self.assertEqual((long["sample_count"], long["net_pnl"], long["win_rate"]), (1, 10_000.0, 1.0))
        self.assertEqual(within_old["sides"]["short"]["sample_count"], 1)
        self.assertEqual(within_old["sides"]["short"]["net_pnl"], -5_000.0)

    def test_small_samples_follow_existing_confidence_and_empty_is_zero(self) -> None:
        split = build_report({"trades": self._basis_trades()}, {}, self.ENVS)["style_periods_by_basis"]["split_by_carryover"]
        self.assertLess(split["within"][1]["confidence"], 0.4)
        empty = build_report({"trades": []}, {}, self.ENVS)["style_periods_by_basis"]
        self.assertEqual(empty["split_by_carryover"]["carryover"], [])
        self.assertEqual(empty["open_basis"]["periods"][0]["confidence"], 0.0)
        self.assertIsNone(empty["open_basis"]["periods"][0]["win_rate"])

    def test_basis_view_adds_no_identifying_fields(self) -> None:
        import json as _json

        view = build_report({"trades": self._basis_trades()}, {}, self.ENVS)["style_periods_by_basis"]
        text = _json.dumps(view, ensure_ascii=False, allow_nan=False)
        for forbidden in ("security_code", "security_name", "account", "quantity", "\"A\""):
            self.assertNotIn(forbidden, text)

    # --- #1148 slice A2: overlapping periods and non-finite P/L --------------

    OVERLAP_ENVS = {
        "environments": [
            {"environment_key": "old", "effective_from": "2024-01-01", "effective_to": "2026-04-05"},
            {"environment_key": "new", "effective_from": "2026-04-01", "effective_to": None},
        ]
    }

    def test_overlapping_period_dates_are_unknown_not_first_match(self) -> None:
        trades = [
            self._t(10_000, "2026-03-10", "2026-03-12"),   # old only
            self._t(20_000, "2026-04-02", "2026-04-03"),   # both open and close in the overlap
            self._t(-4_000, "2026-03-20", "2026-04-03"),   # close in the overlap
            self._t(5_000, "2026-04-10", "2026-04-11"),    # new only
        ]
        report = build_report({"trades": trades}, {}, self.OVERLAP_ENVS)
        view = report["style_periods_by_basis"]
        old, new = view["open_basis"]["periods"]
        self.assertEqual((old["sample_count"], new["sample_count"]), (2, 1))
        self.assertEqual(view["open_basis"]["unknown"]["sample_count"], 1)
        old, new = view["close_basis"]["periods"]
        self.assertEqual((old["sample_count"], new["sample_count"]), (1, 1))
        self.assertEqual(view["close_basis"]["unknown"]["sample_count"], 2)
        split = view["split_by_carryover"]
        self.assertEqual([p["sample_count"] for p in split["within"]], [1, 1])
        self.assertEqual(split["carryover"], [])
        self.assertEqual(split["unknown"]["sample_count"], 2)
        self.assertEqual(split["unknown"]["net_pnl"], 16_000)
        self.assertEqual(view["reconciliation"]["split_by_carryover_total"], 4)
        self.assertIn("more than one environment period", view["basis_note"])
        # legacy style_periods keep their existing per-period behaviour (overlap counted in both)
        self.assertEqual([p["sample_count"] for p in report["style_periods"]], [3, 2])

    def test_non_finite_pnl_is_excluded_and_counted_not_zero_filled(self) -> None:
        import json as _json

        trades = [
            self._t(10_000, "2026-03-10", "2026-03-12"),
            self._t(-5_000, "2026-04-10", "2026-04-11", direction="SHORT"),
        ]
        bad = []
        for value in (float("nan"), float("inf"), float("-inf"), "NaN", "Infinity", "-inf"):
            row = self._t(0, "2026-04-12", "2026-04-13")
            row["net_pnl"] = value
            row["return_rate"] = 0.0
            bad.append(row)
        clean = build_report({"trades": trades}, {}, self.ENVS)
        report = build_report({"trades": trades + bad}, {}, self.ENVS)
        self.assertEqual(report["data_quality"]["non_finite_pnl_count"], len(bad))
        self.assertEqual(clean["data_quality"]["non_finite_pnl_count"], 0)
        for key in ("style_periods", "style_periods_by_basis", "security_lifetime_contributions",
                    "theme_lifetime_contributions", "native_dna", "securities"):
            self.assertEqual(report[key], clean[key], key)
        self.assertEqual(report["style_periods_by_basis"]["reconciliation"]["total_trades"], 2)
        _json.dumps(report, allow_nan=False)  # strict JSON writable

    def test_missing_pnl_keeps_existing_zero_behaviour(self) -> None:
        row = self._t(0, "2026-04-10", "2026-04-11")
        row["net_pnl"] = None
        report = build_report({"trades": [row]}, {}, self.ENVS)
        self.assertEqual(report["data_quality"]["non_finite_pnl_count"], 0)
        self.assertEqual(report["style_periods_by_basis"]["open_basis"]["periods"][1]["sample_count"], 1)

    def test_main_writes_strict_json(self) -> None:
        import json as _json
        import subprocess
        import tempfile

        trades = [self._t(10_000, "2026-03-10", "2026-03-12")]
        nan_row = self._t(0, "2026-04-10", "2026-04-11")
        nan_row["net_pnl"] = "NaN"
        with tempfile.TemporaryDirectory() as tmp:
            trade_json = Path(tmp) / "trades.json"
            env_json = Path(tmp) / "envs.json"
            out = Path(tmp) / "dna.json"
            trade_json.write_text(_json.dumps({"trades": trades + [nan_row]}), encoding="utf-8")
            env_json.write_text(_json.dumps(self.ENVS), encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPTS / "investor_dna_v2.py"), "--trade-json", str(trade_json),
                            "--environment-json", str(env_json), "--output", str(out)], check=True,
                           capture_output=True, text=True)
            text = out.read_text(encoding="utf-8")
        def reject(token):
            raise AssertionError(f"non-finite JSON constant written: {token}")

        strict = _json.loads(text, parse_constant=reject)
        self.assertEqual(strict["data_quality"]["non_finite_pnl_count"], 1)

    def test_daily_fit_penalizes_execution_difficulty(self) -> None:
        dna = {"X": {"compatibility_score": 90, "confidence": 0.8}}
        env = {"score": 50}
        easy = daily_fit({"security_code": "X", "market_score": 90, "execution_difficulty": 30}, dna, env)
        hard = daily_fit({"security_code": "X", "market_score": 90, "execution_difficulty": 90}, dna, env)
        self.assertGreater(easy["final_personal_fit"], hard["final_personal_fit"])


if __name__ == "__main__":
    unittest.main()
