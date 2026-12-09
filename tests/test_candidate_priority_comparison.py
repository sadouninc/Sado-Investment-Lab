from __future__ import annotations

import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.candidate_priority_comparison import (
    COVERAGE_BAND_BOUNDARY,
    ERROR_TEXT_LIMIT,
    compare_timepoints,
    coverage_band,
    filled_score,
    input_commits,
    low_coverage_in_top,
    main,
    mean_rank_shift,
    order_a,
    order_b,
    order_c,
    research_priority_ties,
    restore_inputs,
    restore_symlink_targets,
    run,
    shorten_error,
    signal_state_counts,
    spearman,
    symlink_target_paths,
    top_turnover,
)

WEIGHTS = {
    "investment_relevance": 0.30,
    "change_signal": 0.25,
    "research_gap": 0.20,
    "theme_relevance": 0.15,
    "valuation_interest": 0.10,
}
CONFIG = {"schema_version": 1, "freshness_days": 90, "major_change_threshold": 80, "weights": WEIGHTS}


def row(name: str, *, coverage: float, attractiveness: float | None, signals: dict | None = None, code: str | None = None) -> dict:
    full = {key: None for key in WEIGHTS}
    full.update(signals or {})
    return {
        "security_code": code,
        "company_name": name,
        "coverage": coverage,
        "attractiveness": attractiveness,
        "signals": full,
    }


class FilledScoreTest(unittest.TestCase):
    def test_b_fills_null_with_50_and_a_does_not(self) -> None:
        # One confirmed signal at 90: A (confirmed average) is 90, B fills the rest with 50.
        candidate = row("X", coverage=0.3, attractiveness=90.0, signals={"investment_relevance": 90.0})
        self.assertEqual(filled_score(candidate, WEIGHTS), round(90 * 0.30 + 50 * 0.70, 2))
        # A keeps the confirmed-only value and ranks it above a fully confirmed 80.
        other = row("Y", coverage=1.0, attractiveness=80.0, signals={key: 80.0 for key in WEIGHTS})
        self.assertEqual([item["company_name"] for item in order_a([other, candidate], WEIGHTS)], ["X", "Y"])
        self.assertEqual([item["company_name"] for item in order_b([candidate, other], WEIGHTS)], ["Y", "X"])

    def test_all_unknown_is_50_in_b_and_last_in_a(self) -> None:
        unknown = row("U", coverage=0.0, attractiveness=None)
        low = row("L", coverage=0.3, attractiveness=10.0, signals={"investment_relevance": 10.0})
        self.assertEqual(filled_score(unknown, WEIGHTS), 50.0)
        self.assertEqual([item["company_name"] for item in order_a([unknown, low], WEIGHTS)], ["L", "U"])
        self.assertEqual([item["company_name"] for item in order_b([low, unknown], WEIGHTS)], ["U", "L"])


class CoverageBandTest(unittest.TestCase):
    def test_boundary_is_fixed_at_half_and_half_is_upper(self) -> None:
        self.assertEqual(COVERAGE_BAND_BOUNDARY, 0.5)
        self.assertEqual(coverage_band(0.5), 0)
        self.assertEqual(coverage_band(0.4999), 1)
        self.assertEqual(coverage_band(1.0), 0)

    def test_c_puts_upper_band_first_then_attractiveness(self) -> None:
        high_low_cov = row("H", coverage=0.3, attractiveness=95.0, signals={"investment_relevance": 95.0})
        mid_boundary = row("M", coverage=0.5, attractiveness=40.0)
        top_full = row("T", coverage=1.0, attractiveness=60.0)
        ordered = order_c([high_low_cov, mid_boundary, top_full], WEIGHTS)
        self.assertEqual([item["company_name"] for item in ordered], ["T", "M", "H"])
        # A ignores coverage.
        self.assertEqual([item["company_name"] for item in order_a([mid_boundary, top_full, high_low_cov], WEIGHTS)], ["H", "T", "M"])


