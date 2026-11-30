"""#1090: 生成時刻と元データ観測時刻の遅延を区別する（読み取り専用）の回帰。

合成 fixture のみ。正常・欠損・矛盾・境界を確かめる。

担当: 🪐ソラ（SORA_SCHEDULED）
"""
from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.morning_dataset.providers import (  # noqa: E402
    CandidatesProvider,
    CandidateSelectorProvider,
    CapitalProvider,
    EventsProvider,
    PortfolioProvider,
    WatchlistProvider,
)
from scripts.source_generation_lag import analyze_generation_lag, existing_freshness_limits  # noqa: E402

AS_OF = "2026-11-28"


def _rec(source="candidates", observed="2026-11-27T15:30:00+09:00", generated="2026-11-28T06:00:00+09:00"):
    return {"source": source, "observed_at": observed, "generated_at": generated}


def _one(records, as_of=AS_OF, source="candidates"):
    result = analyze_generation_lag(records, as_of=as_of)
    matches = [s for s in result["sources"] if s["source"] == source]
    if len(matches) != 1:
        raise AssertionError(result)
    return matches[0]


def _default(cls, field):
    return {f.name: f.default for f in dataclasses.fields(cls)}[field]


class ExistingLimitTests(unittest.TestCase):
    def test_limits_are_read_from_existing_providers_not_invented(self):
        limits = existing_freshness_limits()
        self.assertEqual(limits["candidates"]["max_age_days"], _default(CandidatesProvider, "max_age_days"))
        self.assertEqual(limits["candidates"]["max_age_days"], _default(CandidateSelectorProvider, "max_age_days"))
        self.assertEqual(limits["capital"]["max_age_days"], _default(CapitalProvider, "max_age_days"))
        self.assertEqual(limits["portfolio"]["max_age_days"], _default(PortfolioProvider, "max_age_days"))
        self.assertEqual(limits["watchlist"]["max_age_days"], _default(WatchlistProvider, "max_age_days"))
        self.assertEqual(limits["events"]["max_age_days"], _default(EventsProvider, "max_age_days"))
        for entry in limits.values():
            self.assertTrue(entry["references"])
            for ref in entry["references"]:
                self.assertTrue(ref.startswith("scripts/morning_dataset/providers/"), ref)

    def test_limit_table_is_a_copy_and_has_no_conflicts_today(self):
        first = existing_freshness_limits()
        first["candidates"]["max_age_days"] = 99
        self.assertNotEqual(existing_freshness_limits()["candidates"]["max_age_days"], 99)
        self.assertEqual(_one([_rec(observed="2026-11-24")])["observation_freshness"], "STALE")
        self.assertFalse(any(entry["conflict"] for entry in existing_freshness_limits().values()))

    def test_conflicting_provider_limits_are_reported_separately(self):
        # 既存 provider 同士の値が食い違った場合を合成で再現する（閾値を新設するものではない）。
        table = {"candidates": {"max_age_days": None, "conflict": True, "references": ["a", "b"]}}
        with mock.patch("scripts.source_generation_lag._load_freshness_limits", return_value=table):
            source = _one([_rec()])
        self.assertIn("FRESHNESS_LIMIT_CONFLICT", source["issues"])
        self.assertNotIn("FRESHNESS_LIMIT_UNKNOWN", source["issues"])
        self.assertEqual(source["observation_freshness"], "UNKNOWN")
        self.assertEqual(source["freshness_limit_references"], ["a", "b"])

    def test_api_does_not_accept_a_caller_threshold(self):
        with self.assertRaises(TypeError):
            analyze_generation_lag([_rec()], as_of=AS_OF, limits={"candidates": {"max_age_days": 99}})

    def test_source_without_an_existing_limit_is_unknown_not_fresh(self):
        source = _one([_rec(source="sector_rotation")], source="sector_rotation")
        self.assertIsNone(source["freshness_limit_days"])
        self.assertEqual(source["observation_freshness"], "UNKNOWN")
        self.assertEqual(source["generation_freshness"], "UNKNOWN")
        self.assertIn("FRESHNESS_LIMIT_UNKNOWN", source["issues"])
        # 遅延そのものは閾値がなくても算出する。
        self.assertEqual(source["lag_seconds"], int(14.5 * 3600))


