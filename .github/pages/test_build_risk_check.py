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
import sys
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

# "location.hash" は読み取りも含めて禁止のまま。#1555 で許可したフラグメントの読み取りは
# new URL(window.location.href).hash 経由だけで、書き込みの禁止は test_url_fragment_is_only_read_never_written で確かめる。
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

    def run_core(self, index: dict, code: str, text: dict | None = None) -> dict:
        config = json.loads(brc._config_json().replace("<\\/", "</"))
        if text:
            config["text"].update(text)  # #1633 P3-3: 文言の差し替えに強いことを確かめる用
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
        # 根拠なし（index に無い銘柄）で情報源に欠けがあれば、欠けている側の要約。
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
        # #1519: 英語の状態値で始めず、未評価であることを日本語で書く（UNKNOWN は括弧に残す）。
        self.assertIn("UNKNOWN", view["pricedIn"])
        self.assertIn("評価していません", view["pricedIn"])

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

    # ------------------------------------------------------------ #1447 日程の未確認

    def _unconfirmed(self, status: str, confirmed) -> dict:
        index = self._scoped({"status": "CURATED", "count": 1, "source_status": "OK"}, {
            "events:earnings": {"count": 0, "source_status": status},
            "news_theme": {"count": 1, "source_status": "OK"},
        })
        coverage = {"events:earnings": {"status": status, "last_updated": "2026-12-08"},
                    "news_theme": {"status": "OK", "last_updated": "2026-12-08"}}
        if confirmed is not None:
            coverage["events:earnings"]["coverage_confirmed"] = confirmed
        index["source_coverage"] = index["securities"]["9999"]["coverage"] = coverage
        return index

    def test_unconfirmed_schedule_is_never_hidden(self):
        text = brc.TEXT["coverage_unconfirmed"]
        self.assertEqual("一部の銘柄は日程を確認できていません（この銘柄に予定がないという意味ではありません）", text)
        for status, confirmed, expected, gap in (
            ("OK", False, True, True), ("STALE", False, True, True), ("OK", True, False, False),
            ("OK", None, False, False), ("OK", "false", False, False), ("STALE", True, False, True),
            ("NOT_APPLICABLE", False, False, False), ("MISSING", False, False, True),
        ):
            with self.subTest(status=status, confirmed=confirmed):
                index = self._unconfirmed(status, confirmed)
                for code in ("9999", "1234"):  # 根拠データにある銘柄・ない銘柄
                    # 画面に出る li: 情報源の状態の行と、この銘柄の 0 件の行の 2 か所だけ。
                    rows = [n["text"] for n in self.render_texts(index, code) if n["tag"] == "li" and text in n["text"]]
                    self.assertEqual(2 if expected else 0, len(rows), rows)
                    for row in rows:
                        self.assertIn(brc.SOURCE_LABELS["events:earnings"], row)
                        self.assertIn(brc.COVERAGE_STATES[status]["label"], row)  # 新しい状態は作らない
                view = self.run_core(index, "9999")
                self.assertEqual(gap, view["coverageGap"])
                self.assertTrue(view["coverageSummary"].startswith(
                    brc.TEXT["coverage_gap_title" if gap else "coverage_ok_title"] + "（"))

    def test_unconfirmed_is_not_added_to_rows_with_evidence(self):
        index = self._unconfirmed("OK", False)
        index["securities"]["9999"]["research_scope"]["direct_by_source"]["events:earnings"]["count"] = 2
        rows = {row["key"]: row["text"] for row in self.run_core(index, "9999")["scope"]["sources"]}
        self.assertEqual("2件", rows["events:earnings"])

    # ------------------------------------------------------------ #1447 S2 欠けている情報源の名前

    def _gap_index(self, **rows) -> dict:
        """coverage だけを差し替えた合成 index（情報源キーの ``__`` は ``:`` に読み替える）。"""
        index = copy.deepcopy(INDEX)
        coverage = {key.replace("__", ":"): row for key, row in rows.items()}
        index["source_coverage"] = index["securities"]["9999"]["coverage"] = coverage
        return index

    def test_missing_source_names_are_readable_without_opening(self):
        ok = {"status": "OK", "last_updated": "2026-12-08"}
        stale = {"status": "STALE", "last_updated": "2026-12-01"}
        missing = {"status": "MISSING", "last_updated": None}
        na = {"status": "NOT_APPLICABLE", "last_updated": None, "coverage_confirmed": False}
        part = {"coverage_confirmed": False}
        gap, only = brc.TEXT["coverage_gap"], brc.TEXT["coverage_gap_unconfirmed"]
        for label, rows, lines, message in (
            ("古いだけ", {"news_theme": ok, "earnings_change": stale, "research_notes": {**stale, "last_updated": "2026-08-13"}},
             ["古い: 業績の変化（2026-12-01）、研究ノート（2026-08-13）"], gap),
            ("更新日がない", {"relations": {"status": "STALE", "last_updated": None}},
             ["古い: 銘柄どうしの関係データ（更新日不明）"], gap),
            ("見られなかった＋古い", {"news_theme": stale, "earnings_change": missing, "events__policy": na},
             ["見られなかった: 業績の変化", "古い: テーマ・ニュース（2026-12-01）"], gap),
            ("未確認だけ", {"events__earnings": {**ok, **part}, "news_theme": ok}, ["一部が未確認: 決算の予定"], only),
            ("古い＋未確認", {"events__earnings": {**stale, **part}, "news_theme": ok},
             ["古い: 決算の予定（2026-12-01）", "一部が未確認: 決算の予定"], gap),
            ("未確認と、別の古い情報源", {"events__earnings": {**ok, **part}, "news_theme": stale},
             ["古い: テーマ・ニュース（2026-12-01）", "一部が未確認: 決算の予定"], gap),
            ("未確認と、別の見られない情報源", {"events__earnings": {**ok, **part}, "news_theme": missing},
             ["見られなかった: テーマ・ニュース", "一部が未確認: 決算の予定"], gap),
            ("未確認と、状態不明の情報源", {"events__earnings": {**ok, **part}, "news_theme": {"status": "WEIRD"}},
             ["状態不明: テーマ・ニュース", "一部が未確認: 決算の予定"], gap),
            ("4つの理由の順番", {"events__earnings": {**ok, **part}, "mystery": {"status": "WEIRD"},
                          "news_theme": stale, "research_notes": missing},
             ["見られなかった: 研究ノート", "古い: テーマ・ニュース（2026-12-01）", "状態不明: mystery",
              "一部が未確認: 決算の予定"], gap),
            ("欠けなし", {"news_theme": ok, "events__earnings": {**ok, "coverage_confirmed": True}}, [], None),
            ("対象外だけ", {"events__policy": na}, [], None),
            ("情報源 0", {}, [], gap),
        ):
            for code in ("9999", "1234"):  # 根拠データにある銘柄・ない銘柄
                with self.subTest(label, code=code):
                    index = self._gap_index(**rows)
                    view = self.run_core(index, code)
                    self.assertEqual(lines, view["coverageGaps"])
                    # 欠けなしは found・not_found とも情報源の範囲の文（#1488: not_found で「根拠なし」と同じことを繰り返さない）。
                    expected = message or brc.TEXT["coverage_note"]
                    self.assertEqual(expected, view["coverageMessage"])
                    self.assertIn("項目がないことは「リスクなし」を意味しません。", view["coverageMessage"])
                    # 実際に描かれる場所: 要約（alert）のすぐ後、折りたたみ（details）より前。
                    # li の中身（文字と日付の span。S3）は、次のテストで確かめる。
                    drawn = [n for n in self.render_texts(index, code)
                             if n["tag"] != "#text" and n["cls"] != "risk-check-date"]
                    lists = [i for i, n in enumerate(drawn) if "risk-check-gaps" in n["cls"]]
                    self.assertEqual(1 if lines else 0, len(lists))
                    if lines:
                        at = lists[0]
                        self.assertEqual(lines, [n["text"] for n in drawn[at + 1:at + 1 + len(lines)]])
                        self.assertEqual("details", drawn[at + 1 + len(lines)]["tag"])
                        self.assertEqual(view["coverageMessage"], drawn[at - 1]["text"])
                        # 行は1回だけ（折りたたみの中と二重に出さない）。
                        for line in lines:
                            self.assertEqual(1, [n["text"] for n in drawn if n["tag"] == "li"].count(line))

    def test_gap_dates_do_not_break_in_the_middle(self):
        stale = {"status": "STALE"}
        index = self._gap_index(
            earnings_change={**stale, "last_updated": "2026-12-01"}, news_theme={**stale, "last_updated": None},
            relations={**stale, "last_updated": "2026-12-08T15:30:00Z"}, research_notes={**stale, "last_updated": "2026-08-13"})
        for code in ("9999", "1234"):
            drawn = self.render_texts(index, code)
            at = next(i for i, n in enumerate(drawn) if "risk-check-gaps" in n["cls"])
            end = next(i for i, n in enumerate(drawn) if i > at and n["tag"] == "details")
            self.assertEqual(["2026-12-01", "2026-12-09 00:30 JST", "2026-08-13"],
                             [n["text"] for n in drawn[at:end] if n["cls"] == "risk-check-date"])
            # 文言と順番は変えない。
            self.assertEqual([self.run_core(index, code)["coverageGaps"][0]],
                             [n["text"] for n in drawn[at:end] if n["tag"] == "li"])
        self.assertIn(".risk-check-date { white-space: nowrap; }", brc.STYLE)

    def test_security_without_evidence_is_not_called_a_source_gap(self):
        # #1488: not_found で欠けなしなら、見出しは「情報源の状態」、文は情報源の範囲の説明だけ。
        title, text = "情報源の状態", brc.TEXT["coverage_note"]
        ok = {"status": "OK", "last_updated": "2026-12-08"}
        na = {"status": "NOT_APPLICABLE", "last_updated": None}
        stale = {"status": "STALE", "last_updated": "2026-12-01"}
        gap_title, gap = "欠けている情報源があります", brc.TEXT["coverage_gap"]
        for label, rows, counts, missing in (
            ("欠けなし", {"news_theme": ok, "research_notes": ok, "events__policy": na}, "（対象外 1 / 確認できた 2）", None),
            ("対象外だけ", {"events__policy": na}, "（対象外 1）", None),
            ("古い", {"news_theme": stale, "research_notes": ok}, "（古い 1 / 確認できた 1）", gap),
            ("未確認だけ", {"events__earnings": {**ok, "coverage_confirmed": False}}, "（確認できた 1）",
             brc.TEXT["coverage_gap_unconfirmed"]),
            ("情報源 0", {}, "（情報源 0）", gap),
        ):
            for code in ("9999", "1234"):  # 根拠データにある銘柄・ない銘柄
                with self.subTest(label, code=code):
                    if missing:
                        expected = ("stale", gap_title + counts, missing)
                    elif code == "1234":
                        expected = ("stale", title + counts, text)
                    else:
                        expected = ("normal", "確認できた情報源" + counts, brc.TEXT["coverage_note"])
                    # 画面に出る要約（alert）の見た目・見出し・文。
                    drawn = self.render_texts(self._gap_index(**rows), code)
                    at = next(i for i, n in enumerate(drawn) if n["tag"] == "h4" and n["text"] == brc.TEXT["source_status_title"])
                    box, head, body = drawn[at + 1:at + 4]
                    self.assertEqual("codex-alert", box["cls"])
                    self.assertEqual(expected, (box["state"], head["text"], body["text"]))

    def test_unconfirmed_wording_depends_on_the_kind_of_source(self):
        other = "一部の銘柄は確認できていません（この銘柄に変化がないという意味ではありません）"
        self.assertEqual(other, brc.TEXT["coverage_unconfirmed_other"])
        row = {"status": "OK", "last_updated": "2026-12-08", "coverage_confirmed": False}
        for key, text in (("events:earnings", brc.TEXT["coverage_unconfirmed"]), ("events:policy", brc.TEXT["coverage_unconfirmed"]),
                          ("earnings_change", other), ("news_theme", other)):
            index = self._gap_index(**{key.replace(":", "__"): row})
            for code in ("9999", "1234"):
                with self.subTest(key, code=code):
                    rows = [n["text"] for n in self.render_texts(index, code) if n["tag"] == "li"]
                    told = [r for r in rows if text in r]
                    # 情報源の明細。0 件の行は、根拠データに無い銘柄で出る（9999 は件数不明）。
                    self.assertEqual(2 if code == "1234" else 1, len(told), rows)
                    wrong = other if text != other else brc.TEXT["coverage_unconfirmed"]
                    self.assertFalse([r for r in rows if wrong in r], rows)

    # ------------------------------------------------------------ #1639 この銘柄を確かめたか

    ABSENT = object()  # security_confirmed のキーが無い（不明）

    def _security_confirmed(self, key: str, confirmed, status: str = "OK") -> dict:
        """情報源 ``key`` が coverage_confirmed: false で、この銘柄（9999）の security_confirmed だけ変えた合成 index。"""
        index = self._scoped({"status": "CURATED", "count": 1, "source_status": "OK"}, {
            key: {"count": 0, "source_status": status},
            "news_theme": {"count": 1, "source_status": "OK"},
        })
        source = {key: {"status": status, "last_updated": "2026-12-08", "coverage_confirmed": False},
                  "news_theme": {"status": "OK", "last_updated": "2026-12-08"}}
        index["source_coverage"] = copy.deepcopy(source)  # 情報源の行には security_confirmed を付けない（#1636）
        if confirmed is not self.ABSENT:
            source[key]["security_confirmed"] = confirmed
        index["securities"]["9999"]["coverage"] = source
        return index

    def test_security_confirmed_is_said_apart_from_the_source_state(self):
        t = brc.TEXT
        # 候補の情報源（予定以外）と予定の情報源 × true / false / キーなし。
        # #1642 仕様5: 予定の情報源の true は「この銘柄の日程は一次資料で確認済み」（期待値を更新）。
        for key, zero, absent, unconfirmed, confirmed_source, confirmed_zero in (
            ("earnings_change", t["scope_zero"], t["coverage_unconfirmed_other"], t["coverage_security_unconfirmed_other"],
             t["coverage_security_confirmed_source"], t["coverage_security_confirmed"]),
            ("events:earnings", t["scope_zero_event"], t["coverage_unconfirmed"], t["coverage_security_unconfirmed"],
             t["coverage_security_confirmed_event_source"], t["coverage_security_confirmed_event"]),
        ):
            for confirmed, source_text, zero_text in (
                (True, confirmed_source, confirmed_zero),
                (False, unconfirmed, unconfirmed),
                (self.ABSENT, absent, absent),
            ):
                with self.subTest(key, confirmed=confirmed):
                    view = self.run_core(self._security_confirmed(key, confirmed), "9999")
                    rows = {row["key"]: row for row in view["coverage"]}
                    # 情報源の行: 取得状態（チップ）はそのまま、この銘柄の文だけ変わる。
                    self.assertEqual("OK", rows[key]["status"])
                    self.assertEqual(source_text, rows[key]["unconfirmed"])
                    # この銘柄の 0 件の行。
                    scope = {row["key"]: row["text"] for row in view["scope"]["sources"]}
                    self.assertEqual(zero + "。" + zero_text, scope[key])
                    # 画面にも同じ文が出る（明細の行と 0 件の行の 2 か所）。
                    drawn = [n["text"] for n in self.render_texts(self._security_confirmed(key, confirmed), "9999")
                             if n["tag"] == "li"]
                    label = brc.SOURCE_LABELS[key]
                    source_li = [r for r in drawn if label in r and "最終更新" in r]
                    zero_li = [r for r in drawn if label in r and zero in r]
                    self.assertEqual(1, len(source_li), drawn)
                    self.assertTrue(source_li[0].endswith("。" + source_text), source_li)
                    self.assertEqual(1, len(zero_li), drawn)
                    self.assertTrue(zero_li[0].endswith(zero + "。" + zero_text), zero_li)

    def test_security_confirmed_absent_keeps_the_current_output(self):
        # キーなしは、#1639 より前の出力（security_confirmed を知らない index）と全く同じ。
        # 不正な値（文字列・null）も不明として同じ出力にする。
        for key in ("earnings_change", "events:earnings"):
            base = self._security_confirmed(key, self.ABSENT)
            expected = [n["text"] for n in self.render_texts(base, "9999")]
            self.assertTrue(any(brc.TEXT["coverage_unconfirmed" if key.startswith("events:") else
                                     "coverage_unconfirmed_other"] in text for text in expected))
            for odd in ("true", "false", None, 1):
                with self.subTest(key, value=odd):
                    index = self._security_confirmed(key, odd)
                    self.assertEqual(expected, [n["text"] for n in self.render_texts(index, "9999")])
            # 根拠データに無い銘柄は情報源の行だけを見るので、今のまま。
            self.assertEqual([n["text"] for n in self.render_texts(base, "1234")],
                             [n["text"] for n in self.render_texts(self._security_confirmed(key, True), "1234")])

    def test_only_security_confirmed_true_leaves_the_gap_side(self):
        t = brc.TEXT
        for key, name in (("earnings_change", "業績の変化"), ("events:earnings", "決算の予定")):
            for confirmed, gap in ((True, False), (False, True), (self.ABSENT, True)):
                with self.subTest(key, confirmed=confirmed):
                    view = self.run_core(self._security_confirmed(key, confirmed), "9999")
                    self.assertEqual(gap, view["coverageGap"])
                    self.assertEqual(["一部が未確認: " + name] if gap else [], view["coverageGaps"])
                    self.assertEqual(t["coverage_gap_unconfirmed"] if gap else t["coverage_note"], view["coverageMessage"])
                    self.assertTrue(view["coverageSummary"].startswith(
                        t["coverage_gap_title" if gap else "coverage_ok_title"] + "（"))
            # 古い情報源は、この銘柄を確かめていても欠けている側のまま（取得状態は別）。
            stale = self.run_core(self._security_confirmed(key, True, status="STALE"), "9999")
            self.assertTrue(stale["coverageGap"])
            self.assertEqual(1, len(stale["coverageGaps"]))
            self.assertTrue(stale["coverageGaps"][0].startswith("古い: " + name))

    def test_security_confirmed_in_the_head_breakdown(self):
        t = brc.TEXT
        head = ("この銘柄そのものの根拠の内訳: テーマ・ニュース（🍁カエデ）1件・研究ノート（03_Companies）1件。"
                "業績の変化（🌅アサヒ）: 0件。")
        for confirmed, text in ((True, t["coverage_security_confirmed"]),
                                (False, t["coverage_security_unconfirmed_other"]),
                                (self.ABSENT, t["coverage_unconfirmed_other"])):
            with self.subTest(confirmed=confirmed):
                index = self._breakdown_index(self.BY_SOURCE_278A)
                if confirmed is not self.ABSENT:
                    index["securities"]["9999"]["coverage"]["earnings_change"]["security_confirmed"] = confirmed
                self.assertEqual(head + text + "。", self.run_core(index, "9999")["directBreakdown"])

    def test_security_confirmed_does_not_change_confirmed_or_missing_sources(self):
        # coverage_confirmed: true の情報源・MISSING の情報源は、security_confirmed があっても今のまま。
        for status, coverage_confirmed in (("OK", True), ("MISSING", False), ("NOT_APPLICABLE", False)):
            for confirmed in (True, False):
                with self.subTest(status=status, coverage_confirmed=coverage_confirmed, confirmed=confirmed):
                    base = self._security_confirmed("earnings_change", self.ABSENT, status=status)
                    base["securities"]["9999"]["coverage"]["earnings_change"]["coverage_confirmed"] = coverage_confirmed
                    index = copy.deepcopy(base)
                    index["securities"]["9999"]["coverage"]["earnings_change"]["security_confirmed"] = confirmed
                    self.assertEqual([n["text"] for n in self.render_texts(base, "9999")],
                                     [n["text"] for n in self.render_texts(index, "9999")])

    def test_security_confirmed_wording_lives_in_text(self):
        # 文言は TEXT（config）に置き、新しい状態名・トークンは作らない。
        for name in ("coverage_security_confirmed", "coverage_security_confirmed_source",
                     "coverage_security_unconfirmed", "coverage_security_unconfirmed_other"):
            self.assertIn(name, brc.TEXT)
            self.assertIn("この銘柄", brc.TEXT[name])
            for word in ("問題なし", "リスクなし", "安全", "変化なし"):
                self.assertNotIn(word, brc.TEXT[name])
        self.assertIn("意味ではありません", brc.TEXT["coverage_security_unconfirmed"])
        self.assertIn("意味ではありません", brc.TEXT["coverage_security_unconfirmed_other"])

    # ------------------------------------------------------------ #1424 投資仮説

    def _hyp(self, **overrides) -> dict:
        return {
            "hypothesis_id": "hyp-a", "version": 2, "status": "ACTIVE", "statement": "合成: 受注が利益に変わる",
            "must_happen": ["受注が売上に変わる"], "invalidation_conditions": ["受注が急減する", "利益率が下がる"],
            "time_horizon": "FY2027-FY2028", "source_refs": ["https://example.com/ir.pdf"], "revised_at": "2026-12-09",
            "evidence": {"supporting": 0, "contradicting": 0, "evidence_state": "UNDETERMINED",
                         "latest_observation_date": None},
            **overrides,
        }

    def _with_hyp(self, *rows: dict, source: object = None, code: str = "9999") -> dict:
        index = copy.deepcopy(INDEX)
        index["hypotheses_source"] = {"status": "OK"} if source is None else source
        for sec in index["securities"].values():
            sec["hypotheses"] = []
        index["securities"][code]["hypotheses"] = list(rows)
        return index

    def test_hypothesis_shows_all_fields(self):
        hyp = self.run_core(self._with_hyp(self._hyp()), "9999")["hypotheses"]
        self.assertEqual(("listed", "投資仮説と、崩れる条件（1件）", None), (hyp["status"], hyp["title"], hyp["message"]))
        (item,) = hyp["current"]
        self.assertEqual([], hyp["past"])
        self.assertEqual("合成: 受注が利益に変わる", item["statement"])
        self.assertEqual(["受注が急減する", "利益率が下がる"], item["invalidation"])
        self.assertEqual(["受注が売上に変わる"], item["mustHappen"])
        self.assertEqual(("FY2027-FY2028", "第2版", "2026-12-09"), (item["horizon"], item["version"], item["revisedAt"]))
        self.assertEqual(("監視中（ACTIVE）", "normal"), (item["statusLabel"], item["state"]))
        self.assertEqual(["https://example.com/ir.pdf"], item["links"])

    def test_hypothesis_missing_values_say_not_set(self):
        row = self._hyp(must_happen=[], invalidation_conditions=[" ", 3], time_horizon=None, revised_at=None,
                        version=None, source_refs=["javascript:alert(1)", "issue:172", None])
        (item,) = self.run_core(self._with_hyp(row), "9999")["hypotheses"]["current"]
        self.assertEqual((["未設定"], ["未設定"]), (item["mustHappen"], item["invalidation"]))
        self.assertEqual(("未設定", "未設定", "未設定"), (item["horizon"], item["version"], item["revisedAt"]))
        self.assertEqual([], item["links"])

    # ------------------------------------------------------------ #1911 仮説の出典（説明つきの行）

    def _sources(self, refs: object) -> list:
        (item,) = self.run_core(self._with_hyp(self._hyp(source_refs=refs)), "9999")["hypotheses"]["current"]
        return item

    def test_source_with_description_keeps_text_and_links_url(self):
        item = self._sources([
            "一次: 合成社 決算短信（2026-11-13）p.4（防衛 252,073千円） https://example.com/disc/1.pdf",
            "一次・官: 合成省 報道発表（制度の方針） https://example.com/press/2.html （#1277 で確認）",
        ])
        self.assertEqual([
            {"parts": [{"text": "一次: 合成社 決算短信（2026-11-13）p.4（防衛 252,073千円） "},
                       {"href": "https://example.com/disc/1.pdf"}]},
            {"parts": [{"text": "一次・官: 合成省 報道発表（制度の方針） "}, {"href": "https://example.com/press/2.html"},
                       {"text": " （#1277 で確認）"}]},
        ], item["sources"])
        self.assertEqual(["https://example.com/disc/1.pdf", "https://example.com/press/2.html"], item["links"])

    def test_source_url_stops_at_fullwidth_and_trailing_punctuation(self):
        item = self._sources([
            "資料A（https://example.com/a.pdf）と資料B https://example.com/b.pdf、",
            "注 https://example.com/c. と (https://example.com/d_(x)) を見る",
        ])
        self.assertEqual(["https://example.com/a.pdf", "https://example.com/b.pdf",
                          "https://example.com/c", "https://example.com/d_(x)"], item["links"])
        # 文字の欠落・重複はない（行の文字列＝各部分をつないだもの）。
        joined = ["".join(p.get("text") or p.get("href") for p in src["parts"]) for src in item["sources"]]
        self.assertEqual(["資料A（https://example.com/a.pdf）と資料B https://example.com/b.pdf、",
                          "注 https://example.com/c. と (https://example.com/d_(x)) を見る"], joined)

    def test_source_without_safe_https_stays_as_text(self):
        item = self._sources([
            "二次: 合成新聞（会員限定、URL なし）",
            "古い資料 http://example.com/old.pdf",
            "javascript:alert(1)",
            "https://",
        ])
        self.assertEqual([], item["links"])
        self.assertEqual([[{"text": "二次: 合成新聞（会員限定、URL なし）"}], [{"text": "古い資料 http://example.com/old.pdf"}],
                          [{"text": "javascript:alert(1)"}], [{"text": "https://"}]],
                         [src["parts"] for src in item["sources"]])

    def test_source_empty_only_when_no_text(self):
        for refs in ([], None, "https://example.com/not-a-list", [" ", None, 3, {"url": "https://example.com/x"}]):
            with self.subTest(refs=refs):
                self.assertEqual(([], []), (self._sources(refs)["sources"], self._sources(refs)["links"]))

    def _source_nodes(self, refs: object) -> list[dict]:
        drawn = self.render_texts(self._with_hyp(self._hyp(source_refs=refs)), "9999")
        at = next(i for i, node in enumerate(drawn) if node["text"].startswith("出典:") and node["tag"] == "p"
                  and "改訂日" not in node["text"])
        return drawn[at:]

    def test_render_described_sources_as_list_with_links(self):
        nodes = self._source_nodes([
            "一次: 合成社 決算短信 p.4 https://example.com/disc/1.pdf",
            "二次: 合成新聞（URL なし）",
        ])
        self.assertEqual(("p", "出典:"), (nodes[0]["tag"], nodes[0]["text"]))
        self.assertEqual(("ul", "codex-evidence__meta risk-check-conditions risk-check-sources"), (nodes[1]["tag"], nodes[1]["cls"]))
        expected = ["一次: 合成社 決算短信 p.4 https://example.com/disc/1.pdf", "二次: 合成新聞（URL なし）"]
        self.assertEqual("".join(expected), nodes[1]["text"])  # 一覧の中身はこの2行だけ
        self.assertEqual(expected, [node["text"] for node in nodes if node["tag"] == "li"][:2])
        anchors = [(node["href"], node["text"]) for node in nodes[:8] if node["tag"] == "a"]
        self.assertEqual([("https://example.com/disc/1.pdf", "https://example.com/disc/1.pdf")], anchors)
        self.assertNotIn("出典: 未設定", [node["text"] for node in nodes])

    def test_render_bare_url_sources_unchanged(self):
        # 6622 のような URL だけの行は、従来どおり1行に「 / 」で並べる。
        nodes = self._source_nodes(["https://example.com/a.pdf", "https://example.com/b.pdf"])
        self.assertEqual(("p", "出典: https://example.com/a.pdf / https://example.com/b.pdf"), (nodes[0]["tag"], nodes[0]["text"]))
        self.assertEqual(["https://example.com/a.pdf", "https://example.com/b.pdf"],
                         [node["href"] for node in nodes[:5] if node["tag"] == "a"])
        self.assertFalse([node for node in nodes if "risk-check-sources" in node["cls"]])

    def test_render_not_set_only_when_empty(self):
        nodes = self._source_nodes([])
        self.assertEqual("出典: 未設定", nodes[0]["text"])
        self.assertEqual("出典:", self._source_nodes(["説明だけの行"])[0]["text"])

    def test_source_list_wraps_long_urls(self):
        # 390px で横スクロールを出さない: 出典の一覧は折り返しの規則を持つクラスに入る。
        self.assertIn("#risk-check .codex-evidence__meta { margin: .15rem 0; overflow-wrap: anywhere; }", brc.STYLE)
        self.assertIn(".risk-check-conditions { margin: .15rem 0 0 0; padding-left: 1.25rem; overflow-wrap: anywhere; }", brc.STYLE)

    def test_unreadable_hypotheses_are_never_shown_as_none(self):
        cases = [
            ({"status": "UNKNOWN", "reason": "仮説のディレクトリがない"}, "仮説のディレクトリがない"),
            ({"status": "WEIRD"}, "情報源の状態: WEIRD"),
            ({}, brc.TEXT["hyp_reason_missing"]),
        ]
        for source, reason in cases:
            index = self._with_hyp(source=source)
            for code in ("9999", "1234"):  # 根拠データにない銘柄（not_found）でも同じ区別
                hyp = self.run_core(index, code)["hypotheses"]
                self.assertEqual("unavailable", hyp["status"])
                self.assertIn(f"仮説を確認できませんでした（{reason}）", hyp["message"])
                self.assertNotIn("0件", hyp["title"])
                self.assertNotIn("登録されていません", hyp["message"])
                self.assertNotIn("仮説なし", hyp["message"])
        # 項目が無い古い JSON（トップレベル・銘柄側とも）。
        for code in ("9999", "1234"):
            self.assertEqual("unavailable", self.run_core(INDEX, code)["hypotheses"]["status"])
        partial = self._with_hyp()
        del partial["securities"]["9999"]["hypotheses"]
        self.assertEqual("unavailable", self.run_core(partial, "9999")["hypotheses"]["status"])
        broken = self._with_hyp(None)
        self.assertEqual("unavailable", self.run_core(broken, "9999")["hypotheses"]["status"])

    def test_no_registered_hypothesis_is_not_no_risk(self):
        for code in ("9999", "1234"):
            view = self.run_core(self._with_hyp(), code)
            hyp = view["hypotheses"]
            self.assertEqual(("empty", "0件"), (hyp["status"], hyp["alertTitle"]))
            self.assertEqual(
                "この銘柄の投資仮説はまだ登録されていません（リスクがないという意味ではありません）。", hyp["message"])
            self.assertIsNone(view.get("hypothesisNotice"))

    def test_hypothesis_observations_are_never_a_verdict(self):
        def text(**overrides):
            (item,) = self.run_core(self._with_hyp(self._hyp(**overrides)), "9999")["hypotheses"]["current"]
            return item["evidence"]

        zero = "まだ観測が登録されていません。条件が崩れたかどうかは判定していません。"
        self.assertEqual({"text": zero, "latest": None}, text())
        some = text(evidence={"supporting": 1, "contradicting": 2, "evidence_state": "BOTH_PRESENT",
                              "latest_observation_date": "2026-12-02"})
        self.assertEqual("支持 1件 / 反証 2件（支持・反証の両方あり）。条件が崩れたかどうかは判定していません。", some["text"])
        self.assertEqual("2026-12-02", some["latest"])
        odd = text(evidence={"supporting": 1, "contradicting": 0, "evidence_state": "toString"})
        self.assertIn("状態不明（toString）", odd["text"])
        lost = text(evidence=None, evidence_reason="仮説の台帳を読み込めない（X）")
        self.assertEqual(
            "観測の状況を確認できませんでした（仮説の台帳を読み込めない（X））。条件が崩れたかどうかは判定していません。", lost["text"])
        for evidence in (None, {}, {"supporting": "0", "contradicting": 0},
                         {"supporting": 0, "contradicting": 0, "evidence_state": "UNKNOWN"}):
            self.assertIn("観測の件数がありません", text(evidence=evidence)["text"])

    def test_past_hypothesis_says_who_did_not_judge(self):
        # #1424 S5c: 「無効化の記録あり」と矛盾して読めない文言。現在の仮説の文言は変えない。
        evidences = (
            {"supporting": 0, "contradicting": 0, "evidence_state": "UNDETERMINED"},
            {"supporting": 1, "contradicting": 2, "evidence_state": "BOTH_PRESENT"},
            None,
        )
        past, current = "この画面では、条件が崩れたかどうかを判定していません。", "条件が崩れたかどうかは判定していません。"
        for evidence in evidences:
            for status in ("INVALIDATED", "RETIRED", "ACTIVE", "PAUSED", "MYSTERY"):
                row = self._hyp(status=status, evidence=evidence)
                hyp = self.run_core(self._with_hyp(row), "9999")["hypotheses"]
                (item,) = hyp["past"] + hyp["current"]
                own, other = (past, current) if hyp["past"] else (current, past)
                self.assertTrue(item["evidence"]["text"].endswith(own), (status, item))
                self.assertNotIn(other, item["evidence"]["text"])

    def test_past_hypotheses_come_after_current_ones(self):
        index = self._with_hyp(
            self._hyp(hypothesis_id="hyp-a", status="INVALIDATED"), self._hyp(hypothesis_id="hyp-b", status="RETIRED"),
            self._hyp(hypothesis_id="hyp-c", status="MYSTERY"), self._hyp(hypothesis_id="hyp-d"),
            self._hyp(hypothesis_id="hyp-e", status=None), self._hyp(hypothesis_id="hyp-f", status="PAUSED"),
            self._hyp(hypothesis_id="hyp-g", status="constructor"),
        )
        hyp = self.run_core(index, "9999")["hypotheses"]
        self.assertEqual(["hyp-c", "hyp-d", "hyp-e", "hyp-f", "hyp-g"], [i["id"] for i in hyp["current"]])
        self.assertEqual(["hyp-a", "hyp-b"], [i["id"] for i in hyp["past"]])
        self.assertEqual(
            ["状態不明（MYSTERY）", "監視中（ACTIVE）", "状態不明（未設定）", "監視を一時停止（PAUSED）", "状態不明（constructor）"],
            [i["statusLabel"] for i in hyp["current"]])
        # 色だけに頼らず文字で分かる。
        self.assertEqual(["無効化の記録あり（INVALIDATED）", "監視を終了（RETIRED）"], [i["statusLabel"] for i in hyp["past"]])
        self.assertIn("（5件）", hyp["title"])
        only_past = self.run_core(self._with_hyp(self._hyp(status="RETIRED")), "9999")["hypotheses"]
        self.assertEqual(("listed", "0件"), (only_past["status"], only_past["alertTitle"]))
        self.assertIn("現在の仮説は登録されていません", only_past["message"])

    def render_texts(self, index: dict, code: str) -> list[dict]:
        """ページのスクリプトを最小の DOM の代わりで動かし、結果欄の要素を並び順に返す。"""
        config = json.loads(brc._config_json().replace("<\\/", "</"))
        harness = """
function Node(tag) { this.tag = tag; this.id = tag.charAt(0) === '#' ? tag.slice(1) : ''; this.attrs = {}; this.kids = []; this.own = ''; this.on = {}; }
Node.prototype = {
  setAttribute: function (k, v) { this.attrs[k] = v; },
  removeAttribute: function (k) { delete this.attrs[k]; },
  appendChild: function (n) { this.kids.push(n); return n; },
  addEventListener: function (k, f) { this.on[k] = f; },
  focus: function () {},
  scrollIntoView: function () {},
  set textContent(v) { this.own = v; this.kids = []; },
  get textContent() { return this.own + this.kids.map(function (k) { return k.textContent; }).join(''); }
};
const nodes = {};
globalThis.document = {
  getElementById: function (id) { return nodes[id] || (nodes[id] = new Node('#' + id)); },
  createElement: function (tag) { return new Node(tag); },
  createTextNode: function (text) { const n = new Node('#text'); n.textContent = text; return n; }
};
globalThis.window = { location: { href: 'https://example.com/risk-check/', origin: 'https://example.com' } };
globalThis.fetch = function () { return Promise.resolve({ ok: true, json: function () { return INDEX; } }); };
document.getElementById('risk-check-config').textContent = JSON.stringify(CONFIG);
"""
        harness = (
            f"const CONFIG = {json.dumps(config, ensure_ascii=False)};\nconst INDEX = {json.dumps(index, ensure_ascii=False)};\n"
            + harness + brc.SCRIPT + f"""
setTimeout(function () {{
  if (nodes['risk-check'].attrs['data-ready'] !== 'true') {{ throw new Error('not ready'); }}
  nodes['risk-check-code'].value = {json.dumps(code)};
  nodes['risk-check-form'].on.submit({{ preventDefault: function () {{}} }});
  const out = [];
  (function walk(n) {{ out.push({{ tag: n.tag, cls: n.attrs['class'] || '', state: n.attrs['data-state'] || '', text: n.textContent,
    href: n.attrs['href'] || '', aria: n.attrs['aria-label'] || '',
    open: Object.prototype.hasOwnProperty.call(n.attrs, 'open') }}); n.kids.forEach(walk); }})(
    nodes['risk-check-result']);
  process.stdout.write(JSON.stringify(out));
}}, 0);
""")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.js"
            path.write_text(harness, encoding="utf-8")
            out = subprocess.run([NODE, str(path)], capture_output=True, text=True, check=True, timeout=30)
        return json.loads(out.stdout)

    def open_with_hash(self, index: dict, hash_text: str, fetch_ok: bool = True,
                       origin: str = "https://example.com", typed_before_load: str | None = None,
                       submit_before_load: bool = False, click_search_again: bool = False,
                       after_load: tuple[str, str] | None = None) -> dict:
        """#1555: ページを URL のフラグメント付きで開いた直後（読み込み完了後）の入力欄と結果欄を返す。

        #1557: typed_before_load はデータの読み込み完了前に入力欄へ入れる値（submit_before_load なら
        そのまま「根拠を表示」も押す）。click_search_again は読み込み後に「別の銘柄を調べる」を押す。
        #1559: loading_drawn は読み込み完了前（入力・送信の直後）の結果欄。after_load は読み込み後の操作で、
        ("submit", 値) なら入力欄に値を入れて「根拠を表示」、("known", コード) なら既知銘柄ボタンを押す。
        """
        config = json.loads(brc._config_json().replace("<\\/", "</"))
        harness = """
function Node(tag) { this.tag = tag; this.id = tag.charAt(0) === '#' ? tag.slice(1) : ''; this.attrs = {}; this.kids = []; this.own = ''; this.on = {}; this.value = ''; this.focused = 0; this.scrolled = 0; this.selected = 0; }
Node.prototype = {
  setAttribute: function (k, v) { this.attrs[k] = v; },
  removeAttribute: function (k) { delete this.attrs[k]; },
  appendChild: function (n) { this.kids.push(n); return n; },
  addEventListener: function (k, f) { this.on[k] = f; },
  focus: function () { this.focused += 1; },
  select: function () { this.selected += 1; },
  scrollIntoView: function () { this.scrolled += 1; },
  set textContent(v) { this.own = v; this.kids = []; },
  get textContent() { return this.own + this.kids.map(function (k) { return k.textContent; }).join(''); }
};
const nodes = {};
globalThis.document = {
  getElementById: function (id) { return nodes[id] || (nodes[id] = new Node('#' + id)); },
  createElement: function (tag) { return new Node(tag); },
  createTextNode: function (text) { const n = new Node('#text'); n.textContent = text; return n; }
};
const PAGE = 'https://example.com/risk-check/' + HASH;
const LOCATION = { href: PAGE, origin: ORIGIN };
globalThis.window = { location: LOCATION };
const fetched = [];
globalThis.fetch = function (url) {
  fetched.push(url);
  return FETCH_OK ? Promise.resolve({ ok: true, json: function () { return INDEX; } })
                  : Promise.resolve({ ok: false, status: 404, json: function () { return null; } });
};
document.getElementById('risk-check-config').textContent = JSON.stringify(CONFIG);
"""
        harness = (
            f"const CONFIG = {json.dumps(config, ensure_ascii=False)};\nconst INDEX = {json.dumps(index, ensure_ascii=False)};\n"
            f"const HASH = {json.dumps(hash_text, ensure_ascii=False)};\nconst FETCH_OK = {json.dumps(fetch_ok)};\n"
            f"const ORIGIN = {json.dumps(origin)};\nconst TYPED = {json.dumps(typed_before_load, ensure_ascii=False)};\n"
            f"const SUBMIT = {json.dumps(submit_before_load)};\nconst CLICK_AGAIN = {json.dumps(click_search_again)};\n"
            f"const AFTER_LOAD = {json.dumps(list(after_load) if after_load else None, ensure_ascii=False)};\n"
            "process.on('unhandledRejection', function (e) { process.stderr.write('UNHANDLED ' + e); process.exit(3); });\n"
            + harness + brc.SCRIPT + """
function snapshot(links) {
  const out = [];
  (function walk(n) {
    out.push({ tag: n.tag, cls: n.attrs['class'] || '', state: n.attrs['data-state'] || '', text: n.textContent });
    if (links && n.tag === 'a') { links.push(n); }
    n.kids.forEach(walk);
  })(nodes['risk-check-result']);
  return out;
}
// 読み込み（fetch の Promise）の完了より前に、利用者が入力・送信した状態を作る。
if (TYPED !== null) {
  nodes['risk-check-code'].value = TYPED;
  if (SUBMIT) { nodes['risk-check-form'].on.submit({ preventDefault: function () {} }); }
}
const loadingDrawn = snapshot(null);
const loadingFocused = nodes['risk-check-result'].focused;
setTimeout(function () {
  if (AFTER_LOAD) {
    if (AFTER_LOAD[0] === 'submit') {
      nodes['risk-check-code'].value = AFTER_LOAD[1];
      nodes['risk-check-form'].on.submit({ preventDefault: function () {} });
    } else {
      const buttons = nodes['risk-check-known'].kids.filter(function (b) { return b.textContent.split(' ')[0] === AFTER_LOAD[1]; });
      if (buttons.length !== 1) { throw new Error('known button count: ' + buttons.length); }
      buttons[0].on.click();
    }
  }
  const links = [];
  const out = snapshot(links);
  const inputNode = nodes['risk-check-code'];
  const before = { focused: inputNode.focused, scrolled: inputNode.scrolled, selected: inputNode.selected };
  let prevented = 0;
  if (CLICK_AGAIN) {
    const again = links.filter(function (a) { return a.textContent === '別の銘柄を調べる'; });
    if (again.length !== 1) { throw new Error('search-again link count: ' + again.length); }
    again[0].on.click({ preventDefault: function () { prevented += 1; } });
  }
  process.stdout.write(JSON.stringify({ ready: nodes['risk-check'].attrs['data-ready'] || '', input: inputNode.value,
    focused: nodes['risk-check-result'].focused, href: LOCATION.href, fetched: fetched, drawn: out,
    loading_drawn: loadingDrawn, loading_focused: loadingFocused,
    links: links.map(function (a) { return { href: a.attrs.href, target: a.attrs.target || '', text: a.textContent, cls: a.attrs['class'] || '' }; }),
    inputFocused: inputNode.focused - before.focused, inputScrolled: inputNode.scrolled - before.scrolled,
    inputSelected: inputNode.selected - before.selected, prevented: prevented }));
}, 0);
""")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.js"
            path.write_text(harness, encoding="utf-8")
            out = subprocess.run([NODE, str(path)], capture_output=True, text=True, check=True, timeout=30)
        return json.loads(out.stdout)

    def test_code_from_hash_accepts_only_valid_codes(self):
        # #1555: 正規化（NFKC・空白除去・大文字）してから CODE_RE に合うものだけ。
        cases = {
            "#code=6622": "6622", "code=6622": "6622", "#code=%EF%BC%96%EF%BC%96%EF%BC%92%EF%BC%92": "6622",
            "#code=６６２２": "6622", "#code=285a": "285A", "#x=1&code=6622": "6622", "#code=6622&x=1": "6622",
            "#code=<script>": None, "#code=%3Cscript%3E": None, "#code=12": None, "#code=66223": None,
            "#code=": None, "#code": None, "": None, "#": None, "#6622": None, "#codes=6622": None,
            "#code=%E0%A4%A": None, "#code=ABCD": None,
        }
        got = self.run_js("[" + ", ".join("core.codeFromHash(" + json.dumps(k, ensure_ascii=False) + ")" for k in cases) + "]")
        self.assertEqual(dict(zip(cases, got)), cases)
        self.assertIsNone(self.run_js("core.codeFromHash(undefined)"))

    def test_opening_with_code_fragment_fills_input_and_shows_result_after_load(self):
        opened = self.open_with_hash(INDEX, "#code=9999")
        self.assertEqual(("true", "9999"), (opened["ready"], opened["input"]))
        texts = [node["text"] for node in opened["drawn"]]
        expected = [node["text"] for node in self.render_texts(INDEX, "9999")]
        # 「根拠を表示」を押したときと同じ結果になる。
        self.assertEqual(expected, texts)
        self.assertGreaterEqual(opened["focused"], 1)
        # URL は読むだけで書き換えず、データの読み込みにコードを付けない。
        self.assertEqual("https://example.com/risk-check/#code=9999", opened["href"])
        self.assertEqual(["https://example.com/risk-check/security-risk-index.json"], opened["fetched"])

    def test_full_width_code_in_fragment_is_normalized(self):
        opened = self.open_with_hash(INDEX, "#code=%EF%BC%99%EF%BC%99%EF%BC%99%EF%BC%99")
        self.assertEqual("9999", opened["input"])
        self.assertEqual([node["text"] for node in self.render_texts(INDEX, "9999")], [node["text"] for node in opened["drawn"]])

    def test_invalid_or_empty_fragment_leaves_the_page_empty(self):
        for hash_text in ("", "#", "#code=", "#code=12", "#code=<script>", "#code=%3Cscript%3E", "#code=%E0%A4%A"):
            with self.subTest(hash_text=hash_text):
                opened = self.open_with_hash(INDEX, hash_text)
                self.assertEqual(("true", ""), (opened["ready"], opened["input"]))
                # 結果欄は空のまま（エラー表示も出さない）。
                self.assertEqual([""], [node["text"] for node in opened["drawn"]])
                self.assertEqual(0, opened["focused"])

    def test_code_fragment_with_failed_load_shows_the_existing_failure(self):
        opened = self.open_with_hash(INDEX, "#code=9999", fetch_ok=False)
        self.assertEqual(("error", "9999"), (opened["ready"], opened["input"]))
        texts = [node["text"] for node in opened["drawn"]]
        self.assertIn(brc.TEXT["load_failed"], texts)
        self.assertNotIn("根拠なし", texts)
        # フラグメントが無ければ、失敗しても今どおり何も出さない（押したときに失敗を出す）。
        quiet = self.open_with_hash(INDEX, "", fetch_ok=False)
        self.assertEqual(("error", ""), (quiet["ready"], quiet["input"]))
        self.assertEqual([""], [node["text"] for node in quiet["drawn"]])

    def test_cross_origin_guard_marks_error_and_shows_the_existing_failure(self):
        # #1556 レビュー（Amazon Q）: 別オリジン扱いで読み込まない経路も、fetch 失敗と同じく data-ready="error" にする。
        opened = self.open_with_hash(INDEX, "#code=9999", origin="https://other.example")
        self.assertEqual(("error", "9999", []), (opened["ready"], opened["input"], opened["fetched"]))
        self.assertIn(brc.TEXT["load_failed"], [node["text"] for node in opened["drawn"]])
        quiet = self.open_with_hash(INDEX, "", origin="https://other.example")
        self.assertEqual(("error", ""), (quiet["ready"], quiet["input"]))
        self.assertEqual([""], [node["text"] for node in quiet["drawn"]])

    def test_unknown_code_in_fragment_says_no_evidence(self):
        opened = self.open_with_hash(INDEX, "#code=1234")
        self.assertEqual("1234", opened["input"])
        self.assertIn("根拠なし", [node["text"] for node in opened["drawn"]])

    def test_code_typed_before_load_is_not_overwritten_by_the_fragment(self):
        # #1557（❤️レイ P3-2 / ⭐️ミナ D-P3-2）: 読み込み完了前に入れた別のコードを、フラグメントで上書きしない。
        typed = self.open_with_hash(INDEX, "#code=9999", typed_before_load="1234")
        self.assertEqual(("true", "1234"), (typed["ready"], typed["input"]))
        self.assertEqual([""], [node["text"] for node in typed["drawn"]])
        self.assertEqual(0, typed["focused"])
        # 入れて「根拠を表示」まで押していても、読み込み完了時に 9999 の結果へ差し替えない。
        pressed = self.open_with_hash(INDEX, "#code=9999", typed_before_load="1234", submit_before_load=True)
        self.assertEqual("1234", pressed["input"])
        texts = [node["text"] for node in pressed["drawn"]]
        self.assertFalse(any(text.startswith("9999 ") for text in texts), texts)
        # #1559: 押した時点では読み込み中の表示、完了後は押したときの入力値（1234）の結果になる
        # （#1557 では読み込み前の押下を失敗表示として固定していたが、それが P3-1 の不具合だったので期待値を更新）。
        self.assertEqual([node["text"] for node in self.render_texts(INDEX, "1234")], texts)
        self.assertNotIn(brc.TEXT["load_failed"], texts)
        self.assertEqual("https://example.com/risk-check/#code=9999", pressed["href"])

    def test_pressing_before_load_shows_loading_then_the_result(self):
        # #1559（❤️レイ P3-1 / ⭐️ミナ）: 読み込み完了前に押しても「読み込めません」ではなく読み込み中と出し、
        # 完了後に入力欄の値で結果を出す。
        for hash_text in ("", "#code=9999"):
            with self.subTest(hash_text=hash_text):
                opened = self.open_with_hash(INDEX, hash_text, typed_before_load="9999", submit_before_load=True)
                loading = opened["loading_drawn"]
                self.assertEqual(["読み込み中" + brc.TEXT["loading"], "読み込み中", brc.TEXT["loading"]],
                                 [node["text"] for node in loading[1:]])
                # 状態色は新設せず既存の normal。「リスクなし」「根拠なし」「読み込めません」とは読めない。
                self.assertEqual(("codex-alert", "normal"), (loading[1]["cls"], loading[1]["state"]))
                for word in ("読み込めません", "根拠なし", "リスクなし", "リスクがない"):
                    self.assertFalse(any(word in node["text"] for node in loading), word)
                self.assertGreaterEqual(opened["loading_focused"], 1)
                # 完了後は「根拠を表示」を押したときと同じ結果。読み込み中の表示は残らない（二重描画しない）。
                self.assertEqual(("true", "9999"), (opened["ready"], opened["input"]))
                self.assertEqual([node["text"] for node in self.render_texts(INDEX, "9999")],
                                 [node["text"] for node in opened["drawn"]])

    def test_value_typed_while_loading_is_used_when_the_load_finishes(self):
        # #1559: 完了時に使うのは「その時点の入力欄の値」。押した後に入れ直していればそちらを出す。
        unknown = self.open_with_hash(INDEX, "", typed_before_load="1234", submit_before_load=True)
        self.assertEqual([node["text"] for node in self.render_texts(INDEX, "1234")],
                         [node["text"] for node in unknown["drawn"]])
        self.assertIn("根拠なし", [node["text"] for node in unknown["drawn"]])
        # 入力が不正なら、完了後に今の「入力を確認してください」を出す（読み込み中のまま残さない）。
        bad = self.open_with_hash(INDEX, "#code=9999", typed_before_load="12", submit_before_load=True)
        self.assertEqual("12", bad["input"])
        texts = [node["text"] for node in bad["drawn"]]
        self.assertIn("入力を確認してください", texts)
        self.assertNotIn(brc.TEXT["loading"], texts)

    def test_pressing_before_a_failed_load_ends_in_the_existing_failure(self):
        # #1559: 読み込み中に押して、その後の読み込みが失敗したら既存の「読み込めません」。1 回だけ描く。
        for hash_text in ("", "#code=9999", "#code=1234"):
            with self.subTest(hash_text=hash_text):
                opened = self.open_with_hash(INDEX, hash_text, fetch_ok=False, typed_before_load="9999",
                                             submit_before_load=True)
                self.assertIn(brc.TEXT["loading"], [node["text"] for node in opened["loading_drawn"]])
                self.assertEqual("error", opened["ready"])
                self.assertEqual(["読み込めません" + brc.TEXT["load_failed"], "読み込めません", brc.TEXT["load_failed"]],
                                 [node["text"] for node in opened["drawn"]][1:])

    def test_non_object_data_ends_in_the_existing_failure_not_loading(self):
        # #1559（❤️レイ 6331553238 P3-1）: 読み込みの完了は index の値では判定しない。データが JSON の
        # null などでも、完了後の送信は「読み込み中」のまま終わらず、変更前と同じ「読み込めません」になる。
        failed = ["読み込めません" + brc.TEXT["load_failed"], "読み込めません", brc.TEXT["load_failed"]]
        for data in (None, False, 0):
            with self.subTest(data=data):
                after = self.open_with_hash(data, "", after_load=("submit", "9999"))
                self.assertEqual(failed, [node["text"] for node in after["drawn"]][1:])
                pending = self.open_with_hash(data, "", typed_before_load="9999", submit_before_load=True)
                self.assertIn(brc.TEXT["loading"], [node["text"] for node in pending["loading_drawn"]])
                self.assertEqual(failed, [node["text"] for node in pending["drawn"]][1:])

    def test_render_error_from_submit_and_known_button_falls_back_to_the_existing_failure(self):
        # #1559（❤️レイ P3-2）: 例外の受け止めは 1 か所。フォーム送信・既知銘柄ボタン・読み込み完了後の
        # 描画のどの経路でも、途中まで描いた結果を残さず既存の失敗表示にする（未処理ならハーネスが失敗する）。
        broken = copy.deepcopy(INDEX)
        broken["securities"]["9999"]["direct"] = "壊れた値"
        failed = ["読み込めません" + brc.TEXT["load_failed"], "読み込めません", brc.TEXT["load_failed"]]
        for label, kwargs in (
            ("submit", {"after_load": ("submit", "9999")}),
            ("known", {"after_load": ("known", "9999")}),
            ("pending", {"typed_before_load": "9999", "submit_before_load": True}),
        ):
            with self.subTest(path=label):
                opened = self.open_with_hash(broken, "", **kwargs)
                self.assertEqual(("true", "9999"), (opened["ready"], opened["input"]))
                self.assertEqual(failed, [node["text"] for node in opened["drawn"]][1:])
                self.assertGreaterEqual(opened["focused"], 1)
        # 壊れていない銘柄は、どちらの経路でも「根拠を表示」と同じ結果になる。
        expected = [node["text"] for node in self.render_texts(INDEX, "9999")]
        for action in (("submit", "9999"), ("known", "9999")):
            with self.subTest(action=action):
                self.assertEqual(expected, [node["text"] for node in self.open_with_hash(INDEX, "", after_load=action)["drawn"]])

    def test_empty_or_same_code_typed_before_load_still_shows_the_fragment_code(self):
        expected = [node["text"] for node in self.render_texts(INDEX, "9999")]
        for typed in ("", "   ", "9999", "９９９９", " 9999 "):
            with self.subTest(typed=typed):
                opened = self.open_with_hash(INDEX, "#code=9999", typed_before_load=typed)
                self.assertEqual(("true", "9999"), (opened["ready"], opened["input"]))
                self.assertEqual(expected, [node["text"] for node in opened["drawn"]])
                self.assertGreaterEqual(opened["focused"], 1)

    def test_search_again_link_sits_by_the_heading_and_moves_to_the_input(self):
        # #1557（⭐️ミナ D-P3-1）: 結果の見出し（銘柄名・基準日）の近くに置き、入力欄を指す。
        for hash_text, heading in (("#code=9999", "9999 "), ("#code=1234", "1234 ")):
            with self.subTest(hash_text=hash_text):
                opened = self.open_with_hash(INDEX, hash_text, click_search_again=True)
                again = [a for a in opened["links"] if a["text"] == "別の銘柄を調べる"]
                self.assertEqual([{"href": "#risk-check-code", "target": "", "text": "別の銘柄を調べる",
                                   "cls": "risk-check-again"}], again)
                drawn = opened["drawn"]
                card = next(n for n in drawn if n["cls"] == "codex-summary-card")
                # 見出しカード（銘柄名・基準日）の中の最後の行。結果欄で最初のカード。
                self.assertIs(card, drawn[1])
                self.assertTrue(card["text"].startswith(heading), card["text"])
                self.assertIn("根拠データの基準日: ", card["text"])
                self.assertTrue(card["text"].endswith("別の銘柄を調べる"), card["text"])
                # 押すと入力欄へフォーカスして見える位置へ移り、ページ内リンクの既定動作（フラグメントの書き換え）は止める。
                self.assertEqual((1, 1, 1, 1), (opened["prevented"], opened["inputFocused"],
                                                opened["inputScrolled"], opened["inputSelected"]))
                self.assertEqual("https://example.com/risk-check/" + hash_text, opened["href"])
        # 「根拠を表示」から出した結果にも同じリンクがある。
        self.assertIn("別の銘柄を調べる", [node["text"] for node in self.render_texts(INDEX, "9999")])

    def test_search_again_link_has_a_tap_target_as_tall_as_the_input(self):
        # #1561（⭐️ミナ D-P3-3）: 当たり判定の高さを入力欄と同じ 2.75rem 以上にする。文字の見た目は変えない。
        rule = re.search(r"\n\.risk-check-again \{([^}]*)\}", brc.STYLE).group(1)
        height = re.search(r"(?:^|;)\s*min-height:\s*([0-9.]+)rem", rule)
        self.assertIsNotNone(height, rule)
        self.assertGreaterEqual(float(height.group(1)), 2.75)
        self.assertIn("display: inline-flex;", rule)
        self.assertIn("align-items: center;", rule)
        # ボタン風の枠・背景・文字の大きさ・色は付けない（リンクの見た目のまま）。
        for prop in ("border", "background", "font-size", "color", "text-decoration"):
            self.assertNotRegex(rule, rf"(?:^|;)\s*{prop}\b", prop)
        # 行の段落は上下の余白を足さない（見出しカードが縦に伸びすぎない）。
        self.assertIn(".risk-check-again-row { margin: 0; }", brc.STYLE)
        body = brc.SCRIPT
        self.assertIn("el('a', { href: '#' + input.id, 'class': 'risk-check-again' }, '別の銘柄を調べる')", body)
        self.assertIn("el('p', { 'class': 'codex-card-question risk-check-again-row' })", body)

    def test_render_error_from_fragment_falls_back_to_the_existing_failure(self):
        # #1557（❤️レイ P3-3）: フラグメントからの表示で render() が例外を出しても、未処理にせず
        # 既存の「読み込めません」の表示にする（unhandledRejection はハーネスが終了コード 3 にする）。
        broken = copy.deepcopy(INDEX)
        broken["securities"]["9999"]["direct"] = "壊れた値"
        opened = self.open_with_hash(broken, "#code=9999")
        self.assertEqual(("true", "9999"), (opened["ready"], opened["input"]))
        texts = [node["text"] for node in opened["drawn"]]
        self.assertEqual(["読み込めません" + brc.TEXT["load_failed"], "読み込めません", brc.TEXT["load_failed"]], texts[1:])
        self.assertGreaterEqual(opened["focused"], 1)

    def test_hypotheses_are_drawn_on_the_screen(self):
        # #1424 S5c（❤️レイ P3-1）: 表示モデルだけでなく、画面に描く所まで確かめる。
        index = self._with_hyp(
            self._hyp(hypothesis_id="hyp-a", statement="合成: 過去の仮説の文", status="INVALIDATED"),
            self._hyp(hypothesis_id="hyp-b", statement="合成: 現在の仮説の文", invalidation_conditions=["合成: 崩れる条件の文", "合成: 別の条件"]),
        )
        drawn = self.render_texts(index, "9999")
        texts = [node["text"] for node in drawn]
        tokens = ["投資仮説と、崩れる条件（1件）", "合成: 現在の仮説の文", "合成: 崩れる条件の文",
                  "過去の仮説（無効化・監視終了）（1件）", "合成: 過去の仮説の文"]
        self.assertEqual([1] * len(tokens), [texts.count(token) for token in tokens], texts)
        order = [texts.index(token) for token in tokens]
        self.assertEqual(sorted(order), order)
        # 状態チップのすぐ後が仮説の文（間隔の CSS は隣り合うことが前提）。
        for statement in (tokens[1], tokens[4]):
            at = texts.index(statement)
            self.assertEqual(("codex-status-chip", "risk-check-summary"), (drawn[at - 1]["cls"], drawn[at]["cls"]))

    def test_revision_date_does_not_break_in_the_middle(self):
        drawn = self.render_texts(self._with_hyp(self._hyp()), "9999")
        # #1504 以降は根拠カードの補足行も同じ折れない単位を使うので、改訂日の単位だけを見る。
        dates = [node for node in drawn if node["cls"] == "risk-check-date" and "改訂日" in node["text"]]
        self.assertEqual(["改訂日: 2026-12-09"], [node["text"] for node in dates])
        self.assertIn("期間: FY2027-FY2028 · 版: 第2版 · 改訂日: 2026-12-09", [node["text"] for node in drawn])
        self.assertIn(".risk-check-date { white-space: nowrap; }", brc.STYLE)

    def test_chip_and_statement_have_a_gap(self):
        self.assertIn(".codex-status-chip + .risk-check-summary { margin-top: var(--codex-space-1); }", brc.STYLE)
        # 後に書いた規則が勝つよう、基本の規則より後に置く。
        self.assertLess(brc.STYLE.index("\n.risk-check-summary {"), brc.STYLE.index("\n.codex-status-chip + "))

    def test_security_with_only_a_hypothesis_does_not_look_like_zero(self):
        view = self.run_core(self._with_hyp(self._hyp(), code="285A"), "285A")
        self.assertEqual([], view["direct"] + view["indirect"])
        self.assertEqual("根拠は0件、投資仮説は1件", view["hypothesisNotice"]["title"])
        self.assertIn("投資仮説が登録されています", view["hypothesisNotice"]["message"])
        # 根拠がある銘柄、仮説を確認できない銘柄には出さない。
        self.assertIsNone(self.run_core(self._with_hyp(self._hyp()), "9999")["hypothesisNotice"])
        self.assertIsNone(self.run_core(INDEX, "285A")["hypothesisNotice"])

    # ------------------------------------------------------------ #1431 観測の中身

    def _obs(self, stance: str, day: int, **overrides) -> dict:
        return {"stance": stance, "relations": ["SUPPORTS" if stance == "supporting" else "CHALLENGES"],
                "publisher": "合成通信", "published_date": f"2026-12-{day:02d}",
                "url": f"https://example.com/{stance}-{day}", "note": f"合成メモ{day}", **overrides}

    def _hyp_obs(self, *observations: dict, **evidence) -> dict:
        counts = {key: sum(o["stance"] == key for o in observations) for key in ("supporting", "contradicting")}
        return self._hyp(evidence={**counts, "evidence_state": "BOTH_PRESENT",
                                   "latest_observation_date": "2026-12-08", "next_check_date": None,
                                   "observations": list(observations), **evidence})

    def _observations(self, row: dict):
        (item,) = self.run_core(self._with_hyp(row), "9999")["hypotheses"]["current"]
        return item["observations"]

    def test_old_json_without_observations_is_unchanged(self):
        for evidence in (
            {"supporting": 1, "contradicting": 0, "evidence_state": "SUPPORTING_ONLY", "next_check_date": "2027-02-05"},
            {"supporting": 0, "contradicting": 0, "evidence_state": "UNDETERMINED", "observations": None},
            None,
        ):
            row = self._hyp(evidence=evidence)
            self.assertIsNone(self._observations(row))
            texts = " ".join(node["text"] for node in self.render_texts(self._with_hyp(row), "9999"))
            self.assertNotIn("次の確認日", texts)

    def test_no_observation_shows_only_the_next_check_date(self):
        for date, shown in (("2027-02-05", "2027-02-05"), (None, "日付の決まった確認点なし")):
            view = self._observations(self._hyp_obs(evidence_state="UNDETERMINED", next_check_date=date))
            self.assertEqual({"shown": [], "folded": [], "foldTitle": None, "message": None,
                              "nextCheck": f"次の確認日: {shown}"}, view)

    def test_one_observation_shows_what_when_and_source(self):
        for stance, label, state in (("supporting", "支持", "supportive"), ("contradicting", "反証", "challenging")):
            view = self._observations(self._hyp_obs(self._obs(stance, 5)))
            self.assertEqual([{"label": label, "state": state, "date": "2026-12-05", "publisher": "合成通信",
                               "link": f"https://example.com/{stance}-5", "note": "合成メモ5"}], view["shown"])
            self.assertEqual([], view["folded"])

    def test_observation_missing_values(self):
        for url in ("javascript:alert(1)", "//example.com", "issue:1", None, 3):
            for note in (None, " ", 3):
                (item,) = self._observations(self._hyp_obs(self._obs(
                    "supporting", 5, url=url, note=note, published_date=None, publisher=None)))["shown"]
                self.assertEqual((None, None, "日付不明", "未設定"),
                                 (item["link"], item["note"], item["date"], item["publisher"]))

    def test_the_newest_contradiction_is_never_folded_away(self):
        def layout(stances):
            rows = [self._obs({"s": "supporting", "c": "contradicting"}[c], 20 - i) for i, c in enumerate(stances)]
            view = self._observations(self._hyp_obs(*rows))
            days = lambda items: [20 - int(i["date"][-2:]) for i in items]  # noqa: E731
            self.assertEqual(len(stances), len(view["shown"]) + len(view["folded"]))
            return days(view["shown"]), days(view["folded"]), view["foldTitle"]

        self.assertEqual(([0, 1, 2], [], None), layout("sss"))
        self.assertEqual(([0, 1, 2], [3], "ほかの観測 1件"), layout("ssss"))
        self.assertEqual(([0, 1, 2, 4], [3], "ほかの観測 1件"), layout("ssssc"))
        self.assertEqual(([0, 1, 2, 3], [], None), layout("sssc"))
        self.assertEqual(([0, 1, 2], [3, 4], "ほかの観測 2件（反証 1件を含む）"), layout("scssc"))
        self.assertEqual(([0, 1, 2, 3], [4, 5], "ほかの観測 2件（反証 2件を含む）"), layout("sssccc"))
        self.assertEqual(([0, 1, 2], [3], "ほかの観測 1件（反証 1件を含む）"), layout("cccc"))

    # ------------------------------------------------------------ #1436 崩れる条件に当たる観測

    INVALIDATING = "反証（崩れる条件に当たると分類）"

    def test_invalidating_observation_is_named_apart(self):
        for relations, label in (
            (["CHALLENGES"], "反証"), (["INVALIDATES"], self.INVALIDATING),
            (["CHALLENGES", "INVALIDATES"], self.INVALIDATING),
            ([], "反証"), (None, "反証"), ("INVALIDATES", "反証"), (["SOMETHING_NEW"], "反証"), ([None, 3], "反証"),
        ):
            with self.subTest(relations=relations):
                (item,) = self._observations(self._hyp_obs(self._obs("contradicting", 5, relations=relations)))["shown"]
                self.assertEqual((label, "challenging"), (item["label"], item["state"]))
        missing = self._obs("contradicting", 5)
        del missing["relations"]
        (item,) = self._observations(self._hyp_obs(missing))["shown"]
        self.assertEqual("反証", item["label"])
        # 支持の観測は、値がおかしくても反証と呼ばない。
        (item,) = self._observations(self._hyp_obs(self._obs("supporting", 5, relations=["INVALIDATES"])))["shown"]
        self.assertEqual("支持", item["label"])

    def test_the_newest_invalidating_observation_is_never_folded_away(self):
        def layout(kinds):
            rows = [self._obs("supporting" if k == "s" else "contradicting", 20 - i,
                              relations={"s": ["SUPPORTS"], "c": ["CHALLENGES"], "i": ["INVALIDATES"],
                                         "b": ["CHALLENGES", "INVALIDATES"]}[k]) for i, k in enumerate(kinds)]
            row = self._hyp_obs(*rows)
            view = self._observations(row)
            days = lambda items: [20 - int(i["date"][-2:]) for i in items]  # noqa: E731
            self.assertEqual(len(kinds), len(view["shown"]) + len(view["folded"]))
            # 件数の数え方は変わらない。
            (item,) = self.run_core(self._with_hyp(row), "9999")["hypotheses"]["current"]
            against = sum(k != "s" for k in kinds)
            self.assertIn(f"支持 {len(kinds) - against}件 / 反証 {against}件", item["evidence"]["text"])
            return days(view["shown"]), days(view["folded"]), view["foldTitle"]

        # 新しい CHALLENGES があっても、4件目以降の INVALIDATES は外。
        self.assertEqual(([0, 1, 2, 4], [3], "ほかの観測 1件"), layout("csssi"))
        # 外に出るのは最大5件（新しい3件＋いちばん新しい反証＋いちばん新しい INVALIDATES）。
        self.assertEqual(([0, 1, 2, 3, 5], [4, 6], "ほかの観測 2件（反証 2件、うち崩れる条件に当たるもの 1件を含む）"),
                         layout("ssscci" + "i"))
        # いちばん新しい反証と INVALIDATES が同じ観測なら1件。
        self.assertEqual(([0, 1, 2, 4], [3, 5], "ほかの観測 2件（反証 1件を含む）"), layout("ssssic"))
        self.assertEqual(([0, 1, 2, 4], [3], "ほかの観測 1件"), layout("ssssb"))
        # 新しい3件に入っていれば、外に足さない。
        self.assertEqual(([0, 1, 2], [3, 4], "ほかの観測 2件（反証 2件、うち崩れる条件に当たるもの 2件を含む）"),
                         layout("icsib"))
        # ❤️レイ 6275660485 P3-1: 支持と INVALIDATES の反証が両方折りたたまれる。支持は反証の件数に入れない。
        self.assertEqual(([0, 1, 2, 4], [3, 5], "ほかの観測 2件（反証 1件、うち崩れる条件に当たるもの 1件を含む）"),
                         layout("ssssii"))

    def test_invalidating_observation_is_drawn_outside_the_fold(self):
        rows = [self._obs("contradicting", 9)] + [self._obs("supporting", 8 - i) for i in range(3)] + [
            self._obs("contradicting", 1, relations=["INVALIDATES"])]
        drawn = self.render_texts(self._with_hyp(self._hyp_obs(*rows)), "9999")
        texts = [node["text"] for node in drawn]
        self.assertIn(f"{self.INVALIDATING} 2026-12-01 · 発行元: 合成通信", texts)
        (fold,) = [n["text"] for n in drawn if n["tag"] == "details" and n["text"].startswith("ほかの観測")]
        self.assertNotIn("反証", fold)
        self.assertIn("次の確認日: 日付の決まった確認点なし", texts)

    def test_note_has_the_same_colour_inside_the_fold(self):
        rule = re.search(r"\.risk-check-note \{[^}]*\}", brc.STYLE).group(0)
        self.assertIn("color: var(--codex-text-primary)", rule)

    def test_same_source_in_both_stances_is_listed_twice(self):
        view = self._observations(self._hyp_obs(
            self._obs("contradicting", 5, url="https://example.com/x"), self._obs("supporting", 5, url="https://example.com/x"),
            evidence_state="CONFLICT"))
        self.assertEqual(["反証", "支持"], [i["label"] for i in view["shown"]])

    def test_list_that_disagrees_with_the_counts_is_not_shown(self):
        one = self._obs("supporting", 5)
        for row in (
            self._hyp_obs(one, supporting=2), self._hyp_obs(one, contradicting=1), self._hyp_obs(supporting=1),
            self._hyp_obs({**one, "stance": "toString"}, supporting=1), self._hyp_obs(evidence_state="X", observations=[None]),
        ):
            view = self._observations(row)
            self.assertEqual(([], [], brc.TEXT["hyp_observations_mismatch"]),
                             (view["shown"], view["folded"], view["message"]))
        for odd in ({"evidence_state": "UNKNOWN"}, {"supporting": "1"}):
            self.assertIsNone(self._observations(self._hyp_obs(one, **odd)))

    def test_observations_are_drawn_on_the_screen(self):
        rows = [self._obs("supporting", 9 - i) for i in range(4)] + [self._obs("contradicting", 1, note="<b>合成</b>\n2行目")]
        drawn = self.render_texts(self._with_hyp(self._hyp_obs(*rows, next_check_date="2027-02-05")), "9999")
        texts = [node["text"] for node in drawn]
        # ❤️レイ 6273312465 P3-1: 「観測の状況」の文が消えたら失敗する。
        status = ("観測の状況: 支持 4件 / 反証 1件（支持・反証の両方あり）。条件が崩れたかどうかは判定していません。"
                  " 最新の観測日: 2026-12-08")
        order = [status, "支持 2026-12-09 · 発行元: 合成通信", "出典: https://example.com/supporting-9", "合成メモ9",
                 "反証 2026-12-01 · 発行元: 合成通信", "出典: https://example.com/contradicting-1", "<b>合成</b>\n2行目",
                 "ほかの観測 1件", "支持 2026-12-06 · 発行元: 合成通信", "出典: https://example.com/supporting-6",
                 "次の確認日: 2027-02-05"]
        self.assertEqual([1] * len(order), [texts.count(token) for token in order], texts)
        at = [texts.index(token) for token in order]
        self.assertEqual(sorted(at), at)
        # 折りたたみの中は残りの1件だけ。反証は外。
        (fold,) = [n["text"] for n in drawn if n["tag"] == "details" and n["text"].startswith("ほかの観測")]
        self.assertNotIn("反証", fold)
        self.assertEqual(5, len([n for n in drawn if n["cls"] == "risk-check-note"]))

    def test_observation_status_is_drawn_without_observations(self):
        texts = [node["text"] for node in self.render_texts(self._with_hyp(self._hyp()), "9999")]
        self.assertIn("観測の状況: まだ観測が登録されていません。条件が崩れたかどうかは判定していません。", texts)
        lost = self._hyp(evidence=None, evidence_reason="理由X")
        texts = [node["text"] for node in self.render_texts(self._with_hyp(lost), "9999")]
        self.assertIn("観測の状況: 観測の状況を確認できませんでした（理由X）。条件が崩れたかどうかは判定していません。", texts)

    def test_mismatch_message_is_drawn(self):
        row = self._hyp_obs(self._obs("supporting", 5), supporting=2)
        texts = [node["text"] for node in self.render_texts(self._with_hyp(row), "9999")]
        self.assertIn(brc.TEXT["hyp_observations_mismatch"], texts)
        self.assertFalse([t for t in texts if "合成メモ5" in t])

    def test_real_6622_hypothesis_reaches_the_screen(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "index.json"
            subprocess.run([sys.executable, "-m", "scripts.risk_check.build_security_risk_index", "--output", str(out)],
                           cwd=ROOT, check=True, capture_output=True, timeout=60)
            index = json.loads(out.read_text(encoding="utf-8"))
        shipped = json.loads((ROOT / "data/research/hypotheses/hyp-6622-multi-driver-profit.json").read_text(encoding="utf-8"))
        hyp = self.run_core(index, "6622")["hypotheses"]
        items = {item["id"]: item for item in hyp["current"] + hyp["past"]}
        item = items["hyp-6622-multi-driver-profit"]
        self.assertEqual(shipped["invalidation_conditions"], item["invalidation"])
        self.assertIn("条件が崩れたかどうかは判定していません。", item["evidence"]["text"])

    # ------------------------------------------------------------ #1441 登録されているつながり

    def _rel(self, n: int = 1, **overrides) -> dict:
        return {"from": "9999", "to": {"type": "COMPANY", "id": f"ACME{n}", "name": f"合成海外企業{n}"},
                "relation": "PARTNER", "direction": "TO_AFFECTS_FROM", "path_note": f"合成の経路{n}",
                "source_url": f"https://example.com/rel-{n}", "observed_at": f"2026-12-{20 - n:02d}",
                "fetched_at": "2026-12-08T00:00:00Z", "freshness": "FRESH", "age_days": n,
                "confidence": "CONFIRMED", "added_by": "合成", "linked_items": 0, **overrides}

    def _with_rel(self, *rows, indirect=True, **scope) -> dict:
        index = self._scoped({"status": "CURATED" if rows else "NOT_CURATED", "count": len(rows),
                              "source_status": "OK", **scope})
        index["securities"]["9999"]["relations"] = list(rows)
        if not indirect:
            index["securities"]["9999"]["indirect"] = []
        return index

    def test_relations_not_curated_is_unchanged(self):
        view = self.run_core(self._with_rel(indirect=False), "9999")
        self.assertIsNone(view["relations"])
        self.assertEqual(brc.TEXT["no_indirect_not_curated"], view["emptyIndirect"])
        texts = [n["text"] for n in self.render_texts(self._with_rel(indirect=False), "9999")]
        self.assertFalse([t for t in texts if t.startswith(("登録されているつながり", "つながりの先"))])
        # 前からある JSON（relations なし）でも、未整備の銘柄の表示は変わらない。
        old = self._with_rel()
        del old["securities"]["9999"]["relations"]
        self.assertIsNone(self.run_core(old, "9999")["relations"])

    def test_one_relation_with_and_without_evidence_beyond(self):
        view = self.run_core(self._with_rel(self._rel(linked_items=2)), "9999")["relations"]
        self.assertEqual("登録されているつながり（1件）", view["title"])
        (item,) = view["shown"]
        self.assertEqual("9999 → 提携先 → 合成海外企業1（合成の経路1）", item["path"])
        self.assertEqual(("確度: 確認済み", "normal", False), (item["confidence"], item["state"], item["unverified"]))
        self.assertEqual(("2026-12-19", "新しい・1日前", "normal"), (item["observedAt"], item["freshness"], item["freshnessState"]))
        self.assertEqual("この先で見つかった根拠・予定: 2件（下に表示）", item["linked"])
        (item,) = self.run_core(self._with_rel(self._rel()), "9999")["relations"]["shown"]
        self.assertEqual("この先の新しい根拠は登録されていません", item["linked"])
        (item,) = self.run_core(self._with_rel(self._rel(linked_items=None)), "9999")["relations"]["shown"]
        self.assertEqual("この先の根拠の件数は確認できません", item["linked"])
        self.assertNotIn("影響なし", _page())

    def test_relations_fold_after_three_and_name_the_unverified(self):
        def layout(kinds):
            confidence = {"c": "CONFIRMED", "s": "SUPPORTING", "u": "UNVERIFIED"}
            rows = [self._rel(i, confidence=confidence[k]) for i, k in enumerate(kinds, 1)]
            view = self.run_core(self._with_rel(*rows), "9999")["relations"]
            return len(view["shown"]), len(view["folded"]), view["foldTitle"]

        self.assertEqual((3, 0, None), layout("ucu"))
        self.assertEqual((3, 1, "ほかのつながり 1件（うち未確認 0件）"), layout("ucus"))
        self.assertEqual((3, 3, "ほかのつながり 3件（うち未確認 2件）"), layout("cccuus"))

    def test_relation_confidence_is_told_in_words(self):
        for value, label, state, unverified in (
            ("CONFIRMED", "確度: 確認済み", "normal", False), ("SUPPORTING", "確度: 裏付けあり", "normal", False),
            ("UNVERIFIED", "未確認の経路", "unknown", True), ("toString", "確度: toString", "unknown", False),
            (None, "確度: 未評価（UNKNOWN）", "unknown", False),
        ):
            with self.subTest(value=value):
                (item,) = self.run_core(self._with_rel(self._rel(confidence=value)), "9999")["relations"]["shown"]
                self.assertEqual((label, state, unverified), (item["confidence"], item["state"], item["unverified"]))

    def test_relations_that_cannot_be_confirmed_are_never_zero(self):
        missing = self._with_rel(self._rel())
        del missing["securities"]["9999"]["relations"]
        for index, reason in (
            (missing, "rel_reason_missing"),
            (copy.deepcopy(INDEX), "rel_reason_missing"),  # 調査範囲もない、さらに古い JSON
            (self._with_rel(self._rel(), count=2), "rel_reason_mismatch"),
            (self._with_rel(self._rel(), status="NOT_CURATED", count=0), "rel_reason_mismatch"),
            (self._with_rel(None), "rel_reason_mismatch"),
            (self._with_rel({"from": "9999"}), "rel_reason_mismatch"),
            (self._with_rel(status="UNKNOWN", count=None, reason="ファイルがない"), "rel_reason_scope"),
        ):
            with self.subTest(reason=reason):
                view = self.run_core(index, "9999")["relations"]
                self.assertEqual(([], []), (view["shown"], view["folded"]))
                self.assertIn(brc.TEXT[reason], view["message"])
                self.assertIn("つながりがないという意味ではありません", view["message"])
                drawn = self.render_texts(index, "9999")
                heads = [n["text"] for n in drawn if n["tag"] in ("h4", "strong")]
                # ❤️レイ 6277292629 P3-1: 見出しだけでなく、理由の本文も画面に出る。
                self.assertIn(view["message"], [n["text"] for n in drawn if n["tag"] == "p"])
                self.assertIn("登録されているつながり", heads)
                self.assertIn("確認できません", heads)
                self.assertFalse([h for h in heads if h.startswith("登録されているつながり（")])

    # ------------------------------------------------------------ #1488 先頭の要約

    # #1635: 合成データ INDEX の 9999 の直接の根拠（12/01 テーマ FRESH・08/01 研究ノート STALE）から出る行。
    LATEST_IN_INDEX = "いちばん新しい直接の根拠: テーマ・ニュース（2026-12-01、根拠の鮮度: 新しい）。"

    def _head_texts(self, index: dict, code: str) -> list[str]:
        drawn = self.render_texts(index, code)
        at = next(i for i, n in enumerate(drawn) if n["cls"] == "codex-summary-card")
        end = next((i for i, n in enumerate(drawn) if i > at and n["cls"] == "codex-alert"), len(drawn))
        end = min([end] + [i for i, n in enumerate(drawn) if i > at and n["tag"] == "section"])
        return [n["text"] for n in drawn[at + 1:end] if n["tag"] == "p"]

    def test_summary_counts_own_evidence_and_relations_like_the_sections(self):
        kinds = {"c": "CONFIRMED", "s": "SUPPORTING", "u": "UNVERIFIED"}
        for pattern in ("c", "u", "cus", "ucuus"):
            with self.subTest(pattern=pattern):
                rows = [self._rel(i, confidence=kinds[k]) for i, k in enumerate(pattern, 1)]
                index = self._with_rel(*rows)
                view = self.run_core(index, "9999")
                rel = view["relations"]
                items = rel["shown"] + rel["folded"]
                n, m, k = len(view["direct"]), len(items), sum(1 for item in items if item["unverified"])
                self.assertEqual((m, k), (len(pattern), pattern.count("u")))
                expected = (f"この銘柄そのものの根拠: {n}件。登録されているつながり: {m}件（うち未確認 {k}件）。"
                            "つながりは関係の記録で、この銘柄への影響を確かめたものではありません。")
                self.assertEqual(expected, view["relationSummary"])
                self.assertEqual(rel["title"], f"登録されているつながり（{m}件）")
                # 画面では銘柄名と基準日のカードの中、基準日の次に1回だけ出る。
                head = self._head_texts(index, "9999")
                # #1557: 見出しカードの最後に「別の銘柄を調べる」。
                # #1631: 調査範囲（direct_by_source）がある銘柄では、件数の要約の次に内訳の1行が入る。
                self.assertIsNotNone(view["directBreakdown"])
                # #1635: 内訳の次に、直接の根拠のうち日付がいちばん新しい1件の行が入る（合成データは 12/01 のテーマ）。
                self.assertEqual(self.LATEST_IN_INDEX, view["latestDirect"])
                self.assertEqual(["根拠データの基準日: 2026-12-09", expected, view["directBreakdown"],
                                  view["latestDirect"], "別の銘柄を調べる"], head)
                texts = [node["text"] for node in self.render_texts(index, "9999")]
                self.assertEqual(1, texts.count(expected))

    def test_summary_uses_zero_own_evidence_when_only_relations_exist(self):
        index = self._with_rel(self._rel(confidence="UNVERIFIED"), indirect=False)
        index["securities"]["9999"]["direct"] = []
        view = self.run_core(index, "9999")
        self.assertTrue(view["relationSummary"].startswith(
            "この銘柄そのものの根拠: 0件。登録されているつながり: 1件（うち未確認 1件）。"))

    def test_summary_is_not_shown_without_confirmed_relations(self):
        missing = self._with_rel(self._rel())
        del missing["securities"]["9999"]["relations"]
        for label, index, code in (
            ("つながり0件（未整備）", self._with_rel(indirect=False), "9999"),
            ("一覧なし", missing, "9999"),
            ("件数が合わない", self._with_rel(self._rel(), count=2), "9999"),
            ("調査範囲を確認できない", self._with_rel(status="UNKNOWN", count=None, reason="ファイルがない"), "9999"),
            ("調査範囲のない古い JSON", copy.deepcopy(INDEX), "9999"),
            ("根拠データに無い銘柄", self._with_rel(self._rel()), "1234"),
        ):
            with self.subTest(label):
                view = self.run_core(index, code)
                self.assertIsNone(view.get("relationSummary"))
                # #1631: つながりの要約は出ないが、調査範囲（direct_by_source）がある根拠データ内の銘柄には
                # 内訳の1行は出る（つながりとは独立）。調査範囲のない古い JSON・根拠データに無い銘柄では出ない。
                has_scope = code in index["securities"] and "research_scope" in index["securities"][code]
                self.assertEqual(has_scope, bool(view.get("directBreakdown")))
                breakdown = [view["directBreakdown"]] if has_scope else []
                # #1635: 根拠データ内の銘柄（合成データの直接の根拠は日付つき）には、いちばん新しい根拠の行も出る。
                latest = [self.LATEST_IN_INDEX] if code in index["securities"] else []
                self.assertEqual(latest[0] if latest else None, view.get("latestDirect"))
                self.assertEqual(["根拠データの基準日: 2026-12-09", *breakdown, *latest, "別の銘柄を調べる"],
                                 self._head_texts(index, code))

    # ------------------------------------------------------------ #1631 先頭の要約の内訳

    def _breakdown_index(self, by_source: dict | None, earnings_confirmed: bool | None = False) -> dict:
        """278A 型: テーマ1件・研究ノート1件・業績の変化0件（確認できていない銘柄あり）。"""
        index = copy.deepcopy(INDEX)
        sec = index["securities"]["9999"]
        sec["coverage"] = {
            "news_theme": {"status": "OK", "last_updated": "2026-12-08"},
            "research_notes": {"status": "OK", "last_updated": "2026-12-08"},
            "earnings_change": {"status": "OK", "last_updated": "2026-12-16"},
            "developing_signals": {"status": "OK", "last_updated": "2026-12-08"},
            "events:earnings": {"status": "OK", "last_updated": "2026-12-08"},
            "events:policy": {"status": "NOT_APPLICABLE", "last_updated": None},
            "relations": {"status": "OK", "last_updated": "2026-12-08"},
        }
        if earnings_confirmed is not None:
            sec["coverage"]["earnings_change"]["coverage_confirmed"] = earnings_confirmed
        if by_source is not None:
            sec["research_scope"] = {"relations": {"status": "NOT_CURATED", "count": 0, "source_status": "OK"},
                                     "direct_by_source": by_source}
        return index

    BY_SOURCE_278A = {
        "news_theme": {"count": 1, "source_status": "OK"},
        "research_notes": {"count": 1, "source_status": "OK"},
        "earnings_change": {"count": 0, "source_status": "OK"},
        "developing_signals": {"count": 0, "source_status": "OK"},
        "events:earnings": {"count": 1, "source_status": "OK"},
        "events:policy": {"count": 0, "source_status": "NOT_APPLICABLE"},
    }

    def test_breakdown_names_theme_and_note_and_says_earnings_is_zero(self):
        index = self._breakdown_index(self.BY_SOURCE_278A)
        view = self.run_core(index, "9999")
        expected = ("この銘柄そのものの根拠の内訳: テーマ・ニュース（🍁カエデ）1件・研究ノート（03_Companies）1件。"
                    "業績の変化（🌅アサヒ）: 0件。一部の銘柄は確認できていません（この銘柄に変化がないという意味ではありません）。")
        self.assertEqual(expected, view["directBreakdown"])
        # 先頭の要約カードの中（基準日の次）に1回だけ出る。
        # #1635: 内訳の次に、いちばん新しい直接の根拠の行（合成データは 12/01 のテーマ）が入る。
        self.assertEqual(["根拠データの基準日: 2026-12-09", expected, self.LATEST_IN_INDEX, "別の銘柄を調べる"],
                         self._head_texts(index, "9999"))
        drawn = self.render_texts(index, "9999")
        self.assertEqual(1, [node["text"] for node in drawn].count(expected))
        # 「情報源名＋件数」は折れない単位（既存の .risk-check-date）。説明文は折れてよい。
        units = ["テーマ・ニュース（🍁カエデ）1件", "研究ノート（03_Companies）1件", "業績の変化（🌅アサヒ）: 0件"]
        self.assertEqual(units, [part["text"] for part in view["directBreakdownParts"] if part["unit"]])
        self.assertEqual(expected, "".join(part["text"] for part in view["directBreakdownParts"]))
        at = next(i for i, node in enumerate(drawn) if node["text"] == expected)
        self.assertEqual(units, [node["text"] for node in drawn[at + 1:at + 1 + 2 * len(units) + 2]
                                 if node["tag"] == "span" and node["cls"] == "risk-check-date"])
        # 予定（events:*）・対象外は内訳に入れない。
        self.assertNotIn("決算の予定", expected)
        self.assertNotIn("政策の予定", expected)
        for word in ("問題なし", "問題はありません", "リスクなし", "リスクはありません", "安全", "変化なし"):
            self.assertNotIn(word, expected)

    def test_breakdown_counts_match_the_folded_scope_details(self):
        cases = {
            "278A": self.BY_SOURCE_278A,
            "多い": {"news_theme": {"count": 3, "source_status": "OK"},
                     "earnings_change": {"count": 2, "source_status": "OK"},
                     "developing_signals": {"count": 1, "source_status": "STALE"},
                     "research_notes": {"count": 0, "source_status": "OK"}},
        }
        for name, by_source in cases.items():
            with self.subTest(name):
                view = self.run_core(self._breakdown_index(by_source), "9999")
                # 内訳の並びは、折りたたみの明細（scope.sources）の件数・情報源名から作ったものと一致する。
                rows = [row for row in view["scope"]["sources"]
                        if row["status"] != "NOT_APPLICABLE" and not row["key"].startswith("events:")
                        and isinstance(row["count"], int) and row["count"] >= 1]
                self.assertTrue(rows)
                for row in rows:
                    self.assertEqual(f"{row['count']}件", row["text"])  # 明細の表示と同じ件数
                # #1633: 1件以上でも情報源の状態が OK でない行（「多い」の進行中のシグナル STALE）は、
                # 明細のチップと同じ状態の文言を件数の後ろに添える（期待値をこの仕様に合わせて更新）。
                listed = "この銘柄そのものの根拠の内訳: " + "・".join(
                    f"{r['label']}{r['count']}件" + ("" if r["status"] == "OK" else f"（情報源の状態: {r['statusLabel']}）")
                    for r in rows) + "。"
                self.assertTrue(view["directBreakdown"].startswith(listed), view["directBreakdown"])
                for row in view["scope"]["sources"]:
                    self.assertEqual(by_source.get(row["key"], {}).get("count"), row["count"])
        # 業績の変化が1件以上なら、内訳の並びに入り、0件の一文は付けない。
        many = self.run_core(self._breakdown_index(cases["多い"]), "9999")["directBreakdown"]
        self.assertIn("業績の変化（🌅アサヒ）2件", many)
        self.assertNotIn("0件", many)

    def test_breakdown_unknown_count_is_never_written_as_zero(self):
        by_source = dict(self.BY_SOURCE_278A, earnings_change={"count": None, "source_status": "MISSING"})
        text = self.run_core(self._breakdown_index(by_source, earnings_confirmed=None), "9999")["directBreakdown"]
        self.assertIn("業績の変化（🌅アサヒ）: 件数不明（情報源の状態: 見られなかった（MISSING））。", text)
        self.assertNotIn("0件", text)
        # direct_by_source に業績の変化の行が無いときも 0件と書かない。
        del by_source["earnings_change"]
        text = self.run_core(self._breakdown_index(by_source, earnings_confirmed=None), "9999")["directBreakdown"]
        self.assertTrue(text.endswith("業績の変化（🌅アサヒ）: 件数不明。"), text)
        # 情報源が MISSING で 0件なら、状態を添える。
        missing = dict(self.BY_SOURCE_278A, earnings_change={"count": 0, "source_status": "MISSING"})
        text = self.run_core(self._breakdown_index(missing, earnings_confirmed=None), "9999")["directBreakdown"]
        self.assertTrue(text.endswith("業績の変化（🌅アサヒ）: 0件（情報源の状態: 見られなかった（MISSING））。"), text)
        # STALE で確認できていない銘柄もある 0件は、状態と注意の両方を書く（折りたたみの明細と同じ。
        # 古いことと、一部の銘柄を確認できていないことは別の事実で、どちらも落とさない。PR #1632 Amazon Q 指摘の固定）。
        stale = dict(self.BY_SOURCE_278A, earnings_change={"count": 0, "source_status": "STALE"})
        stale_index = self._breakdown_index(stale, earnings_confirmed=False)
        stale_index["securities"]["9999"]["coverage"]["earnings_change"]["status"] = "STALE"
        view = self.run_core(stale_index, "9999")
        self.assertTrue(view["directBreakdown"].endswith(
            "業績の変化（🌅アサヒ）: 0件（情報源の状態: 古い（STALE））。"
            "一部の銘柄は確認できていません（この銘柄に変化がないという意味ではありません）。"), view["directBreakdown"])
        row = next(r for r in view["scope"]["sources"] if r["key"] == "earnings_change")
        self.assertIn(brc.TEXT["coverage_unconfirmed_other"], row["text"])
        self.assertEqual("（情報源の状態: 古い（STALE））", row["statusNote"])
        # 確認できている情報源で 0件なら、0件だけを書く（「変化なし」などと言い換えない）。
        text = self.run_core(self._breakdown_index(self.BY_SOURCE_278A, earnings_confirmed=True), "9999")["directBreakdown"]
        self.assertTrue(text.endswith("業績の変化（🌅アサヒ）: 0件。"), text)

    def test_breakdown_when_no_source_has_evidence(self):
        zero = {key: {**row, "count": 0} for key, row in self.BY_SOURCE_278A.items()}
        text = self.run_core(self._breakdown_index(zero), "9999")["directBreakdown"]
        self.assertTrue(text.startswith("この銘柄そのものの根拠の内訳: 1件以上の根拠がある情報源はありません。"), text)
        self.assertIn("業績の変化（🌅アサヒ）: 0件。", text)

    def test_breakdown_not_shown_without_direct_by_source_or_for_unknown_code(self):
        no_scope = self._breakdown_index(None)
        scope_without_sources = self._breakdown_index(self.BY_SOURCE_278A)
        del scope_without_sources["securities"]["9999"]["research_scope"]["direct_by_source"]
        for label, index, code in (
            ("調査範囲のない古い index", no_scope, "9999"),
            ("direct_by_source の無い index", scope_without_sources, "9999"),
            ("根拠データに無い銘柄", self._breakdown_index(self.BY_SOURCE_278A), "1234"),
        ):
            with self.subTest(label):
                view = self.run_core(index, code)
                self.assertIsNone(view.get("directBreakdown"))
                texts = [node["text"] for node in self.render_texts(index, code)]
                self.assertFalse([t for t in texts if "根拠の内訳" in t], texts)

    # ------------------------------------------------------------ #1633 内訳の1件以上の項目にも状態を併記

    def test_breakdown_notes_non_ok_status_for_sources_with_evidence(self):
        # 278A 型（本番の写しと同じ形）: 研究ノート1件が STALE、テーマ1件は OK。
        by_source = dict(self.BY_SOURCE_278A, research_notes={"count": 1, "source_status": "STALE"})
        index = self._breakdown_index(by_source)
        index["securities"]["9999"]["coverage"]["research_notes"]["status"] = "STALE"
        view = self.run_core(index, "9999")
        expected = ("この銘柄そのものの根拠の内訳: テーマ・ニュース（🍁カエデ）1件・"
                    "研究ノート（03_Companies）1件（情報源の状態: 古い（STALE））。"
                    "業績の変化（🌅アサヒ）: 0件。一部の銘柄は確認できていません（この銘柄に変化がないという意味ではありません）。")
        self.assertEqual(expected, view["directBreakdown"])
        # 状態は研究ノートの項目にだけ付き、OK のテーマには付かない。
        self.assertIn("テーマ・ニュース（🍁カエデ）1件・", view["directBreakdown"])
        self.assertEqual(1, view["directBreakdown"].count("情報源の状態"))
        # 併記した状態の文言は、折りたたみの明細でその行のチップに出る状態と同じ。
        row = next(r for r in view["scope"]["sources"] if r["key"] == "research_notes")
        self.assertEqual("古い（STALE）", row["statusLabel"])
        self.assertIn(f"（情報源の状態: {row['statusLabel']}）", view["directBreakdown"])
        drawn = self.render_texts(index, "9999")
        chips = [n["text"] for n in drawn if n["cls"] == "codex-status-chip" and n["text"] == row["statusLabel"]]
        self.assertTrue(chips, "明細のチップに同じ状態の文言が無い")
        # 「情報源名＋件数」と「状態」はそれぞれ折れない単位。間でだけ折れてよい（320px で語の途中で折れない）。
        units = [part["text"] for part in view["directBreakdownParts"] if part["unit"]]
        self.assertEqual(["テーマ・ニュース（🍁カエデ）1件", "研究ノート（03_Companies）1件",
                          "（情報源の状態: 古い（STALE））", "業績の変化（🌅アサヒ）: 0件"], units)
        self.assertEqual(expected, "".join(part["text"] for part in view["directBreakdownParts"]))
        # 明細（scope_details）の文言・0件の併記の規則は変えない（1件以上の行の statusNote は空のまま）。
        self.assertEqual(("1件", ""), (row["text"], row["statusNote"]))
        # 状態が不明・MISSING の1件以上の情報源にも、同じ書式で添える。
        for status, label in (("MISSING", "見られなかった（MISSING）"), ("BROKEN", "状態不明（BROKEN）")):
            with self.subTest(status):
                other = dict(self.BY_SOURCE_278A, news_theme={"count": 2, "source_status": status})
                text = self.run_core(self._breakdown_index(other), "9999")["directBreakdown"]
                self.assertIn(f"テーマ・ニュース（🍁カエデ）2件（情報源の状態: {label}）・研究ノート（03_Companies）1件。", text)

    def test_breakdown_template_without_items_placeholder_never_says_undefined(self):
        # ❤️レイ P3-3: 文言から {items} が消えても undefined を出さず、内訳の項目も落とさない。
        for template in ("この銘柄そのものの根拠の内訳:", "{items}"):
            with self.subTest(template):
                view = self.run_core(self._breakdown_index(self.BY_SOURCE_278A), "9999",
                                     text={"summary_breakdown": template})
                text = view["directBreakdown"]
                self.assertNotIn("undefined", text)
                self.assertNotIn("{items}", text)
                self.assertIn("テーマ・ニュース（🍁カエデ）1件", text)
                self.assertIn("研究ノート（03_Companies）1件", text)
                self.assertEqual(text, "".join(part["text"] for part in view["directBreakdownParts"]))

    def test_breakdown_skips_not_applicable_earnings(self):
        by_source = dict(self.BY_SOURCE_278A, earnings_change={"count": 0, "source_status": "NOT_APPLICABLE"})
        text = self.run_core(self._breakdown_index(by_source), "9999")["directBreakdown"]
        self.assertNotIn("業績の変化", text)

    # ------------------------------------------------------------ #1635 いちばん新しい直接の根拠

    NOTE_278A = {
        "kind": "RESEARCH_NOTE", "source": "research_notes", "summary": "合成: 研究ノート",
        "source_url": None, "source_urls": [], "source_ref": ["03_Companies/X/9999_note.md"],
        "occurred_at": "2026-08-13", "fetched_at": None,
        "freshness": "STALE", "age_days": 125, "confidence": "UNKNOWN",
    }
    THEME_278A = {
        "kind": "THEME_EVIDENCE", "source": "news_theme", "summary": "合成: テーマの記事",
        "source_url": "https://example.com/t", "source_urls": ["https://example.com/t"], "source_ref": [],
        "occurred_at": "2026-11-26", "fetched_at": "2026-11-27T00:00:00Z",
        "freshness": "FRESH", "age_days": 22, "confidence": "UNKNOWN",
    }
    LATEST_278A = "いちばん新しい直接の根拠: テーマ・ニュース（2026-11-26、根拠の鮮度: 新しい）。"

    def _latest_index(self, *direct: dict) -> dict:
        index = self._breakdown_index(self.BY_SOURCE_278A)
        index["securities"]["9999"]["direct"] = [copy.deepcopy(item) for item in direct]
        return index

    def test_latest_direct_names_kind_date_and_freshness_in_any_order(self):
        for label, direct in (("ノート→テーマ", (self.NOTE_278A, self.THEME_278A)),
                              ("テーマ→ノート", (self.THEME_278A, self.NOTE_278A))):
            with self.subTest(label):
                index = self._latest_index(*direct)
                view = self.run_core(index, "9999")
                self.assertEqual(self.LATEST_278A, view["latestDirect"])
                # 種類・日付・鮮度は、根拠カードに出る文言と同じ。
                card = next(item for item in view["direct"] if item["kind"] == "テーマ・ニュース")
                self.assertIn(f"{card['kind']}（{card['occurredAt']}、根拠の鮮度: {card['freshness']}）", view["latestDirect"])
                # 先頭の要約カードの中、内訳の行の直後に1回だけ出る。
                self.assertEqual(["根拠データの基準日: 2026-12-09", view["directBreakdown"], self.LATEST_278A,
                                  "別の銘柄を調べる"], self._head_texts(index, "9999"))
                drawn = self.render_texts(index, "9999")
                self.assertEqual(1, [node["text"] for node in drawn].count(self.LATEST_278A))
                # 種類・日付・鮮度はそれぞれ折れない単位（既存の .risk-check-date）。
                units = [part["text"] for part in view["latestDirectParts"] if part["unit"]]
                self.assertEqual(["テーマ・ニュース", "2026-11-26", "根拠の鮮度: 新しい"], units)  # #1642 仕様1
                self.assertEqual(self.LATEST_278A, "".join(part["text"] for part in view["latestDirectParts"]))
                at = next(i for i, n in enumerate(drawn) if n["text"] == self.LATEST_278A)
                spans = [n["text"] for n in drawn[at + 1:at + 1 + len(view["latestDirectParts"])]
                         if n["cls"] == "risk-check-date"]
                self.assertEqual(units, spans)

    def test_latest_direct_is_not_shown_without_dated_direct_evidence(self):
        undated = [dict(self.THEME_278A, occurred_at=value)
                   for value in (None, "", "不明", "2026-02-30", "2026-11-26T10:00:00", 20261126)]
        for label, direct in (("直接の根拠 0件", ()), ("日付が読めない項目だけ", undated)):
            with self.subTest(label):
                index = self._latest_index(*direct)
                view = self.run_core(index, "9999")
                self.assertIsNone(view.get("latestDirect"))
                self.assertIsNone(view.get("latestDirectParts"))
                texts = [node["text"] for node in self.render_texts(index, "9999")]
                self.assertFalse([t for t in texts if "いちばん新しい" in t], texts)
                # 「材料がない」とは書かない（件数の文・内訳の行はそのまま）。
                self.assertEqual(["根拠データの基準日: 2026-12-09", view["directBreakdown"], "別の銘柄を調べる"],
                                 self._head_texts(index, "9999"))
        # 根拠データに無い銘柄にも出さない。
        self.assertIsNone(self.run_core(self._latest_index(self.THEME_278A), "1234").get("latestDirect"))
        # 日付の読めない項目が混ざっていても、読める項目だけから選ぶ。
        view = self.run_core(self._latest_index(*undated, self.NOTE_278A), "9999")
        self.assertEqual("いちばん新しい直接の根拠: 研究ノート（2026-08-13、根拠の鮮度: 古い（STALE））。", view["latestDirect"])

    def test_latest_direct_freshness_missing_or_unknown_is_not_guessed(self):
        missing = dict(self.THEME_278A)
        del missing["freshness"]
        for label, item in (("欠落", missing), ("null", dict(self.THEME_278A, freshness=None)),
                            ("未知の値", dict(self.THEME_278A, freshness="VERY_FRESH")),
                            ("継承されたキー名", dict(self.THEME_278A, freshness="toString"))):
            with self.subTest(label):
                view = self.run_core(self._latest_index(self.NOTE_278A, item), "9999")
                self.assertEqual("いちばん新しい直接の根拠: テーマ・ニュース（2026-11-26、根拠の鮮度: 鮮度不明（UNKNOWN））。",
                                 view["latestDirect"])
                self.assertEqual(["テーマ・ニュース", "2026-11-26", "根拠の鮮度: 鮮度不明（UNKNOWN）"],  # #1642 仕様1
                                 [part["text"] for part in view["latestDirectParts"] if part["unit"]])

    # ------------------------------------------------------------ #1642 要約・根拠カードの小修正

    def test_latest_direct_freshness_has_a_subject(self):
        # 仕様1: 情報源の状態（ファイルの更新）と並んでも区別できるよう「根拠の鮮度:」を付ける。文言は TEXT。
        # 主語と鮮度で1つの折れない単位（「根拠の鮮 / 度」と語の途中で折らない）。
        self.assertEqual("根拠の鮮度: {label}", brc.TEXT["summary_latest_direct_freshness"])
        view = self.run_core(self._latest_index(self.THEME_278A), "9999")
        self.assertEqual(self.LATEST_278A, view["latestDirect"])
        units = [part["text"] for part in view["latestDirectParts"] if part["unit"]]
        self.assertEqual(["テーマ・ニュース", "2026-11-26", "根拠の鮮度: 新しい"], units)

    def test_kind_missing_null_or_unknown_says_kind_unknown(self):
        # 仕様2: kind が欠けている・null・未知（継承キー名・数値を含む）は「種類不明」。undefined / null を出さない。
        missing = dict(self.THEME_278A)
        del missing["kind"]
        latest = "いちばん新しい直接の根拠: 種類不明（2026-11-26、根拠の鮮度: 新しい）。"
        for label, item in (("欠落", missing), ("null", dict(self.THEME_278A, kind=None)),
                            ("未知の値", dict(self.THEME_278A, kind="MYSTERY")),
                            ("継承されたキー名", dict(self.THEME_278A, kind="constructor")),
                            ("__proto__", dict(self.THEME_278A, kind="__proto__")),
                            ("数値", dict(self.THEME_278A, kind=3))):
            with self.subTest(label):
                index = self._latest_index(self.NOTE_278A, item)
                view = self.run_core(index, "9999")
                self.assertEqual(latest, view["latestDirect"])
                # #1834 仕様3: 直接の根拠は新しい順（テーマ 11-26 が ノート 08-13 より先）。
                self.assertEqual(["種類不明", "研究ノート"], [card["kind"] for card in view["direct"]])
                texts = [node["text"] for node in self.render_texts(index, "9999")]
                self.assertFalse([t for t in texts if "undefined" in t or "null" in t], texts)
                self.assertEqual(1, texts.count(latest))
        # 既知の種類の表示は変えない（#1834 仕様3 で並びは新しい順）。
        self.assertEqual(["テーマ・ニュース", "研究ノート"],
                         [card["kind"] for card in self.run_core(self._latest_index(self.NOTE_278A, self.THEME_278A),
                                                                 "9999")["direct"]])
        self.assertEqual("種類不明", brc.TEXT["kind_unknown"])

    def test_card_freshness_ignores_inherited_or_unknown_keys(self):
        # 仕様3: 根拠カードの鮮度ラベルは継承キー（constructor・__proto__ など）・欠落・未知で UNKNOWN。
        missing = dict(self.THEME_278A)
        del missing["freshness"]
        unknown = brc.FRESHNESS_STATES["UNKNOWN"]
        for label, item in (("欠落", missing), ("null", dict(self.THEME_278A, freshness=None)),
                            ("未知の値", dict(self.THEME_278A, freshness="VERY_FRESH")),
                            ("constructor", dict(self.THEME_278A, freshness="constructor")),
                            ("__proto__", dict(self.THEME_278A, freshness="__proto__")),
                            ("toString", dict(self.THEME_278A, freshness="toString"))):
            with self.subTest(label):
                index = self._latest_index(item)
                card = self.run_core(index, "9999")["direct"][0]
                self.assertEqual((unknown["label"], unknown["state"]), (card["freshness"], card["freshnessState"]))
                texts = [node["text"] for node in self.render_texts(index, "9999")]
                self.assertFalse([t for t in texts if "undefined" in t], texts)
        card = self.run_core(self._latest_index(self.NOTE_278A), "9999")["direct"][0]
        self.assertEqual(brc.FRESHNESS_STATES["STALE"]["label"], card["freshness"])

    def test_direct_skips_null_string_and_number_items(self):
        # 仕様3: direct に null・文字列・数値が混ざっても例外にせず飛ばす（latestDirect と同じ扱い）。
        clean = self._latest_index(self.NOTE_278A, self.THEME_278A)
        mixed = copy.deepcopy(clean)
        mixed["securities"]["9999"]["direct"] = [None, "x", 3, copy.deepcopy(self.NOTE_278A), None,
                                                 copy.deepcopy(self.THEME_278A), 0]
        want = self.run_core(clean, "9999")
        got = self.run_core(mixed, "9999")
        self.assertEqual(want["direct"], got["direct"])
        self.assertEqual(self.LATEST_278A, got["latestDirect"])
        self.assertEqual([n["text"] for n in self.render_texts(clean, "9999")],
                         [n["text"] for n in self.render_texts(mixed, "9999")])

    # ------------------------------------------------------------ #1649 間接の根拠・次に決まることの非 object 要素

    JUNK = (None, "x", 3, 0, True, "")

    def _mixed(self, index: dict, code: str, key: str) -> dict:
        mixed = copy.deepcopy(index)
        rows = mixed["securities"][code][key]
        junk = [copy.deepcopy(j) for j in self.JUNK]
        mixed["securities"][code][key] = junk[:3] + [r for row in rows for r in (row, None)] + junk[3:]
        return mixed

    def test_indirect_and_upcoming_skip_null_string_and_number_items(self):
        # 仕様1: indirect / upcoming に null・文字列・数値などが混ざっても例外にせず飛ばす（direct と同じ）。
        # 表示モデルと描画は、混ざらない場合と完全に一致する。
        for key in ("indirect", "upcoming"):
            with self.subTest(key):
                mixed = self._mixed(INDEX, "9999", key)
                self.assertEqual(self.run_core(INDEX, "9999"), self.run_core(mixed, "9999"))
                self.assertEqual([n["text"] for n in self.render_texts(INDEX, "9999")],
                                 [n["text"] for n in self.render_texts(mixed, "9999")])
        both = self._mixed(self._mixed(INDEX, "9999", "indirect"), "9999", "upcoming")
        view = self.run_core(both, "9999")
        self.assertEqual((1, 1), (len(view["indirect"]), len(view["upcoming"])))
        self.assertEqual(self.run_core(INDEX, "9999"), view)

    def test_only_junk_items_count_as_empty_sections(self):
        # 欄に出すものが無ければ、空の欄と同じ表示（空の文言）になる。
        empty = copy.deepcopy(INDEX)
        empty["securities"]["9999"]["indirect"] = []
        empty["securities"]["9999"]["upcoming"] = []
        junk = copy.deepcopy(empty)
        junk["securities"]["9999"]["indirect"] = list(self.JUNK)
        junk["securities"]["9999"]["upcoming"] = list(self.JUNK)
        self.assertEqual(self.run_core(empty, "9999"), self.run_core(junk, "9999"))
        self.assertEqual([n["text"] for n in self.render_texts(empty, "9999")],
                         [n["text"] for n in self.render_texts(junk, "9999")])

    def test_upcoming_only_counts_the_same_indirect_items_as_the_section(self):
        # 仕様2: upcomingOnly は間接の根拠の欄と同じ集合で数える（null だけなら「予定だけ」の文言）。
        clean = self._with_rel(self._rel(linked_items=1), indirect=False)
        junk = copy.deepcopy(clean)
        junk["securities"]["9999"]["indirect"] = list(self.JUNK)
        want, got = self.run_core(clean, "9999"), self.run_core(junk, "9999")
        self.assertTrue(got["relations"]["upcomingOnly"])
        self.assertEqual(brc.TEXT["no_indirect_upcoming_only"], got["emptyIndirect"])
        self.assertEqual(want, got)
        # 間接の根拠があれば、null が混ざっていても upcomingOnly ではない（今と同じ）。
        with_indirect = self._with_rel(self._rel(linked_items=1))
        mixed = self._mixed(with_indirect, "9999", "indirect")
        self.assertFalse(self.run_core(with_indirect, "9999")["relations"]["upcomingOnly"])
        self.assertEqual(self.run_core(with_indirect, "9999"), self.run_core(mixed, "9999"))

    def test_hypothesis_notice_counts_the_same_items_as_the_sections(self):
        # 仕様2: 「根拠0件でも仮説あり」は各欄と同じ集合で数える。null だけの indirect は 0 件。
        clean = self._with_hyp(self._hyp(), code="285A")
        junk = copy.deepcopy(clean)
        junk["securities"]["285A"]["indirect"] = list(self.JUNK)
        junk["securities"]["285A"]["direct"] = list(self.JUNK)
        want, got = self.run_core(clean, "285A"), self.run_core(junk, "285A")
        self.assertEqual("根拠は0件、投資仮説は1件", got["hypothesisNotice"]["title"])
        self.assertEqual(want, got)
        self.assertEqual([n["text"] for n in self.render_texts(clean, "285A")],
                         [n["text"] for n in self.render_texts(junk, "285A")])
        # 本物の間接の根拠があれば出さない（今と同じ）。
        real = self._mixed(self._with_hyp(self._hyp()), "9999", "indirect")
        real["securities"]["9999"]["direct"] = [None]
        self.assertIsNone(self.run_core(real, "9999")["hypothesisNotice"])

    def test_event_source_security_confirmed_names_the_schedule(self):
        # 仕様5: 予定の情報源（events:）で security_confirmed: true は「この銘柄の日程は一次資料で確認済み」。
        # STALE の情報源でも同じ（鮮度の確認と読ませない）。予定以外の情報源は今のまま。
        t = brc.TEXT
        for status in ("OK", "STALE"):
            with self.subTest(status=status):
                index = self._security_confirmed("events:earnings", True, status=status)
                view = self.run_core(index, "9999")
                rows = {row["key"]: row for row in view["coverage"]}
                self.assertEqual(t["coverage_security_confirmed_event_source"], rows["events:earnings"]["unconfirmed"])
                scope = {row["key"]: row["text"] for row in view["scope"]["sources"]}
                self.assertTrue(scope["events:earnings"].endswith("。" + t["coverage_security_confirmed_event"]))
                texts = [node["text"] for node in self.render_texts(index, "9999")]
                self.assertFalse([x for x in texts if t["coverage_security_confirmed"] in x], texts)
                other = self.run_core(self._security_confirmed("earnings_change", True, status=status), "9999")
                rows = {row["key"]: row for row in other["coverage"]}
                self.assertEqual(t["coverage_security_confirmed_source"], rows["earnings_change"]["unconfirmed"])
        for name in ("coverage_security_confirmed_event", "coverage_security_confirmed_event_source"):
            self.assertIn("この銘柄の日程は", t[name])
            for word in ("問題なし", "リスクなし", "安全", "変化なし", "新しい"):
                self.assertNotIn(word, t[name])

    def test_source_detail_date_is_one_unbreakable_unit(self):
        # 仕様6: 情報源の明細の行の「最終更新」の日付は、既存の折れない単位（.risk-check-date）で包む。
        index = self._security_confirmed("events:earnings", True, status="STALE")
        index["securities"]["9999"]["coverage"]["news_theme"]["last_updated"] = "2026-12-01T09:30:00+09:00"
        del index["securities"]["9999"]["coverage"]["events:earnings"]["last_updated"]
        drawn = self.render_texts(index, "9999")
        rows = [i for i, n in enumerate(drawn) if n["tag"] == "li" and "最終更新: " in n["text"]]
        self.assertEqual(2, len(rows), [n["text"] for n in drawn])
        units = {}
        for at in rows:
            kids = []
            for n in drawn[at + 1:]:
                if n["tag"] == "li":
                    break
                kids.append(n)
            units[drawn[at]["text"]] = [n["text"] for n in kids if n["tag"] == "span" and n["cls"] == "risk-check-date"]
        theme = next(text for text in units if brc.SOURCE_LABELS["news_theme"] in text)
        self.assertEqual(["2026-12-01 09:30 JST"], units[theme])
        self.assertIn("最終更新: 2026-12-01 09:30 JST", theme)
        events = next(text for text in units if brc.SOURCE_LABELS["events:earnings"] in text)
        self.assertEqual([], units[events])  # 日付が無い行は「不明」のまま（包まない）
        self.assertIn("最終更新: 不明", events)
        self.assertIn(".risk-check-date { white-space: nowrap; }", brc.STYLE)

    def test_latest_direct_same_date_uses_card_order_and_times_compare_in_jst(self):
        signal = dict(self.THEME_278A, kind="DEVELOPING_SIGNAL", source="developing_signals")
        # 同じ日付が複数あるときは、直接の根拠の欄で先に出るもの。
        view = self.run_core(self._latest_index(self.NOTE_278A, signal, self.THEME_278A), "9999")
        self.assertEqual("いちばん新しい直接の根拠: 進行中のシグナル（2026-11-26、根拠の鮮度: 新しい）。", view["latestDirect"])
        view = self.run_core(self._latest_index(self.THEME_278A, signal), "9999")
        self.assertEqual(self.LATEST_278A, view["latestDirect"])
        # 時刻つきの値は JST の日付で比べ、表示は画面の他の日付と同じ formatJst の書式。
        timed = dict(signal, occurred_at="2026-11-26T16:30:00Z")  # JST では 11/27 01:30
        view = self.run_core(self._latest_index(self.THEME_278A, timed), "9999")
        self.assertEqual("いちばん新しい直接の根拠: 進行中のシグナル（2026-11-27 01:30 JST、根拠の鮮度: 新しい）。",
                         view["latestDirect"])
        same_day = dict(signal, occurred_at="2026-11-26T10:00:00+09:00")  # JST でも 11/26 → 並び順で先の方
        view = self.run_core(self._latest_index(self.THEME_278A, same_day), "9999")
        self.assertEqual(self.LATEST_278A, view["latestDirect"])

    def test_latest_direct_template_without_placeholders_never_says_undefined(self):
        for template in ("いちばん新しい直接の根拠:", "{date}{unknown}"):
            with self.subTest(template):
                view = self.run_core(self._latest_index(self.THEME_278A), "9999",
                                     text={"summary_latest_direct": template})
                text = view["latestDirect"]
                self.assertNotIn("undefined", text)
                self.assertEqual(text, "".join(part["text"] for part in view["latestDirectParts"]))
        self.assertEqual("2026-11-26{unknown}", text)
        self.assertIn("summary_latest_direct", brc.TEXT)

    def test_not_found_does_not_repeat_that_the_security_is_missing(self):
        ok = {"status": "OK", "last_updated": "2026-12-08"}
        stale = {"status": "STALE", "last_updated": "2026-12-01"}
        no_gap = self._gap_index(news_theme=ok, research_notes=ok)
        texts = [n["text"] for n in self.render_texts(no_gap, "1234") if n["tag"] in ("p", "strong", "#text")]
        self.assertEqual(1, sum("根拠データに無い" in t or "根拠データに含まれていません" in t or "根拠はまだありません" in t
                                for t in texts), texts)
        view = self.run_core(no_gap, "1234")
        self.assertEqual(("情報源の状態（確認できた 2）", brc.TEXT["coverage_note"]),
                         (view["coverageSummary"], view["coverageMessage"]))
        self.assertTrue(view["coverageGap"])  # 見た目（stale）の規則は変えない
        # 欠けがあれば、今の欠けの注意をそのまま出す。
        gap = self.run_core(self._gap_index(news_theme=stale, research_notes=ok), "1234")
        self.assertEqual(("欠けている情報源があります（古い 1 / 確認できた 1）", brc.TEXT["coverage_gap"]),
                         (gap["coverageSummary"], gap["coverageMessage"]))
        self.assertTrue(gap["coverageGap"])

    def test_relations_without_indirect_evidence_do_not_blame_missing_data(self):
        view = self.run_core(self._with_rel(self._rel(), indirect=False), "9999")
        self.assertEqual("つながりは登録されていますが、その先の根拠は見つかっていません（リスクがないという意味ではありません）。",
                         view["emptyIndirect"])
        # その先で予定だけが見つかったときに、「見つかっていません」とは書かない。
        view = self.run_core(self._with_rel(self._rel(linked_items=1), indirect=False), "9999")
        self.assertEqual(brc.TEXT["no_indirect_upcoming_only"], view["emptyIndirect"])
        self.assertNotIn("関係データが少ない", _page())

    def test_relation_seen_from_the_target_security(self):
        for direction in ("FROM_AFFECTS_TO", "BOTH", "TO_AFFECTS_FROM"):
            row = self._rel(**{"from": "8888"}, direction=direction, relation="SUPPLIER",
                            to={"type": "SECURITY", "id": "9999", "name": "合成テスト工業"})
            (item,) = self.run_core(self._with_rel(row), "9999")["relations"]["shown"]
            self.assertEqual("8888 → 仕入先 → 合成テスト工業（合成の経路1）", item["path"])

    def test_relations_are_drawn_on_the_screen(self):
        rows = [self._rel(1, confidence="UNVERIFIED", path_note="<b>合成</b>"), self._rel(2, linked_items=1),
                self._rel(2, path_note="同じ相手への別の行", source_url="javascript:alert(1)"), self._rel(4, confidence="UNVERIFIED")]
        drawn = self.render_texts(self._with_rel(*rows), "9999")
        texts = [n["text"] for n in drawn]
        order = ["間接の根拠（関係を1段たどる）（1件）", "登録されているつながり（4件）", "未確認の経路",
                 "9999 → 提携先 → 合成海外企業1（<b>合成</b>）", "観測日: 2026-12-19", "出典: https://example.com/rel-1",
                 "この先の新しい根拠は登録されていません", "確度: 確認済み", "9999 → 提携先 → 合成海外企業2（合成の経路2）",
                 "この先で見つかった根拠・予定: 1件（下に表示）", "9999 → 提携先 → 合成海外企業2（同じ相手への別の行）", "出典: 未設定",
                 "ほかのつながり 1件（うち未確認 1件）", "9999 → 提携先 → 合成海外企業4（合成の経路4）",
                 "つながりの先で見つかった根拠（1件）", "合成: 輸出規制の強化"]
        at = [texts.index(token) for token in order]
        self.assertEqual(sorted(at), at)
        # 確度のチップ → 経路の文。未確認の経路は、確認済みと同じ太字にしない。
        for chip, cls in (("未確認の経路", "risk-check-note"), ("確度: 確認済み", "risk-check-summary")):
            found = texts.index(chip, texts.index("登録されているつながり（4件）"))
            self.assertEqual(("p", "codex-status-chip", cls), tuple(
                [drawn[found]["tag"]] + [drawn[found + 1]["cls"], drawn[found + 2]["cls"]]), chip)
        self.assertFalse([n for n in drawn if n["tag"] == "a" and "javascript" in n["text"]])
        (fold,) = [n["text"] for n in drawn if n["tag"] == "details" and n["text"].startswith("ほかのつながり")]
        self.assertIn("合成海外企業4", fold)
        self.assertNotIn("合成海外企業2", fold)

    def test_real_relations_reach_the_screen(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "index.json"
            subprocess.run([sys.executable, "-m", "scripts.risk_check.build_security_risk_index", "--output", str(out)],
                           cwd=ROOT, check=True, capture_output=True, timeout=60)
            index = json.loads(out.read_text(encoding="utf-8"))
        # 件数は実データで変わるので固定しない。登録がある銘柄は全件が出る。
        for code, sec in index["securities"].items():
            if sec["research_scope"]["relations"]["status"] == "CURATED":
                view = self.run_core(index, code)["relations"]
                self.assertIsNone(view["message"], code)
                self.assertEqual(sec["research_scope"]["relations"]["count"], len(view["shown"]) + len(view["folded"]), code)

    # ------------------------------------------------------------ #1504 日程の確定と内容の評価

    def _upcoming(self, **overrides) -> dict:
        index = copy.deepcopy(INDEX)
        row = index["securities"]["9999"]["upcoming"][0]
        for key, value in overrides.items():
            if value is None:
                row.pop(key, None)
            else:
                row[key] = value
        return index

    def test_schedule_status_is_told_in_japanese(self):
        # (a) CONFIRMED・SCHEDULED・欠落・未知の値で出る言葉。未知の値は別の状態に上げない。
        for status, text in (
            ("CONFIRMED", "日程: 会社発表で確定"),
            ("SCHEDULED", "日程: 予定（未確定）"),
            (" scheduled ", "日程: 予定（未確定）"),
            (None, "日程の状態: 不明"),
            ("TENTATIVE", "日程の状態: 不明"),
            ("toString", "日程の状態: 不明"),
            ("", "日程の状態: 不明"),
            (3, "日程の状態: 不明"),
        ):
            with self.subTest(status=status):
                (item,) = self.run_core(self._upcoming(event_status=status), "9999")["upcoming"]
                self.assertEqual(text, item["eventStatusText"])
        # 予定日も状態も無い根拠（決算予定以外）には日程の行を出さない。
        view = self.run_core(INDEX, "9999")
        self.assertEqual([None, None], [item["eventStatusText"] for item in view["direct"]])
        self.assertIsNone(view["indirect"][0]["eventStatusText"])

    def test_evidence_review_is_not_the_schedule(self):
        # 根拠カードの確度は「内容の評価」。UNKNOWN は未評価のまま（推測で埋めない）。
        view = self.run_core(INDEX, "9999")
        for item in view["direct"] + view["indirect"] + view["upcoming"]:
            self.assertEqual("内容の評価: 未評価", item["evidenceReview"])
            self.assertEqual("（このページでは評価していません）", item["evidenceReviewNote"])
        # 辞書に無い値は生の値を出さず「不明」（❤️レイ P3-1 / ⭐️ミナ N2）。
        for value, text, note in (
            ("CONFIRMED", "確認済み", None), ("UNVERIFIED", "未確認", None),
            (None, "未評価", "（このページでは評価していません）"),
            ("HIGH", "不明", None), ("toString", "不明", None),
        ):
            with self.subTest(value=value):
                (item,) = self.run_core(self._upcoming(confidence=value), "9999")["upcoming"]
                self.assertEqual(("内容の評価: " + text, note), (item["evidenceReview"], item["evidenceReviewNote"]))

    def test_schedule_and_review_are_drawn_on_one_line_without_raw_status(self):
        # (b) 英語の生の CONFIRMED が予定日の行に出ない。日程の確定と内容の評価は同じ行・同じ形。
        # (c) つながり・関係の確度の表示は変わらない。
        index = self._with_rel(self._rel(1, confidence="CONFIRMED"), self._rel(2, confidence="UNVERIFIED"))
        index["securities"]["9999"]["upcoming"] = copy.deepcopy(INDEX["securities"]["9999"]["upcoming"])
        drawn = self.render_texts(index, "9999")
        texts = [node["text"] for node in drawn]
        (line,) = [text for text in texts if text.startswith("予定 · 予定日: ")]
        self.assertEqual(
            "予定 · 予定日: 2026-12-15 · 日程: 会社発表で確定 · 取得日時: 2026-12-07 17:45 JST"
            " · 内容の評価: 未評価（このページでは評価していません） 新しい・2日前", line)
        self.assertNotIn("CONFIRMED", line)
        self.assertFalse([text for text in texts if "（CONFIRMED）" in text])
        self.assertFalse([text for text in texts if text.startswith("確度: 未評価") or " · 確度: 未評価" in text])
        self.assertIn("確度: 確認済み", texts)
        self.assertIn("未確認の経路", texts)
        self.assertTrue([text for text in texts if text.startswith("関係の確度: 裏付けあり · ")])

    def test_evidence_meta_items_do_not_break_in_the_middle(self):
        # ⭐️ミナ B1: 補足行の項目は1つずつ折れない単位。折れるのは区切りの「 · 」と、単位の外の補足だけ。
        drawn = self.render_texts(INDEX, "9999")
        at = next(i for i, node in enumerate(drawn) if node["text"].startswith("予定 · 予定日: "))
        line = drawn[at]
        self.assertEqual(("p", "codex-evidence__meta"), (line["tag"], line["cls"]))
        kids = []
        i = at + 1
        while i < len(drawn) and drawn[i]["cls"] != "codex-status-chip":
            kids.append(drawn[i])
            i += 1
        units = [node["text"] for node in kids if node["cls"] == "risk-check-date"]
        self.assertEqual(["予定", "予定日: 2026-12-15", "日程: 会社発表で確定", "取得日時: 2026-12-07 17:45 JST",
                          "内容の評価: 未評価"], units)
        loose = [node["text"] for node in kids if node["tag"] == "#text"]
        self.assertEqual([" · "] * 4 + ["（このページでは評価していません）", " "], loose)
        # 日程の状態が不明・未確定でも同じ単位になる。
        for status, text in (("SCHEDULED", "日程: 予定（未確定）"), (None, "日程の状態: 不明")):
            with self.subTest(status=status):
                texts = [n["text"] for n in self.render_texts(self._upcoming(event_status=status), "9999")
                         if n["cls"] == "risk-check-date"]
                self.assertIn(text, texts)
        self.assertIn(".risk-check-date { white-space: nowrap; }", brc.STYLE)

    # --- #1822（⭐️ミナ P2-2）: 「次に決まること」0件のとき、同じカードに日程の情報源の状態を出す ---

    EARNINGS_LABEL = "決算の予定（🌅アサヒ）"

    def _zero_upcoming(self, events: dict | None, source_events: dict | None = None, upcoming: list | None = None) -> dict:
        index = copy.deepcopy(INDEX)
        sec = index["securities"]["285A"]
        sec["upcoming"] = upcoming or []
        if events is not None:
            sec["coverage"].update(events)
        if source_events is not None:
            index["source_coverage"].update(source_events)
        return index

    @staticmethod
    def _na(**over) -> dict:
        row = {"status": "NOT_APPLICABLE", "path": "x", "last_updated": "2026-12-01",
               "note": "銘柄に結び付くイベントを持たない情報源", "coverage_confirmed": False}
        row.update(over)
        return row

    def test_zero_upcoming_stale_earnings_source_is_named_with_state_and_date(self):
        # ① 0件 + events:earnings STALE → 情報源名・「古い」・更新日（4204 の実データと同じ形）。
        index = self._zero_upcoming({
            "events:earnings": {"status": "STALE", "path": "data/events/sources/earnings.json",
                                "last_updated": "2026-12-11", "note": "最終更新が 7 日より前",
                                "coverage_confirmed": False, "security_confirmed": False},
            "events:economic": self._na(),
            "events:market_calendar": self._na(last_updated="2026-12-26"),
            "events:policy": self._na(),
        })
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(1, len(notes), notes)  # NOT_APPLICABLE の3つは 0 件の理由ではないので出さない
        self.assertIn(self.EARNINGS_LABEL + "の情報源", notes[0])
        self.assertIn("古い（STALE）", notes[0])
        self.assertIn("最終更新 2026-12-11", notes[0])
        # #1828: 枠の中では未確認の注意を短くし、末尾を「。」にする。
        # #1919: この銘柄が未確認なことを、情報源全体の状態より先に書く。
        self.assertEqual(
            "この銘柄の日程は未確認です。"
            "決算の予定（🌅アサヒ）の情報源: 古い（STALE）・最終更新 2026-12-11。",
            notes[0])

    def test_zero_upcoming_unconfirmed_security_gets_the_existing_note(self):
        # ② 0件 + 情報源は OK でも、この銘柄は未確認 → 未確認の注意。
        # #1828: 枠の1行目と同じ注意（かっこ書き）はくり返さず、末尾を「。」にする。
        for security_confirmed, expected in (
            (False, "この銘柄の日程は未確認です。"),
            (None, "一部の銘柄は日程を確認できていません。"),
        ):
            with self.subTest(security_confirmed=security_confirmed):
                row = {"status": "OK", "path": "x", "last_updated": "2026-12-26", "coverage_confirmed": False}
                if security_confirmed is not None:
                    row["security_confirmed"] = security_confirmed
                notes = self.run_core(self._zero_upcoming({"events:earnings": row}), "285A")["emptyUpcomingSources"]
                self.assertEqual(1, len(notes), notes)
                self.assertIn("確認できた", notes[0])
                self.assertIn("最終更新 2026-12-26", notes[0])
                if security_confirmed is False:
                    # #1919: この銘柄が未確認なら先頭に置く。
                    self.assertTrue(notes[0].startswith(expected), notes[0])
                    self.assertEqual(1, notes[0].count(expected), notes[0])
                else:
                    self.assertTrue(notes[0].endswith("。" + expected), notes[0])

    def test_zero_upcoming_all_ok_and_confirmed_adds_nothing(self):
        # ③ 0件 + すべて OK・確認済み（NOT_APPLICABLE を含む）→ 追加の行なし。
        index = self._zero_upcoming({
            "events:earnings": {"status": "OK", "path": "x", "last_updated": "2026-12-26", "coverage_confirmed": True},
            "events:policy": self._na(),
        })
        view = self.run_core(index, "285A")
        self.assertEqual([], view["emptyUpcomingSources"])
        self.assertEqual(brc.TEXT["no_upcoming"], view["emptyUpcoming"])

    def test_one_or_more_upcoming_adds_nothing(self):
        # ④ 1件以上 → 追加の行なし（情報源が STALE でも）。9999 は予定1件。
        index = copy.deepcopy(INDEX)
        index["securities"]["9999"]["coverage"]["events:earnings"] = {
            "status": "STALE", "path": "x", "last_updated": "2026-12-01", "coverage_confirmed": False}
        self.assertEqual([], self.run_core(index, "9999")["emptyUpcomingSources"])
        drawn = self.render_texts(index, "9999")
        self.assertFalse([n for n in drawn if "の情報源:" in n["text"] and n["cls"] == "risk-check-note"])

    def test_zero_upcoming_unreadable_state_is_unknown(self):
        # ⑤ 状態が読めない・行が無い → 推測せず「状態不明」。
        for row, expected in (({"status": "WEIRD"}, "状態不明（WEIRD）"), ({}, "状態不明（UNKNOWN）"),
                              (None, "状態不明（UNKNOWN）"), ("broken", "状態不明（UNKNOWN）")):
            with self.subTest(row=row):
                notes = self.run_core(self._zero_upcoming({"events:earnings": row}), "285A")["emptyUpcomingSources"]
                self.assertEqual(1, len(notes), notes)
                self.assertIn(self.EARNINGS_LABEL + "の情報源: " + expected, notes[0])
                self.assertIn("更新日不明", notes[0])
        # 銘柄にも全体にも events:* の行が無い（285A の既定）。
        notes = self.run_core(INDEX, "285A")["emptyUpcomingSources"]
        self.assertEqual([brc.TEXT["upcoming_source_none"]], notes)
        self.assertIn("状態不明", notes[0])

    def test_zero_upcoming_falls_back_to_source_coverage(self):
        # 銘柄の coverage に events:* が無ければ、全体の source_coverage を使う。
        index = self._zero_upcoming(None, {
            "events:earnings": {"status": "MISSING", "path": "x", "last_updated": None, "note": "ファイルがない"}})
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(["決算の予定（🌅アサヒ）の情報源: 見られなかった（MISSING）・更新日不明。"], notes)

    def test_zero_upcoming_note_is_drawn_inside_the_same_card(self):
        index = self._zero_upcoming({
            "events:earnings": {"status": "STALE", "path": "x", "last_updated": "2026-12-11",
                                "coverage_confirmed": False, "security_confirmed": False}})
        drawn = self.render_texts(index, "285A")
        heading = next(i for i, n in enumerate(drawn) if n["tag"] == "h3" and n["text"].startswith("次に決まること"))
        box = drawn[heading + 1]
        self.assertEqual(("div", "codex-alert", "unknown"), (box["tag"], box["cls"], box["state"]))
        self.assertIn(brc.TEXT["no_upcoming"], box["text"])
        self.assertIn("決算の予定（🌅アサヒ）の情報源: 古い（STALE）・最終更新 2026-12-11", box["text"])
        note = next(n for n in drawn[heading + 1:] if n["cls"] == "risk-check-note" and "の情報源:" in n["text"])
        self.assertEqual("p", note["tag"])
        # 予定の文が先、情報源の行が後。
        self.assertLess(box["text"].index(brc.TEXT["no_upcoming"]), box["text"].index("の情報源:"))

    # --- #1828（#1822 後続）: 決算の情報源の欠け・注意文の重複・句点 ---

    NOT_MEANING = "予定がないという意味ではありません"

    def test_1828_missing_earnings_row_is_shown_as_unknown(self):
        # ① 銘柄の coverage に events:* があるのに events:earnings だけ無い → 決算の行を「状態不明」で出す。
        index = self._zero_upcoming({
            "events:economic": self._na(),
            "events:policy": {"status": "STALE", "path": "x", "last_updated": "2026-12-10"},
        })
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(
            ["決算の予定（🌅アサヒ）の情報源: 状態不明（UNKNOWN）・更新日不明。",
             "政策の予定（🍁カエデ）の情報源: 古い（STALE）・最終更新 2026-12-10。"],
            notes)
        # 決算の行があれば、追加の「状態不明」行は出さない（今のまま）。
        index = self._zero_upcoming({
            "events:earnings": {"status": "OK", "path": "x", "last_updated": "2026-12-26", "coverage_confirmed": True},
            "events:economic": self._na(),
        })
        self.assertEqual([], self.run_core(index, "285A")["emptyUpcomingSources"])
        # 全体の source_coverage へ切り替える条件（銘柄に events:* が1つも無い）は変えない。
        index = self._zero_upcoming(None, {
            "events:policy": {"status": "MISSING", "path": "x", "last_updated": None}})
        self.assertEqual(["政策の予定（🍁カエデ）の情報源: 見られなかった（MISSING）・更新日不明。"],
                         self.run_core(index, "285A")["emptyUpcomingSources"])

    def test_1828_not_meaning_appears_once_in_the_zero_box(self):
        # ② 0件の枠の中で「予定がないという意味ではありません」は1行目の1回だけ。
        for security_confirmed in (False, None, True):
            with self.subTest(security_confirmed=security_confirmed):
                row = {"status": "STALE", "path": "x", "last_updated": "2026-12-11", "coverage_confirmed": False}
                if security_confirmed is not None:
                    row["security_confirmed"] = security_confirmed
                index = self._zero_upcoming({"events:earnings": row})
                drawn = self.render_texts(index, "285A")
                heading = next(i for i, n in enumerate(drawn)
                               if n["tag"] == "h3" and n["text"].startswith("次に決まること"))
                box = drawn[heading + 1]
                self.assertEqual(1, box["text"].count(self.NOT_MEANING), box["text"])
        notes = self.run_core(self._zero_upcoming({"events:earnings": {
            "status": "STALE", "path": "x", "last_updated": "2026-12-11",
            "coverage_confirmed": False, "security_confirmed": False}}), "285A")["emptyUpcomingSources"]
        self.assertEqual([brc.TEXT["upcoming_source_security_unconfirmed"]
                          + "決算の予定（🌅アサヒ）の情報源: 古い（STALE）・最終更新 2026-12-11。"], notes)
        # ほかの場所（情報源の明細）の文は変えない。
        self.assertEqual("この銘柄はまだ日程を確認できていません（予定がないという意味ではありません）",
                         brc.TEXT["coverage_security_unconfirmed"])

    def test_1828_every_source_line_ends_with_kuten(self):
        # ③ 情報源の行の末尾は「。」（1行目とそろえる）。
        cases = (
            {"events:earnings": {"status": "STALE", "path": "x", "last_updated": "2026-12-11",
                                 "coverage_confirmed": False, "security_confirmed": False}},
            {"events:earnings": {"status": "OK", "path": "x", "last_updated": "2026-12-26",
                                 "coverage_confirmed": False}},
            {"events:earnings": {"status": "OK", "path": "x", "last_updated": "2026-12-26",
                                 "coverage_confirmed": False, "security_confirmed": True}},
            {"events:earnings": {"status": "MISSING", "path": "x", "last_updated": None}},
            {"events:earnings": {"status": "WEIRD"}},
            None,
        )
        for events in cases:
            with self.subTest(events=events):
                notes = self.run_core(self._zero_upcoming(events), "285A")["emptyUpcomingSources"]
                self.assertTrue(notes)
                for note in notes:
                    self.assertTrue(note.endswith("。"), note)
                    self.assertNotIn("。。", note)


    # --- #1919（🌙ルナ #1247 8220702578）: 銘柄が未確認なことを、情報源全体の状態より先に書く ---

    def test_1919_unconfirmed_security_comes_first(self):
        # 6376 相当: 情報源は「確認できた」だが、この銘柄の日程は未確認。
        index = self._zero_upcoming({
            "events:earnings": {"status": "OK", "path": "x", "last_updated": "2026-12-26",
                                "coverage_confirmed": False, "security_confirmed": False},
            "events:policy": self._na(),
        })
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(1, len(notes), notes)
        head = brc.TEXT["upcoming_source_security_unconfirmed"]
        self.assertTrue(notes[0].startswith(head), notes[0])
        self.assertEqual(1, notes[0].count(head), notes[0])
        self.assertLess(notes[0].index(head), notes[0].index("確認できた"))
        self.assertTrue(notes[0].endswith("・最終更新 2026-12-26。"), notes[0])
        self.assertNotIn("。。", notes[0])

    def test_1919_true_or_missing_security_keeps_the_old_order(self):
        # security_confirmed が true・未設定の行は今のまま（情報源の状態が先、注意が後）。
        for security_confirmed in (True, None):
            with self.subTest(security_confirmed=security_confirmed):
                row = {"status": "OK", "path": "x", "last_updated": "2026-12-26", "coverage_confirmed": False}
                if security_confirmed is not None:
                    row["security_confirmed"] = security_confirmed
                notes = self.run_core(self._zero_upcoming({"events:earnings": row}), "285A")["emptyUpcomingSources"]
                self.assertEqual(1, len(notes), notes)
                self.assertTrue(notes[0].startswith("決算の予定（🌅アサヒ）の情報源: "), notes[0])
                self.assertNotIn(brc.TEXT["upcoming_source_security_unconfirmed"], notes[0])

    def test_1919_unconfirmed_security_on_a_stale_confirmed_source_also_comes_first(self):
        # 情報源が STALE（coverage_confirmed: true）でも、この銘柄が未確認なら先頭に書く（AC1 の文字どおり）。
        index = self._zero_upcoming({
            "events:earnings": {"status": "STALE", "path": "x", "last_updated": "2026-12-11",
                                "coverage_confirmed": True, "security_confirmed": False}})
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(["この銘柄の日程は未確認です。決算の予定（🌅アサヒ）の情報源: 古い（STALE）・最終更新 2026-12-11。"],
                         notes)

    # --- #1921（PR #1920 ❤️レイ P3-1）: MISSING・UNKNOWN の行でも、銘柄が未確認なら注意文が先頭 ---

    def test_1921_unconfirmed_security_on_a_missing_source_comes_first(self):
        # AC1: 情報源が MISSING（更新日なし）でも、この銘柄が未確認なら先頭に書く。完全一致で固定する。
        index = self._zero_upcoming({
            "events:earnings": {"status": "MISSING", "path": "x", "last_updated": None,
                                "security_confirmed": False}})
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(["この銘柄の日程は未確認です。決算の予定（🌅アサヒ）の情報源: 見られなかった（MISSING）・更新日不明。"],
                         notes)

    def test_1921_unconfirmed_security_on_an_unknown_status_comes_first_once(self):
        # AC2: status が未知の値でも、注意文が先頭に1回だけ、文末の「。」は1つ。
        index = self._zero_upcoming({
            "events:earnings": {"status": "WEIRD", "path": "x", "last_updated": "2026-12-26",
                                "security_confirmed": False}})
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(1, len(notes), notes)
        head = brc.TEXT["upcoming_source_security_unconfirmed"]
        self.assertEqual("この銘柄の日程は未確認です。", head)
        self.assertTrue(notes[0].startswith(head), notes[0])
        self.assertEqual(1, notes[0].count(head), notes[0])
        self.assertTrue(notes[0].endswith("。"), notes[0])
        self.assertFalse(notes[0].endswith("。。"), notes[0])
        self.assertNotIn("。。", notes[0])

    # --- #1923（PR #1922 ❤️レイ P3-1）: status が無い行・status: null の行でも、銘柄が未確認なら注意文が先頭 ---

    def test_1923_unconfirmed_security_without_status_key_comes_first(self):
        # AC1: status キーが無い行（実装では UNKNOWN 扱い）でも先頭に書く。完全一致で固定する。
        index = self._zero_upcoming({
            "events:earnings": {"path": "x", "last_updated": "2026-12-26", "security_confirmed": False}})
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(["この銘柄の日程は未確認です。決算の予定（🌅アサヒ）の情報源: 状態不明（UNKNOWN）・最終更新 2026-12-26。"],
                         notes)

    def test_1923_unconfirmed_security_with_null_status_and_date_comes_first_once(self):
        # AC2: status: null・last_updated: null でも、注意文が先頭に1回だけ、末尾は「更新日不明。」。
        index = self._zero_upcoming({
            "events:earnings": {"status": None, "path": "x", "last_updated": None, "security_confirmed": False}})
        notes = self.run_core(index, "285A")["emptyUpcomingSources"]
        self.assertEqual(1, len(notes), notes)
        head = brc.TEXT["upcoming_source_security_unconfirmed"]
        self.assertEqual("この銘柄の日程は未確認です。", head)
        self.assertTrue(notes[0].startswith(head), notes[0])
        self.assertEqual(1, notes[0].count(head), notes[0])
        self.assertTrue(notes[0].endswith("更新日不明。"), notes[0])
        self.assertNotIn("。。", notes[0])

    # ------------------------------------------------------------ #1834 根拠カードの読み違いを減らす（⭐️ミナ P2-1・P3-1〜P3-3）

    def _direct_index(self, *direct: dict) -> dict:
        index = copy.deepcopy(INDEX)
        index["securities"]["9999"]["direct"] = [copy.deepcopy(item) for item in direct]
        return index

    @staticmethod
    def _dated(summary: str, occurred_at: object) -> dict:
        return {
            "kind": "THEME_EVIDENCE", "source": "news_theme", "summary": summary,
            "source_url": None, "source_urls": [], "source_ref": [],
            "occurred_at": occurred_at, "fetched_at": None,
            "freshness": "FRESH", "age_days": 1, "confidence": "UNKNOWN",
        }

    def test_evidence_date_label_says_this_evidence_date(self):
        # 仕様1（P2-1）: 「発生日: 」ではなく「この根拠の日付: 」。予定日・取得日時・「日付: 不明」はそのまま。
        self.assertEqual("この根拠の日付: ", brc.TEXT["evidence_date"])
        drawn = self.render_texts(INDEX, "9999")
        dates = [n["text"] for n in drawn if n["cls"] == "risk-check-date"]
        self.assertIn("この根拠の日付: 2026-12-01", dates)
        self.assertIn("この根拠の日付: 2026-08-01", dates)
        self.assertIn("取得日時: 2026-12-07 17:45 JST", dates)
        self.assertFalse([n["text"] for n in drawn if "発生日" in n["text"]])

    def test_freshness_rule_is_written_once_from_index(self):
        # 仕様2（P3-1）: 基準は index の freshness_rules から読み、「情報の充足状況」に1回だけ出す。
        line = "根拠は 30 日、情報源は 7 日を超えると「古い」と表示します。"
        for code in ("9999", "1234"):  # 根拠データにある銘柄・ない銘柄
            with self.subTest(code=code):
                self.assertEqual(line, self.run_core(INDEX, code)["freshnessRule"])
                drawn = self.render_texts(INDEX, code)
                texts = [n["text"] for n in drawn]
                self.assertEqual(1, texts.count(line))
                # 見出し「情報の充足状況」のすぐ後（情報源の状態の見出しより前）。
                heading = texts.index("情報の充足状況")
                self.assertEqual(line, texts[heading + 1])
                self.assertLess(texts.index(line), texts.index(brc.TEXT["source_status_title"]))
        # データの値をそのまま使う（推測の既定値を書かない）。
        other = copy.deepcopy(INDEX)
        other["freshness_rules"] = {"item_stale_after_days": 45, "source_stale_after_days": 3}
        self.assertEqual("根拠は 45 日、情報源は 3 日を超えると「古い」と表示します。",
                         self.run_core(other, "9999")["freshnessRule"])

    def test_freshness_rule_is_hidden_without_numeric_rules(self):
        # 仕様2: freshness_rules が無い・数値でないときは行を出さない。
        cases = {
            "無い": None,
            "object でない": "30/7",
            "item が無い": {"source_stale_after_days": 7},
            "source が無い": {"item_stale_after_days": 30},
            "文字列": {"item_stale_after_days": "30", "source_stale_after_days": 7},
            "null": {"item_stale_after_days": 30, "source_stale_after_days": None},
            "真偽値": {"item_stale_after_days": True, "source_stale_after_days": 7},
            "負の数": {"item_stale_after_days": -1, "source_stale_after_days": 7},
        }
        for label, rules in cases.items():
            for code in ("9999", "1234"):
                with self.subTest(label, code=code):
                    index = copy.deepcopy(INDEX)
                    if rules is None:
                        del index["freshness_rules"]
                    else:
                        index["freshness_rules"] = rules
                    self.assertIsNone(self.run_core(index, code)["freshnessRule"])
                    texts = [n["text"] for n in self.render_texts(index, code)]
                    self.assertFalse([t for t in texts if "を超えると「古い」" in t], texts)

    def test_direct_evidence_is_newest_first_and_stable(self):
        # 仕様3（P3-2）: occurred_at の新しい順。読めない項目は最後（その中は元の順）。同じ日付は元の順。
        index = self._direct_index(
            self._dated("A 08-01", "2026-08-01"),
            self._dated("B 不明", None),
            self._dated("C 12-01 先", "2026-12-01"),
            self._dated("D 存在しない日付", "2026-02-30"),
            self._dated("E 12-01 後", "2026-12-01"),
            self._dated("F 11-05 UTC（JST 11-06）", "2026-11-05T20:00:00Z"),
            self._dated("G 文字列でない", 20261201),
        )
        view = self.run_core(index, "9999")
        self.assertEqual(
            ["C 12-01 先", "E 12-01 後", "F 11-05 UTC（JST 11-06）", "A 08-01", "B 不明", "D 存在しない日付", "G 文字列でない"],
            [card["summary"] for card in view["direct"]])
        # 30秒欄の「いちばん新しい直接の根拠」の選び方は変えず、一覧の先頭と一致する。
        self.assertIn("2026-12-01", view["latestDirect"])
        drawn = [n["text"] for n in self.render_texts(index, "9999") if n["cls"] == "risk-check-summary"]
        self.assertEqual("C 12-01 先", drawn[0])
        # 元の並びが新しい順でなくても、先頭と latestDirect は同じ項目。
        for order in ((0, 1), (1, 0)):
            items = [self._dated("古い", "2026-01-02"), self._dated("新しい", "2026-12-20")]
            v = self.run_core(self._direct_index(*[items[i] for i in order]), "9999")
            self.assertEqual("新しい", v["direct"][0]["summary"])
            self.assertIn("2026-12-20", v["latestDirect"])
        # 間接の根拠・次に決まることの並びは変えない。
        self.assertEqual([i["summary"] for i in INDEX["securities"]["9999"]["indirect"]],
                         [i["summary"] for i in self.run_core(INDEX, "9999")["indirect"]])

    def test_source_url_text_is_host_and_href_is_unchanged(self):
        # 仕様4（P3-3）: 表示文だけホスト名（先頭の www. を除く）、.pdf には「（PDF）」。href は元の URL。
        urls = [
            "https://www.tepco.co.jp/press/release/2026/pdf/251201j0101.pdf",
            "https://example.com/news/1?x=1",
            "http://WWW.Example.org/Doc.PDF?download=1#p2",
            "https://ir.example.jp/pdf-list/",
            "https://[::1",
        ]
        item = dict(self._dated("出典の表示", "2026-12-01"), source_urls=urls,
                    source_ref=["https://www.jpx.co.jp/files/a.pdf", "03_Companies/X/9999_note.md", "社内メモ（URL でない）"])
        index = self._direct_index(item)
        links = self.run_core(index, "9999")["direct"][0]["links"]
        self.assertEqual(urls + ["https://www.jpx.co.jp/files/a.pdf", brc.REPO_BLOB_BASE + "03_Companies/X/9999_note.md", None],
                         [link["href"] for link in links])
        self.assertEqual(["tepco.co.jp（PDF）", "example.com", "example.org（PDF）", "ir.example.jp", "https://[::1",
                          "jpx.co.jp（PDF）", "03_Companies/X/9999_note.md", "社内メモ（URL でない）"],
                         [link["text"] for link in links])
        # 画面のリンクも同じ（href は元の URL、文字はホスト名）。
        anchors = [(n["href"], n["text"]) for n in self.render_texts(index, "9999") if n["tag"] == "a"]
        self.assertIn((urls[0], "tepco.co.jp（PDF）"), anchors)
        self.assertIn((urls[1], "example.com"), anchors)
        self.assertNotIn(urls[0], [text for _, text in anchors])

    def _links(self, index):
        return [[(link["href"], link["text"]) for link in card["links"]]
                for card in self.run_core(index, "9999")["direct"]]

    def test_duplicate_source_text_gets_sequence_numbers_per_card(self):
        # #1836 仕様1: 同じ表示文が2つ以上なら、そのすべてに出てくる順で通し番号。1つだけなら付けない。
        # PDF は「（PDF・n）」。リポジトリ参照・URL でない参照・壊れた URL には付けない。カードごとに 1 から。
        first = dict(self._dated("カード1", "2026-12-02"), source_urls=[
            "https://prtimes.jp/main/html/rd/p/000000001.html",
            "https://www.mod.go.jp/j/press/a.pdf",
            "https://prtimes.jp/main/html/rd/p/000000002.html",
            "https://mod.go.jp/j/press/b.pdf",
            "https://example.com/only-once",
            "https://[::1",
            "https://[::1",
        ], source_ref=[
            "https://www.mod.go.jp/j/press/c.PDF?x=1",
            "https://mod.go.jp/j/press/index.html",
            "03_Companies/X/9999_note.md",
            "03_Companies/X/9999_note.md",
            "社内メモ（URL でない）",
            "社内メモ（URL でない）",
        ])
        second = dict(self._dated("カード2", "2026-12-01"), source_urls=[
            "https://prtimes.jp/main/html/rd/p/000000003.html",
            "https://prtimes.jp/main/html/rd/p/000000004.html",
        ], source_ref=["https://www.mod.go.jp/j/press/d.pdf"])
        cards = self._links(self._direct_index(first, second))
        note = brc.REPO_BLOB_BASE + "03_Companies/X/9999_note.md"
        self.assertEqual([
            ("https://prtimes.jp/main/html/rd/p/000000001.html", "prtimes.jp（1）"),
            ("https://www.mod.go.jp/j/press/a.pdf", "mod.go.jp（PDF・1）"),
            ("https://prtimes.jp/main/html/rd/p/000000002.html", "prtimes.jp（2）"),
            ("https://mod.go.jp/j/press/b.pdf", "mod.go.jp（PDF・2）"),
            ("https://example.com/only-once", "example.com"),
            ("https://[::1", "https://[::1"),
            ("https://[::1", "https://[::1"),
            ("https://www.mod.go.jp/j/press/c.PDF?x=1", "mod.go.jp（PDF・3）"),
            ("https://mod.go.jp/j/press/index.html", "mod.go.jp"),
            (note, "03_Companies/X/9999_note.md"),
            (note, "03_Companies/X/9999_note.md"),
            (None, "社内メモ（URL でない）"),
            (None, "社内メモ（URL でない）"),
        ], cards[0])
        # 2枚目は 1 から数え直す。PDF が1つだけなら番号なし。
        self.assertEqual([
            ("https://prtimes.jp/main/html/rd/p/000000003.html", "prtimes.jp（1）"),
            ("https://prtimes.jp/main/html/rd/p/000000004.html", "prtimes.jp（2）"),
            ("https://www.mod.go.jp/j/press/d.pdf", "mod.go.jp（PDF）"),
        ], cards[1])
        # 画面のリンクも同じ（href は元の URL のまま）。
        anchors = [(n["href"], n["text"]) for n in self.render_texts(self._direct_index(first, second), "9999")
                   if n["tag"] == "a"]
        self.assertIn(("https://prtimes.jp/main/html/rd/p/000000002.html", "prtimes.jp（2）"), anchors)
        self.assertIn(("https://www.mod.go.jp/j/press/c.PDF?x=1", "mod.go.jp（PDF・3）"), anchors)
        self.assertIn(("https://prtimes.jp/main/html/rd/p/000000003.html", "prtimes.jp（1）"), anchors)

    def test_no_numbers_when_every_source_text_is_unique(self):
        # #1836 仕様1: 重複がなければ #1834 の表示のまま。
        item = dict(self._dated("重複なし", "2026-12-01"), source_urls=[
            "https://prtimes.jp/a", "https://mod.go.jp/a.pdf", "https://mod.go.jp/a.html"],
            source_ref=["03_Companies/X/9999_note.md"])
        self.assertEqual(["prtimes.jp", "mod.go.jp（PDF）", "mod.go.jp", "03_Companies/X/9999_note.md"],
                         [text for _, text in self._links(self._direct_index(item))[0]])

    def test_japanese_domain_is_shown_readably(self):
        # #1836 仕様2: ASCII 以外を含むホストは punycode（xn--）でなく元の文字列のホスト部分を出す。
        # user@ とポートは除く。www. は除き、（PDF）の付け方は同じ。ASCII のホスト・壊れた URL は今どおり。
        urls = [
            "https://例え.jp/news/1",
            "https://www.日本語.jp/files/a.pdf?dl=1",
            "http://user:pw@例え.テスト:8080/path#x",
            "https://xn--r8jz45g.jp/ascii-punycode",
            "https://WWW.Example.co.jp/b.PDF",
            "https://[::1",
            "https://例え.jp/news/2",
        ]
        item = dict(self._dated("日本語ドメイン", "2026-12-01"), source_urls=urls)
        links = self._links(self._direct_index(item))[0]
        self.assertEqual(urls, [href for href, _ in links])  # href は変えない
        self.assertEqual(["例え.jp（1）", "日本語.jp（PDF）", "例え.テスト", "xn--r8jz45g.jp", "example.co.jp（PDF）",
                          "https://[::1", "例え.jp（2）"], [text for _, text in links])
        self.assertFalse([text for _, text in links if text.startswith("xn--") and "例え" in text])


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

    def test_url_fragment_is_only_read_never_written(self):
        # #1555: フラグメントは読むだけ。hash への代入・履歴の書き換えはしない。
        page = _page()
        self.assertNotRegex(page, r"\.hash\s*=(?!=)")
        self.assertIn("core.codeFromHash(new URL(window.location.href).hash)", page)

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

    def test_priced_in_heading_is_japanese_unevaluated(self):
        # #1519: 「織り込み」の欄の見出しは英語の UNKNOWN ではなく日本語の「未評価」。
        page = _page()
        self.assertIn("alertBox('unknown', '未評価', v.pricedIn)", page)
        self.assertNotRegex(page, r"alertBox\(\s*'[a-z]+'\s*,\s*'UNKNOWN'")
        self.assertEqual(
            "市場がこの根拠をどこまで株価に織り込んだかは、観測根拠がまだないため評価していません（UNKNOWN）。",
            brc.TEXT["priced_in"],
        )
        self.assertFalse(brc.TEXT["priced_in"].startswith("UNKNOWN"))
        # 判定の値（data-state="unknown"）は変えない。
        self.assertIn("alertBox('unknown', '未評価'", brc.SCRIPT)

    def test_display_order_and_links(self):
        page = _page()
        order = [page.index(token) for token in ("'情報の充足状況'", "'直接の根拠'", "'間接の根拠（関係を1段たどる）'", "'次に決まること'", "'織り込み'")]
        self.assertEqual(sorted(order), order)
        self.assertIn("{{ '/risk-preflight/' | relative_url }}", page)
        self.assertIn("permalink: /risk-check/", page)
        self.assertIn("layout: site", page)

    def test_hypotheses_sit_between_evidence_and_upcoming(self):
        # #1424 仕様2・6: ② の後・③ の前。根拠 0 件の注意は情報の充足状況より前。
        render = brc.SCRIPT[brc.SCRIPT.index("function render(raw)"):brc.SCRIPT.index("function renderKnown()")]
        not_found, found = render.split("if (v.status === 'not_found')")[1].split("return;", 1)
        self.assertEqual(1, not_found.count("hypothesesNode(v.hypotheses)"))
        order = [found.index(token) for token in (
            "v.hypothesisNotice.title", "coverageNode(v)", "'間接の根拠（関係を1段たどる）'", "hypothesesNode(v.hypotheses)", "'次に決まること'")]
        self.assertEqual(sorted(order), order)

    def test_invalidation_conditions_come_first(self):
        node = brc.SCRIPT[brc.SCRIPT.index("function hypothesisNode(item)"):brc.SCRIPT.index("function hypothesesNode(hyp)")]
        self.assertLess(node.index("item.invalidation"), node.index("item.mustHappen"))

    def test_hypothesis_labels_match_the_daihen_cockpit(self):
        source = (HERE / "build_daihen_cockpit.py").read_text(encoding="utf-8")
        for code, row in brc.HYPOTHESIS_STATUSES.items():
            self.assertIn(f'"{code}": "{row["label"].split("（")[0]}"', source)
        for code, label in brc.HYPOTHESIS_EVIDENCE_STATES.items():
            self.assertIn(f'"{code}": "{label}"', source)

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
        self.assertEqual(render.count("return;") + 1, render.count("showResult();"))
        self.assertEqual(4, render.count("showResult();"))
        # #1447: focus だけだと縦に長い結果の途中が出る。結果の先頭を固定ヘッダーの下に合わせる。
        self.assertEqual(1, brc.SCRIPT.count("result.focus("))
        self.assertRegex(brc.SCRIPT, r"function showResult\(\) \{\s*result\.focus\(\{ preventScroll: true \}\);"
                                     r"\s*result\.scrollIntoView\(\{ block: 'start' \}\);\s*\}")
        self.assertRegex(brc.STYLE, r"#risk-check-result \{[^}]*scroll-margin-top: 6rem;")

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


LAB_COMMENT_URL = "https://github.com/sadouninc/Sado-Investment-Lab/issues/1618#issuecomment-1"


def _discovery_index(registry_status: str = "OK") -> dict:
    """#1395 S-DR: 台帳にだけある 7001、台帳にも根拠にもある 9999 を足した合成 index。"""
    index = copy.deepcopy(INDEX)
    index["discovery_registry"] = {
        "status": registry_status, "path": "data/research/discovery-registry.json", "updated_at": "2026-12-20",
        "loaded": 2, "excluded": {"missing_origin_ref": 0, "invalid": 0},
    }
    if registry_status != "OK":
        index["discovery_registry"].update({"reason": "発掘台帳: ファイルがない", "loaded": 0})
    record = {
        "name": "合成発掘", "research_state": "RESEARCH_ONLY", "discovered_at": "2026-12-17",
        "origin_url": LAB_COMMENT_URL, "note": "合成の補足",
    }
    index["securities"]["7001"] = {
        "security_code": "7001", "name": "合成発掘", "direct": [], "indirect": [], "upcoming": [], "relations": [],
        "hypotheses": [],
        "coverage": {"news_theme": {"status": "OK", "path": "x", "last_updated": "2026-12-08"}},
        "research_scope": {
            "relations": {"status": "NOT_CURATED", "count": 0, "source_status": "OK"},
            "direct_by_source": {"news_theme": {"count": 0, "source_status": "OK"}},
            "discovery_status": {"status": "DISCOVERED_ONLY", "count": 1},
        },
        "discovery_records": [record],
    }
    nine = index["securities"]["9999"]
    nine.setdefault("research_scope", {})["discovery_status"] = {"status": "LISTED", "count": 1}
    nine["discovery_records"] = [dict(record, name="合成テスト工業", research_state="HYPOTHESIS", note=None)]
    if registry_status != "OK":
        for row in index["securities"].values():
            row.setdefault("research_scope", {})["discovery_status"] = {"status": "UNKNOWN", "count": None, "reason": "x"}
            row["discovery_records"] = []
    return index


@unittest.skipUnless(NODE, "node is required to execute the page logic")
class DiscoveryRegistryTest(unittest.TestCase):
    """#1395 S-DR: 発掘台帳にだけある銘柄を「研究あり・根拠未収録」と出す。"""

    run_core = CoreLogicTest.run_core
    run_js = CoreLogicTest.run_js
    render_texts = CoreLogicTest.render_texts

    def test_discovered_only_security_says_not_yet_collected_first(self):
        view = self.run_core(_discovery_index(), "7001")
        self.assertEqual("found", view["status"])
        self.assertEqual({"title": brc.TEXT["disc_only_title"], "message": brc.TEXT["disc_only"]}, view["discoveryNotice"])
        self.assertEqual(brc.TEXT["no_direct_discovered"], view["emptyDirect"])
        self.assertIn("まだ収録されていません", view["emptyDirect"])
        self.assertIn("リスクがないという意味ではありません", view["discoveryNotice"]["message"])
        disc = view["discovery"]
        self.assertEqual(("listed", "発掘の記録（原研究）（1件）"), (disc["status"], disc["title"]))
        (item,) = disc["items"]
        self.assertEqual("研究のみ・仮説は未作成（RESEARCH_ONLY）", item["label"])
        self.assertEqual("unknown", item["state"])
        self.assertEqual("発掘日: 2026-12-17", item["date"])
        self.assertEqual(LAB_COMMENT_URL, item["link"])
        self.assertEqual("#1618 のコメント（原研究）", item["linkText"])
        self.assertEqual("合成の補足", item["note"])
        self.assertNotIn("by", item)

    def test_notice_comes_before_the_zero_sections_and_looks_different(self):
        nodes = self.render_texts(_discovery_index(), "7001")
        texts = [n["text"] for n in nodes]
        notice = next(i for i, n in enumerate(nodes) if n["cls"] == "codex-alert" and n["text"].startswith(brc.TEXT["disc_only_title"]))
        # 「根拠0件」の枠（unknown）とは違う状態色にする。
        self.assertEqual("stale", nodes[notice]["state"])
        first_zero = next(i for i, n in enumerate(nodes) if n["cls"] == "codex-alert" and n["text"].startswith("0件"))
        coverage = texts.index("情報の充足状況")
        self.assertLess(notice, coverage)
        self.assertLess(coverage, first_zero)
        # 10分欄: 仮説の欄の後、次に決まることの前に原研究のリンク。
        heading = texts.index("発掘の記録（原研究）（1件）")
        self.assertLess(next(i for i, t in enumerate(texts) if t.startswith("投資仮説と、崩れる条件")), heading)
        self.assertLess(heading, next(i for i, t in enumerate(texts) if t.startswith("次に決まること")))
        links = [n for n in nodes[heading:] if n["tag"] == "a"]
        self.assertEqual("#1618 のコメント（原研究）", links[0]["text"])
        self.assertEqual(LAB_COMMENT_URL, links[0]["href"])

    def test_listed_security_with_evidence_keeps_its_view(self):
        plain = self.run_core(INDEX, "9999")
        listed = self.run_core(_discovery_index(), "9999")
        self.assertIsNone(listed["discoveryNotice"])
        self.assertEqual(brc.TEXT["no_direct"], listed["emptyDirect"])
        self.assertEqual("仮説あり（HYPOTHESIS）", listed["discovery"]["items"][0]["label"])
        self.assertIsNone(listed["discovery"]["items"][0]["note"])
        for key in ("direct", "indirect", "upcoming", "coverage", "coverageSummary", "scope", "hypotheses",
                    "relationSummary", "directBreakdown"):
            self.assertEqual(plain[key], listed[key], key)

    def test_old_index_without_registry_adds_nothing(self):
        view = self.run_core(INDEX, "9999")
        self.assertIsNone(view["discovery"])
        self.assertIsNone(view["discoveryNotice"])
        self.assertIsNone(self.run_core(INDEX, "1234")["discovery"])
        self.assertNotIn("発掘の記録", "".join(n["text"] for n in self.render_texts(INDEX, "9999")))

    def test_code_absent_from_readable_registry_shows_no_discovery_section(self):
        # Amazon Q 5021107205: 台帳は読めて、その銘柄が根拠データにも台帳にも無いときは何も足さない
        # （「確認できません」にしない）。
        view = self.run_core(_discovery_index(), "1234")
        self.assertEqual("not_found", view["status"])
        self.assertIsNone(view["discovery"])
        self.assertNotIn("発掘", "".join(n["text"] for n in self.render_texts(_discovery_index(), "1234")))

    def test_unreadable_registry_is_unknown_not_no_discovery(self):
        index = _discovery_index("UNKNOWN")
        for code in ("7001", "9999", "1234"):
            disc = self.run_core(index, code)["discovery"]
            self.assertEqual("unavailable", disc["status"], code)
            self.assertEqual("確認できません", disc["alertTitle"])
            self.assertIn("発掘台帳: ファイルがない", disc["message"])
            self.assertIn("研究済みの銘柄かどうかも分かりません", disc["message"])
        # 台帳を読めないときは、台帳にだけある銘柄とも言わない。
        self.assertIsNone(self.run_core(index, "7001")["discoveryNotice"])
        not_found = self.render_texts(index, "1234")
        self.assertTrue(any(n["state"] == "unavailable" and "発掘台帳を確認できませんでした" in n["text"] for n in not_found))
        no_reason = _discovery_index("UNKNOWN")
        del no_reason["discovery_registry"]["reason"]
        self.assertIn("台帳の状態: UNKNOWN", self.run_core(no_reason, "9999")["discovery"]["message"])

    def test_records_that_do_not_match_the_scope_are_not_shown(self):
        index = _discovery_index()
        index["securities"]["7001"]["discovery_records"] = []
        disc = self.run_core(index, "7001")["discovery"]
        self.assertEqual("unavailable", disc["status"])
        self.assertIn("一致しません", disc["message"])
        index = _discovery_index()
        index["securities"]["7001"]["research_scope"]["discovery_status"]["count"] = 3
        self.assertEqual("unavailable", self.run_core(index, "7001")["discovery"]["status"])
        index = _discovery_index()
        index["securities"]["7001"]["research_scope"]["discovery_status"] = {"status": "NOT_LISTED", "count": 0}
        self.assertEqual("unavailable", self.run_core(index, "7001")["discovery"]["status"])
        self.assertIsNone(self.run_core(index, "7001")["discoveryNotice"])

    def test_notice_needs_every_section_to_be_empty(self):
        index = _discovery_index()
        index["securities"]["7001"]["direct"] = copy.deepcopy(INDEX["securities"]["9999"]["direct"][:1])
        view = self.run_core(index, "7001")
        self.assertIsNone(view["discoveryNotice"])
        self.assertEqual(brc.TEXT["no_direct"], view["emptyDirect"])

    def test_unsafe_origin_and_unknown_state_are_not_trusted(self):
        index = _discovery_index()
        index["securities"]["7001"]["discovery_records"][0].update(
            {"origin_url": "javascript:alert(1)", "research_state": "BUY", "discovered_at": None, "note": "  "})
        (item,) = self.run_core(index, "7001")["discovery"]["items"]
        self.assertIsNone(item["link"])
        self.assertEqual(("状態不明（BUY）", "unknown"), (item["label"], item["state"]))
        self.assertEqual("発掘日: 不明", item["date"])
        self.assertIsNone(item["note"])
        texts = [n["text"] for n in self.render_texts(index, "7001")]
        self.assertIn("原研究: 未設定", texts)

    def _index_with_origin(self, url: str) -> dict:
        index = _discovery_index()
        index["securities"]["7001"]["discovery_records"][0]["origin_url"] = url
        return index

    def _origin(self, url: str) -> tuple:
        """表示モデルの (link, linkText) と、描画した「原研究: 」の行とその中の a 要素を返す。"""
        index = self._index_with_origin(url)
        (item,) = self.run_core(index, "7001")["discovery"]["items"]
        nodes = self.render_texts(index, "7001")
        line = next(n for n in nodes if n["text"].startswith("原研究: "))
        (a,) = [n for n in nodes if n["tag"] == "a" and n["href"] == item["link"]]
        return item["link"], item["linkText"], a, line

    def test_origin_link_text_is_short_japanese_and_href_is_unchanged(self):
        # #1690（⭐️ミナ D-P3-1）: 文字だけ短くし、リンク先は元の URL のまま。
        lab = "https://github.com/sadouninc/Sado-Investment-Lab"
        cases = {
            lab + "/issues/1618#issuecomment-7824679050": "#1618 のコメント（原研究）",
            lab + "/issues/1598": "#1598（原研究）",
            lab + "/pull/1678": "#1678（原研究）",
            "https://github.com/SADOUNINC/sado-investment-lab/issues/12": "#12（原研究）",
            "https://example.com/report?id=1": "example.com（原研究）",
            "http://user@Docs.Example.co.jp:8080/a#b": "docs.example.co.jp（原研究）",
            # Lab 以外の GitHub、Lab でも Issue・PR 以外や余分な続きは、ホスト名で出す。
            "https://github.com/other/repo/issues/5": "github.com（原研究）",
            lab + "/issues/1618#issuecomment-": "github.com（原研究）",
            lab + "/pull/1678#issuecomment-1": "github.com（原研究）",
            lab + "/issues/1598/": "github.com（原研究）",
        }
        for url, text in cases.items():
            href, link_text, a, line = self._origin(url)
            self.assertEqual((url, text), (href, link_text), url)
            self.assertEqual((text, url), (a["text"], a["href"]), url)
            self.assertEqual("原研究: " + text, line["text"], url)

    def test_origin_without_a_usable_host_says_link(self):
        for url in ("https://", "http:///path", "https://ex<b>ample.com/", "https://-bad-.example/", "https://[::1]/x"):
            href, link_text, a, _ = self._origin(url)
            self.assertEqual((url, "原研究のリンク"), (href, link_text), url)
            self.assertEqual(("原研究のリンク", url), (a["text"], a["href"]), url)

    def test_origin_link_text_is_text_not_markup(self):
        # 文字は既存どおり textContent で入れる（HTML として解釈しない）。番号に数字以外が混じれば Lab 形式とみなさない。
        url = "https://github.com/sadouninc/Sado-Investment-Lab/issues/12<img src=x onerror=alert(1)>"
        href, link_text, a, _ = self._origin(url)
        self.assertEqual("github.com（原研究）", link_text)
        self.assertEqual(url, a["href"])
        self.assertIn("textContent = String(text)", brc.SCRIPT)
        self.assertNotIn("innerHTML", brc.SCRIPT)
        # 文言は TEXT に置き、ページ側に直書きしない。
        for key in ("disc_link_comment", "disc_link_issue", "disc_link_host", "disc_link_fallback"):
            self.assertIn("t." + key, brc.SCRIPT)

    def test_non_http_origin_is_still_not_a_link(self):
        for url in ("javascript:alert(1)", "ftp://example.com/x", "#1618", "  "):
            index = self._index_with_origin(url)
            (item,) = self.run_core(index, "7001")["discovery"]["items"]
            self.assertEqual((None, None), (item["link"], item["linkText"]), url)
            nodes = self.render_texts(index, "7001")
            self.assertFalse([n for n in nodes if n["tag"] == "a" and n["href"] == url], url)

    def test_known_list_marks_discovered_only(self):
        rows = self.run_js("core.knownSecurities(" + json.dumps(_discovery_index(), ensure_ascii=False) + ")")
        flags = {row["code"]: row["discoveredOnly"] for row in rows}
        self.assertEqual({"285A": False, "7001": True, "9999": False}, flags)
        rows = self.run_js("core.knownSecurities(" + json.dumps(_discovery_index("UNKNOWN"), ensure_ascii=False) + ")")
        self.assertFalse(any(row["discoveredOnly"] for row in rows))
        self.assertIn("config.text.known_discovered_only", brc.SCRIPT)


@unittest.skipUnless(NODE, "node is required to execute the page logic")
class DiscoveryReasonTest(unittest.TestCase):
    """#1793: 「発掘研究あり・購入前の根拠は未収録」の注意に、台帳の先頭の行の補足（発掘の理由）を1行出す。"""

    run_core = CoreLogicTest.run_core
    render_texts = CoreLogicTest.render_texts

    def _notice(self, index: dict, code: str) -> list[dict]:
        """結果欄の注意の枠（発掘研究のみ）と、その中の要素を並び順で返す。無ければ空。"""
        nodes = self.render_texts(index, code)
        at = [i for i, n in enumerate(nodes)
              if n["cls"] == "codex-alert" and n["text"].startswith(brc.TEXT["disc_only_title"])]
        if not at:
            return []
        self.assertEqual(1, len(at))
        i = at[0]
        end = next((j for j in range(i + 1, len(nodes)) if nodes[j]["tag"] not in ("strong", "p", "#text")), len(nodes))
        return nodes[i:end]

    def _reason_texts(self, index: dict, code: str) -> list[str]:
        prefix = brc.TEXT["disc_only_reason"].split("{note}")[0]
        return [n["text"] for n in self.render_texts(index, code) if n["tag"] == "p" and n["text"].startswith(prefix)]

    def test_reason_is_the_first_row_note_as_is_right_after_the_title(self):
        view = self.run_core(_discovery_index(), "7001")
        self.assertEqual("発掘の理由: 合成の補足", view["discoveryReason"])
        # 既存の注意の中身（見出し・説明）は変えない。
        self.assertEqual({"title": brc.TEXT["disc_only_title"], "message": brc.TEXT["disc_only"]}, view["discoveryNotice"])
        notice = self._notice(_discovery_index(), "7001")
        self.assertEqual("stale", notice[0]["state"])
        parts = [(n["tag"], n["text"]) for n in notice[1:] if n["tag"] in ("strong", "p")]
        self.assertEqual([("strong", brc.TEXT["disc_only_title"]), ("p", "発掘の理由: 合成の補足"),
                          ("p", brc.TEXT["disc_only"])], parts)
        self.assertEqual(["発掘の理由: 合成の補足"], self._reason_texts(_discovery_index(), "7001"))

    def test_long_note_is_not_summarized_or_cut(self):
        note = "政府のサイバー安全保障施策の強化で、ナショナルセキュリティ領域の受注が増える可能性。" * 2
        index = _discovery_index()
        index["securities"]["7001"]["discovery_records"][0]["note"] = note
        self.assertEqual("発掘の理由: " + note, self.run_core(index, "7001")["discoveryReason"])

    def test_special_characters_are_text_not_markup_or_placeholders(self):
        note = "<script>alert(1)</script> & \"引用\" 'x' {note} {count}"
        index = _discovery_index()
        index["securities"]["7001"]["discovery_records"][0]["note"] = note
        self.assertEqual("発掘の理由: " + note, self.run_core(index, "7001")["discoveryReason"])
        # 文字として DOM の text に入る（要素は作らない）。
        notice = self._notice(index, "7001")
        self.assertEqual(["発掘の理由: " + note], [n["text"] for n in notice if n["tag"] == "p" and n["text"].startswith("発掘の理由")])
        self.assertFalse(any(n["tag"] == "script" for n in self.render_texts(index, "7001")))
        # 書き出したページの設定 JSON でも閉じタグを作らない（既存の </ のエスケープに乗る）。
        self.assertNotIn("</", brc._config_json())

    def test_missing_empty_or_non_string_note_adds_no_line(self):
        plain = [(n["tag"], n["text"]) for n in self._notice(_discovery_index(), "7001")
                 if n["tag"] in ("strong", "p") and not n["text"].startswith("発掘の理由")]
        for note in (None, "", "   ", 123, ["x"], {"text": "x"}, True):
            with self.subTest(note=note):
                index = _discovery_index()
                index["securities"]["7001"]["discovery_records"][0]["note"] = note
                self.assertIsNone(self.run_core(index, "7001")["discoveryReason"])
                notice = self._notice(index, "7001")
                self.assertEqual(plain, [(n["tag"], n["text"]) for n in notice if n["tag"] in ("strong", "p")])
                self.assertEqual([], self._reason_texts(index, "7001"))
                self.assertNotIn("理由なし", "".join(n["text"] for n in self.render_texts(index, "7001")))
        index = _discovery_index()
        del index["securities"]["7001"]["discovery_records"][0]["note"]
        self.assertIsNone(self.run_core(index, "7001")["discoveryReason"])

    def test_only_the_first_row_is_used(self):
        index = _discovery_index()
        rows = index["securities"]["7001"]["discovery_records"]
        rows.append(dict(rows[0], note="二つ目の補足"))
        index["securities"]["7001"]["research_scope"]["discovery_status"]["count"] = 2
        self.assertEqual("発掘の理由: 合成の補足", self.run_core(index, "7001")["discoveryReason"])
        self.assertEqual(["発掘の理由: 合成の補足"], self._reason_texts(index, "7001"))
        rows[0]["note"] = None
        self.assertIsNone(self.run_core(index, "7001")["discoveryReason"])
        self.assertEqual([], self._reason_texts(index, "7001"))

    def test_other_states_are_unchanged(self):
        # LISTED（根拠あり・台帳にも行あり）: 注意も理由も出さない。台帳の note があっても出さない。
        listed = _discovery_index()
        listed["securities"]["9999"]["discovery_records"][0]["note"] = "載せない補足"
        self.assertIsNone(self.run_core(listed, "9999")["discoveryReason"])
        self.assertEqual([], self._reason_texts(listed, "9999"))
        # note は従来どおり 10 分欄の「発掘の記録（原研究）」の1か所だけに出る。
        self.assertEqual(1, [n["text"] for n in self.render_texts(listed, "9999") if n["tag"] == "p"].count("載せない補足"))
        # NOT_LISTED・UNKNOWN（台帳を読めない）・台帳の無い古い index・台帳に無い銘柄。
        not_listed = _discovery_index()
        not_listed["securities"]["7001"]["research_scope"]["discovery_status"] = {"status": "NOT_LISTED", "count": 0}
        cases = [("NOT_LISTED", not_listed, "7001"), ("UNKNOWN", _discovery_index("UNKNOWN"), "7001"),
                 ("UNKNOWN", _discovery_index("UNKNOWN"), "9999"), ("old", INDEX, "9999"), ("absent", _discovery_index(), "1234")]
        for label, index, code in cases:
            with self.subTest(label=label, code=code):
                view = self.run_core(index, code)
                self.assertIsNone(view.get("discoveryReason"))
                self.assertIsNone(view.get("discoveryNotice"))
                self.assertEqual([], self._reason_texts(index, code))
                self.assertEqual([], self._notice(index, code))

    def test_unreadable_registry_with_rows_left_adds_no_line(self):
        # 台帳の状態が OK でなければ、銘柄側に行や DISCOVERED_ONLY が残っていても理由を出さない（注意も出さない）。
        index = _discovery_index()
        index["discovery_registry"]["status"] = "UNKNOWN"
        self.assertIsNone(self.run_core(index, "7001")["discoveryReason"])
        self.assertEqual([], self._reason_texts(index, "7001"))


def _discovered_only_index() -> dict:
    """#1722: 発掘台帳にだけある銘柄（7001）しか持たない合成 index。"""
    index = _discovery_index()
    index["securities"] = {"7001": index["securities"]["7001"]}
    return index


@unittest.skipUnless(NODE, "node is required to execute the page logic")
class KnownGroupsTest(unittest.TestCase):
    """#1722（⭐️ミナ D-P3-1）: 一覧を「根拠あり」と「発掘研究のみ（根拠未収録）」に分ける。"""

    run_js = CoreLogicTest.run_js

    def groups(self, index: dict) -> dict:
        return self.run_js("core.knownGroups(" + json.dumps(index, ensure_ascii=False) + ")")

    def open_known(self, index: dict, click: str | None = None) -> dict:
        """ページを読み込んだ後の一覧の各要素（見出し・hidden・ボタン）を返す。click はボタンを押すコード。"""
        config = json.loads(brc._config_json().replace("<\\/", "</"))
        harness = (
            f"const CONFIG = {json.dumps(config, ensure_ascii=False)};\nconst INDEX = {json.dumps(index, ensure_ascii=False)};\n"
            f"const CLICK = {json.dumps(click)};\n"
            """
function Node(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.own = ''; this.on = {}; this.value = ''; this.hidden = 'unset'; }
Node.prototype = {
  setAttribute: function (k, v) { this.attrs[k] = v; },
  removeAttribute: function (k) { delete this.attrs[k]; },
  appendChild: function (n) { this.kids.push(n); return n; },
  addEventListener: function (k, f) { this.on[k] = f; },
  focus: function () {}, select: function () {}, scrollIntoView: function () {},
  set textContent(v) { this.own = v; this.kids = []; },
  get textContent() { return this.own + this.kids.map(function (k) { return k.textContent; }).join(''); }
};
const nodes = {};
globalThis.document = {
  getElementById: function (id) { return nodes[id] || (nodes[id] = new Node('#' + id)); },
  createElement: function (tag) { return new Node(tag); },
  createTextNode: function (text) { const n = new Node('#text'); n.textContent = text; return n; }
};
globalThis.window = { location: { href: 'https://example.com/risk-check/', origin: 'https://example.com' } };
globalThis.fetch = function () { return Promise.resolve({ ok: true, json: function () { return INDEX; } }); };
document.getElementById('risk-check-config').textContent = JSON.stringify(CONFIG);
"""
            + brc.SCRIPT + """
setTimeout(function () {
  function buttons(id) { return nodes[id].kids.map(function (b) { return b.textContent; }); }
  if (CLICK) {
    const all = nodes['risk-check-known'].kids.concat(nodes['risk-check-known-discovered'].kids)
      .filter(function (b) { return b.textContent.split(' ')[0] === CLICK; });
    if (all.length !== 1) { throw new Error('known button count: ' + all.length); }
    all[0].on.click();
  }
  process.stdout.write(JSON.stringify({
    evidenceTitle: nodes['risk-check-known-evidence-title'].textContent,
    evidenceTitleHidden: nodes['risk-check-known-evidence-title'].hidden,
    evidenceHidden: nodes['risk-check-known'].hidden,
    evidence: buttons('risk-check-known'),
    discoveredTitle: nodes['risk-check-known-discovered-title'].textContent,
    discoveredHidden: nodes['risk-check-known-discovered-group'].hidden,
    discovered: buttons('risk-check-known-discovered'),
    evidenceAttrs: nodes['risk-check-known'].attrs,
    discoveredAttrs: nodes['risk-check-known-discovered'].attrs,
    titles: { 'risk-check-known-evidence-title': nodes['risk-check-known-evidence-title'].textContent,
              'risk-check-known-discovered-title': nodes['risk-check-known-discovered-title'].textContent },
    discoveredTitleOwn: nodes['risk-check-known-discovered-title'].own,
    discoveredTitleKids: nodes['risk-check-known-discovered-title'].kids.map(function (k) {
      return { tag: k.tag, cls: k.attrs['class'] || '', text: k.textContent }; }),
    input: nodes['risk-check-code'].value,
    result: nodes['risk-check-result'].textContent
  }));
}, 0);
""")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.js"
            path.write_text(harness, encoding="utf-8")
            out = subprocess.run([NODE, str(path)], capture_output=True, text=True, check=True, timeout=30)
        return json.loads(out.stdout)

    def test_both_groups_keep_order_and_counts(self):
        got = self.groups(_discovery_index())
        self.assertEqual(["285A", "9999"], [row["code"] for row in got["evidence"]])
        self.assertEqual(["7001"], [row["code"] for row in got["discovered"]])
        self.assertEqual("根拠あり（2件）", got["evidenceTitle"])
        self.assertEqual("発掘研究のみ・根拠未収録（1件）", got["discoveredTitle"])
        # 各まとまりの中は knownSecurities の順のまま（まとめ直しても並びは変えない）。
        rows = self.run_js("core.knownSecurities(" + json.dumps(_discovery_index(), ensure_ascii=False) + ")")
        self.assertEqual([r for r in rows if not r["discoveredOnly"]], got["evidence"])
        self.assertEqual([r for r in rows if r["discoveredOnly"]], got["discovered"])

    def test_empty_group_has_no_title(self):
        evidence_only = self.groups(INDEX)
        self.assertEqual([], evidence_only["discovered"])
        self.assertIsNone(evidence_only["discoveredTitle"])
        self.assertEqual(f"根拠あり（{len(INDEX['securities'])}件）", evidence_only["evidenceTitle"])
        discovered_only = self.groups(_discovered_only_index())
        self.assertEqual([], discovered_only["evidence"])
        self.assertIsNone(discovered_only["evidenceTitle"])
        self.assertEqual("発掘研究のみ・根拠未収録（1件）", discovered_only["discoveredTitle"])
        empty = self.groups({"securities": {}})
        self.assertEqual((None, None), (empty["evidenceTitle"], empty["discoveredTitle"]))

    def test_registry_unknown_keeps_current_list(self):
        # 発掘台帳が読めない（UNKNOWN）ときは今のまま: 全件が今までの一覧と同じ並びで、発掘のみのまとまりは出ない。
        index = _discovery_index("UNKNOWN")
        got = self.groups(index)
        rows = self.run_js("core.knownSecurities(" + json.dumps(index, ensure_ascii=False) + ")")
        self.assertEqual(rows, got["evidence"])
        self.assertIsNone(got["discoveredTitle"])

    def test_page_draws_two_groups(self):
        page = self.open_known(_discovery_index())
        self.assertEqual(("根拠あり（2件）", False, False), (page["evidenceTitle"], page["evidenceTitleHidden"], page["evidenceHidden"]))
        self.assertEqual(["285A", "9999 合成テスト工業"], page["evidence"])
        self.assertEqual(("発掘研究のみ・根拠未収録（1件）", False), (page["discoveredTitle"], page["discoveredHidden"]))
        self.assertEqual(["7001 合成発掘（根拠未収録）"], page["discovered"])

    def test_page_hides_empty_group(self):
        page = self.open_known(INDEX)
        self.assertTrue(page["discoveredHidden"])
        self.assertEqual(("", []), (page["discoveredTitle"], page["discovered"]))
        self.assertFalse(page["evidenceHidden"])
        page = self.open_known(_discovered_only_index())
        self.assertTrue(page["evidenceTitleHidden"])
        self.assertTrue(page["evidenceHidden"])
        self.assertEqual([], page["evidence"])
        self.assertEqual(["7001 合成発掘（根拠未収録）"], page["discovered"])

    def test_button_behavior_is_unchanged(self):
        # 押すと入力欄に入れて表示する（どちらのまとまりでも同じ）。
        for code in ("9999", "7001"):
            page = self.open_known(_discovery_index(), click=code)
            self.assertEqual(code, page["input"])
            self.assertIn(code, page["result"])

    # #1724（❤️レイ P3-1・⭐️ミナ D-P3-1）: 2つのボタン列は role="group" で、見出しを aria-labelledby で指す。
    # 0 件のまとまりは role も aria-labelledby も付けない（空の見出しを名前に指さない）。
    GROUP_CASES = (
        ("両方あり", _discovery_index, True, True),
        ("根拠ありのみ", lambda: INDEX, True, False),
        ("発掘のみ", _discovered_only_index, False, True),
        ("0件", lambda: {**INDEX, "securities": {}}, False, False),
    )

    def test_groups_are_labelled_by_their_titles(self):
        for name, make, has_evidence, has_discovered in self.GROUP_CASES:
            with self.subTest(name):
                page = self.open_known(make())
                for attrs, present, title_id in (
                    (page["evidenceAttrs"], has_evidence, "risk-check-known-evidence-title"),
                    (page["discoveredAttrs"], has_discovered, "risk-check-known-discovered-title"),
                ):
                    if present:
                        self.assertEqual("group", attrs.get("role"))
                        self.assertEqual(title_id, attrs.get("aria-labelledby"))
                        self.assertTrue(page["titles"][title_id])  # 指す先の見出しは空でない
                    else:
                        self.assertNotIn("role", attrs)
                        self.assertNotIn("aria-labelledby", attrs)

    def test_discovered_summary_keeps_unrecorded_count_on_one_line(self):
        # #1724（⭐️ミナ D-P3-2）: 「根拠未収録（N件）」を折り返さない span で包み、語の途中で折れないようにする。
        page = self.open_known(_discovery_index())
        self.assertEqual("発掘研究のみ・根拠未収録（1件）", page["discoveredTitle"])
        self.assertEqual("発掘研究のみ・", page["discoveredTitleOwn"])
        self.assertEqual([{"tag": "span", "cls": "risk-check-nowrap", "text": "根拠未収録（1件）"}], page["discoveredTitleKids"])
        # 文言は TEXT に置いたまま（スクリプトに直書きしない）。見出しの末尾が折り返さない部分と一致する。
        self.assertTrue(brc.TEXT["known_discovered_title"].endswith(brc.TEXT["known_discovered_nowrap"]))
        self.assertIn("config.text.known_discovered_nowrap", brc.SCRIPT)
        self.assertNotIn(brc.TEXT["known_discovered_nowrap"], brc.SCRIPT)
        self.assertRegex(brc.STYLE, r"\.risk-check-nowrap[^{]*\{[^}]*white-space:\s*nowrap")
        # 0 件のまとまりは見出しの中身も空のまま。
        empty = self.open_known(INDEX)
        self.assertEqual(("", []), (empty["discoveredTitle"], empty["discoveredTitleKids"]))

    def test_markup_and_text_live_in_config(self):
        content = brc.page_content("2026-12-24")
        self.assertIn("<summary>調べられる銘柄</summary>", content)
        self.assertNotIn("根拠データがある銘柄", content)
        # 発掘のみのまとまりは「根拠あり」の下の、既定で閉じた入れ子の折りたたみ（open 属性なし）。
        evidence = content.index('id="risk-check-known"')
        nested = content.index('<details id="risk-check-known-discovered-group" class="codex-disclosure')
        self.assertLess(evidence, nested)
        self.assertNotIn(" open", content[nested:content.index(">", nested)])
        for key in ("known_evidence_title", "known_discovered_title"):
            self.assertIn("config.text." + key, brc.SCRIPT)
            self.assertNotIn(brc.TEXT[key], brc.SCRIPT)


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


# ---------------------------------------------------------------- #1860（#1647 S4）研究速報（合成データのみ）

def _rf_item(rid: str, **overrides) -> dict:
    item = {
        "research_id": rid, "revision": 1, "status": "flash", "importance": "normal", "summary": f"{rid} の合成要約",
        "event_as_of": "2026-12-01T09:00:00+09:00", "recorded_at": "2026-12-02T09:00:00+09:00",
        "feed_published_at": "2026-12-02T01:30:00Z", "source_url": f"https://example.com/feed/{rid}",
        "hypothesis_impact": None, "open_questions": [],
    }
    item.update(overrides)
    return item


def _with_rf(status: str | None, items=None, *, code: str = "9999", reason: str | None = None) -> dict:
    index = copy.deepcopy(INDEX)
    if status is not None:
        index["research_feed_source"] = {"status": status, "generated_at": None, "reason": reason}
    for sec_code, sec in index["securities"].items():
        sec["research_feed"] = (list(items or []) if sec_code == code else []) if status == "OK" else None
    return index


@unittest.skipUnless(NODE, "node is required to execute the page logic")
class ResearchFeedViewTest(unittest.TestCase):
    run_core = CoreLogicTest.run_core
    render_texts = CoreLogicTest.render_texts

    def _section(self, index: dict, code: str = "9999") -> list[dict]:
        nodes = self.render_texts(index, code)
        starts = [i for i, n in enumerate(nodes) if "risk-check-research-feed" in n["cls"]]
        if not starts:
            return []
        self.assertEqual(1, len(starts))
        section = nodes[starts[0]]
        rest = nodes[starts[0]:]
        # 区切り: 次の section（織り込み）の手前まで。
        end = next((i for i, n in enumerate(rest[1:], 1) if n["tag"] == "section"), len(rest))
        self.assertTrue(section["text"])
        return rest[:end]

    def _texts(self, nodes: list[dict]) -> list[str]:
        return [n["text"] for n in nodes if n["tag"] in ("h3", "p", "strong", "span", "a")]

    def test_statuses_match_the_research_feed_page(self):
        spec_rf = importlib.util.spec_from_file_location("build_research_feed", HERE / "build_research_feed.py")
        brf = importlib.util.module_from_spec(spec_rf)
        spec_rf.loader.exec_module(brf)
        self.assertEqual(brf.STATUSES, brc.RESEARCH_FEED_STATUSES)

    def test_not_provided_shows_no_section(self):
        for status in ("NOT_PROVIDED", None):  # None: 古い index（research_feed_source が無い）
            index = _with_rf(status)
            self.assertIsNone(self.run_core(index, "9999")["researchFeed"])
            self.assertEqual([], self._section(index))

    def test_unavailable_is_not_zero(self):
        index = _with_rf("UNAVAILABLE", reason="研究速報の read model: ファイルがない")
        view = self.run_core(index, "9999")["researchFeed"]
        self.assertEqual("unavailable", view["status"])
        texts = self._texts(self._section(index))
        self.assertIn("研究速報（レビュー前）", texts)
        self.assertIn("研究速報を読み込めませんでした（研究速報のデータが作られていません）。速報が無いという意味ではありません。", texts)
        self.assertFalse(any("この銘柄の研究速報はありません" in t for t in texts), texts)
        self.assertFalse(any("0件" in t for t in texts), texts)
        # 状態は OK なのに銘柄の項目が配列でない（食い違い）も「読み込めません」。
        broken = _with_rf("OK")
        broken["securities"]["9999"]["research_feed"] = None
        self.assertEqual("unavailable", self.run_core(broken, "9999")["researchFeed"]["status"])
        self.assertEqual("unavailable", self.run_core(_with_rf("MYSTERY"), "9999")["researchFeed"]["status"])

    def test_unavailable_reason_is_in_the_users_words(self):
        """#1862 AC1: 内部の言葉（read model・契約）を出さず、理由の種類ごとの文と「速報が無いという意味ではありません。」。"""
        tail = "。速報が無いという意味ではありません。"
        cases = [
            ("研究速報の read model: ファイルがない", "研究速報のデータが作られていません"),
            ("研究速報の read model: 読み込めない（JSONDecodeError）", "研究速報のデータの形式を確認できません"),
            ("研究速報の read model の形式が契約と違う", "研究速報のデータの形式を確認できません"),
            ("研究速報の read model の項目の形式が契約と違う", "研究速報のデータの形式を確認できません"),
            ("研究速報の read model: 読み込めない（OSError）", "理由を確認できません"),
            ("まだ知らない理由", "理由を確認できません"),
            (None, "理由を確認できません"),
        ]
        for reason, words in cases:
            with self.subTest(reason=reason):
                section = self._section(_with_rf("UNAVAILABLE", reason=reason))
                texts = self._texts(section)
                self.assertIn(f"研究速報を読み込めませんでした（{words}）{tail}", texts)
                whole = "".join(n["text"] for n in section)
                for word in ("read model", "契約"):
                    self.assertNotIn(word, whole)
                if reason:
                    self.assertNotIn(reason, whole)
        # 知らない状態の値も同じ（理由なし → 確認できません）。
        texts = self._texts(self._section(_with_rf("MYSTERY")))
        self.assertIn(f"研究速報を読み込めませんでした（理由を確認できません）{tail}", texts)

    def test_reason_map_covers_what_the_index_builder_writes(self):
        """#1862: 画面の対応表の鍵が、index の生成側が実際に書く理由の文字列と一致する（合成ファイルのみ）。"""
        sys.path.insert(0, str(ROOT))
        try:
            from scripts.risk_check import build_security_risk_index as bsri
        finally:
            sys.path.remove(str(ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cases = {
                "missing": (base / "none.json", None),
                "broken": (base / "broken.json", "{not json"),
                "schema": (base / "schema.json", json.dumps({"schema": "other", "items": []})),
                "item": (base / "item.json", json.dumps({"schema": bsri.RESEARCH_FEED_SCHEMA, "items": [1]})),
            }
            reasons = {}
            for name, (path, body) in cases.items():
                if body is not None:
                    path.write_text(body, encoding="utf-8")
                _, source = bsri._load_research_feed(path)
                self.assertEqual("UNAVAILABLE", source["status"], name)
                reasons[name] = source["reason"]
        self.assertEqual("missing", brc.RESEARCH_FEED_REASONS[reasons["missing"]])
        for name in ("broken", "schema", "item"):
            self.assertEqual("format", brc.RESEARCH_FEED_REASONS[reasons[name]], name)

    def test_unavailable_body_matches_the_research_feed_page(self):
        """#1862 仕様1: /research-feed/ の読めないときの文と同じ形（「（理由）。速報が無いという意味ではありません。」）。"""
        spec_rf = importlib.util.spec_from_file_location("build_research_feed", HERE / "build_research_feed.py")
        brf = importlib.util.module_from_spec(spec_rf)
        spec_rf.loader.exec_module(brf)
        self.assertEqual("研究" + brf.TEXT["unavailable_body"], brc.TEXT["rf_unavailable"])

    def test_source_links_have_distinct_labels(self):
        """#1862 AC2: 「研究員の記録を開く」ごとに、状態と原発表日を足した aria-label。見た目の文字は同じ。"""
        items = [
            _rf_item("rf-a", status="flash", event_as_of="2026-12-25T09:00:00+09:00"),
            _rf_item("rf-b", status="flash", event_as_of="2026-12-20T09:00:00+09:00"),
            _rf_item("rf-c", status="verified", event_as_of="2026-12-25T09:00:00+09:00"),
            _rf_item("rf-d", status="corrected", event_as_of=None),
        ]
        section = self._section(_with_rf("OK", items))
        links = [n for n in section if n["tag"] == "a" and n["href"].startswith("https://")]
        self.assertEqual(["研究員の記録を開く"] * 4, [n["text"] for n in links])
        labels = [n["aria"] for n in links]
        self.assertEqual([
            "研究員の記録を開く（速報・2026-12-25）",
            "研究員の記録を開く（速報・2026-12-20）",
            "研究員の記録を開く（検証済み・2026-12-25）",
            "研究員の記録を開く（訂正）",
        ], labels)
        self.assertEqual(len(labels), len(set(labels)))

    def test_feed_link_looks_like_the_card_links(self):
        """#1862 AC3: 一覧へのリンクはカード内のリンク（.codex-evidence a）と同じ規則。新しい色を足さない。"""
        section = self._section(_with_rf("OK", [_rf_item("rf-a")]))
        feed = [i for i, n in enumerate(section) if n["tag"] == "a" and n["href"] == "../research-feed/"]
        self.assertEqual(1, len(feed))
        self.assertIn("risk-check-feed-link", section[feed[0] - 1]["cls"].split())
        css = (HERE / "design-system.css").read_text(encoding="utf-8")
        card_rule = re.search(r"\n\.codex-evidence a \{([^}]*)\}", css).group(1).strip()
        feed_rule = re.search(r"\n\.risk-check-feed-link a \{([^}]*)\}", brc.STYLE).group(1).strip()
        self.assertEqual(card_rule, feed_rule)
        self.assertIn("var(--codex-accent-primary)", feed_rule)

    def test_zero_items_says_none_not_no_risk(self):
        texts = self._texts(self._section(_with_rf("OK", [])))
        self.assertIn("研究速報（レビュー前）（0件）", texts)
        self.assertIn("研究員の速報で、正式なレビュー前の情報です。根拠の件数には含めていません。", texts)
        self.assertIn("この銘柄の研究速報はありません（リスクがないという意味ではありません）。", texts)

    def test_items_show_state_dates_summary_and_links(self):
        items = [
            _rf_item("rf-b", status="retracted", revision=2),
            _rf_item("rf-a", status="corrected"),
            _rf_item("rf-c", status="mystery", source_url="javascript:alert(1)"),
        ]
        section = self._section(_with_rf("OK", items))
        texts = self._texts(section)
        self.assertIn("研究速報（レビュー前）（3件）", texts)
        self.assertEqual(1, texts.count("研究員の速報で、正式なレビュー前の情報です。根拠の件数には含めていません。"))
        chips = [(n["state"], n["text"]) for n in section if "codex-status-chip" in n["cls"]]
        self.assertEqual([("unavailable", "棄却"), ("challenging", "訂正"), ("unknown", "不明（mystery）")], chips)
        self.assertIn("原発表: 2026-12-01", texts)
        self.assertIn("速報に登録: 2026-12-02 10:30 JST", texts)
        # 並びは index のまま。要約は太字（risk-check-summary）にしない。
        summaries = [n["text"] for n in section if n["cls"] == "risk-check-note"]
        self.assertEqual(["rf-b の合成要約", "rf-a の合成要約", "rf-c の合成要約"], summaries)
        hrefs = [n["href"] for n in section if n["tag"] == "a"]
        self.assertEqual(["https://example.com/feed/rf-b", "https://example.com/feed/rf-a", "../research-feed/"], hrefs)
        self.assertIn("元の記録: リンクなし", texts)
        self.assertIn("研究速報の一覧を開く", texts)

    # #1865（#1861 Design Gate P3-4）: 長い要約は冒頭だけを見せ、続きを閉じた開閉に入れる。
    def _cards(self, section: list[dict]) -> list[list[dict]]:
        """欄の中の各カード（li.codex-evidence）の部分木を、先行順のまま返す。"""
        starts = [i for i, n in enumerate(section) if n["tag"] == "li" and n["cls"] == "codex-evidence"]
        ends = starts[1:] + [next(i for i, n in enumerate(section) if "risk-check-feed-link" in n["cls"])]
        return [section[s:e] for s, e in zip(starts, ends)]

    def _long(self, *, with_period: bool) -> str:
        if with_period:
            # 先頭120文字の中に「。」が2つ（最後は 100 文字目）。続きにも「。」がある。
            first = "あ" * 59 + "。"           # 60 文字
            second = "い" * 39 + "。"          # 40 文字（ここまで 100 文字）
            return first + second + "う" * 30 + "。" + "え" * 20
        return "か" * 150

    def test_summary_limit_is_a_setting(self):
        """#1865 仕様1: しきい値と開閉の文言は定数（設定）に置く。"""
        self.assertEqual(120, brc.RESEARCH_FEED_SUMMARY_LIMIT)
        self.assertEqual("要約の続きを読む", brc.TEXT["rf_summary_more"])
        config = json.loads(brc._config_json().replace("<\\/", "</"))
        self.assertEqual(120, config["researchFeedSummaryLimit"])

    def test_short_summary_shows_whole_without_disclosure(self):
        """#1865 AC1: 120文字以下は開閉なしで全文（ちょうど120文字も含む）。"""
        exact = "さ" * 119 + "。"
        self.assertEqual(120, len(exact))
        items = [_rf_item("rf-a"), _rf_item("rf-b", summary=exact), _rf_item("rf-c", summary="し" * 120)]
        section = self._section(_with_rf("OK", items))
        self.assertFalse(any(n["tag"] in ("details", "summary") for n in section))
        summaries = [n["text"] for n in section if n["cls"] == "risk-check-note"]
        self.assertEqual(["rf-a の合成要約", exact, "し" * 120], summaries)
        for item in self.run_core(_with_rf("OK", items), "9999")["researchFeed"]["items"]:
            self.assertIsNone(item["summaryRest"])
            self.assertEqual(item["summary"], item["summaryHead"])

    def test_long_summary_with_period_folds_after_last_period(self):
        """#1865 AC2: 「。」を含む長い要約は、先頭120文字の最後の「。」まで見せ、続きを閉じた開閉に入れる。"""
        text = self._long(with_period=True)
        self.assertGreater(len(text), 120)
        section = self._section(_with_rf("OK", [_rf_item("rf-a", summary=text)]))
        card = self._cards(section)[0]
        notes = [n for n in card if n["cls"] == "risk-check-note"]
        head, rest = notes[0]["text"], notes[1]["text"]
        self.assertEqual(text[:100], head)
        self.assertTrue(head.endswith("。"))
        self.assertFalse(head.endswith("…"))
        self.assertEqual(text, head + rest)
        details = [n for n in card if n["tag"] == "details"]
        self.assertEqual(1, len(details))
        self.assertFalse(details[0]["open"])
        self.assertEqual(["codex-disclosure", "risk-check-coverage-details"], details[0]["cls"].split())
        self.assertEqual(["要約の続きを読む"], [n["text"] for n in card if n["tag"] == "summary"])
        # 続きは開閉の本文（codex-disclosure__body）の中、冒頭は開閉の外。
        d = card.index(details[0])
        self.assertLess(card.index(notes[0]), d)
        self.assertEqual("codex-disclosure__body", card[card.index(notes[1]) - 1]["cls"])
        self.assertGreater(card.index(notes[1]), d)
        # 日付・リンクは開閉の後（開閉の中に入れない）。
        self.assertIn(rest, details[0]["text"])
        self.assertNotIn("原発表", details[0]["text"])
        self.assertNotIn("研究員の記録を開く", details[0]["text"])

    def test_long_summary_without_period_cuts_at_limit_with_ellipsis(self):
        """#1865 AC2: 「。」が無い長い要約は120文字で切り「…」を付ける。冒頭（「…」を除く）＋続き＝元の要約。"""
        text = self._long(with_period=False)
        view = self.run_core(_with_rf("OK", [_rf_item("rf-a", summary=text)]), "9999")["researchFeed"]
        item = view["items"][0]
        self.assertEqual(text[:120] + "…", item["summaryHead"])
        self.assertEqual(text[120:], item["summaryRest"])
        self.assertEqual(text, item["summaryHead"][:-1] + item["summaryRest"])
        self.assertEqual(text, item["summary"])
        section = self._section(_with_rf("OK", [_rf_item("rf-a", summary=text)]))
        details = [n for n in section if n["tag"] == "details"]
        self.assertEqual(1, len(details))
        self.assertFalse(details[0]["open"])

    def test_long_summary_period_only_after_limit_cuts_at_limit(self):
        """#1865: 「。」が先頭120文字の外にだけある場合も120文字で切る。サロゲートペアの文字を割らない。"""
        text = "😀" * 125 + "。" + "末尾"
        item = self.run_core(_with_rf("OK", [_rf_item("rf-a", summary=text)]), "9999")["researchFeed"]["items"][0]
        self.assertEqual("😀" * 120 + "…", item["summaryHead"])
        self.assertEqual("😀" * 5 + "。末尾", item["summaryRest"])

    def test_fold_keeps_other_cards_and_counts(self):
        """#1865 仕様3: 長い要約があっても、件数・根拠の数・他のカードは変わらない。"""
        items = [_rf_item("rf-a", summary=self._long(with_period=True)), _rf_item("rf-b")]
        index = _with_rf("OK", items)
        view = self.run_core(index, "9999")
        self.assertEqual("研究速報（レビュー前）（2件）", view["researchFeed"]["title"])
        base = self.run_core(_with_rf("NOT_PROVIDED"), "9999")
        view.pop("researchFeed"), base.pop("researchFeed")
        self.assertEqual(base, view)
        cards = self._cards(self._section(index))
        self.assertEqual(2, len(cards))
        self.assertEqual(1, sum(1 for n in cards[0] if n["tag"] == "details"))
        self.assertEqual(0, sum(1 for n in cards[1] if n["tag"] == "details"))

    def test_summary_is_text_not_html(self):
        payload = "<script>alert(1)</script><b>x</b>"
        section = self._section(_with_rf("OK", [_rf_item("rf-x", summary=payload)]))
        self.assertIn(payload, [n["text"] for n in section if n["cls"] == "risk-check-note"])
        self.assertFalse(any(n["tag"] in ("script", "b") for n in section))

    def test_section_comes_after_upcoming_and_counts_stay(self):
        with_feed = _with_rf("OK", [_rf_item("rf-a")])
        nodes = self.render_texts(with_feed, "9999")
        h3 = [n["text"] for n in nodes if n["tag"] == "h3"]
        upcoming = next(i for i, t in enumerate(h3) if t.startswith("次に決まること"))
        self.assertTrue(h3[upcoming + 1].startswith("研究速報（レビュー前）"), h3)
        self.assertEqual("織り込み", h3[upcoming + 2])
        # 速報は根拠に数えない: 速報の欄を除けば、速報なしと同じ表示。
        # 先頭（結果欄そのもの）は全体の文字を持つので除き、速報の欄の部分木（先行順で連続）を抜いて比べる。
        without = self.render_texts(_with_rf("NOT_PROVIDED"), "9999")
        start = next(i for i, n in enumerate(nodes) if "risk-check-research-feed" in n["cls"])
        end = start + len(self._section(with_feed))
        self.assertEqual([n["text"] for n in without[1:]], [n["text"] for n in nodes[1:start] + nodes[end:]])
        view = self.run_core(with_feed, "9999")
        base = self.run_core(_with_rf("NOT_PROVIDED"), "9999")
        view.pop("researchFeed"), base.pop("researchFeed")
        self.assertEqual(base, view)

    def test_security_not_in_index_shows_no_section(self):
        self.assertEqual("not_found", self.run_core(_with_rf("OK", [_rf_item("rf-a")]), "1234")["status"])
        self.assertEqual([], self._section(_with_rf("OK", [_rf_item("rf-a")]), "1234"))


# ---------------------------------------------------------------- #1877 研究速報だけがある銘柄（合成データのみ）

def _feed_only_index(items=None, *, name=None, feed_only=True, status: str = "OK") -> dict:
    """研究速報だけがある 7777 を足した合成 index（9999 には速報なし）。"""
    index = _with_rf(status, [], code="9999")
    index["securities"]["7777"] = {
        "security_code": "7777", "name": name, "direct": [], "indirect": [], "upcoming": [], "relations": [],
        "coverage": copy.deepcopy(INDEX["securities"]["285A"]["coverage"]),
        "research_scope": {"relations": {"status": "NOT_CURATED", "count": 0, "source_status": "OK"},
                           "direct_by_source": {}, "feed_only": feed_only},
        "hypotheses": [], "discovery_records": [],
        "research_feed": (list(items if items is not None else [_rf_item("rf-a"), _rf_item("rf-b")])
                          if status == "OK" else None),
    }
    return index


@unittest.skipUnless(NODE, "node is required to execute the page logic")
class FeedOnlySecurityTest(unittest.TestCase):
    """#1877: 研究速報だけがある銘柄も検索で選べ、先頭の1行で状態を言い切る（速報は根拠に数えない）。"""

    run_core = CoreLogicTest.run_core
    run_js = CoreLogicTest.run_js
    render_texts = CoreLogicTest.render_texts

    def test_first_line_and_heading_for_a_feed_only_security(self):
        view = self.run_core(_feed_only_index(), "7777")
        self.assertEqual("found", view["status"])
        self.assertEqual("研究速報が 2件あります。ほかの情報源の材料はまだ集めていません ↓", view["feedOnlyNotice"])
        self.assertEqual("銘柄コード 7777（名前は未登録）", view["feedOnlyHeading"])
        nodes = self.render_texts(_feed_only_index(), "7777")
        self.assertIn("銘柄コード 7777（名前は未登録）", [n["text"] for n in nodes if n["tag"] == "h2"])
        line = "研究速報が 2件あります。ほかの情報源の材料はまだ集めていません ↓"
        # ⭐️ミナ Design Gate 6537987602: 見出しのカードの中、見出し・基準日の直下（「別の銘柄を調べる」の上）に
        # 太字の普通の段落として置く。根拠の内訳の段落は出さず、注意の枠にもしない。
        card = next(i for i, n in enumerate(nodes) if n["cls"] == "codex-summary-card")
        tags = [(n["tag"], n["text"]) for n in nodes[card + 1:card + 6]]
        self.assertEqual("h2", tags[0][0])
        self.assertTrue(tags[1][1].startswith("根拠データの基準日: "))
        self.assertEqual([("p", line), ("strong", line)], tags[2:4])
        self.assertEqual(("p", "別の銘柄を調べる"), tags[4])
        prefix = brc.TEXT["summary_breakdown"].split("{items}")[0]
        self.assertFalse(any(n["text"].startswith(prefix) for n in nodes), "根拠の内訳の段落は出さない")
        self.assertFalse(any(n["cls"] == "codex-alert" and n["text"] == line for n in nodes))
        self.assertEqual(1, sum(1 for n in nodes if n["tag"] == "strong" and n["text"] == line))
        # カードのすぐ後の最初の section が、既存の研究速報の欄（1つだけ）。
        sections = [i for i, n in enumerate(nodes) if n["tag"] == "section"]
        feed = [i for i in sections if "risk-check-research-feed" in nodes[i]["cls"]]
        self.assertEqual(1, len(feed))
        self.assertEqual(feed[0], sections[0])
        self.assertTrue(nodes[feed[0]]["text"].startswith("研究速報（レビュー前）（2件）"))

    def test_normal_security_keeps_the_breakdown_and_has_no_feed_only_line(self):
        # 根拠の内訳が出る形の銘柄（direct_by_source あり）で、feed_only の印だけを変えて比べる。
        prefix = brc.TEXT["summary_breakdown"].split("{items}")[0]
        for mark, shown in ((False, True), (True, False)):
            index = _feed_only_index(feed_only=mark)
            index["securities"]["7777"]["research_scope"]["direct_by_source"] = {
                "news_theme": {"count": 0, "source_status": "OK"}}
            texts = [n["text"] for n in self.render_texts(index, "7777") if n["tag"] == "p"]
            with self.subTest(feed_only=mark):
                self.assertEqual(shown, any(t.startswith(prefix) for t in texts))
                self.assertEqual(not shown, any("ほかの情報源の材料はまだ集めていません" in t for t in texts))
        nodes = self.render_texts(_feed_only_index(), "9999")
        self.assertFalse(any("ほかの情報源の材料はまだ集めていません" in n["text"] for n in nodes))

    def test_a_name_is_kept_when_the_index_has_one(self):
        view = self.run_core(_feed_only_index(name="合成名"), "7777")
        self.assertIsNone(view["feedOnlyHeading"])
        self.assertEqual("合成名", view["name"])
        self.assertIsNotNone(view["feedOnlyNotice"])

    def test_summary_with_script_is_text(self):
        item = _rf_item("rf-x", summary="<script>alert(1)</script> の合成要約")
        nodes = self.render_texts(_feed_only_index([item]), "7777")
        self.assertIn("<script>alert(1)</script> の合成要約", [n["text"] for n in nodes if n["tag"] == "p"])

    def test_not_feed_only_when_the_mark_or_the_state_says_otherwise(self):
        cases = {
            "mark false": _feed_only_index(feed_only=False),
            "no flash": _feed_only_index([]),
            "not readable": _feed_only_index(status="UNAVAILABLE"),
        }
        old = _feed_only_index()
        del old["securities"]["7777"]["research_scope"]["feed_only"]  # 古い index
        cases["old index"] = old
        evidence = _feed_only_index()
        evidence["securities"]["7777"]["direct"] = copy.deepcopy(INDEX["securities"]["9999"]["direct"])
        cases["has evidence"] = evidence
        for label, index in cases.items():
            with self.subTest(label):
                view = self.run_core(index, "7777")
                self.assertIsNone(view["feedOnlyNotice"])
                self.assertIsNone(view["feedOnlyHeading"])
        # 速報のある普通の銘柄（feed_only=false）は今までどおり、研究速報の欄は織り込みの手前。
        normal = self.run_core(_with_rf("OK", [_rf_item("rf-a")]), "9999")
        self.assertIsNone(normal["feedOnlyNotice"])

    def test_page_is_unchanged_for_securities_that_are_not_feed_only(self):
        index = _with_rf("OK", [_rf_item("rf-a")])
        with_feed_only = _feed_only_index()
        with_feed_only["securities"]["9999"]["research_feed"] = [_rf_item("rf-a")]
        for code in ("9999", "285A"):
            with self.subTest(code):
                self.assertEqual(self.render_texts(index, code), self.render_texts(with_feed_only, code))

    def test_known_list_keeps_feed_only_out_of_evidence(self):
        groups = self.run_js("core.knownGroups(" + json.dumps(_feed_only_index(), ensure_ascii=False) + ")")
        self.assertEqual(["285A", "9999"], [row["code"] for row in groups["evidence"]])
        self.assertEqual(["7777"], [row["code"] for row in groups["feed"]])
        self.assertEqual("研究速報のみ・根拠未収録（1件）", groups["feedTitle"])
        self.assertEqual("根拠未収録（1件）", groups["feedTitleTail"])
        none = self.run_js("core.knownGroups(" + json.dumps(_with_rf("OK"), ensure_ascii=False) + ")")
        self.assertEqual(([], None), (none["feed"], none["feedTitle"]))
        page = brc.page_content("2026-12-09")
        self.assertIn('id="risk-check-known-feed-group"', page)
        self.assertIn("config.text.known_feed_only", brc.SCRIPT)

    def test_index_builder_output_is_read_as_feed_only(self):
        """index の生成側（scripts/risk_check/build_security_risk_index.py）の実際の出力を画面が読む（合成ファイルのみ）。"""
        sys.path.insert(0, str(ROOT))
        try:
            from scripts.risk_check import build_security_risk_index as bsri
        finally:
            sys.path.remove(str(ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "read-model.json"
            model.write_text(json.dumps({
                "schema": "research-feed-read-model-v1", "generated_at": "2026-12-09T10:00:00+09:00",
                "items": [{**_rf_item("rf-a"), "tickers": ["7777", "NVDA"], "theme": "t", "author": "a"}],
            }, ensure_ascii=False), encoding="utf-8")
            index = bsri.build_index(Path(tmp), bsri.date(2026, 12, 9), model)
        self.assertTrue(index["securities"]["7777"]["research_scope"]["feed_only"])
        self.assertEqual(1, index["research_feed_source"]["skipped_tickers"])
        view = self.run_core(index, "7777")
        self.assertEqual("研究速報が 1件あります。ほかの情報源の材料はまだ集めていません ↓", view["feedOnlyNotice"])
        self.assertEqual("銘柄コード 7777（名前は未登録）", view["feedOnlyHeading"])


# ---------------------------------------------------------------- #1995 会社 IR の決算予定の確認結果（合成データのみ）

def _earnings_row(check: dict | None = None, **over) -> dict:
    row = {"status": "STALE", "path": "data/events/sources/earnings.json", "last_updated": "2026-12-11",
           "note": "最終更新が 7 日より前", "coverage_confirmed": False, "security_confirmed": False}
    row.update(over)
    if check is not None:
        row["security_check"] = check
    return row


def _sc(result: str, note=None, url: str = "https://example.com/ir/calendar",
        checked_at: str = "2027-01-04T08:34:00Z") -> dict:
    return {"result": result, "checked_at": checked_at, "source_url": url, "note": note}


def _earnings_check(view: dict) -> dict | None:
    """#1997（❤️レイ P3-2）: 確認の1行の並び（emptyUpcomingChecks）のうち、決算（events:earnings）の1行（無ければ None）。"""
    lines = [line for line in view.get("emptyUpcomingChecks", []) if line.get("key") == "events:earnings"]
    return lines[0] if lines else None


def _zero_with_check(check: dict | None) -> dict:
    index = copy.deepcopy(INDEX)
    sec = index["securities"]["285A"]
    sec["upcoming"] = []
    sec["coverage"]["events:earnings"] = _earnings_row(check)
    return index


def _check_only_index(check: dict | None = None, *, name=None, mark=True) -> dict:
    """決算予定の確認の記録だけがある 6524 を足した合成 index。"""
    index = copy.deepcopy(INDEX)
    coverage = copy.deepcopy(INDEX["securities"]["285A"]["coverage"])
    coverage["events:earnings"] = _earnings_row(check if check is not None else _sc("DATE_NOT_POSTED", "2月予定・日は未掲載"))
    index["securities"]["6524"] = {
        "security_code": "6524", "name": name, "direct": [], "indirect": [], "upcoming": [], "relations": [],
        "coverage": coverage,
        "research_scope": {"relations": {"status": "NOT_CURATED", "count": 0, "source_status": "OK"},
                           "direct_by_source": {}, "feed_only": False, "check_only": mark},
        "hypotheses": [], "discovery_records": [],
    }
    return index


@unittest.skipUnless(NODE, "node is required to execute the page logic")
class SecurityCheckDisplayTest(unittest.TestCase):
    """#1995: 「次に決まること」0件の枠で会社 IR の確認結果を先に言い切り、確認の記録だけの銘柄も選べる。"""

    run_core = CoreLogicTest.run_core
    run_js = CoreLogicTest.run_js
    render_texts = CoreLogicTest.render_texts

    EXPECTED = {
        "DATE_NOT_POSTED": ("決算の次の日付は、会社 IR にまだ載っていません（2027-01-04 17:34 JST に確認・出典）。", "出典"),
        "UNREACHABLE": ("決算の次の日付は、会社 IR を開けず確かめられていません（2027-01-04 17:34 JST に試行・開こうとしたページ）。",
                        "開こうとしたページ"),
        "DATE_POSTED": ("会社 IR には日付が載っています（2027-01-04 17:34 JST に確認・出典）が、この画面の予定にはまだ届いていません。",
                        "出典"),
    }

    def test_each_result_comes_first_in_the_zero_box_with_a_link(self):
        for result, (line, link_text) in self.EXPECTED.items():
            with self.subTest(result):
                index = _zero_with_check(_sc(result))
                self.assertEqual(line, _earnings_check(self.run_core(index, "285A"))["text"])
                nodes = self.render_texts(index, "285A")
                start = next(i for i, n in enumerate(nodes) if n["tag"] == "h3" and n["text"].startswith("次に決まること"))
                box = next(i for i in range(start, len(nodes)) if nodes[i]["cls"] == "codex-alert")
                paragraphs = [n for n in nodes[box + 1:box + 20] if n["tag"] == "p"]
                # 枠の「0件」の直下にこの1行、その後に「予定は見つかっていません」、その後に情報源の行。
                self.assertEqual(("strong", "0件"), (nodes[box + 1]["tag"], nodes[box + 1]["text"]))
                self.assertEqual(line, paragraphs[0]["text"])
                self.assertEqual("risk-check-security-check", paragraphs[0]["cls"])
                self.assertEqual(brc.TEXT["no_upcoming"], paragraphs[1]["text"])
                # #1997（⭐️ミナ D-P3-2）: 確認の1行があるときは「未確認」と言わず、何が無いのかを言う。
                self.assertTrue(paragraphs[2]["text"].startswith(brc.TEXT["upcoming_source_security_missing"]),
                                paragraphs[2]["text"])
                self.assertNotIn("未確認", paragraphs[2]["text"])
                self.assertEqual("risk-check-note", paragraphs[2]["cls"])
                anchors = [n for n in nodes[box:box + 20] if n["tag"] == "a"]
                self.assertEqual([("https://example.com/ir/calendar", link_text)],
                                 [(a["href"], a["text"]) for a in anchors])

    def test_without_a_check_the_output_is_unchanged(self):
        base = copy.deepcopy(INDEX)
        base["securities"]["285A"]["upcoming"] = []
        base["securities"]["285A"]["coverage"]["events:earnings"] = _earnings_row()
        without = self.render_texts(base, "285A")
        self.assertEqual(without, self.render_texts(_zero_with_check(None), "285A"))
        self.assertIsNone(_earnings_check(self.run_core(base, "285A")))
        self.assertFalse([n for n in without if n["cls"] == "risk-check-security-check"])
        # 結果が3つのどれでもない・形が違うときも今までどおり（行を出さない）。
        for bad in (_sc("NO_EVENT"), "DATE_NOT_POSTED", {"result": None}):
            with self.subTest(bad=bad):
                self.assertEqual(without, self.render_texts(_zero_with_check(bad), "285A"))
        # 既存の index（INDEX そのもの）の全銘柄の表示は変わらない。
        for code in INDEX["securities"]:
            with self.subTest(code=code):
                self.assertIsNone(_earnings_check(self.run_core(INDEX, code)))

    def test_one_or_more_upcoming_shows_no_check_line(self):
        index = copy.deepcopy(INDEX)
        index["securities"]["9999"]["coverage"]["events:earnings"] = _earnings_row(_sc("DATE_NOT_POSTED"))
        self.assertIsNone(_earnings_check(self.run_core(index, "9999")))
        self.assertFalse([n for n in self.render_texts(index, "9999") if n["cls"] == "risk-check-security-check"])

    def test_note_and_url_are_text_and_only_https_is_a_link(self):
        index = _zero_with_check(_sc("DATE_NOT_POSTED", note="<script>alert(1)</script> 2月予定"))
        nodes = self.render_texts(index, "285A")
        line = next(n for n in nodes if n["cls"] == "risk-check-security-check")
        self.assertTrue(line["text"].endswith("。補足: <script>alert(1)</script> 2月予定"), line["text"])
        self.assertFalse([n for n in nodes if n["tag"] == "script"])
        for url in ("http://example.com/ir", "javascript:alert(1)", "https://example.com/a b", None):
            with self.subTest(url=url):
                nodes = self.render_texts(_zero_with_check(_sc("DATE_NOT_POSTED", url=url)), "285A")
                line = next(n for n in nodes if n["cls"] == "risk-check-security-check")
                self.assertIn("に確認・出典不明）", line["text"])
                self.assertFalse([n for n in nodes if n["tag"] == "a" and n["text"] in ("出典", "出典不明")])
        # 文言に {source} が無いとき（差し替え）も文字が欠けず、文言そのまま（リンクなし）で出る（Amazon Q 5121272926）。
        view = self.run_core(_zero_with_check(_sc("DATE_NOT_POSTED", note="2月予定")), "285A",
                             text={"sc_date_not_posted": "会社 IR に未掲載（{at} に確認）。"})
        line = _earnings_check(view)
        self.assertEqual("会社 IR に未掲載（2027-01-04 17:34 JST に確認）。補足: 2月予定", line["text"])
        self.assertFalse([part for part in line["parts"] if part.get("href")])
        # 時刻が読めないときは書かれたまま、無いときは「時刻不明」。
        view = self.run_core(_zero_with_check(_sc("UNREACHABLE", checked_at="")), "285A")
        self.assertIn("（時刻不明 に試行・", _earnings_check(view)["text"])

    def test_check_only_first_line_heading_and_upcoming_right_below(self):
        view = self.run_core(_check_only_index(), "6524")
        self.assertEqual("found", view["status"])
        line = "決算予定を確かめた記録だけがあります。ほかの情報源の材料はまだ集めていません ↓"
        self.assertEqual(line, view["checkOnlyNotice"])
        self.assertEqual("銘柄コード 6524（名前は未登録）", view["checkOnlyHeading"])
        self.assertIsNone(view["feedOnlyNotice"])
        nodes = self.render_texts(_check_only_index(), "6524")
        card = next(i for i, n in enumerate(nodes) if n["cls"] == "codex-summary-card")
        tags = [(n["tag"], n["text"]) for n in nodes[card + 1:card + 6]]
        self.assertEqual(("h2", "銘柄コード 6524（名前は未登録）"), tags[0])
        self.assertTrue(tags[1][1].startswith("根拠データの基準日: "))
        self.assertEqual([("p", line), ("strong", line)], tags[2:4])
        self.assertEqual(("p", "別の銘柄を調べる"), tags[4])
        prefix = brc.TEXT["summary_breakdown"].split("{items}")[0]
        self.assertFalse(any(n["text"].startswith(prefix) for n in nodes), "根拠の内訳の段落は出さない")
        # カードのすぐ後の最初の section が「次に決まること」（1つだけ）で、確認結果の1行を持つ。
        sections = [i for i, n in enumerate(nodes) if n["tag"] == "section"]
        upcoming = [i for i in sections if nodes[i + 1]["text"].startswith("次に決まること")]
        self.assertEqual([sections[0]], upcoming)
        self.assertIn("決算の次の日付は、会社 IR にまだ載っていません（2027-01-04 17:34 JST に確認・出典）。補足: 2月予定・日は未掲載",
                      nodes[sections[0]]["text"])
        h3 = [n["text"] for n in nodes if n["tag"] == "h3"]
        self.assertEqual("織り込み", h3[-1])

    def test_a_name_is_kept_when_the_index_has_one(self):
        view = self.run_core(_check_only_index(name="合成名"), "6524")
        self.assertIsNone(view["checkOnlyHeading"])
        self.assertEqual("合成名", view["name"])
        self.assertIsNotNone(view["checkOnlyNotice"])

    def test_not_check_only_when_the_mark_or_the_data_says_otherwise(self):
        cases = {"mark false": _check_only_index(mark=False)}
        old = _check_only_index()
        del old["securities"]["6524"]["research_scope"]["check_only"]
        cases["old index"] = old
        evidence = _check_only_index()
        evidence["securities"]["6524"]["direct"] = copy.deepcopy(INDEX["securities"]["9999"]["direct"])
        cases["has evidence"] = evidence
        flashes = _check_only_index()
        flashes["securities"]["6524"]["research_feed"] = [_rf_item("rf-a")]
        cases["has a flash"] = flashes
        for label, index in cases.items():
            with self.subTest(label):
                view = self.run_core(index, "6524")
                self.assertIsNone(view["checkOnlyNotice"])
                self.assertIsNone(view["checkOnlyHeading"])

    def test_page_is_unchanged_for_securities_that_are_not_check_only(self):
        with_check_only = _check_only_index()
        for code in INDEX["securities"]:
            with self.subTest(code):
                self.assertEqual(self.render_texts(INDEX, code), self.render_texts(with_check_only, code))

    def test_known_list_keeps_check_only_out_of_evidence(self):
        groups = self.run_js("core.knownGroups(" + json.dumps(_check_only_index(), ensure_ascii=False) + ")")
        self.assertNotIn("6524", [row["code"] for row in groups["evidence"]])
        self.assertEqual(["6524"], [row["code"] for row in groups["checked"]])
        self.assertTrue(groups["checked"][0]["checkOnly"])
        self.assertEqual("予定の確認のみ・根拠未収録（1件）", groups["checkTitle"])
        self.assertEqual("根拠未収録（1件）", groups["checkTitleTail"])
        none = self.run_js("core.knownGroups(" + json.dumps(INDEX, ensure_ascii=False) + ")")
        self.assertEqual(([], None), (none["checked"], none["checkTitle"]))
        page = brc.page_content("2026-12-09")
        self.assertIn('id="risk-check-known-check-group"', page)
        self.assertIn("config.text.known_check_only", brc.SCRIPT)
        self.assertEqual("（決算予定の確認のみ）", brc.TEXT["known_check_only"])

    def test_check_only_from_another_event_source_stays_out_of_evidence(self):
        """❤️レイ P2-1: 決算以外（events:economic）の確認だけで足された銘柄も「根拠あり」に混ぜない。"""
        sys.path.insert(0, str(ROOT))
        try:
            from scripts.risk_check import build_security_risk_index as bsri
        finally:
            sys.path.remove(str(ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            events = Path(tmp) / bsri.EVENTS_DIR
            events.mkdir(parents=True)
            (events / "economic.json").write_text(json.dumps({
                "as_of": "2026-12-09", "events": [],
                "security_checks": [{"code": "6524", "result": "DATE_NOT_POSTED",
                                     "checked_at": "2026-12-09T17:34:00+09:00",
                                     "source_url": "https://example.com/6524/ir"}],
            }, ensure_ascii=False), encoding="utf-8")
            index = bsri.build_index(Path(tmp), bsri.date(2026, 12, 9))
        self.assertTrue(index["securities"]["6524"]["research_scope"]["check_only"])
        self.assertIn("security_check", index["securities"]["6524"]["coverage"]["events:economic"])
        view = self.run_core(index, "6524")
        self.assertEqual(brc.TEXT["sc_only_title_other"], view["checkOnlyNotice"])
        self.assertEqual("銘柄コード 6524（名前は未登録）", view["checkOnlyHeading"])
        self.assertIsNone(_earnings_check(view))  # 決算の確認結果の1行は無い（#1997 で決算以外は別の並びに出す）
        groups = self.run_js("core.knownGroups(" + json.dumps(index, ensure_ascii=False) + ")")
        self.assertEqual([], groups["evidence"])
        self.assertEqual(["6524"], [row["code"] for row in groups["checked"]])
        self.assertFalse(groups["checked"][0]["checkEarnings"])
        # 決算の確認が使えない形（不明な result）でも印があれば同じ扱い。
        view = self.run_core(_check_only_index(_sc("NO_EVENT")), "6524")
        self.assertEqual(brc.TEXT["sc_only_title_other"], view["checkOnlyNotice"])
        nodes = self.render_texts(index, "6524")
        self.assertIn("銘柄コード 6524（名前は未登録）", [n["text"] for n in nodes if n["tag"] == "h2"])

    def test_index_builder_output_is_read_as_check_only(self):
        """index の生成側の実際の出力を画面が読む（合成ファイルのみ。6524 DATE_NOT_POSTED の1行）。"""
        sys.path.insert(0, str(ROOT))
        try:
            from scripts.risk_check import build_security_risk_index as bsri
        finally:
            sys.path.remove(str(ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            events = Path(tmp) / bsri.EVENTS_DIR
            events.mkdir(parents=True)
            (events / "earnings.json").write_text(json.dumps({
                "as_of": "2026-12-09", "events": [],
                "security_checks": [{"code": "6524", "result": "DATE_NOT_POSTED",
                                     "checked_at": "2026-12-09T17:34:00+09:00",
                                     "source_url": "https://example.com/6524/ir", "note": "2月予定・日は未掲載"}],
            }, ensure_ascii=False), encoding="utf-8")
            index = bsri.build_index(Path(tmp), bsri.date(2026, 12, 9))
        self.assertTrue(index["securities"]["6524"]["research_scope"]["check_only"])
        view = self.run_core(index, "6524")
        self.assertEqual(brc.TEXT["sc_only_title"], view["checkOnlyNotice"])
        self.assertEqual("銘柄コード 6524（名前は未登録）", view["checkOnlyHeading"])
        self.assertEqual("決算の次の日付は、会社 IR にまだ載っていません（2026-12-09 17:34 JST に確認・出典）。補足: 2月予定・日は未掲載",
                         _earnings_check(view)["text"])


def _other_check_index(check: dict | None, key: str = "events:economic", *, earnings=None) -> dict:
    """#1997: 決算以外の予定の情報源（既定 events:economic）にだけ security_check がある 9984 を足した合成 index。"""
    index = copy.deepcopy(INDEX)
    coverage = copy.deepcopy(INDEX["securities"]["285A"]["coverage"])
    coverage["events:earnings"] = _earnings_row(earnings)
    row = {"status": "OK", "path": "data/events/sources/economic.json", "last_updated": "2027-01-04",
           "coverage_confirmed": True}
    if check is not None:
        row["security_check"] = check
    coverage[key] = row
    index["securities"]["9984"] = {
        "security_code": "9984", "name": None, "direct": [], "indirect": [], "upcoming": [], "relations": [],
        "coverage": coverage,
        "research_scope": {"relations": {"status": "NOT_CURATED", "count": 0, "source_status": "OK"},
                           "direct_by_source": {}, "feed_only": False, "check_only": True},
        "hypotheses": [], "discovery_records": [],
    }
    return index


@unittest.skipUnless(NODE, "node is required to execute the page logic")
class OtherSourceCheckDisplayTest(unittest.TestCase):
    """#1997（⭐️ミナ D-P2-1・D-P3-1・D-P3-2）: 決算以外の予定の情報源の確認結果も「次に決まること」0件の枠に1行で出す。"""

    run_core = CoreLogicTest.run_core
    render_texts = CoreLogicTest.render_texts

    EXPECTED = {
        "DATE_NOT_POSTED": "経済指標の予定: この銘柄の次の日付は、確認先にまだ載っていません（2027-01-04 17:34 JST に確認・出典）。",
        "UNREACHABLE": "経済指標の予定: この銘柄の次の日付は、確認先を開けず確かめられていません（2027-01-04 17:34 JST に試行・開こうとしたページ）。",
        "DATE_POSTED": "経済指標の予定: 確認先には日付が載っています（2027-01-04 17:34 JST に確認・出典）が、この画面の予定にはまだ届いていません。",
    }

    def _box(self, nodes):
        start = next(i for i, n in enumerate(nodes) if n["tag"] == "h3" and n["text"].startswith("次に決まること"))
        box = next(i for i in range(start, len(nodes)) if nodes[i]["cls"] == "codex-alert")
        end = next((i for i in range(box + 1, len(nodes)) if nodes[i]["tag"] in ("section", "h3")), len(nodes))
        return nodes[box:end]

    def test_the_arrow_points_at_the_check_line_for_each_result(self):
        for result, line in self.EXPECTED.items():
            with self.subTest(result):
                index = _other_check_index(_sc(result, url="https://example.com/9984/ir"))
                view = self.run_core(index, "9984")
                self.assertEqual(brc.TEXT["sc_only_title_other"], view["checkOnlyNotice"])
                self.assertIsNone(_earnings_check(view))
                self.assertEqual([line], [c["text"] for c in view["emptyUpcomingChecks"]])
                nodes = self.render_texts(index, "9984")
                # 先頭の1行の「↓」のすぐ下（カードの直後の最初の section）が「次に決まること」で、答えの1行を持つ。
                sections = [i for i, n in enumerate(nodes) if n["tag"] == "section"]
                self.assertTrue(nodes[sections[0] + 1]["text"].startswith("次に決まること（0件）"))
                box = self._box(nodes[sections[0]:])
                paragraphs = [n for n in box if n["tag"] == "p"]
                self.assertEqual(("strong", "0件"), (box[1]["tag"], box[1]["text"]))
                self.assertEqual(line, paragraphs[0]["text"])
                self.assertEqual("risk-check-security-check", paragraphs[0]["cls"])
                self.assertEqual(brc.TEXT["no_upcoming"], paragraphs[1]["text"])
                link_text = "開こうとしたページ" if result == "UNREACHABLE" else "出典"
                self.assertEqual([("https://example.com/9984/ir", link_text)],
                                 [(a["href"], a["text"]) for a in box if a["tag"] == "a"])

    def test_earnings_line_comes_first_and_keeps_its_wording(self):
        index = _other_check_index(_sc("DATE_NOT_POSTED"), earnings=_sc("UNREACHABLE"))
        view = self.run_core(index, "9984")
        earnings = SecurityCheckDisplayTest.EXPECTED["UNREACHABLE"][0]
        self.assertEqual(earnings, _earnings_check(view)["text"])
        self.assertEqual([earnings, self.EXPECTED["DATE_NOT_POSTED"]], [c["text"] for c in view["emptyUpcomingChecks"]])
        self.assertEqual(brc.TEXT["sc_only_title"], view["checkOnlyNotice"])
        paragraphs = [n for n in self._box(self.render_texts(index, "9984")) if n["tag"] == "p"]
        self.assertEqual([earnings, self.EXPECTED["DATE_NOT_POSTED"]], [p["text"] for p in paragraphs[:2]])
        self.assertEqual(["risk-check-security-check"] * 2, [p["cls"] for p in paragraphs[:2]])

    def _notes(self, index):
        return [n["text"] for n in self._box(self.render_texts(index, "9984")) if n["cls"] == "risk-check-note"]

    def test_only_a_source_with_its_own_check_line_drops_unconfirmed(self):
        """⭐️ミナ D-P2-1（6589367622）・❤️レイ P3-1: 確かめていない情報源の行からは「未確認」を消さない。"""
        missing = brc.TEXT["upcoming_source_security_missing"]
        unconfirmed = brc.TEXT["upcoming_source_security_unconfirmed"]
        earnings_head = "決算の予定（🌅アサヒ）の情報源: "
        # 9984 型: 経済指標だけ確認、決算は未確認 → 決算の行は「未確認」のまま。
        notes = self._notes(_other_check_index(_sc("DATE_NOT_POSTED")))
        self.assertTrue(notes)
        self.assertTrue(notes[0].startswith(unconfirmed + earnings_head), notes[0])
        self.assertFalse([n for n in notes if missing in n])
        # 確認した情報源（経済指標）の行が出るときは、その行だけ言い分ける。決算の行は「未確認」のまま。
        index = _other_check_index(_sc("DATE_NOT_POSTED"))
        index["securities"]["9984"]["coverage"]["events:economic"].update(
            {"status": "STALE", "coverage_confirmed": False, "security_confirmed": False})
        notes = self._notes(index)
        self.assertEqual(2, len(notes), notes)
        self.assertTrue(notes[0].startswith(unconfirmed + earnings_head), notes[0])
        self.assertTrue(notes[1].startswith(missing + "経済指標の予定の情報源: "), notes[1])
        # 6524 型: 決算も確認 → 決算の行は何が無いのかを言う（「未確認」なし）。
        notes = self._notes(_other_check_index(_sc("DATE_NOT_POSTED"), earnings=_sc("DATE_NOT_POSTED")))
        self.assertTrue(notes[0].startswith(missing + earnings_head), notes[0])
        self.assertFalse([n for n in notes if "未確認" in n])
        # 確認の1行が無いとき（結果が3つのどれでもない・キーが無い）は従来どおり。
        for check in (None, _sc("NO_EVENT")):
            with self.subTest(check=check):
                view = self.run_core(_other_check_index(check), "9984")
                self.assertEqual([], view["emptyUpcomingChecks"])
                self.assertTrue(view["emptyUpcomingSources"][0].startswith(unconfirmed))

    def test_other_source_note_and_url_are_text_and_only_https_is_a_link(self):
        index = _other_check_index(_sc("DATE_NOT_POSTED", note="<b>x</b>", url="javascript:alert(1)"))
        box = self._box(self.render_texts(index, "9984"))
        line = next(n for n in box if n["cls"] == "risk-check-security-check")
        self.assertIn("に確認・出典不明）。補足: <b>x</b>", line["text"])
        self.assertFalse([n for n in box if n["tag"] in ("a", "b")])

    def test_one_or_more_upcoming_shows_no_other_check_line(self):
        index = copy.deepcopy(INDEX)
        index["securities"]["9999"]["coverage"]["events:economic"] = {"status": "OK", "security_check": _sc("DATE_NOT_POSTED")}
        self.assertEqual([], self.run_core(index, "9999")["emptyUpcomingChecks"])

    def test_existing_securities_render_unchanged(self):
        with_other = _other_check_index(_sc("DATE_NOT_POSTED"))
        for code in INDEX["securities"]:
            with self.subTest(code):
                self.assertEqual(self.render_texts(INDEX, code), self.render_texts(with_other, code))
                self.assertEqual([], self.run_core(INDEX, code)["emptyUpcomingChecks"])

    def test_check_line_uses_the_existing_body_color(self):
        self.assertIn(".codex-alert .risk-check-security-check {", brc.STYLE)
        rule = brc.STYLE.split(".codex-alert .risk-check-security-check {", 1)[1].split("}", 1)[0]
        self.assertIn("color: var(--codex-text-primary)", rule)
        css = (HERE / "design-system.css").read_text(encoding="utf-8")
        self.assertIn("--codex-text-primary:", css)
        self.assertIn(".codex-alert p { margin: 0; color: var(--codex-text-muted); }", css)


class ResearchFeedWorkflowTest(unittest.TestCase):
    """#1860 仕様5: 研究速報の step を index の生成より前に置き、同じ read model を渡す（step の順番と引数1つだけ）。"""

    def test_research_feed_is_published_before_the_index_and_passed_to_it(self):
        workflow = (ROOT / ".github" / "workflows" / "publish-site.yml").read_text(encoding="utf-8")
        read_model = '"${RUNNER_TEMP}/research-feed/read-model.json"'
        fetch = workflow.index("python3 scripts/research_feed_fetch.py")
        generate = workflow.index("python3 -m scripts.risk_check.build_security_risk_index")
        self.assertLess(fetch, generate)
        self.assertIn("--output " + read_model, workflow[fetch:generate])
        line = workflow[generate:workflow.index("\n", generate)]
        self.assertTrue(line.endswith("--research-feed " + read_model), line)
        self.assertEqual(1, workflow.count("--research-feed "))
        self.assertEqual(1, workflow.count("- name: Publish research feed"))


if __name__ == "__main__":
    unittest.main()
