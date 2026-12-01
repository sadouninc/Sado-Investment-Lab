from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.expectation_revision import (
    ExpectationContractError,
    append_snapshot,
    latest_revision_view,
    load_history,
    primary_revision_view,
    revision_delta,
    revision_series,
    summarize_revision_direction,
    validate_snapshot,
)


def snapshot(*, as_of: str = "2026-08-01", value=300.0, expectation_type: str = "CONSENSUS", metric: str = "EPS", unit: str = "JPY", status: str = "OK", observed_at: str | None = None):
    return {
        "security_code": "7974",
        "target_fiscal_period": "FY2027",
        "as_of": as_of,
        "expectation_type": expectation_type,
        "metric": metric,
        "value": value,
        "unit": unit,
        "source_ref": "fixture://consensus",
        "source_authority": "SECONDARY" if expectation_type == "CONSENSUS" else "INTERNAL",
        "observed_at": observed_at or f"{as_of}T09:00:00+09:00",
        "coverage": {"analyst_count": 10, "dispersion": None, "status": status},
        "provenance": {"fixture": True},
    }


class ExpectationRevisionTests(unittest.TestCase):
    def test_identity_is_deterministic_and_separates_source_types(self):
        first = validate_snapshot(snapshot())
        second = validate_snapshot(snapshot())
        sado = validate_snapshot(snapshot(expectation_type="SADO_SCENARIO"))
        self.assertEqual(first["expectation_id"], second["expectation_id"])
        self.assertNotEqual(first["expectation_id"], sado["expectation_id"])

    def test_append_is_idempotent_and_conflicting_identity_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "expectations.jsonl"
            row = snapshot()
            self.assertEqual(append_snapshot(path, row), "INSERTED")
            self.assertEqual(append_snapshot(path, row), "UNCHANGED")
            conflict = snapshot(value=310.0)
            with self.assertRaises(ExpectationContractError):
                append_snapshot(path, conflict)
            self.assertEqual(len(load_history(path)), 1)

    def test_unavailable_is_not_zero_and_must_not_carry_value(self):
        unavailable = snapshot(value=None, status="UNAVAILABLE")
        validated = validate_snapshot(unavailable)
        self.assertIsNone(validated["value"])
        with self.assertRaises(ExpectationContractError):
            validate_snapshot(snapshot(value=0.0, status="UNAVAILABLE"))

    def test_available_snapshot_requires_value(self):
        with self.assertRaises(ExpectationContractError):
            validate_snapshot(snapshot(value=None, status="PARTIAL"))

    def test_revision_delta_requires_identical_basis(self):
        old = validate_snapshot(snapshot(as_of="2026-07-01", value=300))
        new = validate_snapshot(snapshot(as_of="2026-08-01", value=330))
        delta = revision_delta(old, new)
        self.assertEqual(delta["direction"], "UP")
        self.assertEqual(delta["pct"], 10.0)
        mismatched = validate_snapshot(snapshot(as_of="2026-08-01", value=330, unit="JPY_MN", metric="NET_INCOME"))
        with self.assertRaises(ExpectationContractError):
            revision_delta(old, mismatched)

    def test_revision_delta_non_finite_difference_is_unknown(self):
        old = validate_snapshot(snapshot(as_of="2026-07-01", value=10**308))
        new = validate_snapshot(snapshot(as_of="2026-08-01", value=-(10**308)))
        self.assertEqual(revision_delta(old, new), {"absolute": None, "pct": None, "direction": "UNKNOWN"})

    def test_revision_delta_non_finite_pct_is_none_and_keeps_direction(self):
        old = validate_snapshot(snapshot(as_of="2026-07-01", value=1e-300))
        new = validate_snapshot(snapshot(as_of="2026-08-01", value=1e10))
        delta = revision_delta(old, new)
        self.assertIsNone(delta["pct"])
        self.assertEqual(delta["direction"], "UP")
        self.assertEqual(delta["absolute"], 1e10)

    def test_revision_delta_unconvertible_value_is_contract_error(self):
        old = snapshot(as_of="2026-07-01", value=10**400)
        new = snapshot(as_of="2026-08-01", value=300)
        with self.assertRaises(ExpectationContractError):
            revision_delta(old, new)
        with self.assertRaises(ExpectationContractError):
            revision_delta(new, old)

    def test_summary_with_unknown_interval_is_unknown_not_mixed(self):
        rows = [
            validate_snapshot(snapshot(as_of="2026-06-01", value=300)),
            validate_snapshot(snapshot(as_of="2026-07-01", value=10**308)),
            validate_snapshot(snapshot(as_of="2026-08-01", value=-(10**308))),
        ]
        self.assertEqual(summarize_revision_direction(rows), "UNKNOWN")
        view = latest_revision_view(rows, template=rows[-1])
        self.assertEqual(view["direction"], "UNKNOWN")
        self.assertEqual(view["revision_since_previous"]["direction"], "UNKNOWN")

    def test_summary_without_unknown_interval_is_unchanged(self):
        up = [validate_snapshot(snapshot(as_of=d, value=v)) for d, v in (("2026-06-01", 280), ("2026-07-01", 300), ("2026-08-01", 300))]
        self.assertEqual(summarize_revision_direction(up), "UP")
        flat = [validate_snapshot(snapshot(as_of=d, value=300)) for d in ("2026-06-01", "2026-07-01")]
        self.assertEqual(summarize_revision_direction(flat), "FLAT")
        self.assertEqual(summarize_revision_direction(flat[:1]), "UNKNOWN")

    def test_revision_view_reports_mixed_and_no_fake_acceleration(self):
        rows = [
            validate_snapshot(snapshot(as_of="2026-06-01", value=280)),
            validate_snapshot(snapshot(as_of="2026-07-01", value=320)),
            validate_snapshot(snapshot(as_of="2026-08-01", value=310)),
        ]
        view = latest_revision_view(rows, template=rows[-1])
        self.assertEqual(view["direction"], "MIXED")
        self.assertIsNone(view["acceleration"])
        self.assertEqual(view["acceleration_status"], "NOT_IMPLEMENTED_V1")

    def test_consensus_company_guidance_and_sado_scenario_remain_separate_series(self):
        consensus = validate_snapshot(snapshot(value=340, expectation_type="CONSENSUS"))
        guidance = validate_snapshot(snapshot(value=330, expectation_type="COMPANY_GUIDANCE"))
        sado = validate_snapshot(snapshot(value=500, expectation_type="SADO_SCENARIO"))
        self.assertEqual(len({consensus["expectation_id"], guidance["expectation_id"], sado["expectation_id"]}), 3)

    def test_value_rejects_bool_numeric_string_nan_and_infinity(self):
        invalid_values = [True, False, "300", float("nan"), float("inf"), float("-inf")]
        for value in invalid_values:
            with self.subTest(value=value):
                with self.assertRaises(ExpectationContractError):
                    validate_snapshot(snapshot(value=value))

    # --- #1158: int too large for float is a contract error, not OverflowError ---
    def test_value_rejects_int_too_large_for_float_as_contract_error(self):
        for value in (10**400, -(10**400)):
            with self.subTest(value="+huge" if value > 0 else "-huge"):
                try:
                    validate_snapshot(snapshot(value=value))
                except ExpectationContractError:
                    pass
                except OverflowError as exc:  # pragma: no cover - regression guard
                    self.fail(f"OverflowError leaked: {exc}")
                else:
                    self.fail("huge int was accepted")

    def test_value_accepts_large_int_convertible_to_float(self):
        for value in (10**300, -(10**300)):
            with self.subTest(value="+large" if value > 0 else "-large"):
                self.assertEqual(validate_snapshot(snapshot(value=value))["value"], value)

    def test_observed_at_requires_timezone_aware_iso8601(self):
        with self.assertRaises(ExpectationContractError):
            validate_snapshot(snapshot(observed_at="2026-08-01T09:00:00"))
        with self.assertRaises(ExpectationContractError):
            validate_snapshot(snapshot(observed_at="not-a-datetime"))
        self.assertEqual(
            validate_snapshot(snapshot(observed_at="2026-08-01T00:00:00Z"))["observed_at"],
            "2026-08-01T00:00:00Z",
        )
        self.assertEqual(
            validate_snapshot(snapshot(observed_at="2026-08-01T09:00:00+09:00"))["observed_at"],
            "2026-08-01T09:00:00+09:00",
        )

    def test_unit_is_limited_to_canonical_enum(self):
        for unit in ("JPY", "JPY_MN", "%", "COUNT", "OTHER"):
            with self.subTest(unit=unit):
                self.assertEqual(validate_snapshot(snapshot(unit=unit))["unit"], unit)
        for unit in ("USD", "jpy", "", "UNKNOWN"):
            with self.subTest(unit=unit):
                with self.assertRaises(ExpectationContractError):
                    validate_snapshot(snapshot(unit=unit))