class NormalLagTests(unittest.TestCase):
    def test_observation_and_generation_are_kept_separately(self):
        source = _one([_rec()])
        self.assertEqual(source["latest_observed_at"], "2026-11-27T15:30:00+09:00")
        self.assertEqual(source["latest_generated_at"], "2026-11-28T06:00:00+09:00")
        self.assertEqual(source["lag_seconds"], int(14.5 * 3600))
        self.assertEqual(source["lag_days"], 1)
        self.assertEqual(source["observation_age_days"], 1)
        self.assertEqual(source["generation_age_days"], 0)
        self.assertEqual(source["observation_freshness"], "OK")
        self.assertEqual(source["generation_freshness"], "OK")
        self.assertFalse(source["masked_by_regeneration"])
        self.assertEqual(source["issues"], [])

    def test_offsets_are_normalised_before_computing_lag(self):
        utc = _rec(observed="2026-11-27T06:30:00Z", generated="2026-11-27T21:00:00Z")
        source = _one([utc])
        self.assertEqual(source["lag_seconds"], int(14.5 * 3600))
        # JST の日付で数える（21:00Z は JST 11-28 06:00）。
        self.assertEqual(source["lag_days"], 1)
        self.assertEqual(source["generation_age_days"], 0)

    def test_session_date_observation_gives_days_only(self):
        source = _one([_rec(observed="2026-11-27")])
        self.assertEqual(source["lag_days"], 1)
        self.assertIsNone(source["lag_seconds"])
        self.assertEqual(source["observation_freshness"], "OK")


class RegenerationTests(unittest.TestCase):
    def test_regeneration_is_not_a_new_observation(self):
        records = [
            _rec(observed="2026-11-20", generated="2026-11-21T06:00:00+09:00"),
            _rec(observed="2026-11-20", generated="2026-11-25T06:00:00+09:00"),
            _rec(observed="2026-11-20", generated="2026-11-28T06:00:00+09:00"),
        ]
        source = _one(records)
        self.assertEqual(source["observation_count"], 1)
        self.assertEqual(source["generation_count"], 3)
        self.assertEqual(source["regeneration_count"], 2)
        self.assertEqual(source["latest_observed_at"], "2026-11-20")
        self.assertEqual(source["observation_age_days"], 8)

    def test_fresh_generation_does_not_hide_a_stale_observation(self):
        records = [_rec(observed="2026-11-20", generated="2026-11-28T06:00:00+09:00")]
        result = analyze_generation_lag(records, as_of=AS_OF)
        source = result["sources"][0]
        self.assertEqual(source["generation_freshness"], "OK")
        self.assertEqual(source["observation_freshness"], "STALE")
        self.assertTrue(source["masked_by_regeneration"])
        self.assertEqual(result["summary"]["masked_by_regeneration"], ["candidates"])
        self.assertEqual(result["summary"]["observation_stale"], ["candidates"])

    def test_new_observation_resets_regeneration_lag(self):
        records = [
            _rec(observed="2026-11-20", generated="2026-11-21T06:00:00+09:00"),
            _rec(observed="2026-11-27", generated="2026-11-28T06:00:00+09:00"),
        ]
        source = _one(records)
        self.assertEqual(source["observation_count"], 2)
        self.assertEqual(source["regeneration_count"], 0)
        self.assertEqual(source["latest_observed_at"], "2026-11-27")
        self.assertEqual(source["lag_days"], 1)

    def test_exact_duplicate_record_collapses(self):
        source = _one([_rec(), _rec()])
        self.assertEqual(source["generation_count"], 1)
        self.assertEqual(source["regeneration_count"], 0)
        self.assertIn("DUPLICATE_RECORD", source["issues"])
        self.assertEqual(source["observation_freshness"], "OK")

    def test_input_order_does_not_matter(self):
        records = [
            _rec(observed="2026-11-20", generated="2026-11-21T06:00:00+09:00"),
            _rec(observed="2026-11-20", generated="2026-11-28T06:00:00+09:00"),
            _rec(source="events", observed="2026-11-27", generated="2026-11-28T06:00:00+09:00"),
        ]
        forward = analyze_generation_lag(records, as_of=AS_OF)
        backward = analyze_generation_lag(list(reversed(records)), as_of=AS_OF)
        self.assertEqual(forward, backward)


