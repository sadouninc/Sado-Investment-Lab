"""#950 Phase C slice C2a (#1273): C02 contrast / C04 control height over captured observations.

担当: 🪐ソラ. Synthetic observation fixtures only; no browser, network or workflow.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from scripts.pages_browser_ux_checks import (
    FAIL,
    NA,
    PASS,
    UNKNOWN,
    composite,
    contrast_ratio,
    effective_background,
    is_large_text,
    main,
    parse_color,
    ratio_label,
    run_checks,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pages_browser_ux_checks"
REQUIRED_FIXTURES = (
    "translucent_background", "element_background_image", "body_background_image", "dark_only_insufficient",
    "contrast_boundary_4_5", "large_text_boundary_3_0", "control_height_44", "inline_link_not_applicable",
    "theme_unknown", "c01_provenance", "controls_missing", "control_height_theme_mismatch",
)


def case(fixture: str, name: str) -> dict:
    data = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return copy.deepcopy(data["cases"][name])


def statuses(report: dict) -> dict:
    return {check_id: result["status"] for check_id, result in report["checks"].items()}


# --- fixtures: every required one has a passing and a not-passing case -----------------------

@pytest.mark.parametrize("fixture", REQUIRED_FIXTURES)
def test_each_required_fixture_has_pass_and_not_pass(fixture):
    data = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    overall = {name: run_checks(copy.deepcopy(doc))["overall"] for name, doc in data["cases"].items()}
    assert data["description"]
    assert PASS in overall.values(), overall
    assert {FAIL, UNKNOWN} & set(overall.values()), overall


# --- colour maths ------------------------------------------------------------------------------

def test_parse_color_forms():
    assert parse_color("rgb(255, 255, 255)") == (255.0, 255.0, 255.0, 1.0)
    assert parse_color("rgba(255,255,255,.035)") == (255.0, 255.0, 255.0, 0.035)
    assert parse_color("rgb(10 20 30 / 50%)") == (10.0, 20.0, 30.0, 0.5)
    assert parse_color("#abc") == (170.0, 187.0, 204.0, 1.0)
    assert parse_color("#00000080")[3] == pytest.approx(128 / 255)
    assert parse_color("transparent")[3] == 0
    for bad in ("red", "rgb(1,2)", "", None, 12, "rgb(nan, 1, 2)"):
        assert parse_color(bad) is None


def test_wcag_ratio_reference_values():
    white, black = parse_color("#ffffff"), parse_color("#000000")
    assert contrast_ratio(white, black) == pytest.approx(21.0)
    assert contrast_ratio(parse_color("#767676"), white) == pytest.approx(4.54, abs=0.01)


def test_ratio_label_truncates_instead_of_rounding_up():
    assert ratio_label(4.4999) == "4.49"
    assert ratio_label(4.5) == "4.50"


def test_large_text_rule():
    assert is_large_text(24, 400)
    assert is_large_text(18.66, 700)
    assert not is_large_text(18.66, 600)
    assert not is_large_text(18.65, 700)
    assert not is_large_text(23.9, 400)


# --- C02 background chain (7344589964 #3) ---------------------------------------------------

def test_translucent_layers_are_composited_until_opaque():
    chain = [{"tag": "article", "background_color": "rgba(255, 255, 255, 0.5)"},
             {"tag": "div", "background_color": "rgba(0, 0, 0, 0)"},
             {"tag": "body", "background_color": "rgb(0, 0, 0)"}]
    color, reason = effective_background(chain)
    assert reason is None
    assert color[:3] == pytest.approx((127.5, 127.5, 127.5))
    assert color[3] == 1.0


def test_stacked_translucent_layers_composite_in_order():
    chain = [{"tag": "span", "background_color": "rgba(255, 0, 0, 0.5)"},
             {"tag": "div", "background_color": "rgba(0, 0, 255, 0.5)"},
             {"tag": "body", "background_color": "rgb(0, 0, 0)"}]
    color, _ = effective_background(chain)
    expected = composite((255, 0, 0, 0.5), composite((0, 0, 255, 0.5), (0, 0, 0, 1)))
    assert color[:3] == pytest.approx(expected[:3])


def test_chain_without_opaque_colour_is_unknown_not_assumed_white():
    color, reason = effective_background([{"tag": "body", "background_color": "rgba(0, 0, 0, 0)"}])
    assert color is None and "no opaque" in reason


def test_translucent_card_passes_when_composited():
    # 7344589964 #2: taking rgba(255,255,255,.035) as opaque white gave 1.52.
    naive = contrast_ratio(parse_color("rgb(236, 236, 236)"), parse_color("rgb(255, 255, 255)"))
    assert naive < 1.6
    report = run_checks(case("translucent_background", "pass"))
    assert statuses(report)["C02"] == PASS
    assert report["checks"]["C02"]["failure_count"] == 0


def test_translucent_foreground_is_composited():
    report = run_checks(case("translucent_background", "fail"))
    group = report["checks"]["C02"]["failure_groups"][0]
    assert group["selector"] == "article h3"
    assert float(group["ratio"]) < 4.5


def test_intermediate_background_image_is_unknown_and_counted():
    report = run_checks(case("element_background_image", "unknown"))
    c02 = report["checks"]["C02"]
    assert c02["status"] == UNKNOWN
    assert c02["failure_count"] == 0
    assert c02["unknown_by_reason"] == {"background image on an intermediate element": 1}
    assert report["overall"] == UNKNOWN


def test_body_background_image_uses_body_colour():
    # 7344589964 #1: the risk-preflight body gradient once read 1.21 if followed literally.
    assert statuses(run_checks(case("body_background_image", "pass")))["C02"] == PASS
    report = run_checks(case("body_background_image", "fail"))
    group = report["checks"]["C02"]["failure_groups"][0]
    assert group["background"] == "#5a5a5a"


# --- C02 thresholds ------------------------------------------------------------------------

def test_boundary_449_fails_and_450_passes():
    assert statuses(run_checks(case("contrast_boundary_4_5", "pass")))["C02"] == PASS
    report = run_checks(case("contrast_boundary_4_5", "fail"))
    group = report["checks"]["C02"]["failure_groups"][0]
    assert (group["ratio"], group["minimum"]) == ("4.49", 4.5)


def test_large_text_boundary_3_0():
    assert statuses(run_checks(case("large_text_boundary_3_0", "pass")))["C02"] == PASS
    groups = {g["selector"]: g for g in run_checks(case("large_text_boundary_3_0", "fail"))["checks"]["C02"]["failure_groups"]}
    assert (groups["main h1"]["ratio"], groups["main h1"]["minimum"]) == ("2.99", 3.0)
    # 18.66px without bold is normal text: 3.00 is below 4.5
    assert (groups["main h2"]["ratio"], groups["main h2"]["minimum"]) == ("3.00", 4.5)


# --- C02 themes (7344589964 #2) -----------------------------------------------------------

def test_dark_only_shortfall_fails_with_theme_recorded():
    assert run_checks(case("dark_only_insufficient", "pass"))["overall"] == PASS
    report = run_checks(case("dark_only_insufficient", "fail"))
    group = report["checks"]["C02"]["failure_groups"][0]
    assert group["where"] == [{"route": "/", "theme": "dark", "viewport": 390}]


@pytest.mark.parametrize("name", ["unknown_missing_theme", "unknown_switch_failed"])
def test_unknown_theme_is_unknown(name):
    report = run_checks(case("theme_unknown", name))
    assert statuses(report)["C02"] == UNKNOWN
    assert report["overall"] == UNKNOWN
    page = report["checks"]["C02"]["pages"][0]
    assert page["themes_observed"] == ["light"]
    assert any("dark" in reason for reason in page["reasons"])


def test_page_observed_in_one_theme_is_never_pass():
    doc = case("theme_unknown", "pass")
    doc["pages"] = [page for page in doc["pages"] if page["theme"] == "light"]
    report = run_checks(doc)
    assert report["checks"]["C02"]["failure_count"] == 0
    assert statuses(report)["C02"] == UNKNOWN
    assert report["overall"] != PASS


# --- C02 targets (AC4) ----------------------------------------------------------------------

def test_hidden_and_closed_details_are_excluded_and_counted():
    doc = case("contrast_boundary_4_5", "pass")
    light = doc["pages"][0]
    bad = copy.deepcopy(light["text_elements"][0])
    bad["color"] = "#eeeeee"
    light["text_elements"] += [
        dict(bad, selector="span.sr", aria_hidden=True),
        dict(bad, selector="span.hidden", hidden=True),
        dict(bad, selector="details p", in_closed_details=True),
    ]
    light["text_elements"].append(dict(bad, selector="details > summary", in_closed_details=True, is_summary=True))
    c02 = run_checks(doc)["checks"]["C02"]
    assert c02["excluded_count"] == 3
    assert c02["excluded_by_reason"] == {"aria-hidden / hidden": 2, "inside a closed details (not its summary)": 1}
    assert [g["selector"] for g in c02["failure_groups"]] == ["details > summary"]


# --- C02 output (AC6) ----------------------------------------------------------------------

def test_same_selector_and_ratio_are_grouped_with_count():
    doc = case("contrast_boundary_4_5", "fail")
    link = copy.deepcopy(doc["pages"][0]["text_elements"][0])
    link["selector"] = "main a.source"
    doc["pages"][0]["text_elements"] = [dict(link, text=f"一次資料 {i}") for i in range(183)]
    for viewport in (320,):
        doc["pages"].append(dict(copy.deepcopy(doc["pages"][0]), viewport=viewport))
        doc["pages"].append(dict(copy.deepcopy(doc["pages"][1]), viewport=viewport))
    report = run_checks(doc)
    groups = report["checks"]["C02"]["failure_groups"]
    assert len(groups) == 1
    assert (groups[0]["selector"], groups[0]["ratio"], groups[0]["count"]) == ("main a.source", "4.49", 366)
    assert {(w["theme"], w["viewport"]) for w in groups[0]["where"]} == {("light", 390), ("light", 320)}
    assert "4.49 × 366" in report["summary_ja"]
    assert set(groups[0]) >= {"text_example", "foreground", "background", "minimum"}


def test_summary_is_what_where_value_next_owner():
    summary = run_checks(case("dark_only_insufficient", "fail"))["summary_ja"]
    line = next(text for text in summary.splitlines() if "「朝の確認へ」" in text)
    assert line.index("「朝の確認へ」") < line.index("/ dark") < line.index("× 1")
    assert "次の担当: ⭐️ミナ" in summary


# --- C04 (AC5) -------------------------------------------------------------------------------

def test_control_height_43_fails_and_44_passes():
    assert statuses(run_checks(case("control_height_44", "pass")))["C04"] == PASS
    report = run_checks(case("control_height_44", "fail"))
    c04 = report["checks"]["C04"]
    assert c04["status"] == FAIL
    # observed in light and dark: still one control
    assert c04["failure_count"] == 1
    assert c04["failure_groups"][0]["height_px"] == 43


def test_same_selector_controls_are_each_judged():
    # ❤️レイ review 6158500085 P2-1: two summaries share one selector; the 28px one must not vanish.
    report = run_checks(case("control_height_44", "fail_same_selector"))
    c04 = report["checks"]["C04"]
    assert (c04["status"], c04["pass_count"], c04["failure_count"]) == (FAIL, 1, 1)
    assert c04["failure_groups"][0]["height_px"] == 28
    assert report["overall"] == FAIL


def test_height_differing_by_theme_is_judged_by_the_smallest():
    # ❤️レイ PR #1274 review 6158658042 P3-4: light 44px / dark 40px must not pass on the light value alone.
    assert run_checks(case("control_height_theme_mismatch", "pass"))["overall"] == PASS
    report = run_checks(case("control_height_theme_mismatch", "fail_dark_smaller"))
    c04 = report["checks"]["C04"]
    assert (c04["status"], c04["pass_count"], c04["failure_count"]) == (FAIL, 0, 1)
    assert c04["failure_groups"][0]["height_px"] == 40
    # a height missing in one theme is UNKNOWN, not the other theme's value
    missing = run_checks(case("control_height_theme_mismatch", "unknown_dark_missing"))
    assert statuses(missing)["C04"] == UNKNOWN
    assert missing["checks"]["C04"]["unknown_examples"][0]["reason"] == "height_px missing"


def test_missing_controls_is_unknown_but_empty_list_is_not_applicable():
    # ❤️レイ review 6158500085 P2-2: a collector that captured no controls must not read as "all pass".
    report = run_checks(case("controls_missing", "unknown_missing"))
    assert statuses(report)["C04"] == UNKNOWN
    assert report["checks"]["C04"]["unknown_examples"][0]["reason"] == "controls is missing"
    assert report["overall"] == UNKNOWN
    empty = run_checks(case("controls_missing", "pass_empty_list"))
    assert (statuses(empty)["C04"], empty["overall"]) == (NA, PASS)


def test_inline_link_is_not_applicable_with_reason():
    report = run_checks(case("inline_link_not_applicable", "not_applicable"))
    c04 = report["checks"]["C04"]
    assert c04["status"] == NA
    assert c04["not_applicable_count"] == 1
    assert c04["not_applicable_examples"][0]["reason"] == "in-text link (not a control)"
    fail = run_checks(case("inline_link_not_applicable", "fail"))["checks"]["C04"]
    assert (fail["status"], fail["failure_count"], fail["not_applicable_count"]) == (FAIL, 1, 1)


def test_navigation_and_breadcrumb_are_one_site_wide_rule():
    doc = case("control_height_44", "pass")
    pages = []
    for route in ("/a/", "/b/", "/c/"):
        for page in copy.deepcopy(doc["pages"]):
            page["route"] = route
            page["controls"] += [{"selector": "nav.site a", "kind": "link", "region": "nav", "height_px": 32},
                                 {"selector": "nav.crumbs a", "kind": "link", "region": "breadcrumb", "height_px": 44}]
            pages.append(page)
    doc["pages"] = pages
    report = run_checks(doc)
    c04 = report["checks"]["C04"]
    assert c04["status"] == FAIL
    assert c04["failure_count"] == 0  # main controls all pass
    shared = {row["region"]: row for row in c04["shared_navigation"]}
    assert (shared["nav"]["status"], shared["nav"]["page_count"], shared["nav"]["min_height_px"]) == (FAIL, 3, 32)
    assert shared["breadcrumb"]["status"] == PASS
    assert summary_count(report["summary_ja"], "共通のnav") == 1


def summary_count(summary: str, needle: str) -> int:
    return sum(needle in line for line in summary.splitlines())


def test_missing_height_is_unknown():
    doc = case("control_height_44", "pass")
    for page in doc["pages"]:
        page["controls"][0].pop("height_px")
    assert statuses(run_checks(doc))["C04"] == UNKNOWN


# --- C01 (AC7) -------------------------------------------------------------------------------

@pytest.mark.parametrize("schema", [None, "pages_browser_ux_observation_v2"])
def test_wrong_or_missing_schema_makes_everything_unknown(schema):
    doc = case("contrast_boundary_4_5", "pass")
    if schema is None:
        doc.pop("schema")
    else:
        doc["schema"] = schema
    report = run_checks(doc)
    assert statuses(report) == {"C01": UNKNOWN, "C02": UNKNOWN, "C04": UNKNOWN}
    assert any("schema" in reason for reason in report["checks"]["C01"]["reasons"])


def test_missing_provenance_makes_everything_unknown():
    report = run_checks(case("c01_provenance", "unknown_no_provenance"))
    assert statuses(report) == {"C01": UNKNOWN, "C02": UNKNOWN, "C04": UNKNOWN}
    assert report["overall"] == UNKNOWN


@pytest.mark.parametrize("provenance", [{"commit": "xyz", "source": "jekyll_site"},
                                        {"commit": "f3ebc18", "source": "dist"},
                                        {"commit": "f3ebc18"}])
def test_invalid_provenance_is_unknown(provenance):
    doc = case("c01_provenance", "pass")
    doc["provenance"] = provenance
    assert statuses(run_checks(doc))["C01"] == UNKNOWN


def test_site_src_markdown_page_is_unknown_but_html_page_is_judged():
    report = run_checks(case("c01_provenance", "unknown_site_src_markdown"))
    assert report["checks"]["C01"]["unconverted_markdown_pages"] == ["/morning-dataset/"]
    assert statuses(report)["C02"] == UNKNOWN
    doc = case("c01_provenance", "unknown_site_src_markdown")
    html = copy.deepcopy(case("contrast_boundary_4_5", "pass")["pages"])
    assert all(page["markdown"] is False for page in html)
    doc["pages"] = html
    assert run_checks(doc)["overall"] == PASS


def test_site_src_page_without_markdown_flag_is_unknown():
    doc = case("c01_provenance", "unknown_site_src_markdown")
    for page in doc["pages"]:
        page.pop("markdown")
    assert run_checks(doc)["checks"]["C01"]["status"] == UNKNOWN


# --- never PASS on nothing (AC6) ------------------------------------------------------------

@pytest.mark.parametrize("doc", [None, {}, [], {"provenance": {"commit": "f3ebc18", "source": "jekyll_site"}, "pages": []},
                                 {"provenance": {"commit": "f3ebc18", "source": "jekyll_site"},
                                  "pages": [{"route": "/x/", "theme": "light", "text_elements": [], "controls": []},
                                            {"route": "/x/", "theme": "dark", "text_elements": [], "controls": []}]}])
def test_nothing_judged_is_never_pass(doc):
    report = run_checks(doc)
    assert report["overall"] == UNKNOWN


@pytest.mark.parametrize("viewport", [[390], {"w": 390}, None, "390", True])
def test_non_numeric_viewport_is_malformed_not_an_exception(viewport):
    # ❤️レイ review 6158500085 P3-1
    doc = case("control_height_44", "pass")
    doc["pages"][0]["viewport"] = viewport
    report = run_checks(doc)
    assert report["inventory"]["malformed_observations"] == 1
    assert report["checks"]["C01"]["status"] == UNKNOWN
    assert report["overall"] != PASS


@pytest.mark.parametrize(("weight", "status"), [("700", PASS), (" 700 ", PASS), ("bold", PASS), ("400", FAIL),
                                                ("heavy", UNKNOWN), ("nan", UNKNOWN)])
def test_font_weight_accepts_computed_style_strings(weight, status):
    # ❤️レイ review 6158500085 P3-2: getComputedStyle().fontWeight returns "700".
    doc = case("large_text_boundary_3_0", "pass")
    doc["pages"][0]["text_elements"] = [dict(doc["pages"][0]["text_elements"][1], font_weight=weight)]
    assert statuses(run_checks(doc))["C02"] == status


def test_malformed_entries_do_not_raise():
    doc = case("contrast_boundary_4_5", "pass")
    doc["pages"][0]["text_elements"] += [None, {"selector": "x", "color": "bogus", "font_size_px": 16,
                                                "background_chain": [{"tag": "body", "background_color": "#fff"}]},
                                         {"selector": "y", "color": "#000", "font_size_px": "16",
                                          "background_chain": [{"tag": "body", "background_color": "#fff"}]}]
    doc["pages"][0]["controls"] = [None]
    doc["pages"].append("junk")
    report = run_checks(doc)
    assert report["overall"] == UNKNOWN
    assert report["checks"]["C02"]["unknown_count"] == 3


# --- CLI ---------------------------------------------------------------------------------------

def test_cli_writes_json_and_prints_japanese_summary(tmp_path, capsys):
    source = tmp_path / "obs.json"
    source.write_text(json.dumps(case("control_height_44", "fail")), encoding="utf-8")
    output = tmp_path / "report.json"
    assert main(["--observations", str(source), "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["schema"] == "pages_browser_ux_checks_v1"
    assert report["overall"] == FAIL
    assert "ブラウザUXチェック" in capsys.readouterr().out


def test_cli_unreadable_input_is_unknown(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    assert main(["--observations", str(bad)]) == 0
    assert "全体 UNKNOWN" in capsys.readouterr().out