# --- #1064: primary_revision_view (additive; existing functions unchanged) ---


def primary(*, as_of: str = "2026-08-01", value=300.0, authority: str = "PRIMARY", status: str = "OK",
            observed_at: str | None = None, source_ref: str = "fixture://tdnet/guidance"):
    row = snapshot(as_of=as_of, value=value, expectation_type="COMPANY_GUIDANCE", status=status,
                   observed_at=observed_at)
    row["source_authority"] = authority
    row["source_ref"] = source_ref
    return row


class PrimaryRevisionViewTests(unittest.TestCase):
    def view(self, history, template=None):
        return primary_revision_view(history, template=template or primary())

    def test_compares_latest_two_primary_records_and_keeps_sources(self):
        rows = [primary(as_of="2026-05-01", value=280), primary(as_of="2026-08-01", value=330,
                source_ref="fixture://tdnet/revision"), primary(as_of="2026-07-01", value=300)]
        view = self.view(rows)
        self.assertEqual(view["status"], "OK")
        self.assertEqual(view["previous"]["as_of"], "2026-07-01")
        self.assertEqual(view["latest"]["as_of"], "2026-08-01")
        self.assertEqual(view["latest"]["source_ref"], "fixture://tdnet/revision")
        self.assertEqual(view["latest"]["source_authority"], "PRIMARY")
        self.assertEqual(view["previous"]["provenance"], {"fixture": True})
        self.assertEqual(view["revision_since_previous"], revision_delta(validate_snapshot(rows[2]),
                                                                         validate_snapshot(rows[1])))
        self.assertEqual(view["direction"], "UP")
        self.assertEqual(view["primary_observation_count"], 3)

    def test_confirmed_flat_is_distinct_from_unconfirmed(self):
        flat = self.view([primary(as_of="2026-07-01"), primary(as_of="2026-08-01")])
        self.assertEqual((flat["status"], flat["direction"]), ("OK", "FLAT"))
        one = self.view([primary()])
        self.assertEqual((one["status"], one["direction"]), ("UNAVAILABLE", "UNKNOWN"))
        self.assertIsNone(one["revision_since_previous"])
        self.assertEqual(one["latest"]["as_of"], "2026-08-01")
        none = self.view([])
        self.assertEqual((none["status"], none["primary_observation_count"]), ("UNAVAILABLE", 0))
        self.assertIsNone(none["latest"])

    def test_unavailable_value_is_not_compared(self):
        view = self.view([primary(as_of="2026-07-01"), primary(as_of="2026-08-01", value=None, status="UNAVAILABLE")])
        self.assertEqual(view["status"], "UNAVAILABLE")
        self.assertIsNone(view["revision_since_previous"])
        self.assertEqual(view["latest"]["coverage_status"], "UNAVAILABLE")

    def test_non_finite_difference_is_unknown_with_reason_and_sources(self):
        # #1164: both values exist but the difference overflows -> "compared, result unknown", not OK
        view = self.view([primary(as_of="2026-07-01", value=10**308),
                          primary(as_of="2026-08-01", value=-(10**308), source_ref="fixture://tdnet/revision")])
        self.assertEqual(view["status"], "UNKNOWN")
        self.assertEqual(len(view["reasons"]), 1)
        self.assertIn("finite", view["reasons"][0])
        self.assertEqual(view["direction"], "UNKNOWN")
        self.assertEqual(view["revision_since_previous"], {"absolute": None, "pct": None, "direction": "UNKNOWN"})
        self.assertEqual(view["previous"]["as_of"], "2026-07-01")
        self.assertEqual(view["previous"]["source_ref"], "fixture://tdnet/guidance")
        self.assertEqual(view["latest"]["as_of"], "2026-08-01")
        self.assertEqual(view["latest"]["source_ref"], "fixture://tdnet/revision")
        self.assertEqual(view["latest"]["source_authority"], "PRIMARY")

    def test_only_pct_non_finite_stays_ok(self):
        # absolute is finite, only pct overflows -> still a confirmed comparison
        view = self.view([primary(as_of="2026-07-01", value=1e-300), primary(as_of="2026-08-01", value=1e10)])
        self.assertEqual(view["status"], "OK")
        self.assertEqual(view["reasons"], [])
        self.assertEqual(view["direction"], "UP")
        self.assertIsNone(view["revision_since_previous"]["pct"])
        self.assertEqual(view["revision_since_previous"]["direction"], "UP")

    def test_secondary_and_internal_are_excluded_not_compared(self):
        rows = [primary(as_of="2026-07-01", value=300), primary(as_of="2026-08-01", value=400, authority="SECONDARY"),
                primary(as_of="2026-08-02", value=500, authority="INTERNAL")]
        view = self.view(rows)
        self.assertEqual(view["status"], "UNAVAILABLE")
        self.assertEqual(view["excluded"]["non_primary"], 2)
        self.assertEqual(view["latest"]["value"], 300)

    def test_other_series_are_ignored(self):
        consensus = snapshot(as_of="2026-07-15", value=999)
        consensus["source_authority"] = "PRIMARY"
        rows = [primary(as_of="2026-07-01"), consensus, primary(as_of="2026-08-01", value=310)]
        view = self.view(rows)
        self.assertEqual(view["primary_observation_count"], 2)
        self.assertEqual(view["excluded"]["non_primary"], 0)

    def test_conflicting_values_for_same_as_of_are_unknown(self):
        rows = [primary(as_of="2026-07-01"), primary(as_of="2026-08-01", value=330),
                primary(as_of="2026-08-01", value=340)]
        for ordered in (rows, list(reversed(rows))):
            view = self.view(ordered)
            self.assertEqual(view["status"], "UNKNOWN")
            self.assertIn("2026-08-01", view["reasons"][0])
            self.assertIsNone(view["revision_since_previous"])
            self.assertIsNone(view["latest"])
            self.assertIsNone(view["previous"])

    def test_identical_and_same_value_duplicates_collapse(self):
        rows = [primary(as_of="2026-07-01"), primary(as_of="2026-08-01", value=330), primary(as_of="2026-08-01", value=330),
                primary(as_of="2026-08-01", value=330, observed_at="2026-08-01T08:00:00+09:00",
                        source_ref="fixture://ir/earliest")]
        for ordered in (rows, list(reversed(rows))):
            view = self.view(ordered)
            self.assertEqual(view["status"], "OK")
            self.assertEqual(view["primary_observation_count"], 2)
            self.assertEqual(view["excluded"]["duplicates_collapsed"], 2)
            self.assertEqual(view["latest"]["source_ref"], "fixture://ir/earliest")

    def test_invalid_records_are_excluded_with_reasons(self):
        bad_value = primary(as_of="2026-07-15", value="300")
        missing = primary(as_of="2026-07-20")
        del missing["source_ref"]
        rows = [primary(as_of="2026-07-01"), bad_value, missing, None, primary(as_of="2026-08-01", value=10**400),
                primary(as_of="2026-08-01", value=330)]
        view = self.view(rows)
        self.assertEqual(view["status"], "OK")
        self.assertEqual([item["index"] for item in view["excluded"]["invalid"]], [1, 2, 3, 4])
        self.assertTrue(all(item["reason"] for item in view["excluded"]["invalid"]))
        self.assertEqual(view["latest"]["value"], 330)

    def test_huge_int_record_is_still_excluded_with_reason(self):  # #1158
        rows = [primary(as_of="2026-07-01"), primary(as_of="2026-08-01", value=10**400),
                primary(as_of="2026-08-01", value=330)]
        view = self.view(rows)
        self.assertEqual(view["status"], "OK")
        self.assertEqual([item["index"] for item in view["excluded"]["invalid"]], [1])
        self.assertTrue(view["excluded"]["invalid"][0]["reason"])
        self.assertEqual(view["latest"]["value"], 330)

    def test_invalid_arguments_raise_contract_error(self):
        for history, template in (("x", primary()), ([], None), ([], {"security_code": "7974"})):
            with self.subTest(history=history, template=template), self.assertRaises(ExpectationContractError):
                primary_revision_view(history, template=template if template is not None else "x")

    def test_existing_view_is_unchanged_and_inputs_not_mutated(self):
        rows = [primary(as_of="2026-07-01"), primary(as_of="2026-08-01", value=400, authority="SECONDARY")]
        before = [dict(r) for r in rows]
        validated = [validate_snapshot(r) for r in rows]
        legacy = latest_revision_view(validated, template=validated[0])
        self.assertEqual(legacy["observation_count"], 2)  # legacy view still mixes authorities
        self.assertEqual(self.view(rows)["primary_observation_count"], 1)
        self.assertEqual(rows, before)

    # --- Rei #1157 (7956f28) P2/P3 ---
    def test_basic_and_extended_as_of_forms_are_ordered_by_date(self):
        rows = [primary(as_of="2026-12-01", value=100), primary(as_of="20261101", value=120)]
        view = self.view(rows)
        self.assertEqual(view["previous"]["as_of"], "2026-11-01")
        self.assertEqual(view["previous"]["as_of_input"], "20261101")
        self.assertEqual(view["latest"]["as_of"], "2026-12-01")
        self.assertEqual(view["direction"], "DOWN")

    def test_same_as_of_in_both_forms_is_one_time_point(self):
        conflict = self.view([primary(as_of="2026-11-01", value=100), primary(as_of="20261101", value=120)])
        self.assertEqual(conflict["status"], "UNKNOWN")
        same = self.view([primary(as_of="2026-10-01"), primary(as_of="2026-11-01", value=100),
                          primary(as_of="20261101", value=100)])
        self.assertEqual((same["status"], same["primary_observation_count"]), ("OK", 2))

    def test_int_and_float_of_same_value_are_not_a_conflict(self):
        view = self.view([primary(as_of="2026-10-01", value=90), primary(as_of="2026-11-01", value=100),
                          primary(as_of="2026-11-01", value=100.0)])
        self.assertEqual(view["status"], "OK")
        self.assertEqual(view["excluded"]["duplicates_collapsed"], 1)