class BoundaryTests(unittest.TestCase):
    def test_existing_limit_boundary_is_inclusive_like_the_providers(self):
        # candidates の上限 3 日: 3 日前は期限内、4 日前は期限切れ（provider と同じ age.days > limit）。
        self.assertEqual(_one([_rec(observed="2026-11-25")])["observation_freshness"], "OK")
        self.assertEqual(_one([_rec(observed="2026-11-24")])["observation_freshness"], "STALE")
        # events の上限 1 日。
        self.assertEqual(_one([_rec("events", observed="2026-11-27")], source="events")["observation_freshness"], "OK")
        self.assertEqual(_one([_rec("events", observed="2026-11-26")], source="events")["observation_freshness"], "STALE")

    def test_jst_day_boundary_for_observation(self):
        # 2026-11-24T15:00:00Z は JST 11-25 00:00 → 3 日前で期限内。1 秒前は JST 11-24 → 期限切れ。
        self.assertEqual(_one([_rec(observed="2026-11-24T15:00:00Z")])["observation_freshness"], "OK")
        self.assertEqual(_one([_rec(observed="2026-11-24T14:59:59Z")])["observation_freshness"], "STALE")

    def test_observation_equal_to_generation_has_zero_lag(self):
        source = _one([_rec(observed="2026-11-28T06:00:00+09:00", generated="2026-11-28T06:00:00+09:00")])
        self.assertEqual(source["lag_seconds"], 0)
        self.assertEqual(source["lag_days"], 0)
        self.assertEqual(source["issues"], [])

    def test_future_generation_or_observation_is_future_not_fresh(self):
        future_gen = _one([_rec(observed="2026-11-28T05:00:00+09:00", generated="2026-11-29T06:00:00+09:00")])
        self.assertEqual(future_gen["generation_freshness"], "FUTURE")
        self.assertEqual(future_gen["observation_freshness"], "OK")
        future_both = _one([_rec(observed="2026-11-29", generated="2026-11-29T06:00:00+09:00")])
        self.assertEqual(future_both["observation_freshness"], "FUTURE")
        self.assertFalse(future_both["masked_by_regeneration"])

    def test_extreme_years_do_not_raise(self):
        for value in ("9999-12-31T23:59:59Z", "0001-01-01T00:00:00+09:00"):
            source = _one([_rec(observed=value)])
            self.assertIn("OBSERVED_AT_INVALID", source["issues"], value)
            self.assertEqual(source["observation_freshness"], "UNKNOWN", value)
            source = _one([_rec(generated=value)])
            self.assertIn("GENERATED_AT_INVALID", source["issues"], value)
            self.assertEqual(source["generation_freshness"], "UNKNOWN", value)

    def test_invalid_as_of_keeps_lag_but_freshness_unknown(self):
        for as_of in (None, "", "2026-11-28T00:00:00+09:00", "2026/11/28", "2027-02-29", 20261128):
            result = analyze_generation_lag([_rec()], as_of=as_of)
            source = result["sources"][0]
            self.assertFalse(result["as_of_valid"], repr(as_of))
            self.assertIsNone(result["as_of"], repr(as_of))
            self.assertEqual(source["lag_seconds"], int(14.5 * 3600), repr(as_of))
            self.assertEqual(source["observation_freshness"], "UNKNOWN", repr(as_of))
            self.assertEqual(source["generation_freshness"], "UNKNOWN", repr(as_of))
            self.assertIn("AS_OF_INVALID", source["issues"], repr(as_of))


