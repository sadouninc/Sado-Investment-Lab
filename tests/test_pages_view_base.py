"""scripts/pages_view.py: PR の写しは作るときの baseurl の下に置く（CSS が読めるように）。"""

from scripts.pages_view import base_for, serve_url


def test_production_base():
    assert base_for("production") == "Sado-Investment-Lab"


def test_pr_preview_base_matches_preview_baseurl():
    assert base_for("pr-1889") == "sadouninc/Sado-Investment-Lab/pages-previews/pr-1889"


def test_serve_url_production():
    assert serve_url(8766, "production") == "http://127.0.0.1:8766/Sado-Investment-Lab/"


def test_serve_url_pr_preview():
    assert serve_url(8766, "pr-1891") == "http://127.0.0.1:8766/sadouninc/Sado-Investment-Lab/pages-previews/pr-1891/"
