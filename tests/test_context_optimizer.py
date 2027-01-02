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
    WITHHELD = ("STALE", "PARTIAL", "MISSING", None)
    FORWARDED = ("OK",)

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
                     [ok, {"name": "portfolio", "status": "STALE"}], [ok, {"name": "portfolio", "status": "PARTIAL"}]):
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


# ── #1469: old holdings do not come back through the candidates; no amounts of money ──

HOLDING_TEXT = (
    "Portfolio snapshot holding (as_of=2026-08-08; source_status=PARTIAL; "
    "NOT current-position verification) (信用買い100株)"
)
RESEARCH_TEXT = "Company Research exists: 03_Companies/4063.md"
HOLDING_EVIDENCE = {"source": "PORTFOLIO", "reference": HOLDING_TEXT, "date_state": "UNDATED"}
RESEARCH_EVIDENCE = {"source": "RESEARCH_INDEX", "reference": RESEARCH_TEXT, "date_state": "UNDATED"}


def _candidate(sources, reason=None, evidence=None, **fields) -> dict:
    return {
        "security_code": "4063", "company_name": "信越化学工業", "rank": None, "status": "STALE",
        "total_priority": None, "owner_pick": False, "candidate_sources": sources, "selection_reason": reason,
        "evidence_sources": evidence, **fields,
    }


class OldHoldingCandidatesTest(unittest.TestCase):
    WITHHELD = ("STALE", "PARTIAL", "MISSING", None)

    def _candidates(self, *candidates, status="STALE") -> list:
        return optimize_dataset(_dataset(status, candidates=list(candidates)))[0]["candidates"]

    def _reason(self, sources, reason):
        return self._candidates(_candidate(sources, reason))[0]["selection_reason"]

    def test_holding_parts_are_removed_and_the_rest_stays(self) -> None:
        candidate = _candidate(
            ["PORTFOLIO", "RESEARCH_INDEX"],
            f"PORTFOLIO: {HOLDING_TEXT}; RESEARCH_INDEX: {RESEARCH_TEXT}",
            [HOLDING_EVIDENCE, RESEARCH_EVIDENCE],
        )
        for status in self.WITHHELD:
            with self.subTest(status=status):
                dataset = _dataset(status, candidates=[candidate])
                before = deepcopy(dataset)
                optimized, _ = optimize_dataset(dataset)
                self.assertEqual(
                    [_candidate(["RESEARCH_INDEX"], f"RESEARCH_INDEX: {RESEARCH_TEXT}", [RESEARCH_EVIDENCE])],
                    optimized["candidates"],
                )
                self.assertNotIn("candidates_withheld_count", optimized)
                self.assertNotIn("Portfolio snapshot holding", json.dumps(optimized, ensure_ascii=False))
                self.assertEqual(before, dataset)

    def test_current_holdings_keep_the_candidates(self) -> None:
        rows = [_candidate(["PORTFOLIO"], f"PORTFOLIO: {HOLDING_TEXT}", [HOLDING_EVIDENCE])]
        self.assertEqual(rows, self._candidates(*rows, status="OK"))

    def test_candidate_only_because_it_was_held_is_counted(self) -> None:
        held = _candidate(["PORTFOLIO"], f"PORTFOLIO: {HOLDING_TEXT}", [HOLDING_EVIDENCE])
        others = [_candidate(["NEWS_THEME"], f"theme_relevance 70 — 材料{i}", []) for i in range(10)]
        optimized, _ = optimize_dataset(_dataset("STALE", candidates=[held, held, *others]))
        # The ones that are left out do not use up the limit of ten.
        self.assertEqual(others, optimized["candidates"])
        self.assertEqual(2, optimized["candidates_withheld_count"])

    def test_scored_reason_rank_and_status_stay(self) -> None:
        reason = "investment_relevance 55 — 保有の信用建玉銘柄（公開投影 2026-12-01）; change_signal 55 — 増益; 上方修正"
        scored = {"rank": 5, "total_priority": 41.5, "status": "CURRENT", "owner_pick": True}
        self.assertEqual(
            [_candidate(["EARNINGS_CHANGE"], reason, [], **scored)],
            self._candidates(_candidate(["EARNINGS_CHANGE", "PORTFOLIO"], reason, [HOLDING_EVIDENCE], **scored)),
        )

    def test_reason_is_split_only_when_the_parts_are_certain(self) -> None:
        own, research = f"PORTFOLIO: {HOLDING_TEXT}", f"RESEARCH_INDEX: {RESEARCH_TEXT}"
        both = ["PORTFOLIO", "RESEARCH_INDEX"]
        for sources, reason, expected in (
            # Position of the PORTFOLIO part, and sources without a reason of their own.
            (["OWNER_PICK", *both], f"OWNER_PICK: 注目; 理由あり; {own}; {research}", f"OWNER_PICK: 注目; 理由あり; {research}"),
            (["OWNER_PICK", "PORTFOLIO"], f"OWNER_PICK: 注目; {own}", "OWNER_PICK: 注目"),
            (both, "PORTFOLIO; RESEARCH_INDEX", "RESEARCH_INDEX"),
            # selection_reason shows at most three sources.
            (["A", "B", *both], f"A: a; B: b; {own}", "A: a; B: b"),
            # Only the PORTFOLIO part is shown: nothing else is left to say.
            (both, own, None),
            # A longer word is not a source name.
            (both, f"PORTFOLIO: x; RESEARCH_INDEXED: y; {research}", research),
            # A part name appears inside another reason: cannot be told apart.
            (both, f"PORTFOLIO: x; RESEARCH_INDEX: y; {research}", None),
            (both, f"{own}; RESEARCH_INDEX: x; PORTFOLIO: 信用買い100株", None),
            # The order or the beginning does not match candidate_sources.
            (both, f"{research}; {own}", None),
            (both, f"注記; {own}; {research}", None),
            (["RESEARCH_INDEX"], f"{own}; {research}", None),
            # The holding text is in another part.
            (both, f"change_signal 55 — {HOLDING_TEXT}", None),
            (both, f"{own}; RESEARCH_INDEX: {HOLDING_TEXT}", None),
            ([None, 3, {}, *both], f"{own}; {research}", research),
            (both, None, None),
            (both, ["PORTFOLIO"], None),
            (both, "", ""),
            (both, "評価可能なシグナルなし", "評価可能なシグナルなし"),
        ):
            with self.subTest(sources=sources, reason=reason):
                self.assertEqual(expected, self._reason(sources, reason))

    def test_malformed_candidates_do_not_fail(self) -> None:
        for candidates in (None, "x", {}, {"rows": 1}, [None, "x", 3, {}], [[]], [{"candidate_sources": []}],
                           [{"candidate_sources": "NEWS_THEME", "evidence_sources": "x"}],
                           [{"candidate_sources": None, "evidence_sources": [None, "x", {}], "selection_reason": None}]):
            with self.subTest(candidates=candidates):
                optimized, _ = optimize_dataset(_dataset("STALE", candidates=candidates))
                self.assertEqual(candidates, optimized["candidates"])
                self.assertNotIn("candidates_withheld_count", optimized)


