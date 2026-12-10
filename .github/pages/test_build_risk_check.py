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

    def run_js(self, expression: str) -> object:
        config = json.loads(brc._config_json().replace("<\\/", "</"))
        harness = (
            brc.SCRIPT
            + "\nconst core = riskCheckCore(" + json.dumps(config, ensure_ascii=False) + ");\n"
            + "process.stdout.write(JSON.stringify(" + expression + "));\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.js"
            path.write_text(harness, encoding="utf-8")
            out = subprocess.run([NODE, str(path)], capture_output=True, text=True, check=True, timeout=30)
        return json.loads(out.stdout)

    def test_coverage_is_one_line_summary_with_counts(self):
        # #1403 仕様1: 欠けがあるときは要約の見出しが警告文になり、内訳の数が出る。
        view = self.run_core(INDEX, "9999")
        self.assertEqual("欠けている情報源があります（見られなかった 1 / 古い 1 / 確認できた 1）", view["coverageSummary"])
        not_applicable = copy.deepcopy(INDEX)
        not_applicable["securities"]["9999"]["coverage"]["events:policy"] = {
            "status": "NOT_APPLICABLE", "last_updated": None, "note": "銘柄に結び付くイベントを持たない情報源",
        }
        not_applicable["securities"]["9999"]["coverage"]["mystery"] = {"status": "WEIRD"}
        view = self.run_core(not_applicable, "9999")
        self.assertEqual(
            "欠けている情報源があります（見られなかった 1 / 古い 1 / 状態不明 1 / 対象外 1 / 確認できた 1）",
            view["coverageSummary"],
        )
        by_key = {row["key"]: row for row in view["coverage"]}
        # チップは短く「対象外」、理由は行の本文（note）に残る。
        self.assertEqual("対象外", by_key["events:policy"]["statusLabel"])
        self.assertEqual("銘柄に結び付くイベントを持たない情報源", by_key["events:policy"]["note"])
        # 欠けがないときは「確認できた情報源」だが「リスクなし」とは言わない。
        ok = self.run_core(INDEX, "285A")
        self.assertEqual("確認できた情報源（確認できた 1）", ok["coverageSummary"])
        self.assertIn("「リスクなし」を意味しません", ok["coverageMessage"])
        # 根拠なし（index に無い銘柄）は常に欠けている側の要約。
        missing = self.run_core(INDEX, "1234")
        self.assertTrue(missing["coverageSummary"].startswith("欠けている情報源があります（"))
        empty = copy.deepcopy(INDEX)
        empty["securities"]["285A"]["coverage"] = {}
        self.assertEqual("欠けている情報源があります（情報源 0）", self.run_core(empty, "285A")["coverageSummary"])

    def test_times_are_jst_and_dates_stay_dates(self):
        # #1403 仕様2: YYYY-MM-DD HH:MM JST。日付だけは日付のまま。TZ 無しは推測しない。
        cases = {
            "2026-12-03T11:30:00Z": "2026-12-03 20:30 JST",
            "2026-12-03T20:30:00+09:00": "2026-12-03 20:30 JST",
            "2026-12-31T15:05:59.123Z": "2027-01-01 00:05 JST",
            "2026-12-03T10:00:00-05:00": "2026-12-04 00:00 JST",
            "2026-12-03T11:30Z": "2026-12-03 20:30 JST",
            "2026-12-03": "2026-12-03",
            "2026-12-03T11:30:00": "2026-12-03T11:30:00",
            "2026-13-03T11:30:00Z": "2026-13-03T11:30:00Z",
            # ❤️レイ 6254667928 P3-1: 繰り上がり・実在しない時差は換算しない。
            "2026-02-30T00:00:00Z": "2026-02-30T00:00:00Z",
            "2026-02-29T00:00:00Z": "2026-02-29T00:00:00Z",
            "2028-02-29T00:00:00Z": "2028-02-29 09:00 JST",
            "2026-12-03T11:30:00+99:00": "2026-12-03T11:30:00+99:00",
            "2026-12-03T11:30:00+14:30": "2026-12-03T11:30:00+14:30",
            "2026-12-03T11:30:00+09:75": "2026-12-03T11:30:00+09:75",
            "2026-12-03T11:30:00+14:00": "2026-12-03 06:30 JST",
            "2026-12-03T24:00:00Z": "2026-12-03T24:00:00Z",
            "2026-12-03T11:30:60Z": "2026-12-03T11:30:60Z",
            "不明な値": "不明な値",
        }
        got = self.run_js("[" + ",".join("core.formatJst(" + json.dumps(k, ensure_ascii=False) + ")" for k in cases) + "]")
        self.assertEqual(list(cases.values()), got)
        self.assertIsNone(self.run_js("core.formatJst(null)"))
        view = self.run_core(INDEX, "9999")
        self.assertEqual("2026-12-02 09:00 JST", view["direct"][0]["fetchedAt"])
        self.assertEqual("2026-12-01", view["direct"][0]["occurredAt"])
        self.assertEqual("2026-12-07 17:45 JST", view["upcoming"][0]["fetchedAt"])
        self.assertEqual("2026-12-15", view["upcoming"][0]["eventDate"])
        self.assertEqual("2026-12-08", {r["key"]: r for r in view["coverage"]}["news_theme"]["lastUpdated"])

    def test_indirect_shows_relation_freshness_and_unknown_when_missing(self):
        # #1403 仕様4: 関係そのものの鮮度。read model に無ければ「未評価（UNKNOWN）」。
        item = self.run_core(INDEX, "9999")["indirect"][0]
        self.assertEqual("新しい", item["viaFreshness"])
        self.assertEqual("normal", item["viaFreshnessState"])
        self.assertEqual(8, item["viaAgeDays"])
        # TO_AFFECTS_FROM で発生元が経路の終点なら、経路の文面だけで足りる。
        self.assertIsNone(item["origin"])
        no_fresh = copy.deepcopy(INDEX)
        via = no_fresh["securities"]["9999"]["indirect"][0]["via"]
        del via["freshness"]
        del via["age_days"]
        item = self.run_core(no_fresh, "9999")["indirect"][0]
        self.assertEqual("未評価（UNKNOWN）", item["viaFreshness"])
        self.assertEqual("unknown", item["viaFreshnessState"])
        self.assertIsNone(item["viaAgeDays"])
        stale = copy.deepcopy(INDEX)
        stale["securities"]["9999"]["indirect"][0]["via"].update({"freshness": "STALE", "age_days": 90})
        item = self.run_core(stale, "9999")["indirect"][0]
        self.assertEqual(("stale", 90), (item["viaFreshnessState"], item["viaAgeDays"]))
        odd = copy.deepcopy(INDEX)
        odd["securities"]["9999"]["indirect"][0]["via"]["freshness"] = "UNKNOWN"
        self.assertEqual("未評価（UNKNOWN）", self.run_core(odd, "9999")["indirect"][0]["viaFreshness"])

    def test_from_affects_to_row_names_its_origin(self):
        # #1403 仕様4: FROM_AFFECTS_TO の行では、どちらが根拠の発生元かを明示する。
        index = copy.deepcopy(INDEX)
        index["securities"]["8888"] = {
            "security_code": "8888", "name": "合成部品", "direct": [], "indirect": [], "upcoming": [], "coverage": {},
        }
        row = copy.deepcopy(INDEX["securities"]["9999"]["direct"][0])
        row["via"] = {
            "from": "8888", "to": {"type": "SECURITY", "id": "9999", "name": "合成テスト工業"},
            "relation": "SUPPLIER", "direction": "FROM_AFFECTS_TO", "path_note": "主要部品を供給",
            "source_url": "https://example.com/rel2", "observed_at": "2026-12-05", "fetched_at": "2026-12-05T00:00:00Z",
            "freshness": "FRESH", "age_days": 4, "confidence": "CONFIRMED", "added_by": "❤️レイ",
        }
        row["origin"] = {"type": "SECURITY", "id": "8888"}
        index["securities"]["9999"]["indirect"].append(row)
        item = self.run_core(index, "9999")["indirect"][1]
        self.assertEqual("8888 → 仕入先 → 合成テスト工業（主要部品を供給）", item["path"])
        self.assertEqual("8888 合成部品（銘柄）", item["origin"])
        self.assertEqual("2026-12-05", item["viaObservedAt"])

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

    # ------------------------------------------------------------ #1411 調査範囲

    def _scoped(self, relations: dict, by_source: dict | None = None) -> dict:
        index = copy.deepcopy(INDEX)
        index["securities"]["9999"]["research_scope"] = {
            "relations": relations,
            "direct_by_source": by_source if by_source is not None else {
                "news_theme": {"count": 1, "source_status": "OK"},
                "earnings_change": {"count": 0, "source_status": "MISSING"},
                "research_notes": {"count": 0, "source_status": "STALE"},
                "developing_signals": {"count": 0, "source_status": "OK"},
                "events:policy": {"count": 0, "source_status": "NOT_APPLICABLE"},
                "events:earnings": {"count": 0, "source_status": "OK"},
            },
        }
        return index

    def test_scope_curated(self):
        view = self.run_core(self._scoped({"status": "CURATED", "count": 4, "source_status": "OK"}), "9999")
        scope = view["scope"]
        self.assertEqual("CURATED", scope["relationStatus"])
        self.assertEqual("関係データ: 4件", scope["relationTitle"])
        self.assertEqual("normal", scope["relationState"])
        self.assertEqual(
            "この銘柄が出てくる関係データは 4 件です。間接の根拠は、この関係を1段たどったものだけです。",
            scope["relationMessage"],
        )
        self.assertEqual(brc.TEXT["no_indirect"], view["emptyIndirect"])

    def test_scope_not_curated_says_why_indirect_is_empty(self):
        view = self.run_core(self._scoped({"status": "NOT_CURATED", "count": 0, "source_status": "OK"}), "9999")
        scope = view["scope"]
        self.assertEqual("NOT_CURATED", scope["relationStatus"])
        self.assertEqual("関係データ: 未整備", scope["relationTitle"])
        self.assertEqual("unknown", scope["relationState"])
        self.assertEqual(
            "この銘柄の関係データはまだ整備されていません。間接の根拠が出ていないのはこのためで、"
            "リスクがないという意味ではありません。",
            scope["relationMessage"],
        )
        self.assertEqual(brc.TEXT["no_indirect_not_curated"], view["emptyIndirect"])
        self.assertIn("リスクがないという意味ではありません", view["emptyIndirect"])
        # 関係データの情報源が古いときは、その状態も併記する。
        stale = self.run_core(self._scoped({"status": "NOT_CURATED", "count": 0, "source_status": "STALE"}), "9999")
        self.assertTrue(stale["scope"]["relationMessage"].endswith("関係データの情報源の状態: 古い（STALE）。"))
        self.assertEqual("stale", stale["scope"]["relationState"])

    def test_scope_unknown_when_relations_cannot_be_read(self):
        view = self.run_core(self._scoped(
            {"status": "UNKNOWN", "count": None, "source_status": "MISSING", "reason": "ファイルがない"}
        ), "9999")
        scope = view["scope"]
        self.assertEqual("UNKNOWN", scope["relationStatus"])
        self.assertEqual("関係データ: 確認できません", scope["relationTitle"])
        self.assertEqual("unavailable", scope["relationState"])
        self.assertEqual("関係データを確認できませんでした（ファイルがない）。", scope["relationMessage"])
        self.assertEqual(brc.TEXT["no_indirect_unknown"], view["emptyIndirect"])
        # read model に調査範囲が無い（古い index）・形が違うときも推測せず UNKNOWN。
        legacy = self.run_core(INDEX, "9999")["scope"]
        self.assertEqual("UNKNOWN", legacy["relationStatus"])
        # ❤️レイ 6261196423 P2-1: 情報源ごとの件数も 0 で埋めず件数不明にする。
        self.assertTrue(legacy["sources"])
        for row in legacy["sources"]:
            self.assertIsNone(row["count"], row)
            self.assertNotIn("見つかっていません", row["text"], row)
        self.assertEqual(0, legacy["zeroSources"])
        self.assertEqual("関係データを確認できませんでした（根拠データに調査範囲がありません）。", legacy["relationMessage"])
        odd = self.run_core(self._scoped({"status": "CURATED", "count": "4"}), "9999")["scope"]
        self.assertEqual("UNKNOWN", odd["relationStatus"])

    def test_zero_direct_sources_are_not_read_as_fine(self):
        scope = self.run_core(self._scoped({"status": "CURATED", "count": 1, "source_status": "OK"}), "9999")["scope"]
        by_key = {row["key"]: row for row in scope["sources"]}
        self.assertNotIn("relations", by_key)
        self.assertEqual("1件", by_key["news_theme"]["text"])
        self.assertEqual("この情報源では、この銘柄の根拠は見つかっていません", by_key["developing_signals"]["text"])
        self.assertEqual("", by_key["developing_signals"]["statusNote"])
        # #1413（⭐️ミナ P3-1）: 状態はチップで出すので本文には括弧を入れず、statusNote に分ける。
        self.assertEqual("この情報源では、この銘柄の根拠は見つかっていません", by_key["earnings_change"]["text"])
        self.assertEqual("（情報源の状態: 見られなかった（MISSING））", by_key["earnings_change"]["statusNote"])
        self.assertEqual("見られなかった（MISSING）", by_key["earnings_change"]["statusLabel"])
        self.assertEqual("unavailable", by_key["earnings_change"]["state"])
        self.assertEqual("この情報源では、この銘柄の根拠は見つかっていません", by_key["research_notes"]["text"])
        self.assertEqual("（情報源の状態: 古い（STALE））", by_key["research_notes"]["statusNote"])
        self.assertEqual("この情報源は銘柄に結び付く項目を持ちません", by_key["events:policy"]["text"])
        # ❤️レイ 6261196423 P3: イベント系は今後の予定だけを数えるので、そう書く。
        self.assertEqual("この情報源では、この銘柄の今後の予定は見つかっていません", by_key["events:earnings"]["text"])
        self.assertEqual(4, scope["zeroSources"])
        # #1413（⭐️ミナ P3-2）: 折りたたみの見出しの件数表記
        self.assertEqual("（根拠が0件の情報源: 4）", scope["zeroSummary"])
        for row in scope["sources"]:
            for word in ("問題なし", "該当なし", "リスクなし", "安全"):
                self.assertNotIn(word, row["text"])

    def test_status_in_parentheses_only_on_rows_without_chip(self):
        # #1413（⭐️ミナ P3-1）: チップがある行は「（情報源の状態: …）」を出さず、
        # チップの無い表示経路だけ従来どおり併記する（状態を落とさない）。
        rows = self.run_js(
            "(function () {"
            " var v = core.view(" + json.dumps(self._scoped({"status": "CURATED", "count": 1, "source_status": "OK"}),
                                               ensure_ascii=False) + ", '9999');"
            " return v.scope.sources.map(function (row) {"
            "   return { key: row.key, chip: core.scopeRowText(row, true), plain: core.scopeRowText(row, false) }; });"
            "})()"
        )
        by_key = {row["key"]: row for row in rows}
        for row in rows:
            self.assertNotIn("（情報源の状態:", row["chip"], row)
        self.assertEqual(
            "この情報源では、この銘柄の根拠は見つかっていません（情報源の状態: 見られなかった（MISSING））",
            by_key["earnings_change"]["plain"],
        )
        self.assertEqual(
            "この情報源では、この銘柄の根拠は見つかっていません（情報源の状態: 古い（STALE））",
            by_key["research_notes"]["plain"],
        )
        # 情報源が OK の行はチップの有無に関わらず括弧なし
        self.assertEqual(by_key["developing_signals"]["chip"], by_key["developing_signals"]["plain"])
        self.assertEqual("1件", by_key["news_theme"]["plain"])

    def test_not_found_scope_is_built_from_source_status(self):
        scope = self.run_core(INDEX, "1234")["scope"]
        # 関係データの情報源は読めている（STALE）ので、この銘柄は未整備として出す。
        self.assertEqual("NOT_CURATED", scope["relationStatus"])
        self.assertIn("まだ整備されていません", scope["relationMessage"])
        self.assertIn("関係データの情報源の状態: 古い（STALE）", scope["relationMessage"])
        by_key = {row["key"]: row for row in scope["sources"]}
        self.assertEqual({"news_theme", "earnings_change"}, set(by_key))
        self.assertEqual(0, by_key["news_theme"]["count"])
        # #1413: 状態はチップ（statusLabel）と、チップの無い経路用の statusNote に出る。
        self.assertEqual("見られなかった（MISSING）", by_key["earnings_change"]["statusLabel"])
        self.assertIn("見られなかった（MISSING）", by_key["earnings_change"]["statusNote"])
        missing = copy.deepcopy(INDEX)
        missing["source_coverage"]["relations"] = {"status": "MISSING", "note": "ファイルがない"}
        scope = self.run_core(missing, "1234")["scope"]
        self.assertEqual("UNKNOWN", scope["relationStatus"])
        self.assertEqual("関係データを確認できませんでした（ファイルがない）。", scope["relationMessage"])
        # Amazon Q 4857040133: 想定外の状態・状態なしも read model と同じく UNKNOWN。
        for entry in ({"note": "x"}, {"status": "WEIRD"}, {"status": "NOT_APPLICABLE"}):
            odd = copy.deepcopy(INDEX)
            odd["source_coverage"]["relations"] = entry
            self.assertEqual("UNKNOWN", self.run_core(odd, "1234")["scope"]["relationStatus"], entry)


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

    def test_coverage_details_fold_but_warning_stays_outside(self):
        # #1403 仕様1: 明細は codex-disclosure の中、要約の警告文（alertBox）は外。
        script = brc.SCRIPT
        start = script.index("function coverageNode(v)")
        body = script[start:script.index("function render(raw)")]
        alert_at = body.index("alertBox(v.coverageGap ? 'stale' : 'normal', v.coverageSummary, v.coverageMessage)")
        details_at = body.index("el('details', { 'class': 'codex-disclosure")
        self.assertLess(alert_at, details_at)
        self.assertIn("sec.appendChild(alertBox(", body[:details_at])
        self.assertIn("body.appendChild(list)", body)
        self.assertNotIn("open", re.findall(r"el\('details', \{[^}]*\}", body)[0])

    def test_result_focus_is_visible_and_moves_for_every_outcome(self):
        # #1403 仕様3: 結果領域のフォーカス枠（トークン色・余白）と、根拠なし・入力エラーでも移す。
        self.assertIn("#risk-check-result:focus { outline: 3px solid var(--codex-accent-brass); outline-offset: 3px; }", brc.STYLE)
        self.assertIn("#risk-check-result { padding: var(--codex-space-1);", brc.STYLE)
        render = brc.SCRIPT[brc.SCRIPT.index("function render(raw)"):brc.SCRIPT.index("function renderKnown()")]
        # 読み込み失敗・入力エラー・根拠なし・根拠ありの 4 つの出口すべてで focus する。
        self.assertEqual(render.count("return;") + 1, render.count("result.focus();"))
        self.assertEqual(4, render.count("result.focus();"))

    def test_scope_heading_is_separate_and_relation_status_stays_outside_fold(self):
        # #1411 仕様2: ① の中を「情報源の状態」と「この銘柄の調査範囲」の見出しで分け、
        # 関係データの整備状況（alertBox）は折りたたみの外に出す。
        script = brc.SCRIPT
        cov = script[script.index("function coverageNode(v)"):script.index("function scopeNode(scope)")]
        self.assertLess(cov.index("config.text.source_status_title"), cov.index("sec.appendChild(scopeNode(v.scope))"))
        node = script[script.index("function scopeNode(scope)"):script.index("function render(raw)")]
        self.assertLess(node.index("config.text.scope_title"), node.index("alertBox(scope.relationState"))
        self.assertLess(node.index("alertBox(scope.relationState"), node.index("el('details'"))
        self.assertEqual("情報源の状態", brc.TEXT["source_status_title"])
        self.assertEqual("この銘柄の調査範囲", brc.TEXT["scope_title"])

    def test_scope_rows_use_chip_aware_text_and_new_fold_heading(self):
        # #1413: 画面の描画は scopeRowText 経由（チップの有無で括弧を出し分け）、見出しは新しい文言。
        node = brc.SCRIPT[brc.SCRIPT.index("function scopeNode(scope)"):brc.SCRIPT.index("function render(raw)")]
        self.assertIn("core.scopeRowText(row, hasChip)", node)
        self.assertNotIn("row.text", node)
        self.assertIn("config.text.scope_details + scope.zeroSummary", node)
        self.assertNotIn("0件の情報源 ", brc.SCRIPT)
        self.assertEqual("（根拠が0件の情報源: {count}）", brc.TEXT["scope_zero_summary"])

    def test_not_applicable_chip_is_short(self):
        self.assertEqual("対象外", brc.COVERAGE_STATES["NOT_APPLICABLE"]["label"])
        self.assertEqual("unknown", brc.COVERAGE_STATES["NOT_APPLICABLE"]["state"])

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
