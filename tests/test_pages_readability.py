import json

from scripts.pages_readability import compare, count_text, main, scan


def write(site, route, body):
    d = site / route.strip("/") if route.strip("/") else site
    d.mkdir(parents=True, exist_ok=True)
    (d / "index.html").write_text(f"<html><body>{body}<script>PARTIAL</script></body></html>", encoding="utf-8")


def test_count_categories():
    c = count_text("全体状態: 一部情報不足 PARTIAL / STALE。company-research:6622:earnings-engine と trade_intent_not_supplied。"
                   "第4節を参照。変化がないという意味ではありません。売買指示を生成しません。")
    assert c == {"status": 2, "internal": 2, "negation": 2, "section": 1}


def test_script_and_comments_are_ignored(tmp_path):
    write(tmp_path, "/a/", "<!-- PARTIAL --> ふつうの文")
    assert scan(tmp_path) == {}


def test_compare_increase_fails_decrease_passes():
    base = {"/a/": {"status": 5, "internal": 0, "negation": 1, "section": 0}}
    assert compare({"/a/": {"status": 4, "internal": 0, "negation": 1, "section": 0}}, base) == []
    assert compare({"/a/": {"status": 8, "internal": 0, "negation": 1, "section": 0}}, base) == []
    assert compare({"/a/": {"status": 9, "internal": 0, "negation": 1, "section": 0}}, base) == [("/a/", "status", 8, 9)]
    assert compare({"/a/": {"status": 5, "internal": 1, "negation": 1, "section": 0}}, base) == [("/a/", "internal", 0, 1)]


def test_new_page_allowance():
    assert compare({"/n/": {"status": 3, "internal": 0, "negation": 3, "section": 0}}, {}) == []
    bad = compare({"/n/": {"status": 0, "internal": 1, "negation": 0, "section": 1}}, {})
    assert ("/n/", "internal", 0, 1) in bad and ("/n/", "section", 0, 1) in bad


def test_check_update_roundtrip(tmp_path, capsys):
    site = tmp_path / "site"
    write(site, "/", "PARTIAL PARTIAL 分かりません")
    b = tmp_path / "b.json"
    assert main(["update", str(site), "--baseline", str(b)]) == 0
    assert json.loads(b.read_text())["pages"]["/"]["status"] == 2
    assert main(["check", str(site), "--baseline", str(b)]) == 0
    write(site, "/", "PARTIAL PARTIAL 分かりません 第1節")
    assert main(["check", str(site), "--baseline", str(b)]) == 1
    assert "節番号: 0 → 1" in capsys.readouterr().out