class InvestorDnaAmountsTest(unittest.TestCase):
    RATIOS = {"win_rate": 0.5, "profit_factor": 1.5, "top1_loss_to_gross_profit": 0.25}

    def _dna(self, dna, status="OK"):
        dataset = _dataset(status, investor_dna=dna)
        before = deepcopy(dataset)
        optimized, _ = optimize_dataset(dataset)
        self.assertEqual(before, dataset)
        return optimized["investor_dna"]

    def test_only_ratios_are_forwarded(self) -> None:
        amounts = {"largest_loss": -11.0, "gross_profit": 22.0, "long_pnl": 33.0, "short_pnl": -44.0, "net_pnl_yen": 55.0}
        pattern = {"security_code": "0000", "pattern_code": "P", "severity": "WARNING", "confidence": 0.5, "explanation": "x"}
        for status in ("OK", "STALE"):
            with self.subTest(status=status):
                dna = self._dna({"risk_patterns": [{**pattern, "evidence": {**self.RATIOS, **amounts}}]}, status)
                self.assertEqual({"risk_patterns": [{**pattern, "evidence": self.RATIOS}]}, dna)

    def test_native_dna_keeps_ratios_and_counts(self) -> None:
        kept = {"win_rate": None, "share_of_trades_in_repeated_securities": 0.5, "sample_count": 3}
        native = {"sample_count": 3, "strengths": [{"key": "k", "score": 1.0, "evidence": {**kept, "realized_pnl": 9.0}}]}
        self.assertEqual(
            {"native_dna": {"sample_count": 3, "strengths": [{"key": "k", "score": 1.0, "evidence": kept}]}},
            self._dna({"native_dna": native}),
        )

    def test_malformed_evidence_never_leaks_or_fails(self) -> None:
        for evidence, expected in (
            (None, None), ("largest_loss=-11", None), ([{"largest_loss": -11}], None), (-11, None), ({}, {}),
            ({"win_rate": {"largest_loss": -11}, "profit_factor": "-11円", "sample_count": [-11]}, {}),
        ):
            with self.subTest(evidence=evidence):
                row = {"pattern_code": "P", "evidence": evidence}
                self.assertEqual(
                    {"risk_patterns": [{"pattern_code": "P", "evidence": expected}]}, self._dna({"risk_patterns": [row]})
                )
                # A single row instead of a list is reduced as well.
                self.assertEqual(
                    {"risk_patterns": {"pattern_code": "P", "evidence": expected}}, self._dna({"risk_patterns": row})
                )
        for dna in (None, "x", [], {}, {"risk_patterns": None}, {"risk_patterns": [None, "x"]}, {"native_dna": "x"}):
            with self.subTest(dna=dna):
                expected = dna if isinstance(dna, dict) and dna else None
                self.assertEqual(expected, self._dna(dna))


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


