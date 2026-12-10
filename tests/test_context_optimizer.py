from __future__ import annotations

from copy import deepcopy
import json
import unittest

from scripts.morning_dataset.context_optimizer import optimize_dataset


class ContextOptimizerTest(unittest.TestCase):
    def test_large_market_history_is_not_forwarded(self) -> None:
        dataset = {
            "schema_version": "1.0",
            "generated_at": "2026-08-07T08:40:00+09:00",
            "as_of": "2026-08-07",
            "data_quality": {"status": "PARTIAL"},
            "warnings": [],
            "source_status": [],
            "market": {
                "phase": "AI_BULL",
                "indices": {"nikkei": 42000},
                "history": [{"x": i, "blob": "x" * 500} for i in range(1000)],
            },
            "portfolio": None,
            "capital": None,
            "candidates": None,
            "investor_dna": None,
            "events": None,
            "watchlist": None,
        }
        optimized, diagnostics = optimize_dataset(dataset)
        self.assertEqual("AI_BULL", optimized["market"]["phase"])
        self.assertNotIn("history", optimized["market"])
        self.assertEqual("OK", diagnostics["status"])
        self.assertGreater(diagnostics["reduction_ratio"], 0.9)

    def test_lists_are_limited(self) -> None:
        dataset = {
            "schema_version": "1.0",
            "generated_at": "2026-08-07T08:40:00+09:00",
            "as_of": "2026-08-07",
            "data_quality": {"status": "OK"},
            "warnings": [],
            "source_status": [],
            "market": None,
            "portfolio": None,
            "capital": None,
            "candidates": [{"code": str(i)} for i in range(30)],
            "investor_dna": None,
            "events": None,
            "watchlist": list(range(30)),
        }
        optimized, _ = optimize_dataset(dataset)
        self.assertEqual(10, len(optimized["candidates"]))
        self.assertEqual(10, len(optimized["watchlist"]))

    def test_optimizer_never_adds_investment_facts(self) -> None:
        dataset = {
            "schema_version": "1.0",
            "generated_at": "2026-08-07T08:40:00+09:00",
            "as_of": "2026-08-07",
            "data_quality": {"status": "MISSING"},
            "warnings": ["market source is missing"],
            "source_status": [{"name": "market", "status": "MISSING"}],
            "market": None,
            "portfolio": None,
            "capital": None,
            "candidates": None,
            "investor_dna": None,
            "events": None,
            "watchlist": None,
        }
        optimized, _ = optimize_dataset(dataset)
        serialized = json.dumps(optimized, ensure_ascii=False)
        self.assertIn("MISSING", serialized)
        self.assertIsNone(optimized["market"])
        self.assertNotIn("recommendation", serialized.lower())


# ── #1465: holdings that are not current are not forwarded; securities are not cut at ten ──

HOLDING_ONLY = {
    "security_code": "1321", "name": "ＥＴＦ", "reasons": ["HOLDING"], "as_of": {"HOLDING": "2026-08-08"},
    "holding_quantity": "5", "margin": [], "text": "1321 ＥＴＦ", "reason": "保有",
}
MARGIN_AND_HOLDING = {
    "security_code": "4063", "name": "信越化学工業", "reasons": ["CANDIDATE", "MARGIN", "HOLDING"],
    "as_of": {"CANDIDATE": "2026-12-10", "MARGIN": "2026-12-01", "HOLDING": "2026-08-08"},
    "holding_quantity": "100", "margin": [{"side": "BUY", "quantity": "100"}, {"side": "SELL", "quantity": "200"}],
    "text": "4063 信越化学工業", "reason": "注目候補・信用建玉（買・売）・保有",
}
MARGIN_ONLY = {
    "security_code": "6524", "name": "湖北工業", "reasons": ["MARGIN"], "as_of": {"MARGIN": "2026-12-01"},
    "holding_quantity": None, "margin": [{"side": "BUY", "quantity": "100"}],
    "text": "6524 湖北工業", "reason": "信用建玉（買）",
}


def _dataset(status: str | None, **sections) -> dict:
    """``status`` is the portfolio status; None means there is no portfolio row."""
    rows = [{"name": "watchlist", "status": "STALE"}]
    if status is not None:
        rows.append({"name": "portfolio", "status": status, "as_of": "2026-08-08"})
    return {
        "schema_version": "1.0",
        "as_of": "2026-12-10",
        "source_status": rows,
        "portfolio": {
            "positions": [
                {"security_code": "1321", "quantity": 5},
                {"security_code": "4063", "quantity": 100},
            ],
            "exposure": {"long": 1},
            "pnl": {"total": 2},
            "verification_status": "x",
        },
        "watchlist": {"items": [HOLDING_ONLY, MARGIN_AND_HOLDING, MARGIN_ONLY], "inputs": {"holdings": {}}},
        **sections,
    }


