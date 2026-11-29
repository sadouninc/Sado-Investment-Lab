import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.provider_rollout_evidence import STATUS_COMPLETE, STATUS_HOLD, build_report, main

ROOT = Path(__file__).resolve().parents[1]


def sha(ch):
    return ch * 40


TARGET_HEAD = sha("a")
DEP_HEAD = sha("b")
DEP_MERGE = sha("c")
BASE = sha("d")


def snapshot():
    return {
        "target": {"pr": 20, "head_sha": TARGET_HEAD},
        "dependencies": [{"pr": 10, "provider": "events"}],
        "prs": [
            {"number": 10, "state": "closed", "merged": True, "head_sha": DEP_HEAD, "merge_commit_sha": DEP_MERGE},
            {"number": 20, "state": "open", "merged": False, "head_sha": TARGET_HEAD},
        ],
        "ci": {
            "head_sha": TARGET_HEAD,
            "required_checks": ["build", "preflight"],
            "checks": [
                {"name": "build", "conclusion": "success"},
                {"name": "preflight", "conclusion": "success"},
                {"name": "deploy", "conclusion": "skipped"},
            ],
        },
        "integration": {
            "base_sha": BASE,
            "refs": [{"pr": 10, "sha": DEP_MERGE}, {"pr": 20, "sha": TARGET_HEAD}],
            "passed": 9,
            "failed": 0,
            "errors": 0,
        },
    }


def codes(report):
    return {r["code"] for r in report["hold_reasons"]}


def test_complete_evidence():
    r = build_report(snapshot())
    assert r["status"] == STATUS_COMPLETE, r["hold_reasons"]
    assert r["hold_reasons"] == []
    assert r["merge_authorized"] is False
    assert r["dependencies"] == [{"pr": 10, "provider": "events", "merged": True, "merge_commit_sha": DEP_MERGE}]
    assert any("not a review" in limit for limit in r["evidence_limits"])


def test_dependency_final_head_is_accepted_in_integration():
    s = snapshot()
    s["integration"]["refs"][0]["sha"] = DEP_HEAD
    assert build_report(s)["status"] == STATUS_COMPLETE


def test_deterministic():
    assert json.dumps(build_report(snapshot()), sort_keys=True) == json.dumps(build_report(snapshot()), sort_keys=True)


def test_merge_authorized_false_even_when_complete_and_when_hold():
    assert build_report(snapshot())["merge_authorized"] is False
    assert build_report({})["merge_authorized"] is False


def test_dependency_not_merged_holds():
    s = snapshot()
    s["prs"][0].update({"merged": False, "state": "open", "merge_commit_sha": None})
    s["integration"]["refs"][0]["sha"] = DEP_HEAD
    r = build_report(s)
    assert r["status"] == STATUS_HOLD
    assert "DEPENDENCY_NOT_MERGED" in codes(r)


def test_dependency_snapshot_missing_holds():
    s = snapshot()
    del s["prs"][0]
    assert "DEPENDENCY_SNAPSHOT_MISSING" in codes(build_report(s))


def test_merged_without_merge_sha_is_malformed():
    s = snapshot()
    s["prs"][0]["merge_commit_sha"] = "abc"
    assert "MALFORMED" in codes(build_report(s))


def test_integration_used_old_dependency_head():
    s = snapshot()
    s["integration"]["refs"][0]["sha"] = sha("e")
    assert "STALE_DEPENDENCY_REF" in codes(build_report(s))


def test_integration_missing_dependency_ref():
    s = snapshot()
    s["integration"]["refs"] = [{"pr": 20, "sha": TARGET_HEAD}]
    assert "INTEGRATION_REF_MISSING" in codes(build_report(s))


def test_integration_ran_old_target_head():
    s = snapshot()
    s["integration"]["refs"][1]["sha"] = sha("f")
    assert "STALE_TARGET_HEAD" in codes(build_report(s))


def test_target_snapshot_head_moved():
    s = snapshot()
    s["prs"][1]["head_sha"] = sha("9")
    assert "STALE_TARGET_HEAD" in codes(build_report(s))


def test_target_already_merged():
    s = snapshot()
    s["prs"][1]["merged"] = True
    assert "TARGET_ALREADY_MERGED" in codes(build_report(s))


def test_integration_failures_and_zero_passed():
    for change in ({"failed": 2}, {"errors": 1}, {"passed": 0}):
        s = snapshot()
        s["integration"].update(change)
        assert "INTEGRATION_NOT_GREEN" in codes(build_report(s)), change