class EventSelectionTest(unittest.TestCase):
    """#1473: finished events must not push out the ones to come. Every event is invented."""

    AS_OF = "2026-12-10"

    def _select(self, rows, *, as_of=AS_OF, key="economic") -> tuple[list, dict]:
        dataset = _dataset("OK", as_of=as_of, events={key: rows})
        before = deepcopy(dataset)
        events = optimize_dataset(dataset)[0]["events"]
        self.assertEqual(before, dataset)
        return events[key], events

    @staticmethod
    def _days(start: int, stop: int, month: str = "2026-12") -> list[dict]:
        return [{"title": f"e{day}", "date": f"{month}-{day:02d}"} for day in range(start, stop)]

    def _dates(self, rows, **options) -> list[str]:
        return [row["date"][5:] for row in self._select(rows, **options)[0]]

    def test_many_past_events_do_not_hide_the_upcoming_ones(self) -> None:
        past = self._days(1, 31, "2026-11")
        self.assertEqual(["12-11", "12-12"], self._dates(past + self._days(11, 13)))

    def test_today_is_upcoming(self) -> None:
        rows, events = self._select(self._days(10, 21))
        self.assertEqual([f"e{day}" for day in range(10, 20)], [row["title"] for row in rows])
        self.assertEqual({"economic": 1}, events["upcoming_omitted_count"])

    def test_seven_days_back_and_not_eight(self) -> None:
        self.assertEqual(["12-03"], self._dates(self._days(2, 4)))

    def test_at_most_three_past_events_newest_first(self) -> None:
        self.assertEqual(["12-07", "12-08", "12-09", "12-10"], self._dates(self._days(1, 11)))

    def test_past_events_leave_seven_places_for_the_upcoming(self) -> None:
        rows, events = self._select(self._days(1, 31))
        self.assertEqual([f"e{day}" for day in range(7, 17)], [row["title"] for row in rows])
        self.assertEqual({"economic": 14}, events["upcoming_omitted_count"])
        # 7 upcoming + 3 past fit exactly.
        rows, events = self._select(self._days(1, 17))
        self.assertEqual([f"e{day}" for day in range(7, 17)], [row["title"] for row in rows])
        self.assertNotIn("upcoming_omitted_count", events)

    def test_events_that_fit_are_not_counted_as_omitted(self) -> None:
        rows, events = self._select(self._days(1, 13))
        self.assertEqual(6, len(rows))  # 3 past + 3 upcoming
        self.assertNotIn("upcoming_omitted_count", events)
        self.assertEqual([], self._select([])[0])

    def test_input_order_does_not_matter(self) -> None:
        rows = self._days(1, 31)
        self.assertEqual(self._dates(rows), self._dates(rows[::-1]))
        same_day = [{"title": name, "date": "2026-12-11"} for name in "ab"]
        self.assertEqual(["a", "b"], [row["title"] for row in self._select(same_day)[0]])

    def test_each_kind_is_selected_and_counted_apart(self) -> None:
        kinds = ("earnings", "economic", "policy", "market_calendar", "company")
        events = optimize_dataset(_dataset("OK", events={
            **{kind: self._days(1, 22 + index) for index, kind in enumerate(kinds)},
            "coverage": {"economic": False}, "other": self._days(1, 31),
        }))[0]["events"]
        for kind in kinds:
            self.assertEqual("e7", events[kind][0]["title"])
        self.assertEqual({kind: 5 + index for index, kind in enumerate(kinds)}, events["upcoming_omitted_count"])
        self.assertEqual({"economic": False}, events["coverage"])
        self.assertEqual("e1", events["other"][0]["title"])  # not a kind of event: as before

    def test_the_date_is_read_as_events_provider_reads_it(self) -> None:
        far = "2027-06-01"
        for row, kept in (
            ({"scheduled_at": "2026-12-09T08:30:00-05:00"}, True),
            ({"timestamp": "2026-12-09 08:30:00"}, True),
            ({"date": None, "timestamp": "2026-12-09"}, True),
            ({"date": "2026-12-01", "scheduled_at": far, "timestamp": far}, False),
            ({"scheduled_at": "2026-12-01", "timestamp": far}, False),
        ):
            with self.subTest(row=row):
                self.assertEqual([row] if kept else [], self._select([row])[0])

    UNREADABLE = ({"title": "x"}, {"date": None}, {"date": ""}, {"date": "2026-13-40"}, {"date": "12/11"}, {"date": 20261211},
                  {"date": "2026-12-11x"}, {"date": "x", "scheduled_at": "2026-12-01"},
                  {"date": "2026-12-01", "scheduled_at": "x"}, "text", None, 5, ["2026-12-01"])

    def test_rows_without_a_readable_date_are_not_dropped(self) -> None:
        for row in self.UNREADABLE:
            with self.subTest(row=row):
                rows, _ = self._select([*self._days(1, 3), row, *self._days(11, 13)])
                self.assertEqual([*self._days(11, 13), row], rows)
                rows, events = self._select([row, *self._days(1, 31)])
                # The place comes from the past events, never from the upcoming ones.
                self.assertEqual([*self._days(8, 17), row], rows)
                self.assertEqual({"economic": 14}, events["upcoming_omitted_count"])

    def test_rows_without_a_readable_date_stay_the_first_ten(self) -> None:
        rows = [{"title": str(index)} for index in range(12)]
        self.assertEqual(rows[:10], self._select(rows)[0])
        # Not among the first ten: not sent before either, and no guess is made about it.
        self.assertEqual(self._days(11, 21), self._select([*self._days(11, 23), rows[0]])[0])
        shown, events = self._select([*rows[:4], *self._days(1, 31)])
        self.assertEqual([*self._days(10, 16), *rows[:4]], shown)
        self.assertEqual({"economic": 15}, events["upcoming_omitted_count"])

    def test_without_a_readable_as_of_nothing_changes(self) -> None:
        rows = self._days(1, 31)
        for as_of in (None, "", "x", 20261210, "2026-13-40", "2026-12-10x", ["2026-12-10"]):
            with self.subTest(as_of=as_of):
                shown, events = self._select(rows, as_of=as_of)
                self.assertEqual(rows[:10], shown)
                self.assertNotIn("upcoming_omitted_count", events)
        dataset = _dataset("OK", events={"economic": rows})
        del dataset["as_of"]
        self.assertEqual(rows[:10], optimize_dataset(dataset)[0]["events"]["economic"])

    def test_other_shapes_stay_as_before(self) -> None:
        for events, expected in (
            (None, None), ([], []), ("x", "x"), (list(range(30)), list(range(10))), ({}, {}),
            ({"economic": None, "policy": "x", "company": {"a": 1}},) * 2,
        ):
            with self.subTest(events=events):
                self.assertEqual(expected, optimize_dataset(_dataset("OK", events=events))[0]["events"])