class OldHoldingsTest(unittest.TestCase):
    WITHHELD = ("STALE", "MISSING", None)
    FORWARDED = ("OK", "PARTIAL")

    def test_old_holdings_become_a_count(self) -> None:
        for status in self.WITHHELD:
            with self.subTest(status=status):
                optimized, _ = optimize_dataset(_dataset(status))
                # positions is None, not []: an empty list would read as "no holdings".
                self.assertEqual(
                    {"positions": None, "exposure": None, "pnl": None, "positions_withheld_count": 2},
                    optimized["portfolio"],
                )

    def test_watch_items_lose_only_what_came_from_old_holdings(self) -> None:
        for status in self.WITHHELD:
            with self.subTest(status=status):
                optimized, _ = optimize_dataset(_dataset(status))
                self.assertEqual(
                    [
                        {
                            "security_code": "4063", "name": "信越化学工業", "reasons": ["CANDIDATE", "MARGIN"],
                            "as_of": {"CANDIDATE": "2026-12-10", "MARGIN": "2026-12-01"},
                            "holding_quantity": None,
                            "margin": [{"side": "BUY", "quantity": "100"}, {"side": "SELL", "quantity": "200"}],
                            "text": "4063 信越化学工業", "reason": "注目候補・信用建玉（買・売）",
                        },
                        MARGIN_ONLY,
                    ],
                    optimized["watchlist"]["items"],
                )
                self.assertEqual(1, optimized["watchlist"]["items_withheld_count"])
                self.assertEqual({"holdings": {}}, optimized["watchlist"]["inputs"])
                self.assertNotIn("1321", json.dumps(optimized, ensure_ascii=False))

    def test_current_holdings_are_forwarded_unchanged(self) -> None:
        for status in self.FORWARDED:
            with self.subTest(status=status):
                dataset = _dataset(status)
                optimized, _ = optimize_dataset(dataset)
                self.assertEqual(
                    {key: dataset["portfolio"][key] for key in ("positions", "exposure", "pnl")},
                    optimized["portfolio"],
                )
                self.assertEqual(dataset["watchlist"], optimized["watchlist"])

    def test_unclear_portfolio_status_is_not_treated_as_current(self) -> None:
        ok = {"name": "portfolio", "status": "OK"}
        for rows in (None, "OK", {}, [], ["portfolio"], [{"status": "OK"}], [{"name": "portfolio"}],
                     [{"name": "portfolio", "status": None}], [{"name": "portfolio", "status": ["OK"]}],
                     [ok, {"name": "portfolio", "status": "STALE"}]):
            with self.subTest(rows=rows):
                optimized, _ = optimize_dataset(_dataset("OK", source_status=rows))
                self.assertIsNone(optimized["portfolio"]["positions"])

    def test_other_sources_do_not_withhold_holdings(self) -> None:
        optimized, _ = optimize_dataset(_dataset("OK"))  # the watchlist row itself is STALE
        self.assertEqual(3, len(optimized["watchlist"]["items"]))
        self.assertNotIn("items_withheld_count", optimized["watchlist"])

    def test_malformed_portfolio_never_leaks_or_fails(self) -> None:
        for portfolio, expected in (
            (None, None), ([], None), ("x", None), ({}, None), ({"verification_status": "x"}, None),
            ({"positions": None}, None), ({"positions": "1321"}, None), ({"positions": {"1321": 5}}, None),
            ({"positions": []}, 0), ({"exposure": {"1321": 5}}, None),
        ):
            with self.subTest(portfolio=portfolio):
                optimized, _ = optimize_dataset(_dataset("STALE", portfolio=portfolio, watchlist=None))
                self.assertNotIn("1321", json.dumps(optimized, ensure_ascii=False))
                if isinstance(portfolio, dict) and {"positions", "exposure"} & set(portfolio):
                    self.assertEqual(expected, optimized["portfolio"]["positions_withheld_count"])
                else:
                    self.assertIsNone(optimized["portfolio"])

    def test_malformed_watchlist_is_passed_through(self) -> None:
        for watchlist in (None, "x", [1, 2], {}, {"items": None}, {"items": "x"}, {"items": [None, "x", 3, {}]},
                          {"items": [{"reasons": None, "as_of": "2026-12-10", "reason": None}]},
                          {"items": [{"text": "手書きの保有メモ", "reason": "保有"}]}):
            with self.subTest(watchlist=watchlist):
                optimized, _ = optimize_dataset(_dataset("STALE", watchlist=watchlist))
                self.assertEqual(watchlist, optimized["watchlist"])

    def test_malformed_holding_rows_still_lose_holding_values(self) -> None:
        items = [
            {"security_code": "1", "reasons": "HOLDING"},
            {"security_code": "2", "reasons": ["HOLDING", "HOLDING"]},
            {"security_code": "3", "reasons": [], "holding_quantity": "9", "as_of": {"HOLDING": "2026-08-08"}},
            {"security_code": "4", "reasons": ["HOLDING", "MARGIN"], "reason": None, "as_of": "x"},
        ]
        optimized, _ = optimize_dataset(_dataset("STALE", watchlist={"items": items}))
        self.assertEqual(
            [
                {"security_code": "3", "reasons": [], "holding_quantity": None, "as_of": {}},
                {"security_code": "4", "reasons": ["MARGIN"], "reason": None, "as_of": "x"},
            ],
            optimized["watchlist"]["items"],
        )

    def test_input_is_not_modified(self) -> None:
        for status in (*self.WITHHELD, *self.FORWARDED):
            dataset = _dataset(status)
            before = deepcopy(dataset)
            optimized, _ = optimize_dataset(dataset)
            self.assertEqual(before, dataset)
            # The result must not share rows with the input either.
            for row in optimized["watchlist"]["items"]:
                row["margin"].append("changed")
            for row in optimized["portfolio"]["positions"] or []:
                row["quantity"] = "changed"
            self.assertEqual(before, dataset)