def test_integration_counts_must_be_ints():
    for bad in (True, -1, "9", None, 9.0):
        s = snapshot()
        s["integration"]["passed"] = bad
        assert "MALFORMED" in codes(build_report(s)), bad


def test_integration_missing():
    s = snapshot()
    del s["integration"]
    assert "INTEGRATION_MISSING" in codes(build_report(s))


def test_conflicting_integration_ref():
    s = snapshot()
    s["integration"]["refs"].append({"pr": 10, "sha": sha("e")})
    assert "CONFLICTING_INTEGRATION_REF" in codes(build_report(s))


def test_ci_for_other_head():
    s = snapshot()
    s["ci"]["head_sha"] = sha("1")
    assert "STALE_CI_HEAD" in codes(build_report(s))


def test_ci_required_check_failed_missing_or_contradictory():
    s = snapshot()
    s["ci"]["checks"][0]["conclusion"] = "failure"
    r = build_report(s)
    assert "CI_NOT_GREEN" in codes(r)
    assert r["ci"]["missing_or_failed"] == ["build"]

    s = snapshot()
    s["ci"]["checks"] = s["ci"]["checks"][1:]
    assert build_report(s)["ci"]["missing_or_failed"] == ["build"]

    s = snapshot()
    s["ci"]["checks"].append({"name": "build", "conclusion": "failure"})
    assert "CI_NOT_GREEN" in codes(build_report(s))


def test_ci_missing_or_empty_required():
    s = snapshot()
    del s["ci"]
    assert "CI_MISSING" in codes(build_report(s))
    s = snapshot()
    s["ci"]["required_checks"] = []
    assert "MALFORMED" in codes(build_report(s))


def test_duplicate_and_conflicting_snapshots():
    s = snapshot()
    s["prs"].append(copy.deepcopy(s["prs"][0]))
    assert "DUPLICATE_SNAPSHOT" in codes(build_report(s))
    s = snapshot()
    other = copy.deepcopy(s["prs"][0])
    other["merged"] = False
    s["prs"].append(other)
    assert "CONFLICTING_SNAPSHOT" in codes(build_report(s))


def test_duplicate_dependency_and_self_dependency():
    s = snapshot()
    s["dependencies"].append({"pr": 10})
    assert "DUPLICATE_DEPENDENCY" in codes(build_report(s))
    s = snapshot()
    s["dependencies"].append({"pr": 20})
    assert "MALFORMED" in codes(build_report(s))


def test_multiple_dependencies_each_checked():
    s = snapshot()
    s["dependencies"].append({"pr": 11, "provider": "market"})
    r = build_report(s)
    assert "DEPENDENCY_SNAPSHOT_MISSING" in codes(r)
    s["prs"].append({"number": 11, "state": "closed", "merged": True, "head_sha": sha("2"), "merge_commit_sha": sha("3")})
    assert "INTEGRATION_REF_MISSING" in codes(build_report(s))
    s["integration"]["refs"].append({"pr": 11, "sha": sha("3")})
    assert build_report(s)["status"] == STATUS_COMPLETE


def test_malformed_documents_never_raise():
    for doc in (None, [], "x", 1, {"target": "x", "dependencies": "y", "prs": "z", "ci": [], "integration": 3},
                {"target": {"pr": True, "head_sha": TARGET_HEAD}}, {"target": {"pr": 1, "head_sha": "A" * 40}}):
        r = build_report(doc)
        assert r["status"] == STATUS_HOLD
        assert r["merge_authorized"] is False


def test_empty_dependencies_hold():
    s = snapshot()
    s["dependencies"] = []
    assert "MALFORMED" in codes(build_report(s))


