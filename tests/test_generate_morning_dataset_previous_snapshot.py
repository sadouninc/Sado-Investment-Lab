"""#1143 slice A: previous-day snapshot in the Morning dataset -> Home focus delta.

The generator embeds a summary of the dataset it is about to overwrite as
``previous_snapshot``; the Pages build feeds it to the existing read models
(#1043 delta -> #1044 persistence -> #1114 cockpit read model) unchanged.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import generate_morning_dataset as gen  # noqa: E402
from scripts.morning_dataset.generator import write_dataset  # noqa: E402
from scripts.morning_dataset.validator import MorningDatasetValidationError  # noqa: E402


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


preflight = _load("build_risk_preflight_1143", ".github/pages/build_risk_preflight.py")
home_focus = _load("home_focus_1143", ".github/pages/enrich_home_focus.py")


def row(code, name, *, researched="2026-11-25", status="CURRENT", rank=1, factor="backlog"):
    return {
        "security_code": code,
        "company_name": name,
        "status": status,
        "rank": rank,
        "total_priority": 0.9,
        "last_researched_at": researched,
        "selection_reason": "not copied into the snapshot",
        "reasons": [{"factor_type": "order", "factor_key": factor, "source_reference": f"03_Companies/{code}.md"}],
    }


DAY1 = [row("6622", "ダイヘン"), row("5805", "SWCC", rank=2)]
DAY2 = [row("6622", "ダイヘン"), row("6504", "富士電機", researched="2026-11-28", rank=2)]


def generate(output: Path, as_of: str, candidates: list, tmp: Path) -> dict:
    source = tmp / f"candidates-{as_of}.json"
    source.write_text(json.dumps(candidates, ensure_ascii=False), encoding="utf-8")
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "generate_morning_dataset.py"),
         "--as-of", as_of, "--candidates", str(source), "--output", str(output)],
        check=True, capture_output=True, text=True, cwd=ROOT,
    )
    return json.loads(output.read_text(encoding="utf-8"))


def rendered_delta(dataset: dict) -> str:
    model = preflight.build_home_focus_read_model(dataset)
    return home_focus.render_focus_delta(model, dataset_as_of=dataset.get("as_of"))


def existing(as_of="2026-11-27", candidates=None, status="OK"):
    return {
        "as_of": as_of,
        "generated_at": f"{as_of}T08:00:00+09:00",
        "source_status": [
            {"name": "market", "status": "OK", "as_of": as_of, "reason": None},
            {"name": "candidates", "status": status, "as_of": as_of, "reason": None,
             "source_reference": "data/generated/public/candidate-selector.json"},
        ],
        "candidates": copy.deepcopy(DAY1 if candidates is None else candidates),
        "portfolio": {"positions": [{"code": "6622", "quantity": 100}]},
        "previous_snapshot": {"as_of": "2026-11-20", "candidates": []},
    }


class BuildPreviousSnapshotTest(unittest.TestCase):
    target = date(2026, 11, 30)

    def test_earlier_dataset_is_embedded_with_only_delta_fields(self):
        snapshot, status = gen.build_previous_snapshot(existing(), target_date=self.target)
        self.assertEqual(status, "OK")
        self.assertEqual(snapshot["as_of"], "2026-11-27")
        self.assertEqual(snapshot["generated_at"], "2026-11-27T08:00:00+09:00")
        self.assertEqual([s["name"] for s in snapshot["source_status"]], ["candidates"])
        self.assertEqual(set(snapshot["source_status"][0]), {"name", "status", "as_of", "reason"})
        self.assertEqual(set(snapshot), {"as_of", "generated_at", "source_status", "candidates"})
        for item in snapshot["candidates"]:
            self.assertEqual(set(item), set(gen.PREVIOUS_SNAPSHOT_CANDIDATE_KEYS))
        # no chaining, no non-candidate payloads
        self.assertNotIn("previous_snapshot", snapshot)
        self.assertNotIn("portfolio", snapshot)

    def test_same_day_future_and_broken_files_are_not_embedded(self):
        cases = {
            "SAME_DAY": existing(as_of="2026-11-30"),
            "INVALID": existing(as_of="2026-12-01"),
        }
        for expected, payload in cases.items():
            self.assertEqual(gen.build_previous_snapshot(payload, target_date=self.target), (None, expected))
        broken = [None, [], "x", {"as_of": None}, {"as_of": "2026-11-27T00:00:00"},
                  {"as_of": "2026-02-30"}, {"as_of": "2026-11-27", "candidates": None, "source_status": []},
                  {"as_of": "2026-11-27", "candidates": [], "source_status": None}]
        for payload in broken:
            self.assertEqual(gen.build_previous_snapshot(payload, target_date=self.target), (None, "INVALID"))

    def test_rows_are_copied_verbatim_and_malformed_rows_kept(self):
        stale = row("6622", "ダイヘン", status="STALE")
        payload = existing(candidates=[stale, "garbage", {"company_name": "コードなし"}])
        snapshot, status = gen.build_previous_snapshot(payload, target_date=self.target)
        self.assertEqual(status, "OK")
        self.assertEqual(snapshot["candidates"][0]["status"], "STALE")  # #949: never upgraded
        self.assertEqual(snapshot["candidates"][1], "garbage")  # absence is never proven by dropping it
        self.assertEqual(snapshot["candidates"][2], {"company_name": "コードなし"})

    def test_input_is_not_mutated(self):
        payload = existing()
        before = copy.deepcopy(payload)
        gen.build_previous_snapshot(payload, target_date=self.target)
        self.assertEqual(payload, before)

    def test_attach_records_missing_and_unreadable_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "morning-dataset.json"
            dataset = gen.attach_previous_snapshot({}, out, target_date=self.target)
            self.assertEqual((dataset["previous_snapshot"], dataset["previous_snapshot_status"]), (None, "MISSING"))
            out.write_text("{not json", encoding="utf-8")
            dataset = gen.attach_previous_snapshot({}, out, target_date=self.target)
            self.assertEqual((dataset["previous_snapshot"], dataset["previous_snapshot_status"]), (None, "INVALID"))


class TwoDayGenerationTest(unittest.TestCase):
    def test_second_day_has_previous_snapshot_and_real_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "morning-dataset.json"
            first = generate(out, "2026-11-27", DAY1, tmp_path)
            self.assertEqual(first["previous_snapshot_status"], "MISSING")
            self.assertIsNone(first["previous_snapshot"])
            second = generate(out, "2026-11-30", DAY2, tmp_path)
        self.assertEqual(second["previous_snapshot_status"], "OK")
        self.assertEqual(second["previous_snapshot"]["as_of"], "2026-11-27")
        self.assertEqual(second["previous_snapshot"]["candidates"][1]["security_code"], "5805")

        model = preflight.build_home_focus_read_model(second)
        self.assertEqual(model["delta"]["counts"],
                         {"ADDED": 1, "REMOVED": 1, "CONTINUED": 1, "EVIDENCE_CHANGED": 0, "UNKNOWN": 0})
        rendered = rendered_delta(second)
        self.assertIn("確認済み / OK", rendered)
        self.assertIn("新規 1件 / 継続 1件 / 根拠更新 0件 / 除外 1件 / 分類未確認 0件", rendered)
        self.assertIn(
            '観測日: <span class="home-focus-date" style="display:inline-block;">2026-11-30</span>'
            ' / 前日: <span class="home-focus-date" style="display:inline-block;">2026-11-27</span>',
            rendered)
        self.assertIn("富士電機（6504）", rendered)
        self.assertIn("ダイヘン（6622）", rendered)
        self.assertIn("SWCC（5805）", rendered)
        self.assertNotIn("未確認 / UNKNOWN", rendered)

    def test_same_day_regeneration_keeps_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out = tmp_path / "morning-dataset.json"
            generate(out, "2026-11-30", DAY1, tmp_path)
            again = generate(out, "2026-11-30", DAY2, tmp_path)
        self.assertEqual(again["previous_snapshot_status"], "SAME_DAY")
        rendered = rendered_delta(again)
        self.assertIn("未確認 / UNKNOWN", rendered)
        self.assertIn("PREVIOUS_SNAPSHOT_SAME_DAY", rendered)
        self.assertNotIn("確認済み・候補0件", rendered)


class HomeDeltaFailClosedTest(unittest.TestCase):
    def current(self, **extra):
        dataset = {
            "as_of": "2026-11-30",
            "source_status": [{"name": "candidates", "status": "OK", "as_of": "2026-11-30"}],
            "candidates": copy.deepcopy(DAY2),
        }
        dataset.update(extra)
        return dataset

    def test_missing_invalid_same_day_are_unknown_not_zero(self):
        for status in ("MISSING", "INVALID", "SAME_DAY", None):
            dataset = self.current(previous_snapshot=None, previous_snapshot_status=status)
            rendered = rendered_delta(dataset)
            self.assertIn("未確認 / UNKNOWN", rendered)
            self.assertIn("件数は表示しません（0件ではありません）", rendered)
            self.assertNotIn("確認済み・候補0件", rendered)
            self.assertNotIn("新規 / ADDED", rendered)
        # an OK status without a usable snapshot is treated as INVALID
        rendered = rendered_delta(self.current(previous_snapshot="x", previous_snapshot_status="OK"))
        self.assertIn("PREVIOUS_SNAPSHOT_INVALID", rendered)
        self.assertIsNone(preflight.build_home_focus_read_model(None))

    def test_empty_on_both_days_is_unknown_not_confirmed_zero(self):
        # no verified focus on either day: #1043 reports UNKNOWN, never zero
        previous = {"as_of": "2026-11-27", "source_status": [{"name": "candidates", "status": "OK"}],
                    "candidates": []}
        dataset = self.current(candidates=[], previous_snapshot=previous, previous_snapshot_status="OK")
        rendered = rendered_delta(dataset)
        self.assertIn("未確認 / UNKNOWN", rendered)
        self.assertNotIn("確認済み・候補0件", rendered)

    def test_stale_previous_rows_are_not_upgraded_issue_949(self):
        stale_prev = [row("6622", "ダイヘン", status="STALE"), row("5805", "SWCC", status="STALE", rank=2)]
        previous = {"as_of": "2026-11-27",
                    "source_status": [{"name": "candidates", "status": "OK", "as_of": "2026-11-27"}],
                    "candidates": stale_prev}
        rendered = rendered_delta(self.current(previous_snapshot=previous, previous_snapshot_status="OK"))
        self.assertIn("未確認 / UNKNOWN", rendered)
        self.assertIn("SNAPSHOT_NOT_VERIFIED", rendered)
        self.assertNotIn("除外 / REMOVED", rendered)

    def test_current_dataset_is_not_mutated(self):
        dataset = self.current(previous_snapshot={"as_of": "2026-11-27", "source_status": [], "candidates": []},
                               previous_snapshot_status="OK")
        before = copy.deepcopy(dataset)
        preflight.build_home_focus_read_model(dataset)
        self.assertEqual(dataset, before)


class OverwriteRegressionTest(unittest.TestCase):
    def test_invalid_new_dataset_does_not_overwrite_previous_file_issue_680(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "morning-dataset.json"
            original = json.dumps(existing(), ensure_ascii=False)
            out.write_text(original, encoding="utf-8")
            broken = gen.attach_previous_snapshot({"as_of": "2026-11-30"}, out, target_date=date(2026, 11, 30))
            self.assertEqual(broken["previous_snapshot_status"], "OK")
            with self.assertRaises(MorningDatasetValidationError):
                write_dataset(broken, out)
            self.assertEqual(out.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
