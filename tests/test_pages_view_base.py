"""scripts/pages_view.py: PR の写しは作るときの baseurl の下に置く（CSS が読めるように）。"""

from scripts.pages_view import base_for


def test_production_base():
    assert base_for("production") == "Sado-Investment-Lab"


def test_pr_preview_base_matches_preview_baseurl():
    assert base_for("pr-1889") == "sadouninc/Sado-Investment-Lab/pages-previews/pr-1889"
