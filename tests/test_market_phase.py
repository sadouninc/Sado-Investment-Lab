from __future__ import annotations

import csv
import json
import math
import tempfile
import unittest
from pathlib import Path

from scripts.market_phase.analysis import (
    cluster, correlation_matrix, daily_returns, lead_lag, normalize,
)
from scripts.market_phase.pipeline import build_report


class MarketPhaseAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.prices = {
            f"2026-01-{day:02d}": 100.0 + day + math.sin(day / 3)
            for day in range(1, 29)
        }

    def test_normalization_starts_at_100(self):
        normalized = normalize(self.prices)
        self.assertEqual(next(iter(normalized.values())), 100.0)

    def test_log_returns_are_correct(self):
        result = daily_returns({"2026-01-01": 100, "2026-01-02": 110})
        self.assertAlmostEqual(result["2026-01-02"], math.log(1.1))

    def test_correlation_is_symmetric_with_unit_diagonal(self):
        returns = {
            "A": daily_returns(self.prices),
            "B": daily_returns({day: value * 2 for day, value in self.prices.items()}),
        }
        matrix, samples = correlation_matrix(returns, minimum=5)
        self.assertAlmostEqual(matrix["A"]["A"], 1.0)
        self.assertAlmostEqual(matrix["A"]["B"], matrix["B"]["A"])
        self.assertEqual(samples["A"]["B"], samples["B"]["A"])
        self.assertGreaterEqual(1 - matrix["A"]["B"], 0)

    def test_each_symbol_has_exactly_one_cluster(self):
        matrix = {
            "A": {"A": 1.0, "B": 0.9, "C": -0.2},
            "B": {"A": 0.9, "B": 1.0, "C": -0.1},
            "C": {"A": -0.2, "B": -0.1, "C": 1.0},
        }
        assignments = cluster(matrix, target=2)
        self.assertEqual(set(assignments), {"A", "B", "C"})
        self.assertEqual(len(assignments), 3)

    def test_lead_lag_sign_and_labels_agree(self):
        base = {f"2026-01-{day:02d}": float(day % 7) for day in range(1, 29)}
        shifted = {
            f"2026-01-{day:02d}": float((day - 2) % 7)
            for day in range(1, 29)
        }
        result = lead_lag({"A": base, "B": shifted}, max_lag=4, minimum=10)[0]
        if result["lag"] > 0:
            self.assertEqual((result["leader"], result["follower"]), ("A", "B"))
        elif result["lag"] < 0:
            self.assertEqual((result["leader"], result["follower"]), ("B", "A"))

    def test_insufficient_overlap_is_warned_by_null_correlation(self):
        matrix, samples = correlation_matrix(
            {"A": {"2026-01-01": 1}, "B": {"2026-01-01": 2}},
            minimum=5,
        )
        self.assertIsNone(matrix["A"]["B"])
        self.assertEqual(samples["A"]["B"], 1)

    def test_pipeline_is_deterministic_except_timestamp(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            universe = root / "universe.json"
            universe.write_text(json.dumps({
                "id": "fixture", "name": "fixture",
                "symbols": [
                    {"code": "A", "name": "A", "group": "one"},
                    {"code": "B", "name": "B", "group": "two"},
                ],
            }), encoding="utf-8")
            prices = root / "prices"
            prices.mkdir()
            for code, multiplier in (("A", 1), ("B", 2)):
                with (prices / f"{code}.csv").open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=["Date", "AdjustedClose"])
                    writer.writeheader()
                    for day, value in self.prices.items():
                        writer.writerow({"Date": day, "AdjustedClose": value * multiplier})
            first = build_report(universe, prices)
            second = build_report(universe, prices)
            first.pop("generated_at")
            second.pop("generated_at")
            self.assertEqual(first, second)
            self.assertEqual(first["data_quality"]["included"], 2)
            for assignments in first["clusters_by_period"].values():
                self.assertEqual(set(assignments), {"A", "B"})
            self.assertIn("autocorrelation", first["cycle_summary"]["A"])

    def report(self, **symbols):
        """{銘柄: 価格の列} の合成データで build_report を動かす。"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            universe = root / "universe.json"
            universe.write_text(json.dumps({
                "id": "fixture", "name": "fixture",
                "symbols": [{"code": code, "name": code, "group": "g"} for code in symbols],
            }), encoding="utf-8")
            for code, values in symbols.items():
                with (root / f"{code}.csv").open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["Date", "Close", "AdjustedClose"])
                    for index, value in enumerate(values):
                        writer.writerow([f"2026-01-{index + 1:02d}", 100, value])
            return build_report(universe, root)

    def test_price_steps_are_listed(self):
        split = [100.0] * 10 + [20.0] * 15
        both = [100.0] * 10 + [200.0] * 5 + [100.0] * 10
        quality = self.report(B=split, A=both, C=[100.0] * 25)["data_quality"]
        self.assertEqual(quality["price_steps"], [
            {"code": "A", "date": "2026-01-11", "ratio": 2.0},
            {"code": "B", "date": "2026-01-11", "ratio": 0.2},
            {"code": "A", "date": "2026-01-16", "ratio": 0.5},
        ])
        self.assertEqual(quality["included"], 3)

    def test_no_price_step_is_an_empty_list(self):
        for last in (60.0, 166.0):
            quality = self.report(A=[100.0] * 24 + [last])["data_quality"]
            self.assertEqual(quality["price_steps"], [])
        for last in (59.9, 167.0):
            quality = self.report(A=[100.0] * 24 + [last])["data_quality"]
            self.assertEqual(len(quality["price_steps"]), 1)

    def test_invalid_price_excludes_only_that_symbol(self):
        good = list(self.prices.values())
        for bad in ("nan", "inf", "-inf", "0", "-1", "abc"):
            for position in (0, 10, 27):
                with self.subTest(bad=bad, position=position):
                    values = list(good)
                    values[position] = bad
                    report = self.report(A=good, B=values)
                    quality = report["data_quality"]
                    self.assertEqual(
                        quality["excluded"], [{"code": "B", "reason": "invalid_price"}])
                    self.assertEqual(quality["included"], 1)
                    self.assertEqual(quality["price_steps"], [])
                    self.assertNotIn("B", report["normalized"])
                    json.dumps(report, allow_nan=False)

    def test_short_history_reason_is_kept(self):
        quality = self.report(A=[100.0] * 20)["data_quality"]
        self.assertEqual(quality["excluded"][0]["reason"], "insufficient_history")


if __name__ == "__main__":
    unittest.main()
