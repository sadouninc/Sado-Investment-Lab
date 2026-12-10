from __future__ import annotations

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from scripts.candidate_selector import (
    MAX_WEIGHT,
    MIN_POSITIVE_WEIGHT,
    CandidateSelectorError,
    build_selector,
    load_config,
    validate_config,
)


CONFIG = {
    "freshness_days": 90,
    "major_change_threshold": 80,
    "weights": {
        "investment_relevance": 0.30,
        "change_signal": 0.25,
        "research_gap": 0.20,
        "theme_relevance": 0.15,
        "valuation_interest": 0.10,
    },
}


def row(code="5803", name="フジクラ", owner=False, status="NOT_STARTED", researched=None, signals=None, sources=None):
    scores = signals or {key: 50 for key in CONFIG["weights"]}
    return {
        "security_code": code,
        "company_name": name,
        "candidate_sources": sources or ["WATCHLIST"],
        "source_reasons": {"WATCHLIST": ["監視対象"]},
        "owner_pick": owner,
        "owner_pick_note": "owner" if owner else None,
        "signals": scores,
        "signal_reasons": {key: [key] for key in CONFIG["weights"]},
        "research_status": status,
        "last_researched_at": researched,
        "updated_at": "2026-08-09",
    }


class CandidateSelectorTest(unittest.TestCase):
    def test_owner_pick_survives_low_score_without_bonus(self):
        low = {key: 1 for key in CONFIG["weights"]}
        high = {key: 90 for key in CONFIG["weights"]}
        result = build_selector(
            [row("5801", "古河電工", owner=True, signals=low), row("5803", "フジクラ", signals=high)],
            config=CONFIG,
            as_of=date(2026, 8, 9),
        )
        self.assertEqual(["5801"], [item["security_code"] for item in result["owner_picks"]])
        self.assertEqual("5803", result["ranked_candidates"][0]["security_code"])

    def test_merge_prefers_a_real_name_over_the_code(self):
        code, name, other = "278A", "合成ドローン", "合成別名"
        for names, expected in (
            ([name, code], name),
            ([code, name], name),
            ([code, code], code),
            ([name, other], name),
            ([other, name], other),
            ([code, code, name], name),
            ([code, name, other], name),
            ([name, code, other], name),
            ([code, name, code], name),
        ):
            with self.subTest(names=names):
                merged = build_selector(
                    [row(code, value) for value in names], config=CONFIG, as_of=date(2026, 8, 9))
                self.assertEqual([expected], [item["company_name"] for item in merged["candidates"]])

    def test_name_choice_does_not_change_the_order(self):
        rows = [row("278A", "278A"), row("5803", "フジクラ"), row("1001", "合成A")]
        named = build_selector([*rows, row("278A", "合成ドローン")], config=CONFIG, as_of=date(2026, 8, 9))
        coded = build_selector([*rows, row("278A", "278A")], config=CONFIG, as_of=date(2026, 8, 9))
        self.assertEqual("合成ドローン", next(
            item["company_name"] for item in named["ranked_candidates"] if item["security_code"] == "278A"))
        for item in [*named["ranked_candidates"], *named["candidates"]]:
            if item["security_code"] == "278A":
                item["company_name"] = "278A"
        self.assertEqual(coded["ranked_candidates"], named["ranked_candidates"])

    def test_same_code_merges_but_name_only_does_not(self):
        merged = build_selector(
            [row("5803", sources=["WATCHLIST"]), row("5803", sources=["THEME"])],
            config=CONFIG,
            as_of=date(2026, 8, 9),
        )
        self.assertEqual(1, len(merged["candidates"]))
        self.assertEqual(["THEME", "WATCHLIST"], merged["candidates"][0]["candidate_sources"])
        unresolved = build_selector(
            [row(None, "フジクラ"), row("5803", "フジクラ")],
            config=CONFIG,
            as_of=date(2026, 8, 9),
        )
        self.assertEqual(2, len(unresolved["candidates"]))

    def test_missing_signal_is_not_zero(self):
        scores = {key: None for key in CONFIG["weights"]}
        scores["investment_relevance"] = 100
        result = build_selector([row(signals=scores)], config=CONFIG, as_of=date(2026, 8, 9))
        self.assertEqual(100.0, result["candidates"][0]["total_priority"])

    def test_freshness_and_major_change_mark_stale(self):
        old = build_selector(
            [row(status="CURRENT", researched="2026-04-01")], config=CONFIG, as_of=date(2026, 8, 9)
        )
        self.assertEqual("STALE", old["candidates"][0]["research_status"])
        scores = {key: 50 for key in CONFIG["weights"]}
        scores["change_signal"] = 85
        changed = build_selector(
            [row(status="CURRENT", researched="2026-08-01", signals=scores)],
            config=CONFIG,
            as_of=date(2026, 8, 9),
        )
        self.assertEqual("STALE", changed["candidates"][0]["research_status"])

    def test_ranking_is_deterministic(self):
        a = row("5803", "フジクラ")
        b = row("4063", "信越化学", signals={key: 70 for key in CONFIG["weights"]})
        first = build_selector([a, b], config=CONFIG, as_of=date(2026, 8, 9))
        second = build_selector([b, a], config=CONFIG, as_of=date(2026, 8, 9))
        self.assertEqual(
            [(x["security_code"], x["total_priority"], x["selection_reason"]) for x in first["ranked_candidates"]],
            [(x["security_code"], x["total_priority"], x["selection_reason"]) for x in second["ranked_candidates"]],
        )


