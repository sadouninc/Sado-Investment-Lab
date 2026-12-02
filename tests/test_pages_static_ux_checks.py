"""#950 Phase C slice C1: static UX checks on a generated site (synthetic fixtures only).

担当: ♦️ソラ
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from scripts.pages_static_ux_checks import (
    FAIL,
    NA,
    PASS,
    REQUIRED_BUILD_STEPS,
    UNKNOWN,
    is_identifier_only,
    main,
    run_checks,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pages_static_ux_checks"
FULL = FIXTURES / "full_site"
INTERMEDIATE = FIXTURES / "intermediate_site"
EVIDENCE = json.loads((FIXTURES / "build_evidence.json").read_text(encoding="utf-8"))


def run(site: Path = FULL, evidence=EVIDENCE, css: Path | None = None):
    return run_checks(site, css or site / "assets" / "design-system.css", copy.deepcopy(evidence))


def site_with(tmp_path: Path, pages: dict[str, str]) -> Path:
    """A full-build copy of the fixture site with only the given pages."""
    root = tmp_path / "site"
    shutil.copytree(FULL / "_layouts", root / "_layouts")
    shutil.copytree(FULL / "assets", root / "assets")
    for route, body in pages.items():
        path = root / route.strip("/") / "index.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nlayout: site\npermalink: {route}\n---\n\n{body}\n", encoding="utf-8")
    return root


# --- C01 precondition -------------------------------------------------------------------

def test_full_build_passes_precondition():
    report = run()
    assert report["checks"]["C01"]["status"] == PASS
    assert report["inventory"]["pages_without_stylesheet"] == []


def test_intermediate_build_is_unknown_and_blocks_every_check():
    # #806 7311188323: a layout before build_architecture.py has no design-system.css link.
    report = run(INTERMEDIATE)
    assert report["checks"]["C01"]["status"] == UNKNOWN
    assert any("do not load design-system.css" in r for r in report["checks"]["C01"]["reasons"])
    for check_id in ("C03", "C07", "C08"):
        assert report["checks"][check_id]["status"] == UNKNOWN
    assert report["overall"] == UNKNOWN


@pytest.mark.parametrize("evidence,needle", [
    (None, "missing or not a JSON object"),
    ({}, "commit is missing"),
    ({**EVIDENCE, "commit": "not-a-sha"}, "commit is missing"),
    ({**EVIDENCE, "steps_completed": EVIDENCE["steps_completed"][:-1]}, "build_ai_morning_reports.py"),
    ({**EVIDENCE, "steps_completed": "all"}, "not a list"),
])
def test_missing_or_incomplete_build_evidence_is_unknown(evidence, needle):
    report = run(evidence=evidence)
    assert report["checks"]["C01"]["status"] == UNKNOWN
    assert any(needle in r for r in report["checks"]["C01"]["reasons"])
    assert report["overall"] == UNKNOWN


def test_unreadable_css_or_missing_site_is_unknown(tmp_path):
    report = run(css=tmp_path / "missing.css")
    assert report["checks"]["C01"]["status"] == UNKNOWN
    empty = run(tmp_path / "no-site")
    assert empty["checks"]["C01"]["status"] == UNKNOWN


def test_required_steps_match_publish_site_workflow():
    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "publish-site.yml").read_text(encoding="utf-8")
    for step in REQUIRED_BUILD_STEPS:
        assert step in workflow, step


# --- C03 state tokens --------------------------------------------------------------------

def test_c03_flags_undefined_state_per_component():
    c03 = run()["checks"]["C03"]
    assert c03["status"] == FAIL
    found = {(f["route"], f["component"], f["value"]) for f in c03["failures"]}
    assert ("/bad/", "codex-status-chip", "caution") in found
    # challenging is defined for chips but not for alerts in the CSS: still FAIL on an alert
    assert ("/bad/", "codex-alert", "challenging") in found
    assert not any(f["route"] == "/good/" for f in c03["failures"])


def test_c03_passes_when_all_states_are_defined(tmp_path):
    site = site_with(tmp_path, {"/ok/": '<span class="codex-status-chip" data-state="normal">正常 / OK</span>'
                                        '<div class="codex-alert" data-state="stale">古い</div>'})
    assert run(site)["checks"]["C03"]["status"] == PASS


def test_c03_skips_templated_values_and_is_na_without_components(tmp_path):
    # only templated values: they exist but cannot be checked statically -> UNKNOWN, never PASS
    site = site_with(tmp_path, {"/t/": '<span class="codex-status-chip" data-state="{{ state }}">x</span>'})
    c03 = run(site)["checks"]["C03"]
    assert c03["status"] == UNKNOWN and c03["templated_skipped"] == 1 and c03["observed"] == 0
    # templated values are counted separately from the checked ones
    mixed = site_with(tmp_path / "m", {"/m/": '<span class="codex-status-chip" data-state="{{ s }}">x</span>'
                                              '<span class="codex-status-chip" data-state="normal">正常</span>'})
    c03 = run(mixed)["checks"]["C03"]
    assert c03["status"] == PASS and c03["observed"] == 1 and c03["templated_skipped"] == 1
    plain = site_with(tmp_path / "p", {"/p/": "<p>状態チップなし</p>"})
    assert run(plain)["checks"]["C03"]["status"] == NA


# --- C07 UTC timestamps -----------------------------------------------------------------------

def test_c07_flags_utc_without_jst_in_the_same_unit():
    c07 = run()["checks"]["C07"]
    assert c07["status"] == FAIL
    texts = [f["text"] for f in c07["failures"]]
    assert any("生成時刻: 2026-11-30T23:47:42+00:00" in t for t in texts)
    assert any("as of: 2026-08-12T12:24:28Z" in t for t in texts)  # Markdown line, Z suffix
    assert all(f["route"] == "/bad/" for f in c07["failures"])  # /good/ shows JST in the same <p>


@pytest.mark.parametrize("body,status", [
    ("<p>生成: 2026-12-01 08:47 JST（UTC 2026-11-30T23:47:42+00:00）</p>", PASS),
    ("<p>2026-11-30T23:47:42+00:00 / 2026-12-01T08:47:42+09:00</p>", PASS),
    ("<p>2026-11-30T23:47+00:00</p>", FAIL),  # minutes only
    ("<p>2026-11-30T23:47:42.123Z</p>", FAIL),
    ("<p>2026-12-01T08:47:42+09:00</p>", NA),  # not UTC
    ("<pre>2026-11-30T23:47:42Z</pre><p><code>2026-11-30T23:47:42Z</code></p>", NA),  # code / pre excluded
    ("```\n2026-11-30T23:47:42Z\n```", NA),  # fenced code excluded
])
def test_c07_boundaries(tmp_path, body, status):
    site = site_with(tmp_path, {"/x/": body})
    assert run(site)["checks"]["C07"]["status"] == status


# --- C08 identifiers ----------------------------------------------------------------------------

def test_c08_flags_identifier_only_headings_and_chips():
    c08 = run()["checks"]["C08"]
    assert c08["status"] == FAIL
    found = {(f["kind"], f["text"]) for f in c08["failures"]}
    assert ("heading", "investor_dna") in found  # HTML <h2>
    assert ("heading", "NOT_COMPARABLE") in found  # Markdown ###
    assert ("chip", "sector_rotation") in found
    assert not any(f["route"] == "/good/" for f in c08["failures"])


def test_c08_records_english_prose_without_failing(tmp_path):
    site = site_with(tmp_path, {"/en/": "## Data Flow\n\n<h3>Bear / Base / Bull</h3>"})
    c08 = run(site)["checks"]["C08"]
    assert c08["status"] == PASS
    assert c08["english_only_recorded"] == 2


def test_c08_ignores_details_and_code(tmp_path):
    site = site_with(tmp_path, {"/d/": "<details><summary>原文</summary><h3>source_status</h3></details>"
                                       "\n\n```\n# investor_dna\n```"})
    assert run(site)["checks"]["C08"]["status"] in {PASS, NA}


@pytest.mark.parametrize("text,expected", [
    ("investor_dna", True), ("NOT_COMPARABLE", True), ("sector-rotation", True), ("a_b / c_d", True),
    ("正常 / OK", False), ("Data Flow", False), ("PARTIAL", False), ("market", False), ("", False),
])
def test_identifier_rule(text, expected):
    assert is_identifier_only(text) is expected


# --- archives, output, CLI -----------------------------------------------------------------------

def test_dated_archives_are_excluded_and_counted():
    report = run()
    assert report["inventory"]["dated_archives_excluded"] == 1
    for check_id in ("C03", "C07", "C08"):
        assert not any("/2026/" in f.get("route", "") for f in report["checks"][check_id].get("failures", []))


def test_overall_and_japanese_summary_order():
    report = run()
    assert report["overall"] == FAIL
    summary = report["summary_ja"]
    assert summary.splitlines()[0].startswith("静的UXチェック（#950 C1）: 全体 FAIL")
    line = next(line for line in summary.splitlines() if line.startswith("- C03"))
    assert "→ 次の担当:" in line
    assert "/bad/" in summary  # 何が → どこで → 値 → 次の担当


def test_report_is_strict_json_and_inputs_unchanged(tmp_path):
    before = {p: p.read_bytes() for p in FIXTURES.rglob("*") if p.is_file()}
    report = run()
    json.dumps(report, allow_nan=False, ensure_ascii=False)
    assert {p: p.read_bytes() for p in FIXTURES.rglob("*") if p.is_file()} == before


def test_cli_writes_json_and_prints_summary(tmp_path, capsys):
    out = tmp_path / "report.json"
    code = main(["--site-root", str(FULL), "--css", str(FULL / "assets" / "design-system.css"),
                 "--build-evidence", str(FIXTURES / "build_evidence.json"), "--output", str(out)])
    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8"))["overall"] == FAIL
    assert "静的UXチェック" in capsys.readouterr().out
    assert main(["--site-root", str(FULL), "--css", str(FULL / "assets" / "design-system.css")]) == 0


def test_circular_layout_chain_does_not_recurse_forever(tmp_path):
    site = site_with(tmp_path, {"/c/": "<p>本文</p>"})
    (site / "_layouts" / "site.html").write_text("---\nlayout: other\n---\n<body>{{ content }}</body>", encoding="utf-8")
    (site / "_layouts" / "other.html").write_text("---\nlayout: site\n---\n<body>{{ content }}</body>", encoding="utf-8")
    report = run(site)  # must not raise RecursionError
    assert report["checks"]["C01"]["status"] == UNKNOWN
    assert any("do not load design-system.css" in r for r in report["checks"]["C01"]["reasons"])


def test_nested_layout_with_stylesheet_is_accepted(tmp_path):
    site = site_with(tmp_path, {"/n/": "<p>本文</p>"})
    base = (FULL / "_layouts" / "site.html").read_text(encoding="utf-8")
    (site / "_layouts" / "base.html").write_text(base, encoding="utf-8")
    (site / "_layouts" / "site.html").write_text("---\nlayout: base\n---\n{{ content }}", encoding="utf-8")
    assert run(site)["checks"]["C01"]["status"] == PASS


# --- Rei #1223 (4fe22d6) P2 / P3 --------------------------------------------------------------

@pytest.mark.parametrize("body", [
    "<p>生成: <span>2026-12-01T23:47:45Z</span>（JST 08:47）</p>",
    "<p>2026-12-01T23:47:45Z <span>JST</span></p>",
    "<p><strong>2026-12-01T23:47:45+00:00</strong> <small>（2026-12-02 08:47 JST）</small></p>",
])
def test_c07_inline_elements_stay_in_the_enclosing_block(tmp_path, body):
    site = site_with(tmp_path, {"/s/": body})
    assert run(site)["checks"]["C07"]["status"] == PASS


def test_c07_separate_blocks_are_still_separate_units(tmp_path):
    site = site_with(tmp_path, {"/b/": "<p>2026-12-01T23:47:45Z</p><p>JST 08:47</p>"})
    assert run(site)["checks"]["C07"]["status"] == FAIL


def test_reported_line_numbers_match_the_file():
    c03 = run()["checks"]["C03"]
    lines = (FULL / "bad" / "index.md").read_text(encoding="utf-8").splitlines()
    for failure in c03["failures"]:
        if failure["route"] == "/bad/":
            assert f'data-state="{failure["value"]}"' in lines[failure["line"] - 1]
    c08 = run()["checks"]["C08"]
    md = next(f for f in c08["failures"] if f["text"] == "NOT_COMPARABLE")
    assert lines[md["line"] - 1].startswith("### NOT_COMPARABLE")


def test_stylesheet_link_inside_code_does_not_count_as_loaded(tmp_path):
    site = site_with(tmp_path, {"/k/": "```html\n<link rel=\"stylesheet\" href=\"/assets/design-system.css\">\n```"})
    (site / "k" / "index.md").write_text(
        "---\npermalink: /k/\n---\n\n```html\n<link rel=\"stylesheet\" href=\"/assets/design-system.css\">\n```\n",
        encoding="utf-8")  # no layout: only the code block mentions the stylesheet
    report = run(site)
    assert report["checks"]["C01"]["status"] == UNKNOWN
    assert "/k/" in report["inventory"]["pages_without_stylesheet"]