class MarketCoverageTest(unittest.TestCase):
    """#1983: the AI input names which market series are missing and whether they stay missing."""

    FORWARDED = {
        "available": 10,
        "requested": 11,
        "missing": ["wti(CL=F): ValueError: no close values for CL=F"],
        "continued_missing": ["wti(CL=F)"],
        "continued_missing_status": "OK",
    }

    def test_forwards_only_the_five_keys_with_the_same_values(self) -> None:
        coverage = {**deepcopy(self.FORWARDED), "failure_details": [{"series": "wti(CL=F)", "rows": 3}]}
        market = {"phase": "AI_BULL", "coverage": coverage}
        optimized, diagnostics = optimize_dataset(_dataset("OK", market=market))
        self.assertEqual(self.FORWARDED, optimized["market"]["coverage"])
        self.assertNotIn("failure_details", optimized["market"]["coverage"])
        self.assertEqual("AI_BULL", optimized["market"]["phase"])
        self.assertEqual("OK", diagnostics["status"])

    def test_no_coverage_adds_no_key(self) -> None:
        for market in ({"phase": "AI_BULL"}, {"phase": "AI_BULL", "coverage": "broken"}, {"phase": "AI_BULL", "coverage": {}}):
            with self.subTest(market=market):
                optimized, _ = optimize_dataset(_dataset("OK", market=market))
                self.assertNotIn("coverage", optimized["market"])

    def test_no_market_stays_none(self) -> None:
        self.assertIsNone(optimize_dataset(_dataset("OK", market=None))[0]["market"])

    def test_continued_missing_none_stays_none(self) -> None:
        coverage = {"available": 11, "requested": 11, "missing": [], "continued_missing": None}
        optimized, _ = optimize_dataset(_dataset("OK", market={"phase": "AI_BULL", "coverage": coverage}))
        self.assertIsNone(optimized["market"]["coverage"]["continued_missing"])
        self.assertEqual(coverage, optimized["market"]["coverage"])

    def test_absent_keys_are_not_filled_in(self) -> None:
        optimized, _ = optimize_dataset(_dataset("OK", market={"coverage": {"available": 10}}))
        self.assertEqual({"coverage": {"available": 10}}, optimized["market"])


