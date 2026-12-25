from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cockpit_focus_read_model import build_cockpit_focus_read_model  # noqa: E402
from scripts.morning_dataset.providers.watchlist import (
    REASON_CANDIDATE,
    REASON_HOLDING,
    REASON_MARGIN,
    REASON_OWNER_PICK,
    DerivedWatchlistProvider,
)

MODULE_PATH = ROOT / ".github" / "pages" / "enrich_home_focus.py"
CSS_PATH = ROOT / "assets" / "images" / "home-os-map.css"
SPEC = importlib.util.spec_from_file_location("home_focus", MODULE_PATH)
assert SPEC and SPEC.loader
home_focus = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = home_focus
SPEC.loader.exec_module(home_focus)


class HomeTodayFocusTest(unittest.TestCase):
    def dataset(self, status="OK"):
        return {
            "as_of": "2026-11-30",
            "source_status": [{"name": "watchlist", "status": status, "as_of": "2026-08-12"}],
            "watchlist": {
                "items": [
                    {"text": "ダイヘンの次決算を確認", "reason": "受注から利益への転換を見る", "priority": None},
                    {"text": "富士電機の受注を確認", "reason": "DC電源需要を見る", "priority": None},
                    {"text": "SWCCの増産効果を確認", "reason": "海外通信ケーブルを見る", "priority": None},
                    {"text": "4件目", "reason": "表示上限外", "priority": None},
                ]
            },
        }

    def test_projection_preserves_source_order_and_caps_at_three(self):
        projection = home_focus.project_today_focus(self.dataset())
        self.assertEqual([row["text"] for row in projection["items"]], [
            "ダイヘンの次決算を確認", "富士電機の受注を確認", "SWCCの増産効果を確認"
        ])
        self.assertEqual(projection["status"], "OK")

    def test_stale_is_visible_and_not_promoted_to_current(self):
        rendered = home_focus.render_today_focus(self.dataset("STALE"))
        self.assertIn("情報が古い / STALE", rendered)
        self.assertIn("STALEを現在の優先順位へ昇格せず", rendered)
        self.assertIn("ダイヘンの次決算を確認", rendered)
        self.assertNotIn("4件目", rendered)

    def test_missing_fails_closed(self):
        rendered = home_focus.render_today_focus(None)
        self.assertIn("取得できません / MISSING", rendered)
        self.assertIn("Morning Datasetを取得できません", rendered)

    def test_focus_actions_have_contextual_accessible_names(self):
        rendered = home_focus.render_today_focus(self.dataset())
        self.assertIn('aria-label="ダイヘンの次決算を確認の根拠をMorning Datasetで確認する"', rendered)
        self.assertIn('aria-label="富士電機の受注を確認の根拠をMorning Datasetで確認する"', rendered)
        self.assertIn('aria-label="SWCCの増産効果を確認の根拠をMorning Datasetで確認する"', rendered)

    def test_mobile_focus_is_single_column_tap_safe_and_no_horizontal_scroll(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        self.assertIn(".home-today-focus-grid", css)
        mobile = css.split("@media (max-width: 640px)", 1)[1]
        self.assertIn(".home-today-focus-grid", mobile)
        self.assertIn("grid-template-columns: 1fr", mobile)
        self.assertIn("min-height: 2.75rem", mobile)
        self.assertNotIn("overflow-x: auto", mobile)

    def test_focus_cards_allow_long_labels_without_overflow(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        self.assertIn(".home-today-focus-grid .codex-summary-card", css)
        self.assertIn("overflow-wrap: anywhere", css)
        self.assertIn("min-width: 0", css)

    def test_enrichment_places_focus_before_map_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.md"
            path.write_text("before\n" + home_focus.MAP_MARKER + "\nafter\n", encoding="utf-8")
            home_focus.enrich_home_focus(self.dataset(), home_path=path)
            once = path.read_text(encoding="utf-8")
            home_focus.enrich_home_focus(self.dataset(), home_path=path)
            twice = path.read_text(encoding="utf-8")
            self.assertEqual(once, twice)
            self.assertLess(once.index("today-focus-title"), once.index("map-title"))
            self.assertIn("最大3件", once)
            self.assertIn("ホームでは独自の点数・順位付けや売買の判断は出しません。", once)


# --- #1295: per-reason observation dates from the derived watchlist (#1244) ----


def derived_row(code, name, reasons, as_of, reason, **extra):
    """Shape of a DerivedWatchlistProvider row (synthetic values only)."""
    return {"security_code": code, "name": name, "reasons": reasons, "as_of": as_of,
            "holding_quantity": extra.get("holding_quantity"), "margin": extra.get("margin", []),
            "text": f"{code} {name}", "reason": reason}


def derived_dataset(status="STALE", rows=None):
    rows = rows if rows is not None else [
        derived_row("6232", "ACSL", [REASON_OWNER_PICK], {REASON_OWNER_PICK: "2026-12-03"}, "オーナー指定（Owner Pick）"),
        derived_row("7011", "三菱重工業", [REASON_CANDIDATE, REASON_MARGIN],
                    {REASON_CANDIDATE: "2026-12-03", REASON_MARGIN: "2026-12-01"}, "注目候補・信用建玉（買）",
                    margin=[{"side": "BUY", "quantity": 300}]),
        derived_row("6622", "ダイヘン", [REASON_CANDIDATE, REASON_MARGIN, REASON_HOLDING],
                    {REASON_CANDIDATE: "2026-12-03", REASON_MARGIN: "2026-12-01", REASON_HOLDING: "2026-08-08"},
                    "注目候補・信用建玉（買・売）・保有", holding_quantity=200,
                    margin=[{"side": "BUY", "quantity": 100}, {"side": "SELL", "quantity": 100}]),
    ]
    return {
        "as_of": "2026-12-03",
        "source_status": [{"name": "watchlist", "status": status, "as_of": "2026-08-08",
                           "reason": "watchlist input is 117 days old (freshness limit 3)"}],
        "watchlist": {"items": rows},
    }


DATE_CHUNK_OPEN = '<span class="home-focus-date" style="display:inline-block;">'
DATE_CHUNK_RE = re.compile(re.escape(DATE_CHUNK_OPEN) + r"(.*?)</span>")


def strip_date_chunks(rendered):
    """Remove only the #1308 / #1331 date-chunk wrapper (text is unchanged)."""
    return DATE_CHUNK_RE.sub(r"\1", rendered)


def render_visible(*args):
    """Rendered HTML with only the #1308 date-chunk wrapper removed (text is unchanged)."""
    return strip_date_chunks(home_focus.render_today_focus(*args))


def focus_cards(rendered):
    """The TODAY FOCUS cards grid only (excludes the STALE note and the delta block)."""
    start = rendered.index('<div class="summary-grid home-today-focus-grid">')
    return rendered[start:rendered.index('<div class="home-focus-delta">', start)]


class HomeTodayFocusReasonDatesTest(unittest.TestCase):
    def test_each_reason_shows_its_own_observation_date(self):
        rendered = render_visible(derived_dataset("OK"))
        self.assertIn("なぜ見る: オーナー指定（Owner Pick）（2026-12-03 観測）</p>", rendered)
        self.assertIn("なぜ見る: 注目候補（2026-12-03 観測）・信用建玉（買）（2026-12-01 観測）</p>", rendered)

    def test_side_labels_with_inner_separator_stay_one_reason(self):
        projection = home_focus.project_today_focus(derived_dataset())
        daihen = projection["items"][2]["reason_dates"]
        self.assertEqual(daihen, [
            {"label": "注目候補", "as_of": "2026-12-03"},
            {"label": "信用建玉（買・売）", "as_of": "2026-12-01"},
            {"label": "保有", "as_of": "2026-08-08"},
        ])
        rendered = render_visible(derived_dataset())
        self.assertIn("信用建玉（買・売）（2026-12-01 観測）・保有（2026-08-08 観測）", rendered)

    def test_fresh_pick_is_not_shown_with_the_oldest_input_date(self):
        rendered = render_visible(derived_dataset())
        acsl = rendered[rendered.index("<h3>6232 ACSL</h3>"):]
        acsl = acsl[:acsl.index("</article>")]
        self.assertIn("2026-12-03 観測", acsl)
        self.assertNotIn("2026-08-08", acsl)
        self.assertNotIn("Current Focus as of", rendered)

    def test_stale_notice_and_chips_remain(self):
        rendered = render_visible(derived_dataset("STALE"))
        self.assertEqual(rendered.count("情報が古い / STALE"), 3)
        self.assertIn("Current Focusは古い情報です", rendered)
        self.assertIn("STALEを現在の優先順位へ昇格せず", rendered)
        self.assertIn("入力のうち最も古い日付: 2026-08-08", rendered)

    def test_rows_without_per_reason_dates_keep_the_source_date(self):
        legacy = HomeTodayFocusTest().dataset()  # hand-written Current Focus rows
        rendered = render_visible(legacy)
        self.assertIn("なぜ見る: 受注から利益への転換を見る</p>", rendered)
        self.assertIn("観測日（Current Focus as of）: 2026-08-12", rendered)
        self.assertNotIn(" 観測）", rendered)

    def test_incomplete_or_invalid_dates_fall_back_without_guessing(self):
        broken = [
            derived_row("1001", "日付欠損", [REASON_CANDIDATE, REASON_HOLDING], {REASON_CANDIDATE: "2026-12-03"}, "注目候補・保有"),
            derived_row("1002", "日付不正", [REASON_HOLDING], {REASON_HOLDING: "2026-02-30"}, "保有"),
            derived_row("1003", "ラベル数違い", [REASON_CANDIDATE, REASON_HOLDING],
                        {REASON_CANDIDATE: "2026-12-03", REASON_HOLDING: "2026-08-08"}, "注目候補"),
        ]
        projection = home_focus.project_today_focus(derived_dataset("PARTIAL", broken))
        self.assertEqual([item["reason_dates"] for item in projection["items"]], [None, None, None])
        rendered = render_visible(derived_dataset("PARTIAL", broken))
        self.assertEqual(rendered.count("観測日（Current Focus as of）: 2026-08-08"), 3)
        self.assertNotIn(" 観測）", rendered)

    def test_cards_do_not_show_share_counts_or_amounts(self):
        rendered = render_visible(derived_dataset())
        for leaked in ("300", "200", "株", "円", "quantity"):
            self.assertNotIn(leaked, rendered)

    def test_description_matches_the_derived_order(self):
        rendered = render_visible(derived_dataset())
        self.assertIn("保有・信用建玉・朝の注目候補から組み立てた先頭最大3件", rendered)
        self.assertNotIn("記録順のまま", rendered)
        self.assertNotIn("記録された順序", rendered)

    def test_real_provider_rows_get_per_reason_dates(self):
        """End to end: DerivedWatchlistProvider output -> Home projection (real reason codes)."""
        inputs = {
            "current.json": {"as_of": "2026-08-08", "positions": [
                {"security_code": "6622", "security_name": "ダイヘン", "position_type": "cash", "quantity": "200"}]},
            "margin-positions.json": {"observed_at": "2026-12-01T08:03:00+09:00", "positions": [
                {"security_code": "6622", "security_name": "ダイヘン", "side": "BUY", "quantity": 100},
                {"security_code": "6622", "security_name": "ダイヘン", "side": "SELL", "quantity": 100}]},
            "candidate-selector.json": {"as_of": "2026-12-03",
                "owner_picks": [{"security_code": "6232", "company_name": "ACSL", "owner_pick": True}],
                "ranked_candidates": [{"security_code": "6622", "company_name": "ダイヘン",
                                       "candidate_sources": ["EARNINGS_CHANGE"]}]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            paths = {}
            for name, payload in inputs.items():
                paths[name] = Path(tmp) / name
                paths[name].write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            result = DerivedWatchlistProvider(paths["current.json"], paths["margin-positions.json"],
                                              paths["candidate-selector.json"], today=date(2026, 12, 3)).collect()
        dataset = {"watchlist": result.data, "source_status": [
            {"name": "watchlist", "status": result.status, "as_of": result.as_of, "reason": result.reason}]}
        projection = home_focus.project_today_focus(dataset)
        self.assertEqual(projection["status"], "STALE")
        self.assertEqual([item["reason_dates"] for item in projection["items"]], [
            [{"label": "オーナー指定（Owner Pick）", "as_of": "2026-12-03"}],
            [{"label": "注目候補", "as_of": "2026-12-03"},
             {"label": "信用建玉（買・売）", "as_of": "2026-12-01"},
             {"label": "保有", "as_of": "2026-08-08"}],
        ])
        rendered = render_visible(dataset)
        self.assertIn("なぜ見る: 注目候補（2026-12-03 観測）・信用建玉（買・売）（2026-12-01 観測）・保有（2026-08-08 観測）",
                      rendered)
        self.assertNotIn("観測日（Current Focus as of）", rendered)

    def test_reason_dates_are_escaped(self):
        rows = [derived_row("9999", "x", [REASON_CANDIDATE], {REASON_CANDIDATE: "2026-12-03"}, "<b>注目</b>")]
        rendered = render_visible(derived_dataset("OK", rows))
        self.assertNotIn("<b>", rendered)
        self.assertIn("&lt;b&gt;注目&lt;/b&gt;（2026-12-03 観測）", rendered)


class HomeTodayFocusDateChunkTest(unittest.TestCase):
    """#1308: "（YYYY-MM-DD 観測）" stays one unit at 320px (⭐️ミナ PR #1306 P3-1)."""

    def test_each_reason_date_is_one_unbroken_chunk(self):
        rendered = focus_cards(home_focus.render_today_focus(derived_dataset()))
        self.assertIn(f"信用建玉（買・売）{DATE_CHUNK_OPEN}（2026-12-01 観測）</span>・保有{DATE_CHUNK_OPEN}（2026-08-08 観測）</span>",
                      rendered)
        self.assertIn(f"オーナー指定（Owner Pick）{DATE_CHUNK_OPEN}（2026-12-03 観測）</span></p>", rendered)
        # #1331: counted inside the cards; the STALE note's date chunk is tested separately
        self.assertEqual(rendered.count(DATE_CHUNK_OPEN), 6)  # 1 + 2 + 3 reasons
        for chunk in DATE_CHUNK_RE.findall(rendered):
            self.assertRegex(chunk, r"^（\d{4}-\d{2}-\d{2} 観測）$")

    def test_chunk_is_inline_block_only_so_it_cannot_overflow(self):
        # inline-block moves as a unit and only breaks inside when wider than the card;
        # nowrap would overflow a narrow card instead.
        self.assertEqual(home_focus._DATE_STYLE, "display:inline-block;")
        self.assertNotIn("nowrap", home_focus.render_today_focus(derived_dataset()))

    def test_reason_labels_are_outside_the_chunk_and_still_wrap(self):
        rendered = home_focus.render_today_focus(derived_dataset())
        for chunk in DATE_CHUNK_RE.findall(rendered):
            for label in ("注目候補", "信用建玉", "保有", "オーナー指定"):
                self.assertNotIn(label, chunk)

    def test_escaping_is_kept_inside_the_chunk(self):
        rows = [derived_row("9999", "x", [REASON_CANDIDATE], {REASON_CANDIDATE: "2026-12-03"}, "<b>注目</b>")]
        rendered = home_focus.render_today_focus(derived_dataset("OK", rows))
        self.assertIn(f"&lt;b&gt;注目&lt;/b&gt;{DATE_CHUNK_OPEN}（2026-12-03 観測）</span>", rendered)
        self.assertNotIn("<b>", rendered)

    def test_fallback_date_is_a_chunk_and_its_wording_is_unchanged(self):
        rendered = home_focus.render_today_focus(HomeTodayFocusTest().dataset())
        self.assertIn(f"観測日（Current Focus as of）: {DATE_CHUNK_OPEN}2026-08-12</span></p>", rendered)
        self.assertIn("観測日（Current Focus as of）: 2026-08-12", render_visible(HomeTodayFocusTest().dataset()))


# --- #1051 Stage A: focus delta (5 display states) ---------------------------

CLASSIFICATIONS = ("ADDED", "REMOVED", "CONTINUED", "EVIDENCE_CHANGED", "UNKNOWN")


def delta_input(securities, *, current="2026-11-30", previous="2026-11-27"):
    counts = {key: 0 for key in CLASSIFICATIONS}
    for row in securities:
        counts[row["classification"]] += 1
    return {
        "schema": "morning_focus_delta_v1",
        "status": "OK",
        "current": {"as_of": current},
        "previous": {"as_of": previous},
        "securities": securities,
        "counts": counts,
    }


def persistence_input(focuses, *, latest="2026-11-30"):
    return {
        "schema": "focus_persistence_diagnostics_v1",
        "latest_session_usable": True,
        "calendar_supplied": True,
        "latest_session": latest,
        "data_gap_days": [],
        "focuses": focuses,
        "days": ["2026-11-26", "2026-11-27", latest],
        "usable_days": 3,
    }


def focus_row(code, *, observed_days=1, run=1, evidence="2026-11-28", since="2026-11-30"):
    return {
        "security_code": code,
        "observed_days": observed_days,
        "first_observed": "2026-11-26" if observed_days > 1 else "2026-11-30",
        "consecutive_sessions": run,
        "consecutive_sessions_status": "EXACT",
        "evidence_last_researched_at": evidence,
        "evidence_unchanged_since_observation": since,
        "evidence_last_changed_observed_on": since,
        "evidence_date_regressed": False,
    }


def normal_securities():
    return [
        {"security_code": "6622", "company_name": "ダイヘン", "classification": "ADDED",
         "current_evidence": {"last_researched_at": "2026-11-28"}, "previous_evidence": None},
        {"security_code": "6504", "company_name": "富士電機", "classification": "CONTINUED",
         "current_evidence": {"last_researched_at": "2026-11-20"},
         "previous_evidence": {"last_researched_at": "2026-11-20"}},
        {"security_code": "5805", "company_name": "SWCC", "classification": "REMOVED",
         "current_evidence": None, "previous_evidence": {"last_researched_at": "2026-11-25"}},
    ]


def normal_focuses():
    return [
        focus_row("6622"),
        focus_row("6504", observed_days=3, run=3, evidence="2026-11-20", since="2026-11-26"),
    ]


def model_normal():
    return build_cockpit_focus_read_model(delta_input(normal_securities()), persistence_input(normal_focuses()))


def model_partial():
    # persistence not supplied: delta is shown, persistence is listed as missing
    return build_cockpit_focus_read_model(delta_input(normal_securities()), None)


def model_stale():
    # #1043 reports UNKNOWN when either day is not fresh / verified
    return build_cockpit_focus_read_model(
        {"schema": "morning_focus_delta_v1", "status": "UNKNOWN", "unknown_reason": "SNAPSHOT_NOT_VERIFIED",
         "current": {"as_of": "2026-11-30"}, "previous": {"as_of": "2026-11-27"}},
        persistence_input([]),
    )


def model_zero():
    return build_cockpit_focus_read_model(delta_input([]), persistence_input([]))


class HomeFocusDeltaTest(unittest.TestCase):
    def render(self, model, as_of="2026-11-30"):
        # Visible wording checks: only the #1331 date-chunk wrapper is removed.
        # The wrapper itself is asserted in HomeFocusDateNoBreakTest.
        return strip_date_chunks(home_focus.render_focus_delta(model, dataset_as_of=as_of))

    def test_normal_shows_added_continued_removed_with_evidence(self):
        model = model_normal()
        self.assertEqual(model["status"], "OK")
        rendered = self.render(model)
        self.assertIn("確認済み / OK", rendered)
        self.assertIn("新規 / ADDED", rendered)
        self.assertIn("継続 / CONTINUED", rendered)
        self.assertIn("除外 / REMOVED", rendered)
        self.assertIn("ダイヘン（6622）", rendered)
        self.assertIn("根拠日: 2026-11-28", rendered)
        self.assertIn("前日の根拠日: 2026-11-25", rendered)
        self.assertIn("新規 1件 / 継続 1件 / 根拠更新 0件 / 除外 1件 / 分類未確認 0件", rendered)
        self.assertIn("観測日: 2026-11-30 / 前日: 2026-11-27", rendered)

    def test_persistence_diagnosis_is_distinct_from_new_recommendation(self):
        rendered = self.render(model_normal())
        self.assertIn("富士電機（6504）の固定化の診断を見る（推奨ではありません）", rendered)
        self.assertIn("連続: 3営業日（営業日暦で確認）", rendered)
        self.assertIn("新規の推奨ではありません", rendered)
        self.assertIn('<details class="codex-disclosure">', rendered)
        # removed securities carry no persistence diagnosis
        self.assertNotIn("SWCC（5805）の固定化の診断", rendered)
        for forbidden in ("BUY", "SELL", "HOLD", "買い", "売り", "最新"):
            self.assertNotIn(forbidden, rendered)

    def test_partial_lists_missing_input_and_never_hides_it_as_zero(self):
        model = model_partial()
        self.assertEqual(model["status"], "PARTIAL")
        rendered = self.render(model)
        self.assertIn("一部欠損 / PARTIAL", rendered)
        self.assertIn("PERSISTENCE_UNAVAILABLE", rendered)
        self.assertIn("新規 / ADDED", rendered)
        self.assertNotIn("固定化の診断を見る", rendered)

    def test_stale_upstream_is_not_shown_as_current_candidates(self):
        model = model_stale()
        rendered = self.render(model)
        self.assertIn("未確認 / UNKNOWN", rendered)
        self.assertIn("SNAPSHOT_NOT_VERIFIED", rendered)
        self.assertIn("件数は表示しません（0件ではありません）", rendered)
        self.assertNotIn("新規 / ADDED", rendered)
        self.assertNotIn("確認済み・候補0件", rendered)

    def test_unconnected_read_model_is_unknown_not_zero(self):
        for value in (None, {}, {"schema": "other"}, "garbage"):
            rendered = self.render(value)
            self.assertIn("未確認 / UNKNOWN", rendered)
            self.assertIn("未接続", rendered)
            self.assertNotIn("0件です", rendered)
            self.assertNotIn("確認済み・候補0件", rendered)

    def test_confirmed_zero_is_distinct_from_unknown_in_text_and_chip(self):
        model = model_zero()
        self.assertEqual(model["status"], "OK")
        zero = self.render(model)
        unknown = self.render(None)
        self.assertIn('data-state="normal">確認済み・候補0件 / OK', zero)
        self.assertIn("未確認ではありません", zero)
        self.assertIn('data-state="unknown">未確認 / UNKNOWN', unknown)
        self.assertNotIn("確認済み・候補0件", unknown)
        self.assertNotIn("未確認 / UNKNOWN", zero)

    def test_observation_date_conflict_hides_classification(self):
        model = build_cockpit_focus_read_model(
            delta_input(normal_securities()), persistence_input(normal_focuses(), latest="2026-11-27"))
        self.assertEqual(model["status"], "CONFLICT")
        rendered = self.render(model)
        self.assertIn("矛盾あり / CONFLICT", rendered)
        self.assertIn("件数は表示しません（理由: OBSERVATION_DATE_MISMATCH）", rendered)
        self.assertIn("未確認・矛盾", rendered)
        self.assertNotIn("新規 / ADDED", rendered)

    def test_delta_date_different_from_dataset_is_not_today(self):
        rendered = self.render(model_normal(), as_of="2026-12-01")
        self.assertIn("今日の注目候補として扱わず", rendered)
        # B2: no chip keeps the "normal" (today's confirmed) colour
        self.assertNotIn('data-state="normal"', rendered)
        self.assertIn('data-state="stale">基準日と不一致 / OK', rendered)
        self.assertIn('data-state="stale">新規 / ADDED', rendered)
        self.assertIn('data-state="stale">継続 / CONTINUED', rendered)
        self.assertIn('data-state="stale">除外 / REMOVED', rendered)
        # the notice sits inside the top alert, first, not in a separate box
        alert_start = rendered.index('<div class="codex-alert" data-state="stale">')
        alert = rendered[alert_start:rendered.index("</div>", alert_start)]
        self.assertTrue(alert.split(">", 1)[1].startswith("<strong>差分の観測日（2026-11-30）"))
        self.assertIn("基準日（2026-12-01）", alert)
        self.assertEqual(rendered.count('class="codex-alert"'), 1)

    def test_confirmed_zero_on_other_day_is_not_todays_result(self):
        # B1: the zero branch must not bypass the date comparison
        rendered = self.render(model_zero(), as_of="2026-12-01")
        self.assertIn("今日（基準日 2026-12-01）の結果ではありません", rendered)
        self.assertIn("観測日 2026-11-30 の結果では0件でした", rendered)
        self.assertNotIn('data-state="normal">確認済み・候補0件', rendered)
        self.assertNotIn('data-state="normal"', rendered)
        self.assertIn('data-state="stale">基準日と不一致 / OK', rendered)
        self.assertIn("差分の観測日（2026-11-30）", rendered)
        # same day keeps the confirmed-zero display
        self.assertIn('data-state="normal">確認済み・候補0件 / OK', self.render(model_zero()))

    def test_date_mismatch_does_not_override_conflict(self):
        model = build_cockpit_focus_read_model(
            delta_input(normal_securities()), persistence_input(normal_focuses(), latest="2026-11-27"))
        rendered = self.render(model, as_of="2026-12-01")
        self.assertIn('data-state="critical">矛盾あり / CONFLICT', rendered)
        self.assertNotIn("基準日と不一致", rendered)

    def test_partial_on_other_day_uses_stale_chip_and_keeps_upstream_code(self):
        rendered = self.render(model_partial(), as_of="2026-12-01")
        self.assertIn('data-state="stale">基準日と不一致 / PARTIAL', rendered)
        self.assertNotIn('data-state="normal"', rendered)

    def test_persistence_numbers_never_print_none(self):
        row = {"security_code": "6622", "company_name": "ダイヘン", "persistence": {
            "observed_days": None, "first_observed": None, "consecutive_sessions": None,
            "consecutive_sessions_status": "UNKNOWN_NO_CALENDAR",
            "evidence_unchanged_since_observation": None, "evidence_last_changed_observed_on": None,
            "evidence_date_regressed": False}}
        rendered = home_focus._persistence_disclosure(row)
        self.assertNotIn("None", rendered)
        self.assertIn("観測された日数: 未確認", rendered)
        self.assertIn("連続: 未確認", rendered)

    def test_html_is_escaped(self):
        securities = [{"security_code": "9999", "company_name": "<img src=x onerror=alert(1)>",
                       "classification": "ADDED", "current_evidence": {"last_researched_at": "2026-11-28"},
                       "previous_evidence": None}]
        model = build_cockpit_focus_read_model(delta_input(securities), persistence_input([focus_row("9999")]))
        rendered = self.render(model)
        self.assertNotIn("<img", rendered)
        self.assertIn("&lt;img", rendered)

    def test_read_model_input_is_not_mutated(self):
        model = model_normal()
        before = copy.deepcopy(model)
        self.render(model)
        self.assertEqual(model, before)

    def test_focus_section_includes_delta_and_enrichment_passes_model(self):
        rendered = home_focus.render_today_focus(HomeTodayFocusTest().dataset(), model_normal())
        self.assertIn("注目候補の前日差分", rendered)
        self.assertLess(rendered.index("today-focus-title"), rendered.index("today-focus-delta-title"))
        missing = home_focus.render_today_focus(None)
        self.assertIn("注目候補の前日差分", missing)
        self.assertIn("未確認 / UNKNOWN", missing)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.md"
            path.write_text("before\n" + home_focus.MAP_MARKER + "\nafter\n", encoding="utf-8")
            home_focus.enrich_home_focus(HomeTodayFocusTest().dataset(), home_path=path, focus_read_model=model_zero())
            self.assertIn("確認済み・候補0件", path.read_text(encoding="utf-8"))


    # --- #1143 / ミナ条件 P2・P3 -------------------------------------------------

    def test_unreadable_base_date_shows_record_not_today(self):
        for as_of in (None, "", "2026/11/30", "2026-11-30T00:00:00", "2026-02-30", 20261130):
            rendered = self.render(model_normal(), as_of=as_of)
            alert_start = rendered.index('<div class="codex-alert" data-state="unknown">')
            alert = rendered[alert_start:rendered.index("</div>", alert_start)]
            self.assertTrue(alert.split(">", 1)[1].startswith(
                "<strong>基準日を確認できないため、今日の結果かどうか分かりません。記録として表示します。</strong>"))
            self.assertIn('data-state="unknown">基準日未確認 / OK', alert)
            self.assertIn('data-state="stale">新規 / ADDED', rendered)
            self.assertIn('data-state="stale">継続 / CONTINUED', rendered)
            self.assertIn('data-state="stale">除外 / REMOVED', rendered)
            self.assertNotIn('data-state="normal"', rendered)
            self.assertNotIn("基準日と不一致", rendered)

    def test_unreadable_base_date_zero_is_not_confirmed_zero(self):
        rendered = self.render(model_zero(), as_of="not-a-date")
        self.assertNotIn("確認済み・候補0件", rendered)
        self.assertIn('data-state="unknown">基準日未確認 / OK', rendered)
        self.assertIn("基準日を確認できないため", rendered)
        self.assertNotIn('data-state="normal"', rendered)

    def test_unreadable_base_date_does_not_override_conflict_or_unknown(self):
        conflict = build_cockpit_focus_read_model(
            delta_input(normal_securities()), persistence_input(normal_focuses(), latest="2026-11-27"))
        rendered = self.render(conflict, as_of=None)
        self.assertIn('data-state="critical">矛盾あり / CONFLICT', rendered)
        self.assertNotIn("基準日未確認", rendered)
        unknown = self.render(model_stale(), as_of=None)
        self.assertIn("未確認 / UNKNOWN", unknown)
        self.assertNotIn("基準日未確認", unknown)

    def test_zero_chip_keeps_upstream_status(self):
        partial_zero = build_cockpit_focus_read_model(delta_input([]), None)
        self.assertEqual(partial_zero["status"], "PARTIAL")
        same_day = self.render(partial_zero)
        self.assertIn('data-state="challenging">確認済み・候補0件 / PARTIAL', same_day)
        self.assertNotIn("/ OK", same_day)
        other_day = self.render(partial_zero, as_of="2026-12-01")
        self.assertIn('data-state="stale">基準日と不一致 / PARTIAL', other_day)
        self.assertNotIn("/ OK", other_day)

class HomeFocusDateNoBreakTest(unittest.TestCase):
    """#1331 (⭐️ミナ PR #1327 P3-1): the remaining dates in TODAY FOCUS never split mid-date."""

    def chunk(self, value):
        return f"{DATE_CHUNK_OPEN}{value}</span>"

    def delta(self, model, as_of="2026-11-30"):
        return home_focus.render_focus_delta(model, dataset_as_of=as_of)

    def assert_every_date_is_chunked(self, rendered):
        bare = re.sub(DATE_CHUNK_RE, "", rendered)
        self.assertNotRegex(bare, r"\d{4}-\d{2}-\d{2}")
        for chunk in DATE_CHUNK_RE.findall(rendered):
            self.assertRegex(chunk, r"^(（\d{4}-\d{2}-\d{2} 観測）|\d{4}-\d{2}-\d{2})$")

    def test_stale_note_oldest_input_date_is_a_chunk(self):
        rendered = home_focus.render_today_focus(derived_dataset("STALE"))
        self.assertIn(f"入力のうち最も古い日付: {self.chunk('2026-08-08')}</p></div>", rendered)
        legacy = home_focus.render_today_focus(HomeTodayFocusTest().dataset("STALE"))
        self.assertIn(f"入力のうち最も古い日付: {self.chunk('2026-08-12')}</p></div>", legacy)
        self.assert_every_date_is_chunked(rendered)

    def test_stale_note_without_a_date_is_unchanged(self):
        dataset = HomeTodayFocusTest().dataset("STALE")
        dataset["source_status"][0].pop("as_of")
        rendered = home_focus.render_today_focus(dataset)
        self.assertIn("入力のうち最も古い日付: 時点不明</p></div>", rendered)

    def test_normal_delta_dates_are_chunks(self):
        rendered = self.delta(model_normal())
        self.assertIn(f"根拠日: {self.chunk('2026-11-28')}</span></li>", rendered)
        self.assertIn(f"根拠日: {self.chunk('2026-11-20')} / 前日の根拠日: {self.chunk('2026-11-20')}</span>", rendered)
        self.assertIn(f"前日の根拠日: {self.chunk('2026-11-25')}</span></li>", rendered)
        self.assertIn(f"（初回: {self.chunk('2026-11-26')}）", rendered)
        self.assertIn(f"根拠日が変わっていない観測開始日: {self.chunk('2026-11-26')}</li>", rendered)
        self.assertIn(f"根拠日が最後に変わった観測日: {self.chunk('2026-11-26')}</li>", rendered)

    def test_delta_heading_observed_and_previous_dates_are_chunks(self):
        rendered = self.delta(model_normal())
        self.assertIn(f"<p>観測日: {self.chunk('2026-11-30')} / 前日: {self.chunk('2026-11-27')}</p>", rendered)
        self.assert_every_date_is_chunked(rendered)

    def test_mismatch_notice_dates_are_chunks(self):
        rendered = self.delta(model_normal(), as_of="2026-12-01")
        self.assertIn(
            f"差分の観測日（{self.chunk('2026-11-30')}）がMorning Datasetの基準日（{self.chunk('2026-12-01')}）と異なります",
            rendered)

    def test_zero_branches_dates_are_chunks(self):
        same_day = self.delta(model_zero())
        self.assertIn(f"観測日 {self.chunk('2026-11-30')} の注目候補は、前日（{self.chunk('2026-11-27')}）と比べて", same_day)
        self.assert_every_date_is_chunked(same_day)
        other_day = self.delta(model_zero(), as_of="2026-12-01")
        self.assertIn(
            f"観測日 {self.chunk('2026-11-30')} の結果では0件でした。今日（基準日 {self.chunk('2026-12-01')}）の結果ではありません。",
            other_day)
        self.assert_every_date_is_chunked(other_day)
        unknown_day = self.delta(model_zero(), as_of=None)
        self.assertIn(f"観測日 {self.chunk('2026-11-30')} の結果では0件でした。今日の結果かどうかは確認できません。", unknown_day)
        self.assert_every_date_is_chunked(unknown_day)

    def test_output_equals_previous_html_except_the_wrapper(self):
        # Removing only the date-chunk wrapper gives exactly the HTML of the previous
        # implementation (plain escaping): wording, order, chips and states are unchanged.
        delta_cases = [
            (model_normal(), "2026-11-30"), (model_normal(), "2026-12-01"), (model_normal(), None),
            (model_zero(), "2026-11-30"), (model_zero(), "2026-12-01"), (model_zero(), "x"),
            (model_partial(), "2026-12-01"), (model_stale(), "2026-11-30"), (None, "2026-11-30"),
        ]
        page_cases = [(derived_dataset("STALE"), model_normal()), (HomeTodayFocusTest().dataset("STALE"), None),
                      (derived_dataset("OK"), model_zero())]
        new_delta = [self.delta(m, as_of=a) for m, a in delta_cases]
        new_page = [home_focus.render_today_focus(d, m) for d, m in page_cases]
        original = home_focus._date_html
        home_focus._date_html = home_focus._e
        try:
            old_delta = [self.delta(m, as_of=a) for m, a in delta_cases]
            old_page = [home_focus.render_today_focus(d, m) for d, m in page_cases]
        finally:
            home_focus._date_html = original
        for new, old in zip(new_delta + new_page, old_delta + old_page):
            self.assertEqual(strip_date_chunks(new), strip_date_chunks(old))
            self.assertNotIn(DATE_CHUNK_OPEN + DATE_CHUNK_OPEN, new)
            for chunk in DATE_CHUNK_RE.findall(new):
                self.assertNotIn("<", chunk)
        self.assertGreater(sum(n.count(DATE_CHUNK_OPEN) for n in new_delta),
                           sum(o.count(DATE_CHUNK_OPEN) for o in old_delta))

    def test_incomplete_dates_and_non_dates_are_not_wrapped(self):
        for text in ("未確認", "2026-11", "2026/11/30", "12026-11-300", "時点不明"):
            self.assertEqual(home_focus._date_html(text), home_focus._e(text))
        self.assertEqual(home_focus._date_html("2026-11-30T09:00"), f"{self.chunk('2026-11-30')}T09:00")

    def test_escaping_is_kept_before_wrapping(self):
        self.assertEqual(home_focus._date_html('<b>2026-11-30</b>&"'),
                         f"&lt;b&gt;{self.chunk('2026-11-30')}&lt;/b&gt;&amp;&quot;")
        row = {"security_code": "9999", "company_name": "<i>x</i>", "evidence_date": "<b>2026-11-28</b>",
               "previous_evidence_date": "2026-11-27"}
        rendered = home_focus._delta_security_item(row, removed=False)
        self.assertNotIn("<b>", rendered)
        self.assertNotIn("<i>", rendered)
        self.assertIn(f"&lt;b&gt;{self.chunk('2026-11-28')}&lt;/b&gt;", rendered)

    def test_chunk_stays_inline_block_without_nowrap(self):
        rendered = self.delta(model_normal(), as_of="2026-12-01") + home_focus.render_today_focus(derived_dataset())
        self.assertNotIn("nowrap", rendered)


class HomeFocusStateTokenTest(unittest.TestCase):
    """#1051 slice B: only state tokens defined in design-system.css are emitted."""

    def test_focus_module_does_not_emit_undefined_caution_token(self):
        source = (ROOT / ".github" / "pages" / "enrich_home_focus.py").read_text(encoding="utf-8")
        self.assertNotIn("caution", source)


if __name__ == "__main__":
    unittest.main()