class MissingTests(unittest.TestCase):
    def test_missing_observation_is_unknown_not_assumed_from_generation(self):
        for observed in (None, "", "   "):
            source = _one([_rec(observed=observed)])
            self.assertIn("OBSERVED_AT_MISSING", source["issues"], repr(observed))
            self.assertIn("LATEST_OBSERVATION_UNKNOWN", source["issues"], repr(observed))
            self.assertIsNone(source["latest_observed_at"])
            self.assertIsNone(source["lag_days"])
            self.assertEqual(source["observation_freshness"], "UNKNOWN")
            # 生成日は分かるので生成側の鮮度は出すが、隠れた期限切れとはみなさない。
            self.assertEqual(source["generation_freshness"], "OK")
            self.assertFalse(source["masked_by_regeneration"])

    def test_invalid_timestamp_forms_are_rejected(self):
        bad = (
            "2026-11-27T15:30:00",  # 時差なし
            "2026-11-27 15:30:00+09:00",
            "2026-11-27T15:30:00+0900",
            "20261127",
            "2026-02-30",
            "yesterday",
            20261127,
            ["2026-11-27"],
        )
        for value in bad:
            source = _one([_rec(observed=value)])
            self.assertIn("OBSERVED_AT_INVALID", source["issues"], repr(value))
            self.assertEqual(source["observation_freshness"], "UNKNOWN", repr(value))

    def test_generation_must_be_a_datetime_not_a_date(self):
        source = _one([_rec(generated="2026-11-28")])
        self.assertIn("GENERATED_AT_INVALID", source["issues"])
        self.assertIsNone(source["latest_generated_at"])
        self.assertEqual(source["generation_freshness"], "UNKNOWN")
        self.assertEqual(source["observation_freshness"], "UNKNOWN")

    def test_unordered_generation_makes_the_whole_source_unknown(self):
        # どれが最新の生成か分からないので、古い観測を最新扱いしない。
        records = [_rec(observed="2026-11-27", generated="2026-11-28T06:00:00+09:00"), _rec(observed="2026-11-20", generated=None)]
        source = _one(records)
        self.assertIn("GENERATED_AT_MISSING", source["issues"])
        self.assertEqual(source["observation_freshness"], "UNKNOWN")
        self.assertIsNone(source["latest_observed_at"])

    def test_malformed_records_and_inputs_fail_closed(self):
        result = analyze_generation_lag([None, 1, "x", {"observed_at": "2026-11-27"}, {"source": "  "}, _rec()], as_of=AS_OF)
        self.assertEqual(
            result["invalid_records"],
            [
                {"index": 0, "reason": "RECORD_NOT_OBJECT"},
                {"index": 1, "reason": "RECORD_NOT_OBJECT"},
                {"index": 2, "reason": "RECORD_NOT_OBJECT"},
                {"index": 3, "reason": "SOURCE_MISSING"},
                {"index": 4, "reason": "SOURCE_MISSING"},
            ],
        )
        self.assertEqual([s["source"] for s in result["sources"]], ["candidates"])
        for bad in (None, "records", {"source": "candidates"}, 5):
            result = analyze_generation_lag(bad, as_of=AS_OF)
            self.assertFalse(result["input_valid"], repr(bad))
            self.assertEqual(result["sources"], [])
            self.assertEqual(result["summary"]["source_count"], 0)

    def test_empty_input_is_empty_not_fresh(self):
        result = analyze_generation_lag([], as_of=AS_OF)
        self.assertTrue(result["input_valid"])
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["summary"]["observation_stale"], [])


class ContradictionTests(unittest.TestCase):
    def test_generated_before_observation_is_a_contradiction(self):
        source = _one([_rec(observed="2026-11-28T07:00:00+09:00", generated="2026-11-28T06:00:00+09:00")])
        self.assertIn("GENERATED_BEFORE_OBSERVATION", source["issues"])
        self.assertIsNone(source["lag_seconds"])
        self.assertIsNone(source["lag_days"])
        self.assertEqual(source["observation_freshness"], "UNKNOWN")
        self.assertEqual(source["observation_count"], 0)

    def test_contradictory_records_are_not_counted_as_observations_or_regenerations(self):
        records = [
            _rec(observed="2026-11-27", generated="2026-11-27T21:00:00+09:00"),
            _rec(observed="2026-11-29", generated="2026-11-28T05:00:00+09:00"),  # 生成より後の観測
            _rec(observed="2026-11-29", generated="2026-11-28T06:00:00+09:00"),  # 同じ矛盾の再生成
        ]
        source = _one(records)
        self.assertIn("GENERATED_BEFORE_OBSERVATION", source["issues"])
        self.assertEqual(source["observation_count"], 1)
        self.assertEqual(source["regeneration_count"], 0)
        self.assertEqual(source["newest_observed_at"], "2026-11-27")
        # 最新の出力は矛盾した記録なので、観測側の鮮度は判定しない。
        self.assertEqual(source["observation_freshness"], "UNKNOWN")

    def test_session_date_after_generation_day_is_a_contradiction(self):
        source = _one([_rec(observed="2026-11-29", generated="2026-11-28T06:00:00+09:00")])
        self.assertIn("GENERATED_BEFORE_OBSERVATION", source["issues"])
        self.assertIsNone(source["lag_days"])

    def test_same_generation_with_two_observations_is_a_conflict(self):
        records = [_rec(observed="2026-11-27"), _rec(observed="2026-11-20")]
        source = _one(records)
        self.assertIn("GENERATION_CONFLICT", source["issues"])
        self.assertEqual(source["observation_freshness"], "UNKNOWN")
        self.assertEqual(source["generation_freshness"], "UNKNOWN")
        self.assertIsNone(source["latest_observed_at"])

    def test_later_generation_with_older_observation_is_reported(self):
        records = [
            _rec(observed="2026-11-27", generated="2026-11-27T21:00:00+09:00"),
            _rec(observed="2026-11-20", generated="2026-11-28T06:00:00+09:00"),
        ]
        source = _one(records)
        self.assertIn("OBSERVATION_REGRESSED", source["issues"])
        # 最新の出力はあくまで古い観測にもとづく。新しい観測で上書きしない。
        self.assertEqual(source["latest_observed_at"], "2026-11-20")
        self.assertEqual(source["newest_observed_at"], "2026-11-27")
        self.assertEqual(source["observation_freshness"], "STALE")
        self.assertTrue(source["masked_by_regeneration"])


