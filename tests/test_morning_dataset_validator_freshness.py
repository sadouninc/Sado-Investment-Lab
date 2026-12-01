"""#1051 Stage A slice C2: validate_dataset checks the structured freshness fields.

The generator path (ProviderResult / generator._source_record) already rejects
contradictory age_days / freshness_limit_days / reason_code values. These tests
pin the same rule on the standalone validate_dataset path, so a hand-edited or
otherwise produced dataset cannot pass with inconsistent "how old" numbers.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.morning_dataset.generator import build_dataset
from scripts.morning_dataset.schema import FRESHNESS_FIELDS
from scripts.morning_dataset.validator import MorningDatasetValidationError, validate_dataset

STALE_FRESHNESS = {"age_days": 116, "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"}


def _payload() -> dict:
    """A generator-built dataset with one valid STALE row carrying the three fields."""
    return build_dataset(
        generated_at=datetime(2026, 12, 2, 8, 40, tzinfo=timezone.utc),
        as_of=date(2026, 12, 2),
        market={"indices": {"nikkei": 1}},
        portfolio={"positions": []},
        watchlist=[],
        source_metadata={
            "portfolio": {"status": "STALE", "reason": "holdings are 116 days old", **STALE_FRESHNESS},
            "watchlist": {"status": "STALE", "reason": "watchlist is 5 days old", "age_days": 5,
                          "freshness_limit_days": 3, "reason_code": "age_exceeds_limit"},
        },
    )


def _row(payload: dict, name: str) -> dict:
    return next(row for row in payload["source_status"] if row["name"] == name)


class ValidateDatasetFreshnessTest(unittest.TestCase):
    def assert_invalid(self, payload: dict, message: str) -> None:
        with self.assertRaises(MorningDatasetValidationError) as ctx:
            validate_dataset(payload)
        self.assertIn(message, str(ctx.exception))

    # --- valid shapes -------------------------------------------------------

    def test_valid_stale_row_passes(self) -> None:
        payload = _payload()
        self.assertEqual({**STALE_FRESHNESS}, {f: _row(payload, "portfolio")[f] for f in FRESHNESS_FIELDS})
        self.assertIs(payload, validate_dataset(payload))

    def test_rows_without_the_fields_remain_valid(self) -> None:
        # Backward compatibility: datasets produced before slice C have no keys.
        payload = _payload()
        for row in payload["source_status"]:
            for field in FRESHNESS_FIELDS:
                row.pop(field, None)
        self.assertIs(payload, validate_dataset(payload))

    def test_rows_with_all_null_fields_remain_valid(self) -> None:
        payload = build_dataset()
        for row in payload["source_status"]:
            self.assertTrue(all(row[field] is None for field in FRESHNESS_FIELDS))
        self.assertIs(payload, validate_dataset(payload))

    # --- fail-closed shapes (each failed before slice C2) -------------------

    def _broken(self, **overrides: object) -> dict:
        payload = deepcopy(_payload())
        _row(payload, "portfolio").update(overrides)
        return payload

    def test_partially_set_fields_are_rejected(self) -> None:
        for field in FRESHNESS_FIELDS:
            with self.subTest(null=field):
                self.assert_invalid(self._broken(**{field: None}), "must be all set or all null")

    def test_partially_present_keys_are_rejected(self) -> None:
        payload = _payload()
        del _row(payload, "portfolio")["reason_code"]
        self.assert_invalid(payload, "must be all set or all null")

    def test_negative_day_counts_are_rejected(self) -> None:
        self.assert_invalid(self._broken(age_days=-1), "age_days must be a non-negative integer")
        self.assert_invalid(
            self._broken(freshness_limit_days=-3), "freshness_limit_days must be a non-negative integer"
        )

    def test_non_integer_day_counts_are_rejected(self) -> None:
        for value in (True, False, 116.0, "116", [116]):
            with self.subTest(value=value):
                self.assert_invalid(self._broken(age_days=value), "age_days must be a non-negative integer")
                self.assert_invalid(
                    self._broken(freshness_limit_days=value),
                    "freshness_limit_days must be a non-negative integer",
                )

    def test_unknown_reason_code_is_rejected(self) -> None:
        for value in ("too_old", "", "AGE_EXCEEDS_LIMIT", 1, ["age_exceeds_limit"]):
            with self.subTest(value=value):
                self.assert_invalid(self._broken(reason_code=value), "unsupported reason_code")

    def test_fields_on_non_stale_rows_are_rejected(self) -> None:
        payload = _payload()
        # Put valid-looking numbers on an OK row; counts stay consistent so the
        # freshness rule itself is what fails.
        _row(payload, "market").update(STALE_FRESHNESS)
        self.assert_invalid(payload, "market: freshness fields are only allowed on STALE rows")

    def test_age_not_exceeding_limit_is_rejected(self) -> None:
        for age, limit in ((3, 3), (2, 3), (0, 0)):
            with self.subTest(age=age, limit=limit):
                self.assert_invalid(
                    self._broken(age_days=age, freshness_limit_days=limit),
                    "age_days must exceed freshness_limit_days",
                )

    def test_error_names_the_offending_source(self) -> None:
        payload = _payload()
        _row(payload, "watchlist")["age_days"] = 1
        self.assert_invalid(payload, "watchlist: age_days must exceed freshness_limit_days")


if __name__ == "__main__":
    unittest.main()