def test_cli_exit_codes(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(snapshot()), encoding="utf-8")
    out = tmp_path / "out.json"
    assert main(["--snapshot", str(good), "--output", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == STATUS_COMPLETE
    held = tmp_path / "held.json"
    s = snapshot()
    s["prs"][0]["merged"] = False
    held.write_text(json.dumps(s), encoding="utf-8")
    assert main(["--snapshot", str(held)]) == 1
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert main(["--snapshot", str(broken)]) == 2


def test_cli_runs_as_module(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(snapshot()), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.provider_rollout_evidence", "--snapshot", str(good)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["merge_authorized"] is False


# --- review 6099042165 regressions ------------------------------------------------


@pytest.mark.parametrize("conclusion", [["success"], {"x": 1}, 1, True])
def test_non_string_ci_conclusion_does_not_raise(conclusion):
    s = snapshot()
    s["ci"]["checks"][0]["conclusion"] = conclusion
    r = build_report(s)
    assert r["status"] == STATUS_HOLD
    assert "MALFORMED" in codes(r)


@pytest.mark.parametrize("bad", [None, "build", {"conclusion": "success"}, {"name": "", "conclusion": "success"}])
def test_malformed_check_entry_is_hold_not_ignored(bad):
    s = snapshot()
    s["ci"]["checks"].append(bad)
    assert "MALFORMED" in codes(build_report(s))


def test_duplicate_same_sha_integration_ref():
    s = snapshot()
    s["integration"]["refs"].append({"pr": 10, "sha": DEP_MERGE})
    assert "DUPLICATE_INTEGRATION_REF" in codes(build_report(s))


def test_duplicate_required_and_same_result_checks():
    s = snapshot()
    s["ci"]["required_checks"].append("build")
    assert "DUPLICATE_REQUIRED_CHECK" in codes(build_report(s))
    s = snapshot()
    s["ci"]["checks"].append({"name": "build", "conclusion": "success"})
    r = build_report(s)
    assert {"DUPLICATE_CHECK", "CI_NOT_GREEN"} <= codes(r)


@pytest.mark.parametrize("state", ["open", None, "merged"])
def test_dependency_merged_but_not_closed_is_contradictory(state):
    s = snapshot()
    s["prs"][0]["state"] = state
    assert "CONTRADICTORY_SNAPSHOT" in codes(build_report(s))


@pytest.mark.parametrize("merged", ["true", 1, None])
def test_non_boolean_merged_flag(merged):
    s = snapshot()
    s["prs"][0]["merged"] = merged
    assert "MALFORMED" in codes(build_report(s))
    s = snapshot()
    s["prs"][1]["merged"] = merged
    assert "MALFORMED" in codes(build_report(s))


def test_target_snapshot_absent_holds():
    s = snapshot()
    del s["prs"][1]
    assert "TARGET_SNAPSHOT_MISSING" in codes(build_report(s))


@pytest.mark.parametrize("state", ["closed", None])
def test_target_closed_or_unknown_state_holds(state):
    s = snapshot()
    s["prs"][1]["state"] = state
    assert "TARGET_NOT_OPEN" in codes(build_report(s))


def test_target_snapshot_without_head_holds():
    s = snapshot()
    del s["prs"][1]["head_sha"]
    assert "MALFORMED" in codes(build_report(s))


def test_sha_with_trailing_newline_rejected():
    s = snapshot()
    s["target"]["head_sha"] = TARGET_HEAD + "\n"
    assert "MALFORMED" in codes(build_report(s))
    s = snapshot()
    s["prs"][0]["merge_commit_sha"] = DEP_MERGE + "\n"
    assert "MALFORMED" in codes(build_report(s))


def test_ancestry_limit_is_documented():
    r = build_report(snapshot())
    assert any("ancestry" in limit for limit in r["evidence_limits"])
    assert r["merge_authorized"] is False



def test_cli_recursion_error_from_json_is_input_error(tmp_path, monkeypatch):
    # Whether json.loads raises RecursionError on deep nesting depends on the
    # interpreter (CPython 3.12/3.13 raise it and it is not a ValueError;
    # 3.14 parses deep input). main() keeps catching it either way (review
    # thread PRRT_kwDOTp4gls69F1Ls), so force the error deterministically.
    import scripts.provider_rollout_evidence as mod

    def boom(*_args, **_kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(mod.json, "loads", boom)
    snap = tmp_path / "s.json"
    snap.write_text("[]", encoding="utf-8")
    assert main(["--snapshot", str(snap)]) == 2


def test_cli_deeply_nested_json_never_crashes(tmp_path):
    depth = 100_000
    deep = tmp_path / "deep.json"
    deep.write_text("[" * depth + "]" * depth, encoding="utf-8")
    # RecursionError (3.12/3.13) or the post-parse depth bound (3.14): both exit 2.
    assert main(["--snapshot", str(deep)]) == 2


# --- #1021 input / output error contract -------------------------------------------


def _write(tmp_path, text, name="s.json"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_cli_duplicate_key_cannot_flip_merged_to_true(tmp_path, capsys):
    # json.loads keeps the last duplicate: "merged": false, "merged": true would
    # otherwise read as merged and could reach EVIDENCE_COMPLETE.
    text = json.dumps(snapshot()).replace('"merged": true', '"merged": false, "merged": true', 1)
    assert '"merged": false, "merged": true' in text
    out = tmp_path / "out.json"
    assert main(["--snapshot", str(_write(tmp_path, text)), "--output", str(out)]) == 2
    captured = capsys.readouterr()
    assert "duplicate object key 'merged'" in captured.err
    assert captured.out == ""
    assert not out.exists()


def test_cli_duplicate_top_level_key(tmp_path):
    text = json.dumps(snapshot())
    text = text[:-1] + ', "target": {"pr": 20, "head_sha": "' + TARGET_HEAD + '"}}'
    assert main(["--snapshot", str(_write(tmp_path, text))]) == 2


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"])
def test_cli_non_finite_numbers_rejected(tmp_path, capsys, literal):
    text = json.dumps(snapshot()).replace('"passed": 9', f'"passed": {literal}', 1)
    assert main(["--snapshot", str(_write(tmp_path, text))]) == 2
    assert "non-finite" in capsys.readouterr().err


def test_cli_oversized_integer_rejected(tmp_path):
    text = json.dumps(snapshot()).replace('"passed": 9', '"passed": ' + "9" * 5000, 1)
    assert main(["--snapshot", str(_write(tmp_path, text))]) == 2


def test_cli_non_utf8_snapshot_is_input_error(tmp_path):
    path = tmp_path / "bin.json"
    path.write_bytes(b"\xff\xfe{}")
    assert main(["--snapshot", str(path)]) == 2


def test_cli_missing_snapshot_is_input_error(tmp_path):
    assert main(["--snapshot", str(tmp_path / "absent.json")]) == 2


@pytest.mark.parametrize("field", ["provider", "state", "ci_head", "snapshot_extra"])
def test_deep_nesting_in_any_field_cli_exit_2(tmp_path, field):
    deep = "[" * 5000 + "]" * 5000
    s = json.dumps(snapshot())
    if field == "provider":
        s = s.replace('"provider": "events"', f'"provider": {deep}', 1)
    elif field == "state":
        s = s.replace('"state": "closed"', f'"state": {deep}', 1)
    elif field == "ci_head":
        s = s.replace('"ci": {"head_sha": "' + TARGET_HEAD + '"', '"ci": {"head_sha": ' + deep, 1)
    else:
        s = s.replace('"number": 10,', f'"extra": {deep}, "number": 10,', 1)
    assert deep in s
    assert main(["--snapshot", str(_write(tmp_path, s))]) == 2


def _nested(depth):
    value = []
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize("field", ["provider", "state", "ci_head", "duplicate_snapshot"])
def test_build_report_deep_python_objects_hold_without_raising(field):
    deep = _nested(10_000)
    s = snapshot()
    if field == "provider":
        s["dependencies"][0]["provider"] = deep
    elif field == "state":
        s["prs"][0]["state"] = deep
    elif field == "ci_head":
        s["ci"]["head_sha"] = deep
    else:
        dup = copy.deepcopy(s["prs"][0])
        dup["extra"] = deep
        s["prs"].append(dup)
    r = build_report(s)
    assert r["status"] == STATUS_HOLD
    assert any(h["code"] == "MALFORMED" and "nesting" in h["detail"] for h in r["hold_reasons"])
    assert r["dependencies"] == [] and r["ci"]["head_sha"] is None
    assert r["merge_authorized"] is False
    json.dumps(r, allow_nan=False)  # report is always serialisable


def test_depth_at_limit_is_accepted():
    from scripts.provider_rollout_evidence import MAX_DEPTH, exceeds_depth

    assert not exceeds_depth(_nested(MAX_DEPTH - 1))
    assert exceeds_depth(_nested(MAX_DEPTH))


@pytest.mark.parametrize("provider", [["events"], {"name": "events"}, 7, True, ""])
def test_non_string_provider_is_hold_not_copied(provider):
    s = snapshot()
    s["dependencies"][0]["provider"] = provider
    r = build_report(s)
    assert "MALFORMED" in codes(r)
    assert r["status"] == STATUS_HOLD
    assert r["dependencies"][0]["provider"] is None


def test_provider_may_be_omitted():
    s = snapshot()
    del s["dependencies"][0]["provider"]
    r = build_report(s)
    assert r["status"] == STATUS_COMPLETE, r["hold_reasons"]
    assert r["dependencies"][0]["provider"] is None


def test_malformed_ci_head_not_echoed():
    s = snapshot()
    s["ci"]["head_sha"] = {"sha": TARGET_HEAD}
    r = build_report(s)
    assert "MALFORMED" in codes(r)
    assert r["ci"]["head_sha"] is None


def test_container_state_detail_is_bounded():
    s = snapshot()
    s["prs"][0]["state"] = ["closed"] * 1000
    r = build_report(s)
    detail = next(h["detail"] for h in r["hold_reasons"] if h["code"] == "CONTRADICTORY_SNAPSHOT")
    assert detail.endswith("<list>")


def test_unserialisable_duplicate_snapshot_is_conflicting():
    s = snapshot()
    dup = copy.deepcopy(s["prs"][0])
    dup["extra"] = {1, 2}
    s["prs"].append(dup)
    assert "CONFLICTING_SNAPSHOT" in codes(build_report(s))


def test_float_nan_python_input_does_not_raise():
    s = snapshot()
    s["integration"]["passed"] = float("nan")
    s["prs"].append(dict(s["prs"][0], extra=float("nan")))
    r = build_report(s)
    assert {"MALFORMED", "CONFLICTING_SNAPSHOT"} <= codes(r)
    json.dumps(r, allow_nan=False)


def test_cli_output_write_failure_is_exit_2(tmp_path, capsys):
    good = _write(tmp_path, json.dumps(snapshot()))
    target_dir = tmp_path / "is_a_dir"
    target_dir.mkdir()
    assert main(["--snapshot", str(good), "--output", str(target_dir)]) == 2
    captured = capsys.readouterr()
    assert "cannot write output" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""  # no report printed as if the run had finished


def test_cli_output_write_failure_missing_parent(tmp_path):
    good = _write(tmp_path, json.dumps(snapshot()))
    assert main(["--snapshot", str(good), "--output", str(tmp_path / "no" / "such" / "out.json")]) == 2


def test_cli_output_write_failure_beats_hold_exit_code(tmp_path):
    s = snapshot()
    s["prs"][0]["merged"] = False
    held = _write(tmp_path, json.dumps(s))
    assert main(["--snapshot", str(held), "--output", str(tmp_path)]) == 2


def test_cli_write_failure_subprocess_has_no_traceback(tmp_path):
    good = _write(tmp_path, json.dumps(snapshot()))
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.provider_rollout_evidence", "--snapshot", str(good), "--output", str(tmp_path)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 2
    assert "Traceback" not in proc.stderr
    assert proc.stderr.startswith("error: cannot write output")


def test_cli_success_still_writes_and_prints(tmp_path, capsys):
    good = _write(tmp_path, json.dumps(snapshot()))
    out = tmp_path / "out.json"
    assert main(["--snapshot", str(good), "--output", str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == json.loads(out.read_text(encoding="utf-8"))
    assert printed["merge_authorized"] is False


# --- review 6101057650: unbounded Python ints in the pure API ----------------------

HUGE = 10**5000  # str() of this raises ValueError under the default int digit limit


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: (s["target"].__setitem__("pr", HUGE), s.__setitem__("prs", [])),
        lambda s: s["dependencies"][0].__setitem__("pr", HUGE),
        lambda s: s["prs"][0].__setitem__("number", HUGE),
        lambda s: s["integration"]["refs"][0].__setitem__("pr", HUGE),
        lambda s: s["integration"].__setitem__("failed", HUGE),
        lambda s: s["integration"].__setitem__("passed", HUGE),
        lambda s: s["prs"][0].__setitem__("state", HUGE),
        lambda s: s["prs"][1].__setitem__("state", -HUGE),
    ],
    ids=["target_pr", "dependency_pr", "snapshot_number", "integration_ref_pr",
         "failed_count", "passed_count", "dependency_state", "target_state"],
)
def test_oversized_python_ints_hold_without_raising(mutate):
    s = snapshot()
    mutate(s)
    r = build_report(s)
    assert r["status"] == STATUS_HOLD
    text = json.dumps(r, allow_nan=False)
    assert len(text) < 20_000
    assert "9" * 100 not in text and "0" * 100 not in text


def test_int_bound_edges():
    from scripts.provider_rollout_evidence import MAX_INT_DIGITS, _is_count, _is_pr

    assert _is_pr(10**MAX_INT_DIGITS - 1)
    assert not _is_pr(10**MAX_INT_DIGITS)
    assert _is_count(0) and not _is_count(10**MAX_INT_DIGITS)
    assert not _is_pr(True) and not _is_count(False)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (HUGE, "<int>"),
        (-HUGE, "<int>"),
        (12, "12"),
        (None, "None"),
        (True, "True"),
        (float("nan"), "nan"),
        ("x" * 10_000, None),
        ({"a": 1}, "<dict>"),
        (b"closed", "<bytes>"),
    ],
    ids=["huge", "neg_huge", "int", "none", "bool", "nan", "long_str", "dict", "bytes"],
)
def test_label_is_bounded_for_malformed_scalars(value, expected):
    from scripts.provider_rollout_evidence import _label

    got = _label(value)
    assert len(got) <= 80
    if expected is not None:
        assert got == expected