class MixedPrecisionOrderTests(unittest.TestCase):
    """❤️レイ review 6113037373 P1: 日付だけの観測と時刻付き観測の同日比較。"""

    def test_session_date_after_same_day_datetime_is_not_a_regression(self):
        records = [
            _rec(observed="2026-11-27T15:30:00+09:00", generated="2026-11-27T21:00:00+09:00"),
            _rec(observed="2026-11-27", generated="2026-11-28T06:00:00+09:00"),
        ]
        source = _one(records)
        self.assertIn("OBSERVATION_ORDER_UNKNOWN", source["issues"])
        self.assertNotIn("OBSERVATION_REGRESSED", source["issues"])
        self.assertIsNone(source["newest_observed_at"])
        self.assertFalse(source["counts_confirmed"])
        self.assertIsNone(source["observation_count"])
        self.assertIsNone(source["regeneration_count"])
        self.assertEqual(source["observed_observation_count"], 2)
        # 最新の出力の観測日（JST）は分かるので、鮮度そのものは日単位で判定できる。
        self.assertEqual(source["latest_observed_at"], "2026-11-27")
        self.assertEqual(source["observation_freshness"], "OK")

    def test_datetime_after_same_day_session_date_is_not_assumed_newer(self):
        records = [
            _rec(observed="2026-11-27", generated="2026-11-27T21:00:00+09:00"),
            _rec(observed="2026-11-27T15:30:00+09:00", generated="2026-11-28T06:00:00+09:00"),
        ]
        source = _one(records)
        self.assertIn("OBSERVATION_ORDER_UNKNOWN", source["issues"])
        self.assertNotIn("OBSERVATION_REGRESSED", source["issues"])
        self.assertIsNone(source["newest_observed_at"])
        self.assertIsNone(source["regeneration_count"])
        self.assertEqual(
            analyze_generation_lag(records, as_of=AS_OF)["summary"]["counts_unconfirmed"], ["candidates"]
        )

    def test_mixed_precision_on_different_days_keeps_a_known_order(self):
        regressed = _one(
            [
                _rec(observed="2026-11-27", generated="2026-11-27T21:00:00+09:00"),
                _rec(observed="2026-11-26T15:30:00+09:00", generated="2026-11-28T06:00:00+09:00"),
            ]
        )
        self.assertIn("OBSERVATION_REGRESSED", regressed["issues"])
        self.assertNotIn("OBSERVATION_ORDER_UNKNOWN", regressed["issues"])
        self.assertEqual(regressed["newest_observed_at"], "2026-11-27")
        self.assertTrue(regressed["counts_confirmed"])
        advanced = _one(
            [
                _rec(observed="2026-11-26T15:30:00+09:00", generated="2026-11-27T06:00:00+09:00"),
                _rec(observed="2026-11-27", generated="2026-11-28T06:00:00+09:00"),
            ]
        )
        self.assertEqual(advanced["issues"], [])
        self.assertEqual(advanced["newest_observed_at"], "2026-11-27")
        self.assertEqual(advanced["observation_count"], 2)


