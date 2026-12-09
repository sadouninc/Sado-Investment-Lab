"""#1399 (#1395 S3): 購入前リスクチェック /risk-check/ の生成テスト。

担当: 🪐ソラ（SORA_SCHEDULED）

合成の read model だけを使う（実データ・保有・約定は読まない）。表示ロジック
（riskCheckCore）は node があれば node で実行して確かめる。
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
spec = importlib.util.spec_from_file_location("build_risk_check", HERE / "build_risk_check.py")
brc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(brc)

NODE = shutil.which("node")

INDEX = {
    "schema_version": 1,
    "as_of": "2026-12-09",
    "notice": "synthetic",
    "freshness_rules": {"item_stale_after_days": 30, "source_stale_after_days": 7, "max_relation_hops": 1},
    "source_coverage": {
        "news_theme": {"status": "OK", "path": "data/candidates/news-theme.json", "last_updated": "2026-12-08"},
        "earnings_change": {"status": "MISSING", "path": "data/candidates/earnings-change.json", "last_updated": None, "note": "ファイルがない"},
        "relations": {"status": "STALE", "path": "data/research/security-relations.json", "last_updated": None, "note": "情報源に更新日がないため鮮度を確認できない"},
    },
    "relations": {"loaded": 1, "excluded": {"missing_source_url": 0, "invalid": 0}},
    "dropped_without_evidence": {},
    "securities": {
        "9999": {
            "security_code": "9999",
            "name": "合成テスト工業",
            "direct": [
                {
                    "kind": "THEME_EVIDENCE", "source": "news_theme", "summary": "合成: 主要顧客の設備投資が延期",
                    "source_url": "https://example.com/a", "source_urls": ["https://example.com/a"], "source_ref": [],
                    "occurred_at": "2026-12-01", "fetched_at": "2026-12-02T00:00:00Z",
                    "freshness": "FRESH", "age_days": 8, "confidence": "UNKNOWN",
                },
                {
                    "kind": "RESEARCH_NOTE", "source": "research_notes", "summary": "合成ノート",
                    "source_url": None, "source_urls": [], "source_ref": ["03_Companies/X/9999_note.md"],
                    "occurred_at": "2026-08-01", "fetched_at": None,
                    "freshness": "STALE", "age_days": 130, "confidence": "UNKNOWN",
                },
            ],
            "indirect": [
                {
                    "kind": "DEVELOPING_SIGNAL", "source": "developing_signals", "summary": "合成: 輸出規制の強化",
                    "source_url": None, "source_urls": ["javascript:alert(1)", "https://example.com/b"], "source_ref": [],
                    "occurred_at": "2026-12-03", "fetched_at": None,
                    "freshness": "FRESH", "age_days": 6, "confidence": "UNKNOWN",
                    "via": {
                        "from": "9999", "to": {"type": "POLICY", "id": "export-control", "name": "輸出管理"},
                        "relation": "REGULATED_BY", "direction": "TO_AFFECTS_FROM", "path_note": "主要製品が規制対象",
                        "source_url": "https://example.com/rel", "observed_at": "2026-12-01", "fetched_at": "2026-12-01T00:00:00Z",
                        "freshness": "FRESH", "age_days": 8, "confidence": "SUPPORTING", "added_by": "❤️レイ",
                    },
                    "origin": {"type": "POLICY", "id": "export-control"},
                }
            ],
            "upcoming": [
                {
                    "kind": "EVENT", "source": "events:earnings", "summary": "合成 第3四半期決算発表",
                    "source_url": "https://example.com/ir", "source_urls": ["https://example.com/ir"], "source_ref": [],
                    "occurred_at": None, "fetched_at": "2026-12-07T08:45:00Z",
                    "freshness": "FRESH", "age_days": 2, "confidence": "UNKNOWN",
                    "event_date": "2026-12-15", "event_status": "CONFIRMED",
                }
            ],
            "coverage": {
                "news_theme": {"status": "OK", "path": "data/candidates/news-theme.json", "last_updated": "2026-12-08"},
                "earnings_change": {"status": "MISSING", "path": "data/candidates/earnings-change.json", "last_updated": None, "note": "ファイルがない"},
                "relations": {"status": "STALE", "path": "data/research/security-relations.json", "last_updated": None},
            },
        },
        "285A": {
            "security_code": "285A", "name": None, "direct": [], "indirect": [], "upcoming": [],
            "coverage": {"news_theme": {"status": "OK", "path": "x", "last_updated": "2026-12-08"}},
        },
    },
}

# 出力に出してはいけない判定語・売買語・合成点数（表示文言・スクリプトの両方）。
FORBIDDEN_OUTPUT = [
    "BUY", "SELL", "HOLD", "AVOID", "BUY_WATCH", "REENTRY", "PASS", "BLOCK",
    "買い推奨", "売り推奨", "買うべき", "売るべき", "買い時", "売り時", "買い候補", "おすすめ",
    "スコア", "score", "総合点", "合成点", "リスクなし。", "問題なし。", "安全です",
]

STORAGE_OR_SEND = [
    "localStorage", "sessionStorage", "indexedDB", "document.cookie", "XMLHttpRequest",
    "sendBeacon", "WebSocket", "EventSource", "pushState", "replaceState", "location.hash",
    "location.search", "location.assign", "location.replace", "window.open", "postMessage",
    "serviceWorker", "caches.",
]


def _page(as_of: str = "2026-12-09") -> str:
    return brc.page_content(as_of)


def _scripts(page: str) -> list[str]:
    return re.findall(r"<script\b[^>]*>(.*?)</script>", page, flags=re.S)


@unittest.skipUnless(NODE, "node is required to execute the page logic")
class CoreLogicTest(unittest.TestCase):
    """riskCheckCore を node で実行し、表示モデルを確かめる。"""

    def run_core(self, index: dict, code: str) -> dict:
        config = json.loads(brc._config_json().replace("<\\/", "</"))
        harness = (
            brc.SCRIPT
            + "\nconst core = riskCheckCore(" + json.dumps(config, ensure_ascii=False) + ");\n"
            + "process.stdout.write(JSON.stringify(core.view(" + json.dumps(index, ensure_ascii=False)
            + ", " + json.dumps(code, ensure_ascii=False) + ")));\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.js"
            path.write_text(harness, encoding="utf-8")
            out = subprocess.run([NODE, str(path)], capture_output=True, text=True, check=True, timeout=30)
        return json.loads(out.stdout)

    def test_found_in_30_second_order_with_coverage_gap(self):
        view = self.run_core(INDEX, "９９９９ ")  # 全角・空白も正規化する
        self.assertEqual("found", view["status"])
        self.assertEqual("9999", view["code"])
        self.assertEqual("合成テスト工業", view["name"])
        self.assertEqual("2026-12-09", view["asOf"])
        # MISSING / STALE があるときは「欠けている」側の文言・状態になる。
        self.assertTrue(view["coverageGap"])
        self.assertEqual(brc.TEXT["coverage_gap"], view["coverageMessage"])
        by_key = {row["key"]: row for row in view["coverage"]}
        self.assertEqual("unavailable", by_key["earnings_change"]["state"])
        self.assertIn("MISSING", by_key["earnings_change"]["statusLabel"])
        self.assertEqual("stale", by_key["relations"]["state"])
        self.assertIn("STALE", by_key["relations"]["statusLabel"])
        # OK でも「問題なし」「リスクなし」とは言わない。
        self.assertEqual("確認できた", by_key["news_theme"]["statusLabel"])
        self.assertEqual(1, len(view["indirect"]))
        self.assertEqual(2, len(view["direct"]))
        self.assertEqual(1, len(view["upcoming"]))
        self.assertEqual(brc.TEXT["priced_in"], view["pricedIn"])
        self.assertTrue(view["pricedIn"].startswith("UNKNOWN"))

    def test_indirect_path_is_one_line_with_via_evidence(self):
        item = self.run_core(INDEX, "9999")["indirect"][0]
        self.assertEqual("9999 → 規制 → 輸出管理（主要製品が規制対象）", item["path"])
        self.assertEqual("https://example.com/rel", item["viaLink"])
        self.assertEqual("裏付けあり", item["viaConfidence"])
        # http(s) 以外の URL はリンクにしない。
        self.assertEqual(["https://example.com/b"], [link["href"] for link in item["links"]])

    def test_repository_reference_links_to_public_repo_and_confidence_stays_unknown(self):
        note = self.run_core(INDEX, "9999")["direct"][1]
        self.assertEqual(
            [brc.REPO_BLOB_BASE + "03_Companies/X/9999_note.md"], [link["href"] for link in note["links"]]
        )
        self.assertEqual("stale", note["freshnessState"])
        self.assertEqual("未評価（UNKNOWN）", note["confidence"])

    def test_unknown_code_says_no_evidence_is_not_no_risk(self):
        view = self.run_core(INDEX, "1234")
        self.assertEqual("not_found", view["status"])
        self.assertEqual("この銘柄の根拠はまだありません（リスクがないという意味ではありません）。", view["message"])
        self.assertTrue(view["coverageGap"])
        self.assertEqual({"news_theme", "earnings_change", "relations"}, {row["key"] for row in view["coverage"]})

    def test_invalid_input_is_rejected_without_lookup(self):
        self.assertEqual("invalid", self.run_core(INDEX, "abc")["status"])
        self.assertEqual("invalid", self.run_core(INDEX, "")["status"])
        self.assertEqual("invalid", self.run_core(INDEX, "12345")["status"])

    def test_empty_security_and_empty_coverage_are_not_shown_as_safe(self):
        view = self.run_core(INDEX, "285a")
        self.assertEqual("found", view["status"])
        self.assertEqual("285A", view["code"])
        self.assertFalse(view["coverageGap"])  # 唯一の源は OK
        self.assertIn("リスクがないという意味ではありません", view["emptyDirect"])
        self.assertIn("リスクがないという意味ではありません", view["emptyIndirect"])
        self.assertIn("予定がないという意味ではありません", view["emptyUpcoming"])
        self.assertIn("リスクなし」を意味しません", view["coverageMessage"])
        no_coverage = copy.deepcopy(INDEX)
        no_coverage["securities"]["285A"]["coverage"] = {}
        self.assertTrue(self.run_core(no_coverage, "285A")["coverageGap"])
        unknown_status = copy.deepcopy(INDEX)
        unknown_status["securities"]["285A"]["coverage"] = {"news_theme": {"status": "WEIRD"}}
        view = self.run_core(unknown_status, "285A")
        self.assertTrue(view["coverageGap"])
        self.assertEqual("unknown", view["coverage"][0]["state"])


class PrivacyContractTest(unittest.TestCase):
    """入力を保存・送信しないこと（ストレージ API・通信先の静的確認）。"""

    def test_only_one_same_site_json_fetch(self):
        page = _page()
        code = "\n".join(_scripts(page))
        self.assertEqual(1, len(re.findall(r"\bfetch\(", code)))
        self.assertIn("fetch(dataUrl.href", code)
        self.assertIn("new URL(config.dataFile, window.location.href)", code)
        self.assertIn("dataUrl.origin !== window.location.origin", code)
        self.assertEqual("security-risk-index.json", brc.DATA_FILE_NAME)
        # 入力値は通信に使わない（fetch に渡るのは設定のファイル名だけ）。
        fetch_line = next(line for line in code.splitlines() if "fetch(" in line)
        self.assertNotIn("input", fetch_line)
        self.assertNotIn("raw", fetch_line)

    def test_no_storage_cookie_url_or_external_send(self):
        page = _page()
        for token in STORAGE_OR_SEND:
            self.assertNotIn(token, page, token)
        self.assertNotRegex(page, r"<script[^>]+src=")
        self.assertNotRegex(page, r"<(img|iframe|link)\b")

    def test_input_is_not_submitted_or_remembered(self):
        page = _page()
        input_tag = re.search(r"<input\b[^>]*>", page).group(0)
        self.assertNotIn("name=", input_tag)
        self.assertIn('autocomplete="off"', input_tag)
        form_tag = re.search(r"<form\b[^>]*>", page).group(0)
        self.assertNotIn("action=", form_tag)
        self.assertNotIn("method=", form_tag)
        self.assertIn("event.preventDefault()", page)
        self.assertIn("入力した銘柄コードは保存も送信もしません", page)

    def test_data_is_rendered_as_text_not_html(self):
        code = "\n".join(_scripts(_page()))
        self.assertNotIn("innerHTML", code)
        self.assertNotIn("outerHTML", code)
        self.assertNotIn("insertAdjacentHTML", code)
        self.assertNotIn("document.write", code)
        self.assertNotIn("eval(", code)


class WordingAndDesignContractTest(unittest.TestCase):
    def test_no_verdict_trade_or_score_words(self):
        page = _page()
        for word in FORBIDDEN_OUTPUT:
            if word.isascii():
                # 英字は単語として（SHAREHOLDER の HOLD などは対象外）。
                self.assertNotRegex(page, rf"(?<![A-Za-z_]){re.escape(word)}(?![A-Za-z_])", word)
            else:
                self.assertNotIn(word, page, word)
        # 冒頭で「出さない」ことと、欠けが安全に見えないことを明記する。
        self.assertIn("売買の推奨・判定・点数は出しません", page)
        self.assertIn("「リスクなし」を意味しません", page)

    def test_display_order_and_links(self):
        page = _page()
        order = [page.index(token) for token in ("'情報の充足状況'", "'直接の根拠'", "'間接の根拠（関係を1段たどる）'", "'次に決まること'", "'織り込み'")]
        self.assertEqual(sorted(order), order)
        self.assertIn("{{ '/risk-preflight/' | relative_url }}", page)
        self.assertIn("permalink: /risk-check/", page)
        self.assertIn("layout: site", page)

    def test_uses_existing_design_system_only(self):
        page = _page()
        css = (HERE / "design-system.css").read_text(encoding="utf-8")
        classes = re.findall(r'class="([^"]*)"', page) + re.findall(r"'class': '([^']*)'", page)
        used = {name for value in classes for name in value.split() if name.startswith("codex-")}
        self.assertGreaterEqual(len(used), 8)
        for cls in used:
            self.assertRegex(css, rf"\.{re.escape(cls)}\b", cls)
        for token in set(re.findall(r"var\((--codex-[a-z0-9-]+)\)", page)):
            self.assertIn(token + ":", css, token)
        # 新しい色を作らない（色はトークン経由のみ）。
        self.assertNotRegex(brc.STYLE, r"#[0-9a-fA-F]{3,8}\b")
        self.assertNotRegex(brc.STYLE, r"rgb|hsl")
        for state in re.findall(r'"state":\s*"([a-z]+)"', brc._config_json()):
            self.assertIn(f'[data-state="{state}"]', css, state)

    def test_no_liquid_or_script_break_inside_script(self):
        script = brc.SCRIPT + brc._config_json()
        self.assertNotIn("{{", script)
        self.assertNotIn("{%", script)
        self.assertNotIn("</", brc._config_json())


class BuildTest(unittest.TestCase):
    def test_build_copies_index_and_writes_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "security-risk-index.json"
            src.write_text(json.dumps(INDEX, ensure_ascii=False), encoding="utf-8")
            site = Path(tmp) / "site" / "risk-check"
            page = brc.build(src, site)
            self.assertEqual(INDEX, json.loads((site / "security-risk-index.json").read_text(encoding="utf-8")))
            text = page.read_text(encoding="utf-8")
            self.assertIn("根拠データの基準日: 2026-12-09", text)
            self.assertIn("permalink: /risk-check/", text)

    def test_build_fails_closed_without_valid_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site"
            with self.assertRaises(brc.RiskCheckBuildError):
                brc.build(Path(tmp) / "missing.json", site)
            # 読み込み・検証に失敗したら、出力先を作らない（部分的な出力を残さない）。
            self.assertFalse(site.exists())
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({**INDEX, "schema_version": 2}), encoding="utf-8")
            with self.assertRaises(brc.RiskCheckBuildError):
                brc.build(bad, site)
            self.assertFalse(site.exists())
            broken = Path(tmp) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            with self.assertRaises(brc.RiskCheckBuildError):
                brc.build(broken, site)
            self.assertFalse(site.exists())

    def test_as_of_is_escaped(self):
        self.assertNotIn("<b>", brc.page_content(brc.html.escape("<b>")))

    def test_navigation_and_workflow_wiring(self):
        nav = json.loads((HERE / "navigation-v1.json").read_text(encoding="utf-8"))
        rows = [row for row in nav["routes"] if row.get("route") == "/risk-check/"]
        self.assertEqual(1, len(rows))
        self.assertEqual("decide", rows[0]["primary_journey_stage"])
        self.assertEqual("/", rows[0]["parent_route"])
        self.assertEqual("購入前リスクチェック", rows[0]["user_facing_label_ja"])
        workflow = (ROOT / ".github" / "workflows" / "publish-site.yml").read_text(encoding="utf-8")
        generate = workflow.index(
            "python3 -m scripts.risk_check.build_security_risk_index --output data/generated/public/security-risk-index.json"
        )
        publish = workflow.index("python3 .github/pages/build_risk_check.py")
        self.assertLess(workflow.index("python3 .github/pages/build_site.py"), generate)
        self.assertLess(generate, publish)


if __name__ == "__main__":
    unittest.main()
