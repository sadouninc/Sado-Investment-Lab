"""scripts/pages_view.py: PR の写しは作るときの baseurl の下に置く（CSS が読めるように）。"""

from scripts.pages_view import base_for, page_url, root_url, route_name, serve_url


def test_production_base():
    assert base_for("production") == "Sado-Investment-Lab"


def test_pr_preview_base_matches_preview_baseurl():
    assert base_for("pr-1889") == "sadouninc/Sado-Investment-Lab/pages-previews/pr-1889"


def test_serve_url_production():
    assert serve_url(8766, "production") == "http://127.0.0.1:8766/Sado-Investment-Lab/"


def test_serve_url_pr_preview():
    assert serve_url(8766, "pr-1891") == "http://127.0.0.1:8766/sadouninc/Sado-Investment-Lab/pages-previews/pr-1891/"


def test_root_url_shape():
    assert root_url(8766, "Sado-Investment-Lab") == "http://127.0.0.1:8766/Sado-Investment-Lab/"


def test_serve_url_uses_root_url():
    for ns in ("production", "pr-1903"):
        assert serve_url(8766, ns) == root_url(8766, base_for(ns))


def test_page_url_routes():
    base = base_for("pr-1903")
    assert page_url(8766, base, "/") == root_url(8766, base)
    assert page_url(8766, base, "") == root_url(8766, base)
    assert page_url(8766, base, "/companies/") == root_url(8766, base) + "companies/"
    assert page_url(8766, "Sado-Investment-Lab", "decide") == "http://127.0.0.1:8766/Sado-Investment-Lab/decide/"


def test_route_name():
    assert route_name("/") == "home"
    assert route_name("") == "home"
    assert route_name("/companies/") == "companies"
    assert route_name("/a/b/") == "a_b"