class CountConfirmationTests(unittest.TestCase):
    """❤️レイ review 6113037373 P2: 観測された件数と、順序に依存する確定件数を分ける。"""

    def test_confirmed_counts_match_observed_counts_when_order_is_known(self):
        records = [
            _rec(observed="2026-11-20", generated="2026-11-21T06:00:00+09:00"),
            _rec(observed="2026-11-20", generated="2026-11-28T06:00:00+09:00"),
        ]
        source = _one(records)
        self.assertTrue(source["counts_confirmed"])
        self.assertEqual(source["observation_count"], source["observed_observation_count"])
        self.assertEqual(source["generation_count"], source["observed_generation_count"])
        self.assertEqual(source["regeneration_count"], source["observed_repeat_count"])
        self.assertEqual(source["regeneration_count"], 1)

    def test_generation_conflict_leaves_confirmed_counts_unknown(self):
        records = [
            _rec(observed="2026-11-20", generated="2026-11-21T06:00:00+09:00"),
            _rec(observed="2026-11-20", generated="2026-11-28T06:00:00+09:00"),
            _rec(observed="2026-11-27", generated="2026-11-28T06:00:00+09:00"),
        ]
        result = analyze_generation_lag(records, as_of=AS_OF)
        source = result["sources"][0]
        self.assertIn("GENERATION_CONFLICT", source["issues"])
        self.assertFalse(source["counts_confirmed"])
        self.assertIsNone(source["observation_count"])
        self.assertIsNone(source["generation_count"])
        self.assertIsNone(source["regeneration_count"])
        self.assertEqual(source["observed_observation_count"], 2)
        self.assertEqual(source["observed_generation_count"], 2)
        self.assertEqual(source["observed_repeat_count"], 1)
        self.assertEqual(result["summary"]["regenerated_without_new_observation"], [])
        self.assertEqual(result["summary"]["counts_unconfirmed"], ["candidates"])

    def test_missing_generation_leaves_confirmed_counts_unknown(self):
        records = [
            _rec(observed="2026-11-20", generated="2026-11-21T06:00:00+09:00"),
            _rec(observed="2026-11-20", generated="2026-11-28T06:00:00+09:00"),
            _rec(observed="2026-11-27", generated=None),
        ]
        source = _one(records)
        self.assertIn("GENERATED_AT_MISSING", source["issues"])
        self.assertFalse(source["counts_confirmed"])
        self.assertIsNone(source["regeneration_count"])
        self.assertIsNone(source["observation_count"])
        # 生成時刻のある2件だけが観測された件数として残る（欠損分は数えない）。
        self.assertEqual(source["observed_observation_count"], 1)
        self.assertEqual(source["observed_repeat_count"], 1)


class LimitBasisTests(unittest.TestCase):
    """❤️レイ review 6113037373 P2: provider 既定値の参照を実効設定と区別する。"""

    def test_limit_is_labelled_as_provider_default_not_effective_setting(self):
        result = analyze_generation_lag([_rec()], as_of=AS_OF)
        self.assertEqual(result["freshness_limit_basis"], "PROVIDER_DEFAULT")
        self.assertFalse(result["effective_limit_verified"])
        source = result["sources"][0]
        self.assertEqual(source["freshness_limit_basis"], "PROVIDER_DEFAULT")
        self.assertFalse(source["effective_limit_verified"])
        for entry in existing_freshness_limits().values():
            self.assertEqual(entry["basis"], "PROVIDER_DEFAULT")
            self.assertFalse(entry["effective_limit_verified"])

    def test_source_without_limit_has_no_basis(self):
        source = _one([_rec(source="sector_rotation")], source="sector_rotation")
        self.assertIsNone(source["freshness_limit_basis"])
        self.assertFalse(source["effective_limit_verified"])


class ReadOnlyTests(unittest.TestCase):
    def test_input_is_not_modified_and_output_is_json_serialisable(self):
        records = [_rec(), _rec(observed=None), {"source": "events", "observed_at": "2026-11-27", "generated_at": "2026-11-28T06:00:00Z"}]
        before = copy.deepcopy(records)
        result = analyze_generation_lag(records, as_of=AS_OF)
        self.assertEqual(records, before)
        self.assertTrue(result["read_only"])
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_generator_input_is_accepted(self):
        result = analyze_generation_lag((r for r in [_rec()]), as_of=AS_OF)
        self.assertEqual(result["summary"]["source_count"], 1)


if __name__ == "__main__":
    unittest.main()