def config_with(**changes):
    config = deepcopy(CONFIG)
    for key, value in changes.items():
        if key in config["weights"]:
            config["weights"][key] = value
        else:
            config[key] = value
    return config


class CandidateSelectorConfigGuardTest(unittest.TestCase):
    """#1035: malformed config must never reach the scoring arithmetic."""

    BAD_WEIGHTS = (True, False, float("nan"), float("inf"), float("-inf"), -0.1, "0.3", None)

    def test_valid_config_still_accepted(self):
        self.assertIs(CONFIG, validate_config(CONFIG))
        shipped = load_config(Path("data/config/candidate-selector-v1.json"))
        self.assertEqual(set(CONFIG["weights"]), set(shipped["weights"]))

    def test_rejects_bool_and_nonfinite_weights_on_direct_call(self):
        for bad in self.BAD_WEIGHTS:
            with self.subTest(weight=bad):
                with self.assertRaises(CandidateSelectorError):
                    build_selector([row()], config=config_with(change_signal=bad), as_of=date(2026, 8, 9))

    def test_rejects_overflowing_weight_total(self):
        config = config_with(**{key: 1e308 for key in CONFIG["weights"]})
        with self.assertRaises(CandidateSelectorError):
            build_selector([row()], config=config, as_of=date(2026, 8, 9))

    def test_rejects_malformed_config_shape(self):
        missing = deepcopy(CONFIG)
        del missing["weights"]["valuation_interest"]
        extra = deepcopy(CONFIG)
        extra["weights"]["bonus"] = 0.1
        cases = {
            "not_object": [],
            "missing_weight": missing,
            "extra_weight": extra,
            "weights_not_object": config_with(weights=[0.3]),
            "zero_total": config_with(**{key: 0 for key in CONFIG["weights"]}),
            "freshness_bool": config_with(freshness_days=True),
            "freshness_float": config_with(freshness_days=90.0),
            "freshness_zero": config_with(freshness_days=0),
            "threshold_bool": config_with(major_change_threshold=True),
            "threshold_nan": config_with(major_change_threshold=float("nan")),
            "threshold_inf": config_with(major_change_threshold=float("inf")),
            "threshold_range": config_with(major_change_threshold=101),
        }
        for name, config in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(CandidateSelectorError):
                    build_selector([row()], config=config, as_of=date(2026, 8, 9))

    def test_load_config_rejects_json_nan_and_non_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(config_with(research_gap=float("nan"))), encoding="utf-8")
            self.assertIn("NaN", path.read_text(encoding="utf-8"))
            with self.assertRaises(CandidateSelectorError):
                load_config(path)
            path.write_text("[1, 2]", encoding="utf-8")
            with self.assertRaises(CandidateSelectorError):
                load_config(path)

    def test_rejects_bool_and_nonfinite_signal_scores(self):
        for bad in (True, False, float("nan"), float("inf"), float("-inf")):
            with self.subTest(score=bad):
                scores = {key: 50 for key in CONFIG["weights"]}
                scores["theme_relevance"] = bad
                with self.assertRaises(CandidateSelectorError):
                    build_selector([row(signals=scores)], config=CONFIG, as_of=date(2026, 8, 9))

    def test_rejects_extreme_finite_weights_outside_contract(self):
        # Rei review 6101217077: 1e308 is finite alone and in total, but 100 * 1e308 is inf.
        cases = {
            "huge_single": {key: 0 for key in CONFIG["weights"]} | {"investment_relevance": 1e308},
            "above_max": config_with(change_signal=MAX_WEIGHT * 10)["weights"],
            "below_min": config_with(change_signal=MIN_POSITIVE_WEIGHT / 10)["weights"],
            "subnormal": config_with(change_signal=5e-324)["weights"],
        }
        for name, weights in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(CandidateSelectorError):
                    build_selector([row(signals={key: 100 for key in CONFIG["weights"]})],
                                   config=config_with(weights=weights), as_of=date(2026, 8, 9))

    def test_contract_boundary_weights_give_finite_strict_json(self):
        scores = {key: 100 for key in CONFIG["weights"]}
        for weight in (MAX_WEIGHT, MIN_POSITIVE_WEIGHT):
            with self.subTest(weight=weight):
                config = config_with(**{key: weight for key in CONFIG["weights"]})
                result = build_selector([row(signals=scores), row("4063", "信越化学")], config=config, as_of=date(2026, 8, 9))
                self.assertEqual(100.0, result["ranked_candidates"][0]["total_priority"])
                self.assertEqual(50.0, result["ranked_candidates"][1]["total_priority"])
                json.dumps(result, ensure_ascii=False, allow_nan=False)
        mixed = config_with(investment_relevance=MAX_WEIGHT, change_signal=MIN_POSITIVE_WEIGHT,
                            research_gap=0, theme_relevance=0, valuation_interest=0)
        result = build_selector([row(signals=scores)], config=mixed, as_of=date(2026, 8, 9))
        self.assertEqual(100.0, result["candidates"][0]["total_priority"])
        self.assertTrue(result["candidates"][0]["selection_reason"].startswith("investment_relevance 100"))
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_huge_integers_raise_selector_error_not_overflow(self):
        huge = 10**400
        direct = {
            "weight": config_with(investment_relevance=huge),
            "threshold": config_with(major_change_threshold=huge),
        }
        for name, config in direct.items():
            with self.subTest(direct=name):
                with self.assertRaises(CandidateSelectorError):
                    build_selector([row()], config=config, as_of=date(2026, 8, 9))
        scores = {key: 50 for key in CONFIG["weights"]}
        scores["research_gap"] = huge
        with self.assertRaises(CandidateSelectorError):
            build_selector([row(signals=scores)], config=CONFIG, as_of=date(2026, 8, 9))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            for field in ("investment_relevance", "major_change_threshold"):
                with self.subTest(file=field):
                    text = json.dumps(config_with(**{field: 7}))
                    text = text.replace(f'"{field}": 7', f'"{field}": 1{"0" * 400}')
                    path.write_text(text, encoding="utf-8")
                    with self.assertRaises(CandidateSelectorError):
                        load_config(path)

    def test_priority_is_always_finite_for_valid_input(self):
        edge = {key: 100 for key in CONFIG["weights"]}
        result = build_selector([row(signals=edge)], config=config_with(change_signal=0), as_of=date(2026, 8, 9))
        self.assertEqual(100.0, result["candidates"][0]["total_priority"])
        json.dumps(result, ensure_ascii=False, allow_nan=False)