class MeasureTest(unittest.TestCase):
    def test_top_turnover_counts_new_entries_in_top_five(self) -> None:
        previous = ["a", "b", "c", "d", "e", "f"]
        current = ["a", "f", "b", "c", "g", "d"]
        self.assertEqual(top_turnover(previous, current), 2)  # f and g entered, d and e left
        self.assertEqual(top_turnover(previous, previous), 0)

    def test_low_coverage_in_top_counts_below_boundary_only(self) -> None:
        rows = [row(str(index), coverage=value, attractiveness=1.0) for index, value in enumerate([0.5, 0.49, 0.0, 1.0, 0.2, 0.1])]
        result = low_coverage_in_top(rows)
        self.assertEqual(result, {"top_size": 5, "count": 3, "ratio": 0.6})

    def test_spearman_and_rank_shift_use_common_candidates(self) -> None:
        self.assertEqual(spearman(["a", "b", "c"], ["a", "b", "c"]), 1.0)
        self.assertEqual(spearman(["a", "b", "c"], ["c", "b", "a"]), -1.0)
        self.assertEqual(spearman(["a", "b", "x"], ["b", "a", "y"]), -1.0)
        self.assertIsNone(spearman(["a"], ["a", "b"]))
        self.assertEqual(mean_rank_shift(["a", "b", "c"], ["b", "a", "c"]), round(2 / 3, 4))

    def test_unknown_and_not_applicable_are_counted_separately(self) -> None:
        rows = [
            row("A", coverage=0.3, attractiveness=70.0, signals={"investment_relevance": 70.0}),
            row("B", coverage=0.0, attractiveness=None),
        ]
        counts = signal_state_counts(rows, WEIGHTS)
        self.assertEqual(counts["confirmed"], 1)
        self.assertEqual(counts["unknown"], 9)
        self.assertEqual(counts["not_applicable"], 0)
        self.assertEqual(counts["candidates_all_unknown"], 1)

    def test_research_priority_ties(self) -> None:
        rows = [{"research_priority": 80.0}, {"research_priority": 80.0}, {"research_priority": 61.5}, {}]
        self.assertEqual(research_priority_ties(rows), {"most_common_value": 80.0, "count": 2, "candidates": 3})


def _point(as_of: str, orders: dict[str, list[str]]) -> dict:
    return {
        "as_of": as_of,
        "status": "OK",
        "result": {
            "methods": {
                name: {"order": order, "low_coverage_in_top": {"top_size": min(5, len(order)), "count": 0, "ratio": 0.0}}
                for name, order in orders.items()
            }
        },
    }


class CompareTimepointsTest(unittest.TestCase):
    def test_single_timepoint_is_not_comparable(self) -> None:
        result = compare_timepoints([_point("2026-12-01", {"A": ["a"], "B": ["a"], "C": ["a"]})])
        self.assertFalse(result["comparable"])
        self.assertEqual(result["pairs"], [])
        self.assertIsNone(result["summary"]["A"]["spearman_mean"])
        self.assertIsNone(result["summary"]["A"]["top_turnover_total"])
        self.assertTrue(any("比較不能" in note for note in result["notes"]))
        self.assertTrue(any("結論に使えない" in note for note in result["notes"]))

    def test_error_points_are_skipped_and_few_points_are_flagged(self) -> None:
        orders = {"A": ["a", "b"], "B": ["a", "b"], "C": ["b", "a"]}
        points = [
            _point("2026-12-01", orders),
            {"as_of": "2026-12-02", "status": "ERROR", "error": "x"},
            _point("2026-12-03", {"A": ["b", "a"], "B": ["a", "b"], "C": ["b", "a"]}),
        ]
        result = compare_timepoints(points)
        self.assertTrue(result["comparable"])
        self.assertEqual(result["usable_timepoints"], 2)
        self.assertEqual(len(result["pairs"]), 1)
        self.assertEqual(result["pairs"][0]["methods"]["A"]["spearman"], -1.0)
        self.assertEqual(result["pairs"][0]["methods"]["B"]["spearman"], 1.0)
        # C differs from A at the first point only; B differs at the last point only.
        self.assertEqual(result["timepoints_order_differs_from_a"], {"B": 1, "C": 1})
        self.assertFalse(any("比較不能" in note for note in result["notes"]))
        self.assertTrue(any("結論に使えない" in note for note in result["notes"]))


