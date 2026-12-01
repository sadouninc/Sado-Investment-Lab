from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from scripts.portfolio_state import PortfolioStateError
from scripts.position_snapshot_delta import (
    PositionSnapshotDeltaError,
    compute_position_snapshot_delta,
    main,
)

SCOPE = "synthetic scope: domestic listed equities"


def _snapshot(snapshot_id: str, as_of: str, positions: list, **extra) -> dict:
    payload = {
        "schema_version": 1,
        "snapshot_id": snapshot_id,
        "as_of": as_of,
        "verification_status": "VERIFIED",
        "verification_scope": SCOPE,
        "positions": positions,
    }
    payload.update(extra)
    return payload


def _pos(code: str, name: str, qty, position_type: str = "cash", account: str = "特定") -> dict:
    return {
        "security_code": code,
        "security_name": name,
        "position_type": position_type,
        "account_type": account,
        "quantity": qty,
    }


def _row(result: dict, code: str, position_type: str = "cash", account: str = "特定") -> dict:
    for row in result["changes"]:
        if (
            row["security_code"] == code
            and row["position_type"] == position_type
            and row["account_type"] == account
        ):
            return row
    raise AssertionError(f"row {code}/{position_type}/{account} not found")


class PositionSnapshotDeltaTest(unittest.TestCase):
    """Synthetic fixtures only (no real holdings)."""

    def setUp(self) -> None:
        self.previous = _snapshot(
            "verified-2026-01-09",
            "2026-01-09",
            [
                _pos("9001", "合成A", 100),
                _pos("9002", "合成B", 200),
                _pos("9003", "合成C", 300),
                _pos("9004", "合成D", 100, "margin_long"),
                _pos("9005", "合成E", 50),
            ],
        )
        self.current = _snapshot(
            "verified-2026-01-16",
            "2026-01-16",
            [
                _pos("9001", "合成A", 150),
                _pos("9002", "合成B", 100),
                _pos("9003", "合成C", 300),
                _pos("9004", "合成D", 100, "margin_long"),
                _pos("9006", "合成F", 10),
            ],
        )

    # --- normal -----------------------------------------------------------------

    def test_normal_delta_classifies_each_position(self) -> None:
        result = compute_position_snapshot_delta(self.previous, self.current)
        self.assertEqual(result["schema"], "position_snapshot_delta_v1")
        self.assertTrue(result["read_only"])
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["scope_status"], "MATCHED")
        self.assertTrue(result["presence_verifiable"])
        a = _row(result, "9001")
        self.assertEqual((a["status"], a["previous_quantity"], a["current_quantity"], a["quantity_delta"]),
                         ("INCREASED", 100, 150, 50))
        b = _row(result, "9002")
        self.assertEqual((b["status"], b["quantity_delta"]), ("DECREASED", -100))
        self.assertEqual(_row(result, "9003")["status"], "UNCHANGED")
        self.assertEqual(_row(result, "9003")["quantity_delta"], 0)
        self.assertEqual(_row(result, "9004", "margin_long")["status"], "UNCHANGED")
        self.assertEqual(result["counts"], {
            "INCREASED": 1, "DECREASED": 1, "UNCHANGED": 2,
            "ADDED": 1, "REMOVED": 1, "UNKNOWN": 0,
        })
        self.assertEqual(result["previous"]["as_of"], "2026-01-09")
        self.assertEqual(result["current"]["snapshot_id"], "verified-2026-01-16")

    def test_removed_and_added_carry_no_inferred_quantity_change(self) -> None:
        result = compute_position_snapshot_delta(self.previous, self.current)
        removed = _row(result, "9005")
        self.assertEqual(removed["status"], "REMOVED")
        self.assertEqual(removed["previous_quantity"], 50)
        self.assertIsNone(removed["current_quantity"])
        self.assertIsNone(removed["quantity_delta"])
        added = _row(result, "9006")
        self.assertEqual(added["status"], "ADDED")
        self.assertIsNone(added["previous_quantity"])
        self.assertEqual(added["current_quantity"], 10)
        self.assertIsNone(added["quantity_delta"])
        self.assertNotIn("SOLD", json.dumps(result))

    def test_inputs_are_not_mutated(self) -> None:
        before = (copy.deepcopy(self.previous), copy.deepcopy(self.current))
        compute_position_snapshot_delta(self.previous, self.current)
        self.assertEqual((self.previous, self.current), before)

    # --- missing ----------------------------------------------------------------

    def test_missing_positions_list_is_not_an_empty_portfolio(self) -> None:
        del self.current["positions"]
        with self.assertRaises(PositionSnapshotDeltaError):
            compute_position_snapshot_delta(self.previous, self.current)

    def test_invalid_quantity_is_unknown_not_removed(self) -> None:
        self.current["positions"][1]["quantity"] = None
        result = compute_position_snapshot_delta(self.previous, self.current)
        b = _row(result, "9002")
        self.assertEqual(b["status"], "UNKNOWN")
        self.assertEqual(b["unknown_reasons"], ["invalid_quantity"])
        self.assertEqual(b["previous_quantity"], 200)
        self.assertIsNone(b["current_quantity"])
        self.assertIsNone(b["quantity_delta"])
        self.assertEqual(result["status"], "PARTIAL")
        # Other positions are still compared.
        self.assertEqual(_row(result, "9001")["status"], "INCREASED")
        self.assertEqual(_row(result, "9005")["status"], "REMOVED")

    def test_zero_or_negative_quantity_is_unknown(self) -> None:
        self.current["positions"][0]["quantity"] = 0
        self.current["positions"][1]["quantity"] = -5
        result = compute_position_snapshot_delta(self.previous, self.current)
        self.assertEqual(_row(result, "9001")["unknown_reasons"], ["invalid_quantity"])
        self.assertEqual(_row(result, "9002")["unknown_reasons"], ["invalid_quantity"])

    def test_non_finite_quantity_is_row_unknown_not_a_crash(self) -> None:
        values = ("NaN", "sNaN", "Infinity", "-Infinity", float("nan"), float("inf"))
        for side in ("previous", "current", "both"):
            for bad in values:
                with self.subTest(side=side, value=bad):
                    prev, curr = copy.deepcopy(self.previous), copy.deepcopy(self.current)
                    if side in ("previous", "both"):
                        prev["positions"][1]["quantity"] = bad
                    if side in ("current", "both"):
                        curr["positions"][1]["quantity"] = bad
                    result = compute_position_snapshot_delta(prev, curr)
                    b = _row(result, "9002")
                    self.assertEqual(b["status"], "UNKNOWN")
                    self.assertEqual(b["unknown_reasons"], ["invalid_quantity"])
                    self.assertIsNone(b["quantity_delta"])
                    self.assertEqual(result["status"], "PARTIAL")
                    self.assertEqual(_row(result, "9001")["quantity_delta"], 50)
                    self.assertEqual(_row(result, "9005")["status"], "REMOVED")
                    json.dumps(result, allow_nan=False)

    def test_non_finite_quantity_on_one_side_only_positions(self) -> None:
        for bad in ("Infinity", "NaN", float("inf")):
            with self.subTest(value=bad):
                curr = copy.deepcopy(self.current)
                curr["positions"][4]["quantity"] = bad  # 9006, current only
                prev = copy.deepcopy(self.previous)
                prev["positions"][4]["quantity"] = bad  # 9005, previous only
                result = compute_position_snapshot_delta(prev, curr)
                for code in ("9005", "9006"):
                    row = _row(result, code)
                    self.assertEqual(row["status"], "UNKNOWN")
                    self.assertEqual(row["unknown_reasons"], ["invalid_quantity"])

    def test_cli_handles_json_nan_literal_as_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prev_path = Path(tmp, "prev.json")
            curr_path = Path(tmp, "curr.json")
            prev_path.write_text(json.dumps(self.previous, ensure_ascii=False), encoding="utf-8")
            curr = copy.deepcopy(self.current)
            curr["positions"][1]["quantity"] = float("nan")
            curr_path.write_text(json.dumps(curr, ensure_ascii=False), encoding="utf-8")
            self.assertIn("NaN", curr_path.read_text(encoding="utf-8"))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["--previous", str(prev_path), "--current", str(curr_path)]), 0)
            self.assertEqual(json.loads(out.getvalue())["counts"]["UNKNOWN"], 1)

    def test_missing_scope_makes_presence_unknown(self) -> None:
        del self.previous["verification_scope"]
        result = compute_position_snapshot_delta(self.previous, self.current)
        self.assertEqual(result["scope_status"], "UNKNOWN")
        self.assertFalse(result["presence_verifiable"])
        for code in ("9005", "9006"):
            row = _row(result, code)
            self.assertEqual(row["status"], "UNKNOWN")
            self.assertEqual(row["unknown_reasons"], ["verification_scope_unknown"])
        # Positions present on both sides keep a measured delta.
        self.assertEqual(_row(result, "9001")["quantity_delta"], 50)
        self.assertEqual(result["status"], "PARTIAL")

    def test_unknown_scope_is_never_complete_even_without_presence_changes(self) -> None:
        prev = _snapshot("p", "2026-01-09", [_pos("9001", "合成A", 100)])
        curr = _snapshot("c", "2026-01-16", [_pos("9001", "合成A", 120)])
        del curr["verification_scope"]
        result = compute_position_snapshot_delta(prev, curr)
        self.assertEqual(result["counts"]["UNKNOWN"], 0)
        self.assertFalse(result["presence_verifiable"])
        self.assertEqual(result["status"], "PARTIAL")

    def test_unidentified_row_makes_presence_unknown(self) -> None:
        self.current["positions"].append({"security_code": "9007", "position_type": "cash", "quantity": 1})
        self.current["positions"].append("not-a-row")
        result = compute_position_snapshot_delta(self.previous, self.current)
        self.assertFalse(result["presence_verifiable"])
        self.assertEqual(result["current"]["unidentified_row_count"], 2)
        self.assertEqual([r["index"] for r in result["unidentified_rows"]], [5, 6])
        removed = _row(result, "9005")
        self.assertEqual(removed["status"], "UNKNOWN")
        self.assertEqual(removed["unknown_reasons"], ["unidentified_rows"])
        self.assertEqual(result["status"], "PARTIAL")

    # --- contradictory ----------------------------------------------------------

    def test_duplicate_rows_are_unknown(self) -> None:
        self.current["positions"].append(_pos("9001", "合成A", 999))
        result = compute_position_snapshot_delta(self.previous, self.current)
        a = _row(result, "9001")
        self.assertEqual(a["status"], "UNKNOWN")
        self.assertEqual(a["unknown_reasons"], ["duplicate_rows"])
        self.assertIsNone(a["previous_quantity"])
        self.assertIsNone(a["current_quantity"])

    def test_different_explicit_scope_is_rejected(self) -> None:
        self.current["verification_scope"] = "another account"
        with self.assertRaises(PositionSnapshotDeltaError):
            compute_position_snapshot_delta(self.previous, self.current)

    def test_name_disagreement_for_same_code_is_unknown(self) -> None:
        self.current["positions"][2]["security_name"] = "合成C（新社名）"
        result = compute_position_snapshot_delta(self.previous, self.current)
        rows = [r for r in result["changes"] if r["security_code"] == "9003"]
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["status"], "UNKNOWN")
            self.assertEqual(row["unknown_reasons"], ["security_name_differs"])

    def test_non_verified_snapshot_is_rejected(self) -> None:
        for status in ("PROVISIONAL", "MISMATCH", None):
            current = dict(self.current, verification_status=status)
            with self.subTest(status=status), self.assertRaises(PositionSnapshotDeltaError):
                compute_position_snapshot_delta(self.previous, current)

    def test_unknown_position_type_does_not_crash_and_blocks_presence(self) -> None:
        self.current["positions"][0]["position_type"] = "fund"
        result = compute_position_snapshot_delta(self.previous, self.current)
        self.assertFalse(result["presence_verifiable"])
        self.assertEqual(_row(result, "9001")["status"], "UNKNOWN")

    # --- boundary ---------------------------------------------------------------

    def test_order_and_dates_are_enforced(self) -> None:
        with self.assertRaises(PositionSnapshotDeltaError):
            compute_position_snapshot_delta(self.current, self.previous)
        same_day = dict(self.current, as_of="2026-01-09")
        with self.assertRaises(PositionSnapshotDeltaError):
            compute_position_snapshot_delta(self.previous, same_day)
        for bad in ("20260116", "2026/01/16", "2026-02-30", "2026-W03-5", None):
            with self.subTest(as_of=bad), self.assertRaises(PositionSnapshotDeltaError):
                compute_position_snapshot_delta(self.previous, dict(self.current, as_of=bad))

    def test_same_snapshot_id_is_rejected(self) -> None:
        with self.assertRaises(PositionSnapshotDeltaError):
            compute_position_snapshot_delta(
                self.previous, dict(self.current, snapshot_id=self.previous["snapshot_id"])
            )

    def test_errors_are_portfolio_state_errors(self) -> None:
        self.assertTrue(issubclass(PositionSnapshotDeltaError, PortfolioStateError))
        with self.assertRaises(PositionSnapshotDeltaError):
            compute_position_snapshot_delta([], self.current)

    def test_empty_verified_snapshots(self) -> None:
        prev = _snapshot("verified-2026-01-09", "2026-01-09", [])
        curr = _snapshot("verified-2026-01-16", "2026-01-16", [])
        result = compute_position_snapshot_delta(prev, curr)
        self.assertEqual(result["changes"], [])
        self.assertEqual(result["status"], "COMPLETE")

    def test_account_and_position_type_are_separate_positions(self) -> None:
        prev = _snapshot("p", "2026-01-09", [_pos("9001", "合成A", 100, account="特定")])
        curr = _snapshot("c", "2026-01-16", [
            _pos("9001", "合成A", 100, account="NISA"),
            _pos("9001", "合成A", 100, "margin_long", account="特定"),
        ])
        result = compute_position_snapshot_delta(prev, curr)
        self.assertEqual(_row(result, "9001", account="特定")["status"], "REMOVED")
        self.assertEqual(_row(result, "9001", account="NISA")["status"], "ADDED")
        self.assertEqual(_row(result, "9001", "margin_long")["status"], "ADDED")

    def test_fractional_quantities_are_exact(self) -> None:
        prev = _snapshot("p", "2026-01-09", [_pos("9001", "合成A", "0.1")])
        curr = _snapshot("c", "2026-01-16", [_pos("9001", "合成A", "0.3")])
        row = _row(compute_position_snapshot_delta(prev, curr), "9001")
        self.assertEqual((row["previous_quantity"], row["current_quantity"], row["quantity_delta"]),
                         ("0.1", "0.3", "0.2"))

    def test_uses_canonical_portfolio_state_row_contract(self) -> None:
        import scripts.portfolio_state as portfolio_state
        import scripts.position_snapshot_delta as delta_module

        self.assertIs(delta_module._key, portfolio_state._key)
        self.assertIs(delta_module._quantity, portfolio_state._quantity)
        key = portfolio_state._key(_pos("9001", "合成A", 1, account="NISA"))
        self.assertEqual((key.security_code, key.position_type, key.account_type), ("9001", "cash", "NISA"))

    # --- CLI --------------------------------------------------------------------

    def test_cli_reads_files_and_prints_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prev_path = Path(tmp, "prev.json")
            curr_path = Path(tmp, "curr.json")
            prev_path.write_text(json.dumps(self.previous, ensure_ascii=False), encoding="utf-8")
            curr_path.write_text(json.dumps(self.current, ensure_ascii=False), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = main(["--previous", str(prev_path), "--current", str(curr_path)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["counts"]["ADDED"], 1)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["curr.json", "prev.json"])

            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main(["--previous", str(curr_path), "--current", str(prev_path)])
            self.assertEqual(code, 2)
            self.assertIn("must be after previous", err.getvalue())

            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["--previous", str(Path(tmp, "missing.json")), "--current", str(curr_path)]), 2)