class SecurityRowLimitTest(unittest.TestCase):
    def _rows(self, count: int) -> list[dict]:
        return [{"security_code": f"c{i}", "reasons": ["MARGIN"], "margin": list(range(12))} for i in range(count)]

    def _optimize(self, count: int, status: str = "OK") -> dict:
        return optimize_dataset(
            _dataset(status, portfolio={"positions": self._rows(count)}, watchlist={"items": self._rows(count)})
        )[0]

    def test_up_to_forty_securities_are_forwarded_in_order(self) -> None:
        for count in (0, 10, 11, 19, 40):
            with self.subTest(count=count):
                optimized = self._optimize(count)
                expected = [f"c{i}" for i in range(count)]
                for section, key in (("portfolio", "positions"), ("watchlist", "items")):
                    self.assertEqual(expected, [row["security_code"] for row in optimized[section][key]])
                    self.assertNotIn(f"{key}_omitted_count", optimized[section])

    def test_the_rest_is_counted(self) -> None:
        optimized = self._optimize(43)
        for section, key in (("portfolio", "positions"), ("watchlist", "items")):
            self.assertEqual(40, len(optimized[section][key]))
            self.assertEqual("c39", optimized[section][key][-1]["security_code"])
            self.assertEqual(3, optimized[section][f"{key}_omitted_count"])

    def test_old_holdings_do_not_use_up_the_forty(self) -> None:
        items = [{**HOLDING_ONLY} for _ in range(5)] + self._rows(41)
        watchlist = optimize_dataset(_dataset("STALE", watchlist={"items": items}))[0]["watchlist"]
        self.assertEqual("c39", watchlist["items"][-1]["security_code"])
        self.assertEqual((5, 1), (watchlist["items_withheld_count"], watchlist["items_omitted_count"]))

    def test_other_lists_keep_the_limit_of_ten(self) -> None:
        dataset = _dataset(
            "OK",
            portfolio={"positions": self._rows(1), "exposure": {"by_theme": list(range(30))}},
            watchlist={"items": self._rows(1), "other": list(range(30))},
            candidates=self._rows(30),
            events={"company": list(range(30))},
        )
        optimized, _ = optimize_dataset(dataset)
        self.assertEqual(10, len(optimized["portfolio"]["positions"][0]["margin"]))
        self.assertEqual(10, len(optimized["portfolio"]["exposure"]["by_theme"]))
        self.assertEqual(10, len(optimized["watchlist"]["items"][0]["margin"]))
        self.assertEqual(10, len(optimized["watchlist"]["other"]))
        self.assertEqual(10, len(optimized["candidates"]))
        self.assertEqual(10, len(optimized["events"]["company"]))

    def test_long_text_in_rows_is_still_clipped(self) -> None:
        row = {"security_code": "c0", "details": "x" * 5_000}
        optimized, _ = optimize_dataset(_dataset("OK", portfolio={"positions": [row]}))
        self.assertEqual(1_500, len(optimized["portfolio"]["positions"][0]["details"]))


if __name__ == "__main__":
    unittest.main()