def _git(repo: Path, *args: str, extra_env: dict[str, str] | None = None) -> None:
    env = {
        **os.environ,
        **(extra_env or {}),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def _commit(repo: Path, stamp: str, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message, extra_env={"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})


class HistoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q")
        (self.repo / "data/config").mkdir(parents=True)
        (self.repo / "data/config/candidate-selector-v1.json").write_text(json.dumps(CONFIG), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_quant(self, rows: list[dict]) -> None:
        path = self.repo / "data/candidates/quant-valuation.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": 1, "candidates": [{"reason": "test", **item} for item in rows]}, ensure_ascii=False), encoding="utf-8")

    def test_one_point_per_jst_day_rebuilt_from_that_commit_only(self) -> None:
        self._write_quant([{"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 60}}])
        _commit(self.repo, "2026-12-01T10:00:00+09:00", "first")
        self._write_quant([{"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 70}}])
        _commit(self.repo, "2026-12-01T20:00:00+09:00", "same JST day")
        # 2026-12-02 00:30 JST is still 12-01 in UTC; the day is taken in JST.
        self._write_quant(
            [
                {"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 70}},
                {"security_code": "2222", "company_name": "Beta", "signals": {"investment_relevance": 90}},
            ]
        )
        _commit(self.repo, "2026-12-02T00:30:00+09:00", "second day")
        (self.repo / "README.md").write_text("not an input", encoding="utf-8")
        _commit(self.repo, "2026-12-03T10:00:00+09:00", "not an input")

        commits = input_commits(self.repo)
        self.assertEqual([item["as_of"] for item in commits], ["2026-12-01", "2026-12-02"])

        result = run(self.repo, self.repo / "data/config/candidate-selector-v1.json")
        first, second = result["timepoints"]
        self.assertEqual(first["status"], "OK")
        self.assertEqual(first["source_status"]["QUANT_VALUATION"]["status"], "OK")
        self.assertEqual(first["result"]["candidates"], 1)
        self.assertEqual(first["result"]["methods"]["A"]["top"][0]["attractiveness"], 70.0)
        self.assertEqual(second["result"]["candidates"], 2)
        self.assertEqual(second["result"]["methods"]["A"]["order"], ["code:2222", "code:1111"])
        self.assertEqual(second["result"]["signal_states"]["not_applicable"], 0)
        self.assertTrue(result["comparison"]["comparable"])
        self.assertEqual(result["comparison"]["pairs"][0]["methods"]["A"]["top_turnover"], 1)
        self.assertFalse(result["conditions"]["uses_future_returns"])

    def test_single_commit_history_is_not_comparable(self) -> None:
        self._write_quant([{"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 60}}])
        _commit(self.repo, "2026-12-01T10:00:00+09:00", "only")
        result = run(self.repo, self.repo / "data/config/candidate-selector-v1.json")
        self.assertEqual(len(result["timepoints"]), 1)
        self.assertFalse(result["comparison"]["comparable"])
        self.assertEqual(result["comparison"]["pairs"], [])

    def test_git_failure_at_one_point_is_recorded_and_other_points_are_kept(self) -> None:
        self._write_quant([{"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 60}}])
        _commit(self.repo, "2026-12-01T10:00:00+09:00", "first")
        self._write_quant([{"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 70}}])
        _commit(self.repo, "2026-12-02T10:00:00+09:00", "second")
        first_sha = input_commits(self.repo)[0]["commit"]
        real_restore = restore_inputs

        def failing_restore(repo: Path, commit: str, target: Path, *args: object) -> list[str]:
            if commit == first_sha:
                raise subprocess.CalledProcessError(128, ["git", "-C", str(repo), "archive", commit], stderr=b"fatal: boom")
            return real_restore(repo, commit, target)

        with mock.patch("scripts.candidate_priority_comparison.restore_inputs", side_effect=failing_restore):
            result = run(self.repo, self.repo / "data/config/candidate-selector-v1.json")
        first, second = result["timepoints"]
        self.assertEqual(first["status"], "ERROR")
        self.assertIn("fatal: boom", first["error"])
        self.assertEqual(second["status"], "OK")
        self.assertEqual(result["comparison"]["usable_timepoints"], 1)

    def test_symlink_targets_are_restored_from_the_same_commit(self) -> None:
        (self.repo / "docs").mkdir()
        (self.repo / "docs/note.md").write_text("# Gamma (3333)\n", encoding="utf-8")
        (self.repo / "03_Companies/AI").mkdir(parents=True)
        (self.repo / "03_Companies/AI/3333_Gamma.md").symlink_to("../../docs/note.md")
        _commit(self.repo, "2026-12-01T10:00:00+09:00", "link")
        sha = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        with tempfile.TemporaryDirectory() as out:
            target = Path(out)
            self.assertEqual(restore_inputs(self.repo, sha, target), ["03_Companies"])
            self.assertEqual(restore_symlink_targets(self.repo, sha, target), ["docs/note.md"])
            self.assertEqual((target / "03_Companies/AI/3333_Gamma.md").read_text(encoding="utf-8"), "# Gamma (3333)\n")

    def test_commit_that_changes_only_a_link_target_makes_a_time_point(self) -> None:
        (self.repo / "docs").mkdir()
        (self.repo / "docs/note.md").write_text("# Gamma (3333)\n", encoding="utf-8")
        (self.repo / "03_Companies/AI").mkdir(parents=True)
        (self.repo / "03_Companies/AI/3333_Gamma.md").symlink_to("../../docs/note.md")
        _commit(self.repo, "2026-12-01T10:00:00+09:00", "link")
        # Only the link target changes; nothing under 03_Companies does.
        (self.repo / "docs/note.md").write_text("# Gamma (3333)\nupdated\n", encoding="utf-8")
        _commit(self.repo, "2026-12-02T10:00:00+09:00", "target only")
        (self.repo / "docs/other.md").write_text("unrelated\n", encoding="utf-8")
        _commit(self.repo, "2026-12-03T10:00:00+09:00", "unrelated doc")

        self.assertEqual(symlink_target_paths(self.repo), ["docs/note.md"])
        self.assertEqual([item["as_of"] for item in input_commits(self.repo)], ["2026-12-01", "2026-12-02"])
        result = run(self.repo, self.repo / "data/config/candidate-selector-v1.json")
        self.assertEqual(result["conditions"]["symlink_targets_in_pathspec"], ["docs/note.md"])
        self.assertEqual([point["status"] for point in result["timepoints"]], ["OK", "OK"])
        # run() collects the targets once and uses the same list for selection and output.
        with mock.patch(
            "scripts.candidate_priority_comparison.symlink_target_paths", return_value=["docs/note.md"]
        ) as collect:
            run(self.repo, self.repo / "data/config/candidate-selector-v1.json")
        self.assertEqual(collect.call_count, 1)

    def test_link_targets_outside_the_repository_are_ignored(self) -> None:
        (self.repo / "03_Companies/AI").mkdir(parents=True)
        (self.repo / "03_Companies/AI/out.md").symlink_to("../../../outside.md")
        (self.repo / "03_Companies/AI/abs.md").symlink_to("/etc/hostname")
        _commit(self.repo, "2026-12-01T10:00:00+09:00", "links out")
        self.assertEqual(symlink_target_paths(self.repo), [])

    def test_long_error_text_is_cut_with_a_mark(self) -> None:
        self.assertEqual(shorten_error("short"), "short")
        text = "x" * (ERROR_TEXT_LIMIT + 50)
        cut = shorten_error(text)
        self.assertTrue(cut.startswith("x" * ERROR_TEXT_LIMIT))
        self.assertNotIn("x" * (ERROR_TEXT_LIMIT + 1), cut)
        self.assertIn(f"以下省略、全 {ERROR_TEXT_LIMIT + 50} 文字", cut)

    def test_long_error_at_a_time_point_is_cut(self) -> None:
        self._write_quant([{"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 60}}])
        _commit(self.repo, "2026-12-01T10:00:00+09:00", "first")

        def failing_restore(*args: object) -> list[str]:
            raise OSError("y" * 5000)

        with mock.patch("scripts.candidate_priority_comparison.restore_inputs", side_effect=failing_restore):
            result = run(self.repo, self.repo / "data/config/candidate-selector-v1.json")
        error = result["timepoints"][0]["error"]
        self.assertTrue(error.startswith("OSError: "))
        self.assertLess(len(error), ERROR_TEXT_LIMIT + 50)
        self.assertIn("以下省略", error)

    def test_tar_error_at_one_point_is_recorded_and_other_points_are_kept(self) -> None:
        self._write_quant([{"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 60}}])
        _commit(self.repo, "2026-12-01T10:00:00+09:00", "first")
        self._write_quant([{"security_code": "1111", "company_name": "Alpha", "signals": {"investment_relevance": 70}}])
        _commit(self.repo, "2026-12-02T10:00:00+09:00", "second")
        first_sha = input_commits(self.repo)[0]["commit"]
        real_restore = restore_inputs

        def failing_restore(repo: Path, commit: str, target: Path, *args: object) -> list[str]:
            if commit == first_sha:
                raise tarfile.OutsideDestinationError(tarfile.TarInfo("x"), "/outside")
            return real_restore(repo, commit, target)

        with mock.patch("scripts.candidate_priority_comparison.restore_inputs", side_effect=failing_restore):
            result = run(self.repo, self.repo / "data/config/candidate-selector-v1.json")
        first, second = result["timepoints"]
        self.assertEqual(first["status"], "ERROR")
        self.assertTrue(first["error"].startswith("OutsideDestinationError"))
        self.assertEqual(second["status"], "OK")


class OutputGuardTest(unittest.TestCase):
    def test_output_inside_data_is_refused_and_nothing_is_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            for output in (repo / "data/compare.json", repo / "data/sub/../x/compare.json", repo / "data"):
                with self.subTest(output=str(output)), mock.patch("scripts.candidate_priority_comparison.run") as run_mock:
                    with self.assertRaises(SystemExit) as caught, mock.patch("sys.stderr"):
                        main(["--repo", str(repo), "--output", str(output)])
                    self.assertEqual(caught.exception.code, 2)
                    run_mock.assert_not_called()
                    self.assertFalse((repo / "data").exists())

    def test_output_outside_data_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            output = Path(tmp) / "out/compare.json"
            with (
                mock.patch("scripts.candidate_priority_comparison._git", return_value="false\n"),
                mock.patch("scripts.candidate_priority_comparison.run", return_value={"ok": True}),
            ):
                self.assertEqual(main(["--repo", str(repo), "--output", str(output)]), 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"ok": True})


if __name__ == "__main__":
    unittest.main()