class ExtremeQuantityRowTest(unittest.TestCase):
    """#1174: extreme quantities become row-level invalid; other rows keep their results."""

    def test_extreme_quantities_are_row_invalid_and_output_is_json_safe(self) -> None:
        for bad in ("1e9999999", "1e5000", "1e400", "NaN", "Infinity", "1." + "1" * 28):
            with self.subTest(bad=bad):
                previous = _snapshot("verified-2026-01-09", "2026-01-09",
                                     [_pos("9001", "合成A", 100), _pos("9002", "合成B", 200)])
                current = _snapshot("verified-2026-01-16", "2026-01-16",
                                    [_pos("9001", "合成A", bad), _pos("9002", "合成B", 250)])
                result = compute_position_snapshot_delta(previous, current)
                self.assertEqual(_row(result, "9001")["unknown_reasons"], ["invalid_quantity"])
                other = _row(result, "9002")
                self.assertEqual(other["unknown_reasons"], [])
                self.assertEqual(other["current_quantity"], 250)
                json.dumps(result, allow_nan=False)


class TinyQuantityRowTest(unittest.TestCase):
    """#1179: tiny non-zero quantities become row-level invalid; other rows keep their results."""

    def test_tiny_quantities_are_row_invalid_and_output_is_json_safe(self) -> None:
        for bad in ("1e-9999999", "1e-500", "1e-13"):
            with self.subTest(bad=bad):
                previous = _snapshot("verified-2026-01-09", "2026-01-09",
                                     [_pos("9001", "合成A", 100), _pos("9002", "合成B", 200)])
                current = _snapshot("verified-2026-01-16", "2026-01-16",
                                    [_pos("9001", "合成A", bad), _pos("9002", "合成B", 250)])
                result = compute_position_snapshot_delta(previous, current)
                self.assertEqual(_row(result, "9001")["unknown_reasons"], ["invalid_quantity"])
                self.assertEqual(_row(result, "9002")["unknown_reasons"], [])
                self.assertEqual(_row(result, "9002")["current_quantity"], 250)
                json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