# --- #1162: revision_series orders by calendar date / actual instant, not by string ---


class RevisionSeriesOrderTests(unittest.TestCase):
    def test_mixed_as_of_forms_are_ordered_by_calendar_date(self):
        rows = [
            validate_snapshot(snapshot(as_of="2026-12-01", value=100, observed_at="2026-12-01T09:00:00+09:00")),
            validate_snapshot(snapshot(as_of="20261101", value=120, observed_at="2026-11-01T09:00:00+09:00")),
        ]
        view = latest_revision_view(rows, template=rows[0])
        self.assertEqual(view["previous"]["as_of"], "20261101")  # record content (input form) is unchanged
        self.assertEqual(view["latest"]["as_of"], "2026-12-01")
        self.assertEqual(view["revision_since_previous"]["direction"], "DOWN")
        self.assertEqual(view["direction"], "DOWN")
        series = revision_series(rows, template=rows[0])
        self.assertEqual(summarize_revision_direction(series), "DOWN")

    def test_same_as_of_with_mixed_timezones_is_ordered_by_actual_instant(self):
        # 2026-11-01T09:30+09:00 == 00:30Z, which is earlier than 01:00Z even though "+09:00" sorts after "Z" textually
        early = validate_snapshot(snapshot(as_of="2026-11-01", value=200, observed_at="2026-11-01T09:30:00+09:00"))
        late = validate_snapshot(snapshot(as_of="2026-11-01", value=210, observed_at="2026-11-01T01:00:00Z"))
        for history in ([early, late], [late, early]):
            with self.subTest(order=[r["observed_at"] for r in history]):
                series = revision_series(history, template=early)
                self.assertEqual([r["value"] for r in series], [200, 210])
                self.assertEqual(series[-1]["observed_at"], "2026-11-01T01:00:00Z")
                self.assertEqual(latest_revision_view(history, template=early)["direction"], "UP")

    def test_uniform_forms_keep_existing_order(self):
        rows = [validate_snapshot(snapshot(as_of=d, value=v)) for d, v in
                (("2026-08-01", 310), ("2026-06-01", 280), ("2026-07-01", 320))]
        series = revision_series(rows, template=rows[0])
        self.assertEqual([r["as_of"] for r in series], ["2026-06-01", "2026-07-01", "2026-08-01"])
        self.assertEqual(latest_revision_view(rows, template=rows[0])["direction"], "MIXED")

    def test_unparseable_as_of_or_observed_at_is_contract_error(self):
        base = validate_snapshot(snapshot(as_of="2026-08-01"))
        broken = [
            {**base, "as_of": "2026/08/02"},
            {**base, "as_of": None},
            {**base, "observed_at": "not-a-date"},
            {**base, "observed_at": "2026-08-02T09:00:00"},  # timezone-naive
            {k: v for k, v in base.items() if k != "observed_at"},
        ]
        for row in broken:
            with self.subTest(row={k: row.get(k) for k in ("as_of", "observed_at")}):
                with self.assertRaises(ExpectationContractError):
                    revision_series([base, row], template=base)
                with self.assertRaises(ExpectationContractError):
                    latest_revision_view([base, row], template=base)

    def test_rows_outside_the_series_are_not_parsed(self):
        base = validate_snapshot(snapshot(as_of="2026-08-01"))
        other = {**snapshot(as_of="bad", expectation_type="SADO_SCENARIO"), "observed_at": "bad"}
        self.assertEqual(revision_series([base, other], template=base), [base])



if __name__ == "__main__":
    unittest.main()