class OwnerPickAuthorityTest(unittest.TestCase):
    """#1035: only an explicit boolean true can mark an Owner Pick."""

    def test_malformed_owner_pick_flag_never_promotes(self):
        for bad in ("false", "False", "true", "0", "", "yes", 1, 0, 1.0, [], {}, ["true"]):
            with self.subTest(flag=bad):
                candidate = row()
                candidate["owner_pick"] = bad
                with self.assertRaises(CandidateSelectorError):
                    build_selector([candidate], config=CONFIG, as_of=date(2026, 8, 9))

    def test_malformed_flag_in_duplicate_row_cannot_promote_via_merge(self):
        bad = row("5803")
        bad["owner_pick"] = "false"
        with self.assertRaises(CandidateSelectorError):
            build_selector([row("5803"), bad], config=CONFIG, as_of=date(2026, 8, 9))

    def test_missing_or_null_flag_is_not_owner_pick(self):
        missing = row("5801", "古河電工")
        del missing["owner_pick"]
        null = row("5803", "フジクラ")
        null["owner_pick"] = None
        result = build_selector([missing, null], config=CONFIG, as_of=date(2026, 8, 9))
        self.assertEqual([], result["owner_picks"])
        self.assertTrue(all(item["owner_pick"] is False for item in result["candidates"]))

    def test_real_owner_pick_preserved_and_merged(self):
        result = build_selector(
            [row("4063", "信越化学", owner=True), row("4063", "信越化学", owner=False, sources=["THEME"])],
            config=CONFIG,
            as_of=date(2026, 8, 9),
        )
        self.assertEqual(["4063"], [item["security_code"] for item in result["owner_picks"]])
        self.assertIs(True, result["owner_picks"][0]["owner_pick"])

    def test_selector_output_can_be_fed_back(self):
        first = build_selector([row("5801", owner=True), row("5803")], config=CONFIG, as_of=date(2026, 8, 9))
        second = build_selector(first["candidates"], config=CONFIG, as_of=date(2026, 8, 9))
        self.assertEqual(
            [(x["security_code"], x["owner_pick"], x["total_priority"]) for x in first["ranked_candidates"]],
            [(x["security_code"], x["owner_pick"], x["total_priority"]) for x in second["ranked_candidates"]],
        )


if __name__ == "__main__":
    unittest.main()
