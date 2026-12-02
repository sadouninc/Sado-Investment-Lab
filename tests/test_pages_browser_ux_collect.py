"""#950 Phase C slice C2b (#1275): collector of C02 / C04 browser observations.

担当: 🪐ソラ. The pure parts (argument checks, document shape, the "child only" rule,
local server) always run. The end-to-end test renders the synthetic fixture site
with Playwright + Chromium and feeds the result to the C2a judge; it is skipped
with a reason where Chromium cannot be launched.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from pathlib import Path

import pytest

from scripts.pages_browser_ux_checks import (
    FAIL,
    OBSERVATION_SCHEMA,
    PASS,
    UNKNOWN,
    run_checks,
)
from scripts.pages_browser_ux_collect import (
    argument_problems,
    build_document,
    failed_page,
    is_local_request,
    main,
    markdown_flag,
    measured_page,
    normalize_base_path,
    normalize_route,
    page_url,
    parse_themes,
    parse_viewports,
    playwright_status,
    read_routes,
    select_text_elements,
    serve,
)

SITE = Path(__file__).resolve().parent / "fixtures" / "pages_browser_ux_collect" / "site"
SHA = "4b3ab3b0123456789abcdef0123456789abcdef0"


# --- arguments (AC1) ---------------------------------------------------------------------------

def test_viewports_always_include_the_mandatory_widths():
    assert parse_viewports("1280") == [320, 390, 1280]
    assert parse_viewports("") == [320, 390]
    assert parse_viewports("390, 320") == [320, 390]
    for bad in ("0", "-1", "abc", "390px"):
        with pytest.raises(ValueError):
            parse_viewports(bad)


def test_themes_are_light_and_dark_only():
    assert parse_themes("light,dark") == ["light", "dark"]
    assert parse_themes("dark") == ["dark"]
    for bad in ("", "sepia", "light,auto"):
        with pytest.raises(ValueError):
            parse_themes(bad)


def test_routes_are_plain_site_paths(tmp_path):
    assert normalize_route(" /risk-preflight/ ") == "/risk-preflight/"
    for bad in ("risk/", "//evil.example/", "https://example.com/", "/a/../b/", "/a?x=1", "/a#top"):
        with pytest.raises(ValueError):
            normalize_route(bad)
    listing = tmp_path / "routes.txt"
    listing.write_text("# comment\n/\n\n/b/\n/\n", encoding="utf-8")
    assert read_routes(["/a/"], str(listing)) == ["/a/", "/", "/b/"]


def test_argument_problems_cover_dir_commit_and_source(tmp_path):
    assert argument_problems(str(tmp_path), "4b3ab3b", "jekyll_site") == []
    problems = argument_problems(str(tmp_path / "missing"), "HEAD", "site")
    assert len(problems) == 3
    assert argument_problems(str(tmp_path), "4B3AB3B", "site_src") != []  # uppercase is not what git prints


def test_base_path_and_url():
    assert normalize_base_path("/") == "/"
    assert normalize_base_path("Sado-Investment-Lab") == "/Sado-Investment-Lab/"
    assert page_url("http://127.0.0.1:1", "/Lab/", "/x/") == "http://127.0.0.1:1/Lab/x/"
    assert page_url("http://127.0.0.1:1", "/", "/") == "http://127.0.0.1:1/"


def test_only_local_requests_pass_the_gate():
    origin = "http://127.0.0.1:4000"
    assert is_local_request(origin + "/assets/a.css", origin)
    assert is_local_request("data:image/png;base64,AA", origin)
    assert not is_local_request("https://fonts.googleapis.com/css", origin)
    assert not is_local_request("http://127.0.0.1:40001/x", origin)  # another port is not ours


def test_markdown_flag_only_for_site_src(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "index.html").write_text("<p>a</p>", encoding="utf-8")
    (tmp_path / "b.md").write_text("# b", encoding="utf-8")
    assert markdown_flag("jekyll_site", tmp_path, "/a/") is None
    assert markdown_flag("site_src", tmp_path, "/a/") is False
    assert markdown_flag("site_src", tmp_path, "/b/") is True
    assert markdown_flag("site_src", tmp_path, "/nowhere/") is None  # judge: may be Markdown -> UNKNOWN


def test_cli_rejects_bad_arguments_before_any_browser(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--site-dir", str(tmp_path), "--commit", "nothex", "--source", "jekyll_site", "--route", "/"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        main(["--site-dir", str(tmp_path), "--commit", "4b3ab3b", "--source", "jekyll_site"])  # no route
    with pytest.raises(SystemExit):
        main(["--site-dir", str(tmp_path), "--commit", "4b3ab3b", "--source", "jekyll_site", "--route", "x"])
    assert "route" in capsys.readouterr().err


# --- "child only" rule (AC3 / 7344589964 #4) ---------------------------------------------------

def raw(index, ancestors, own, text, **extra):
    return {"index": index, "ancestors": ancestors, "own_text": own, "text": text, "selector": f"e{index}",
            "color": "rgb(0, 0, 0)", "font_size_px": 16, "font_weight": "400", "background_chain": [], **extra}


def test_container_without_own_text_is_not_measured():
    # <p><strong><a>同じ文字</a></strong></p>: only the link carries the text
    rows = [raw(0, [], "", "同じ文字"), raw(1, [0], "", "同じ文字"), raw(2, [1, 0], "同じ文字", "同じ文字")]
    assert [row["selector"] for row in select_text_elements(rows)] == ["e2"]


def test_same_text_child_wins_over_parent():
    # parent whose own text is only whitespace-normalised duplicate of a child's text
    rows = [raw(0, [], " 同じ ", "同じ"), raw(1, [0], "同じ", "同じ")]
    assert [row["selector"] for row in select_text_elements(rows)] == ["e1"]


def test_parent_with_its_own_words_is_kept_beside_the_link():
    # <p>前置き <a>リンク</a></p>: both carry their own words (different colours possible)
    rows = [raw(0, [], "前置き", "前置き リンク"), raw(1, [0], "リンク", "リンク")]
    kept = select_text_elements(rows)
    assert [row["selector"] for row in kept] == ["e0", "e1"]
    assert kept[0]["text"] == "前置き"
    assert set(kept[0]) == {"selector", "text", "color", "font_size_px", "font_weight", "aria_hidden", "hidden",
                            "in_closed_details", "is_summary", "background_chain"}


# --- output shape (AC2 / AC5) ------------------------------------------------------------------

def test_theme_switch_failure_is_recorded_not_passed():
    measured = {"text_elements_raw": [], "controls": []}
    ok = measured_page("/", "dark", 390, None, {"applied": "dark", "timed_out": False}, measured, 0)
    assert ok["theme_switch_failed"] is False
    stuck = measured_page("/", "dark", 390, None, {"applied": "light", "timed_out": False}, measured, 0)
    late = measured_page("/", "dark", 390, None, {"applied": "dark", "timed_out": True}, measured, 0)
    assert stuck["theme_switch_failed"] and late["theme_switch_failed"]


def test_failed_page_stays_in_output_and_judges_unknown():
    pages = [failed_page("/broken/", theme, 390, None, "HTTP 404", 0) for theme in ("light", "dark")]
    document = build_document(commit=SHA, source="jekyll_site", site_dir="_site", base_path="/", routes=["/broken/"],
                              viewports=[320, 390], themes=["light", "dark"], pages=pages, blocked_total=0)
    assert document["schema"] == OBSERVATION_SCHEMA
    assert document["provenance"]["render_failures"] == 2
    assert {page["render_error"] for page in document["pages"]} == {"HTTP 404"}
    report = run_checks(document)
    assert report["overall"] == UNKNOWN
    assert report["checks"]["C02"]["status"] == UNKNOWN and report["checks"]["C04"]["status"] == UNKNOWN


def test_provenance_carries_the_inputs():
    document = build_document(commit=SHA, source="site_src", site_dir="site-src", base_path="Lab", routes=["/"],
                              viewports=[320, 390], themes=["light"], pages=[], blocked_total=3)
    prov = document["provenance"]
    assert (prov["commit"], prov["source"], prov["base_path"], prov["routes"]) == (SHA, "site_src", "/Lab/", ["/"])
    assert prov["blocked_external_requests"] == 3


# --- local server (no browser) -----------------------------------------------------------------

def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_server_is_local_and_respects_base_path():
    with serve(SITE, "/Lab/") as origin:
        assert origin.startswith("http://127.0.0.1:")
        assert fetch(origin + "/Lab/pass/") == 200
        assert fetch(origin + "/Lab/assets/style.css") == 200
        assert fetch(origin + "/pass/") == 404  # outside the base path
        assert fetch(origin + "/Lab/missing/") == 404


@pytest.mark.parametrize("base", ["/", "/Lab/"])
@pytest.mark.parametrize("attack", ["/%2F..%2F..%2F..%2Fetc%2Fpasswd", "/..%2F..%2F..%2Fetc/passwd", "//etc/passwd",
                                    "/%252F..%252Fetc%252Fpasswd", "/../../../etc/passwd"])
def test_server_never_leaves_the_site_directory(base, attack):
    # Amazon Q review 6159251844: percent-encoded slashes / dot segments must not reach files outside the site.
    import http.client
    import urllib.parse
    with serve(SITE, base) as origin:
        parts = urllib.parse.urlsplit(origin)
        connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
        connection.request("GET", base.rstrip("/") + attack)  # raw request line, no client-side normalisation
        response = connection.getresponse()
        body = response.read()
        connection.close()
    assert response.status == 404
    assert b"root:" not in body


# --- end to end with a real browser (AC7) ------------------------------------------------------

READY, NOT_READY_REASON = playwright_status()
needs_browser = pytest.mark.skipif(not READY, reason=f"Playwright/Chromium unavailable: {NOT_READY_REASON}")


@pytest.fixture(scope="module")
def collected():
    from scripts.pages_browser_ux_collect import collect
    return collect(site_dir=str(SITE), routes=["/pass/", "/fail/", "/unknown/", "/external/", "/missing/"],
                   viewports=[320, 390], themes=["light", "dark"], commit=SHA, source="jekyll_site")


def judged(document, route):
    return run_checks({**document, "pages": [page for page in document["pages"] if page["route"] == route]})


@needs_browser
def test_e2e_one_page_per_route_theme_viewport(collected):
    combos = {(page["route"], page["theme"], page["viewport"]) for page in collected["pages"]}
    assert len(collected["pages"]) == len(combos) == 5 * 2 * 2
    assert collected["provenance"]["render_failures"] == 4  # /missing/ x 2 themes x 2 viewports


@needs_browser
@pytest.mark.parametrize("route,expected", [("/pass/", PASS), ("/fail/", FAIL), ("/unknown/", UNKNOWN),
                                            ("/external/", PASS), ("/missing/", UNKNOWN)])
def test_e2e_judge_results(collected, route, expected):
    assert judged(collected, route)["overall"] == expected


@needs_browser
def test_e2e_fail_page_findings(collected):
    report = judged(collected, "/fail/")
    c02, c04 = report["checks"]["C02"], report["checks"]["C04"]
    assert {(where["theme"]) for group in c02["failure_groups"] for where in group["where"]} == {"dark"}
    assert c04["failure_groups"][0]["height_px"] == 30
    assert judged(collected, "/unknown/")["checks"]["C02"]["unknown_by_reason"] == {
        "background image on an intermediate element": 4}


@needs_browser
def test_e2e_measures_after_the_transition(collected):
    page = next(p for p in collected["pages"] if (p["route"], p["theme"], p["viewport"]) == ("/pass/", "dark", 390))
    assert page["theme_switch_failed"] is False and page["theme_switch"]["applied"] == "dark"
    assert page["theme_switch"]["waited_animations"] > 0
    heading = next(row for row in page["text_elements"] if row["selector"] == "main > h1")
    assert heading["color"] == "rgb(236, 236, 236)"  # final dark colour, not mid-transition
    assert heading["background_chain"][-1]["tag"] == "html"


@needs_browser
def test_e2e_text_rules(collected):
    page = next(p for p in collected["pages"] if (p["route"], p["theme"], p["viewport"]) == ("/pass/", "light", 320))
    by_text = {row["text"]: row for row in page["text_elements"]}
    assert by_text["同じ文字"]["selector"].endswith("> a")  # child only, the <p>/<strong> are not rows
    assert sum(1 for row in page["text_elements"] if row["text"] == "同じ文字") == 1
    assert by_text["飾りの文字"]["aria_hidden"] is True
    assert by_text["読み上げ専用の文字"]["hidden"] is True
    assert by_text["閉じた詳細の見出し"]["is_summary"] is True and by_text["閉じた詳細の見出し"]["hidden"] is False
    inner = by_text["閉じた詳細の中身"]
    assert inner["in_closed_details"] is True and inner["is_summary"] is False


@needs_browser
def test_e2e_controls_and_regions(collected):
    page = next(p for p in collected["pages"] if (p["route"], p["theme"], p["viewport"]) == ("/pass/", "light", 390))
    kinds = {(row["kind"], row["region"]) for row in page["controls"]}
    assert {("summary", "main"), ("button", "main"), ("a.codex-action", "main"), ("link", "nav"),
            ("link", "breadcrumb")} <= kinds
    inline = [row for row in page["controls"] if row["kind"] == "link" and row["region"] == "main"]
    assert inline and all(row["inline"] for row in inline)
    assert all(row["height_px"] >= 44 for row in page["controls"] if row["kind"] != "link")


@needs_browser
def test_e2e_external_requests_are_blocked_and_counted(collected):
    pages = [p for p in collected["pages"] if p["route"] == "/external/"]
    assert all(page["blocked_external_requests"] == 2 for page in pages)
    assert collected["provenance"]["blocked_external_requests"] == 2 * 2  # 2 per load x 2 viewports