class TruncatedMarketCoverageTest(unittest.TestCase):
    """#1991: when the second pass replaces market by a preview, market.coverage is kept beside it."""

    COVERAGE = MarketCoverageTest.FORWARDED

    def _big_market(self, coverage=None) -> dict:
        market = {"phase": "AI_BULL", "leaders": [{"code": str(i), "note": "x" * 1_000} for i in range(10)]}
        if coverage is not None:
            market["coverage"] = {**deepcopy(coverage), "failure_details": [{"series": "wti(CL=F)"}]}
        return market

    def test_truncated_market_keeps_the_forwarded_coverage(self) -> None:
        optimized, diagnostics = optimize_dataset(
            _dataset("OK", market=self._big_market(self.COVERAGE)), max_chars=8_000
        )
        market = optimized["market"]
        self.assertEqual("TRUNCATED_BY_CONTEXT_OPTIMIZER", market["status"])
        self.assertEqual(5_000, len(market["preview"]))
        self.assertEqual(self.COVERAGE, market["coverage"])
        self.assertEqual({"status", "preview", "coverage"}, set(market))
        self.assertEqual("OK", diagnostics["status"])
        self.assertNotIn("optimizer_warning", optimized)

    def test_truncated_market_without_coverage_adds_no_key(self) -> None:
        for coverage in (None, {}):
            with self.subTest(coverage=coverage):
                market = self._big_market()
                if coverage is not None:
                    market["coverage"] = coverage
                optimized, _ = optimize_dataset(_dataset("OK", market=market), max_chars=8_000)
                self.assertEqual({"status", "preview"}, set(optimized["market"]))

    def test_coverage_survives_the_last_pass(self) -> None:
        candidates = [{"code": str(i), "reason": "y" * 400} for i in range(10)]
        for max_chars in (7_000, 1_000):
            with self.subTest(max_chars=max_chars):
                optimized, diagnostics = optimize_dataset(
                    _dataset("OK", market=self._big_market(self.COVERAGE), candidates=candidates),
                    max_chars=max_chars,
                )
                self.assertIn("optimizer_warning", optimized)
                self.assertIsNone(optimized["watchlist"])
                self.assertEqual(self.COVERAGE, optimized["market"]["coverage"])
                chars = len(json.dumps(optimized, ensure_ascii=False, separators=(",", ":")))
                self.assertEqual(chars, diagnostics["optimized_prompt_chars"])
                self.assertEqual("OK" if chars <= max_chars else "OVER_LIMIT", diagnostics["status"])
        self.assertEqual("OVER_LIMIT", diagnostics["status"])

    def test_within_the_limit_market_is_not_truncated(self) -> None:
        optimized, diagnostics = optimize_dataset(_dataset("OK", market=self._big_market(self.COVERAGE)))
        self.assertEqual("AI_BULL", optimized["market"]["phase"])
        self.assertNotIn("status", optimized["market"])
        self.assertEqual(self.COVERAGE, optimized["market"]["coverage"])
        self.assertEqual("OK", diagnostics["status"])


if __name__ == "__main__":
    unittest.main()
