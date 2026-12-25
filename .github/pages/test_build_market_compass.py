"""Focused unit and integration tests for owner-facing Market Compass Pages projection (#586 B4)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import pytest

HERE = Path(__file__).resolve().parent
BUILDER_PATH = HERE / "build_market_compass.py"

spec = importlib.util.spec_from_file_location("build_market_compass", BUILDER_PATH)
bmc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bmc)

# #1189: 生成日は引数で固定する（ページ側で今日の日付を取らない）。
GENERATED_ON = "2026-12-02"


def test_section_separation_and_membership():
    """Verify Current Holdings and Re-entry Watch are strictly separated."""
    portfolio = {
        "as_of": "2026-08-08",
        "verification_status": "VERIFIED",
        "positions": [
            {"security_code": "6702", "security_name": "富士通", "quantity": 100},
            {"security_code": "6622", "security_name": "ダイヘン", "quantity": 100},
        ],
    }
    reentry_watch = {
        "as_of": "2026-08-15",
        "macro_state": "RED",
        "candidates": [
            {
                "security_code": "6702",
                "name": "富士通",
                "exit_date": "2026-08-14",
                "exit_price": 3715.0,
                "benchmark": "TOPIX",
            },
        ],
    }
    subsector_evidence = {
        "6702": {"status": "PASS"},
        "6622": {"status": "PASS"},
    }

    evaluated = bmc.generate_market_compass_projection(
        portfolio=portfolio,
        reentry_watch=reentry_watch,
        subsector_evidence=subsector_evidence,
    )

    current_codes = [x["security_code"] for x in evaluated["current_holdings"]]
    reentry_codes = [x["security_code"] for x in evaluated["reentry_watch"]]

    assert "6622" in current_codes
    assert "6702" not in current_codes
    assert "6702" in reentry_codes
    assert "6622" not in reentry_codes
    assert evaluated["as_of"] == "2026-08-15"
    assert evaluated["macro_state"] == "RED"

    rendered = bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON)

    assert '<h2 class="mc-section-title">2. 現在保有の危険管理</h2>' in rendered
    assert "(Current Holdings)" not in rendered
    assert "3. 売却済み銘柄の過去の観測記録（2026-08 時点・更新停止）" in rendered
    assert "富士通" in rendered
    assert "売却価格: 3715.0円" in rendered
    assert "ベンチマーク: TOPIX" in rendered


def test_provisional_authority_and_unknown_visibility():
    """Verify PROVISIONAL authority warning and fail-closed UNKNOWN visibility."""
    portfolio = {
        "as_of": "2026-08-15",
        "verification_status": "PROVISIONAL",
        "positions": [
            {"security_code": "9999", "security_name": "テスト銘柄", "quantity": 100},
        ],
    }
    reentry_watch = {"as_of": "2026-08-15", "macro_state": "ORANGE", "candidates": []}
    subsector_evidence = {}  # Missing evidence triggers UNKNOWN

    evaluated = bmc.generate_market_compass_projection(
        portfolio=portfolio,
        reentry_watch=reentry_watch,
        subsector_evidence=subsector_evidence,
    )

    rendered = bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON)

    assert "PROVISIONAL" in rendered
    assert "仮確定" in rendered
    assert "最新の約定明細照合まで" in rendered
    assert "UNKNOWN" in rendered
    assert "ORANGE (橙 / シャドー観測)" in rendered


def test_reentry_ready_warning_and_boj_context():
    """Verify REENTRY_READY displays owner-facing warning and BOJ is context only."""
    evaluated_mock = {
        "as_of": "2026-08-15",
        "macro_state": "RED",
        "current_holdings": [],
        "reentry_watch": [
            {
                "security_code": "6702",
                "security_name": "富士通",
                "market_compass_state": "REENTRY_READY",
                "evaluation_status": "EVALUATED",
                "fundamental_integrity": "PASS",
                "portfolio_authority_status": "STALE_RELATIVE_TO_EXIT",
                "score_total": 75,
                "scores": {
                    "excess_decline": 20,
                    "valuation_reset": 20,
                    "fundamental_strength": 20,
                    "risk_stabilization": 15,
                },
                "reentry_candidate": {"exit_date": "2026-08-14"},
            }
        ],
        "membership_unknown": [],
    }

    rendered = bmc.render_market_compass_page(evaluated_mock, generated_on=GENERATED_ON)

    assert "RE-ENTRY READY (再参入準備)" in rendered
    assert "実際の購入決定や売買発注を意味するものではありません" in rendered
    assert "RED (赤 / アクティブ観測)" in rendered
    assert "BOJ RED != 全銘柄AVOID" in rendered


def test_buy_watch_japanese_label_is_non_directive():
    """Verify BUY_WATCH Japanese label is non-directive (買い候補を監視)."""
    evaluated_mock = {
        "as_of": "2026-08-15",
        "macro_state": "RED",
        "current_holdings": [
            {
                "security_code": "6622",
                "security_name": "ダイヘン",
                "market_compass_state": "BUY_WATCH",
                "evaluation_status": "EVALUATED",
                "fundamental_integrity": "PASS",
                "portfolio_authority_status": "VERIFIED",
                "score_total": 55,
                "scores": {
                    "excess_decline": 15,
                    "valuation_reset": 15,
                    "fundamental_strength": 15,
                    "risk_stabilization": 10,
                },
                "position": {"quantity": 100, "position_type": "margin_long"},
            }
        ],
        "reentry_watch": [],
        "membership_unknown": [],
    }

    rendered = bmc.render_market_compass_page(evaluated_mock, generated_on=GENERATED_ON)

    assert "買い候補を監視 (BUY WATCH)" in rendered
    assert "買付打診" not in rendered


def test_w33_reentry_watch_json_dynamic_loading():
    """Verify default reentry watch is loaded from canonical W33 JSON artifact."""
    default_reentry = bmc.get_default_reentry_watch()

    assert default_reentry.get("as_of") == "2026-08-15"
    assert default_reentry.get("macro_state") == "RED"
    assert len(default_reentry.get("candidates", [])) == 5

    candidate_codes = [c["security_code"] for c in default_reentry["candidates"]]
    assert "6702" in candidate_codes
    assert "4588" in candidate_codes
    assert "5801" in candidate_codes
    assert "3778" in candidate_codes
    assert "6376" in candidate_codes

    evaluated = bmc.generate_market_compass_projection()
    assert evaluated["as_of"] == "2026-08-15"
    assert evaluated["macro_state"] == "RED"

    rendered = bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON)
    assert "RED (赤 / アクティブ観測)" in rendered
    assert "GREEN (緑 / 観測非活性)" not in rendered


def test_missing_json_fails_closed():
    """Verify missing JSON falls back fail-closed to UNKNOWN rather than inventing defaults."""
    empty_portfolio = bmc.generate_market_compass_projection(
        portfolio={"as_of": "UNKNOWN", "verification_status": "PROVISIONAL", "positions": []},
        reentry_watch={"as_of": "UNKNOWN", "macro_state": "UNKNOWN", "candidates": []},
    )

    assert empty_portfolio["as_of"] == "UNKNOWN"
    assert empty_portfolio["macro_state"] == "UNKNOWN"

    rendered = bmc.render_market_compass_page(empty_portfolio, generated_on=GENERATED_ON)
    assert "UNKNOWN (不明)" in rendered


def test_no_duplicate_threshold_logic_in_pages_layer():
    """Verify Pages builder does not duplicate state evaluator threshold constants."""
    source_code = BUILDER_PATH.read_text(encoding="utf-8")

    # The canonical state evaluator owns threshold numbers like >= 70, >= 50, score_total < 50
    assert "score_total >= 70" not in source_code
    assert "score_total >= 50" not in source_code
    assert "risk_stabilization >= 15" not in source_code
    assert "risk_stabilization >= 10" not in source_code


def test_mobile_responsive_layout_primitives():
    """Verify responsive primitives support 390px and 320px viewports without horizontal overflow."""
    portfolio = {
        "as_of": "2026-08-08",
        "verification_status": "VERIFIED",
        "positions": [
            {"security_code": "6622", "security_name": "ダイヘン", "quantity": 100},
        ],
    }

    evaluated = bmc.generate_market_compass_projection(portfolio=portfolio)
    rendered = bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON)

    assert "max-width: 100%" in rendered
    assert "box-sizing: border-box" in rendered
    assert "word-break: break-word" in rendered
    assert "@media (min-width: 768px)" in rendered


def test_shared_visual_contract_and_japanese_primary_title():
    """Verify Market Compass reuses shared primitives without hiding state semantics."""
    evaluated = {
        "as_of": "2026-08-15",
        "macro_state": "UNKNOWN",
        "current_holdings": [
            {
                "security_code": "6622",
                "security_name": "ダイヘン",
                "market_compass_state": None,
                "evaluation_status": "UNKNOWN",
                "fundamental_integrity": "UNKNOWN",
                "portfolio_authority_status": "PROVISIONAL",
                "score_total": None,
                "scores": {},
                "position": {"quantity": 100},
            }
        ],
        "reentry_watch": [],
        "membership_unknown": [],
    }

    rendered = bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON)

    assert "title: 市場コンパス" in rendered
    assert "<h1>🧭 市場コンパス</h1>" in rendered
    assert '<p class="mc-subtitle">読み取り専用の観測記録（売買の推奨・発注はしない）</p>' in rendered
    assert "Market Compass v0.1" not in rendered
    assert "読み取り専用エビデンス" not in rendered
    assert 'class="mc-container codex-page-shell"' in rendered
    assert "codex-page-header" in rendered
    assert "codex-summary-grid" in rendered
    assert "codex-alert" in rendered
    assert 'codex-status-chip" data-state="unknown"' in rendered


def test_status_badges_expose_text_and_shared_semantic_role():
    """State remains understandable from text while shared data-state drives styling."""
    ready = bmc._render_state_badge("REENTRY_READY", "EVALUATED")
    unknown = bmc._render_authority_badge("UNKNOWN")

    assert "再参入準備 (RE-ENTRY READY)" in ready
    assert 'data-state="supportive"' in ready
    assert "不明 (UNKNOWN)" in unknown
    assert 'data-state="unknown"' in unknown


def test_real_fixture_payload_is_not_globally_false_avoid():
    """Regression test proving real fixture projection does not evaluate non-FAIL/REVIEW securities as false AVOID."""
    evaluated = bmc.generate_market_compass_projection()

    reentry_6376 = next(
        (x for x in evaluated["reentry_watch"] if x["security_code"] == "6376"),
        None,
    )
    assert reentry_6376 is not None
    assert reentry_6376["fundamental_integrity"] == "PASS"
    assert reentry_6376["market_compass_state"] != "AVOID"
    assert reentry_6376["evaluation_status"] == "UNKNOWN"
    assert reentry_6376["evaluation_reason"] == "SCORE_UNKNOWN"



def _minimal_evaluated(as_of):
    return {
        "as_of": as_of,
        "macro_state": "UNKNOWN",
        "current_holdings": [],
        "reentry_watch": [],
        "membership_unknown": [],
    }


def test_header_shows_observation_date_with_age_and_generation_basis():
    """#1189 I1: 観測基準日・何日前か・生成日を、共通部品（パターン1、上流の判定なし）で出す。"""
    rendered = bmc.render_market_compass_page(_minimal_evaluated("2026-08-15"), generated_on=GENERATED_ON)

    assert '<p class="codex-data-date">' in rendered
    assert '<span class="codex-data-date__label">観測基準日: </span>' in rendered
    assert '<time datetime="2026-08-15">2026-08-15</time>' in rendered
    assert '（<span class="codex-data-date__age">109日前</span>）' in rendered
    assert '<span class="codex-data-date__basis">生成日 2026-12-02 時点</span>' in rendered
    # 上流の判定がないページなので状態チップは出さない。判定の言葉も足さない。
    header = rendered.split('<p class="codex-data-date">', 1)[1].split("</p>", 1)[0]
    assert "codex-status-chip" not in header
    assert "古い" not in header and "注意" not in header
    # 旧表示（日付だけの太字）は残さない。Authority の表示は残す。
    assert "観測基準日: <strong>" not in rendered
    assert '<p class="mc-meta">Authority: <code>READ_ONLY_EVIDENCE</code></p>' in rendered


def test_header_unknown_as_of_uses_unknown_pattern():
    """#1189 I1: as_of が UNKNOWN（日付として読めない）なら「不明」パターン。"""
    rendered = bmc.render_market_compass_page(_minimal_evaluated("UNKNOWN"), generated_on=GENERATED_ON)

    header = rendered.split('<p class="codex-data-date">', 1)[1].split("</p>", 1)[0]
    assert '<span class="codex-status-chip" data-state="unknown">日付不明</span>' in header
    assert "観測基準日: </span>不明（新しいとは限りません）" in header
    assert "<time" not in header
    assert "生成日 2026-12-02 時点" in header


def test_header_age_follows_given_generation_date_not_today():
    """#1189 I1: 経過日数は渡された生成日との差（ページ側で今日の日付を取らない）。"""
    rendered = bmc.render_market_compass_page(_minimal_evaluated("2026-08-15"), generated_on="2026-08-15")

    assert '<span class="codex-data-date__age">今日</span>' in rendered
    assert "生成日 2026-08-15 時点" in rendered


def test_build_writes_page_with_given_generation_date(tmp_path, monkeypatch):
    """#1189 I1: build() は渡された生成日でページを書く。"""
    output = tmp_path / "research" / "market-compass" / "index.md"
    monkeypatch.setattr(bmc, "OUTPUT_FILE", output)

    bmc.build("2026-12-02")

    written = output.read_text(encoding="utf-8")
    assert '<p class="codex-data-date">' in written
    assert "生成日 2026-12-02 時点" in written


# --- #1229 D: W33 を「過去の記録」として表示する ---------------------------------


def _history_section(rendered: str) -> str:
    return rendered.split('<section class="mc-section mc-history-section">', 1)[1].split("</section>", 1)[0]


def _history_heading_and_notice(rendered: str) -> str:
    section = _history_section(rendered)
    return section.split("<details", 1)[0]


def _real_rendered() -> str:
    evaluated = bmc.generate_market_compass_projection()
    return bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON)


def test_history_section_heading_and_notice_are_past_record_not_candidates():
    """#1229 D: 節の見出し・説明に「再評価候補」「今の候補」と読める文言を残さない。"""
    rendered = _real_rendered()
    head = _history_heading_and_notice(rendered)

    assert '<h2 class="mc-section-title">3. 売却済み銘柄の過去の観測記録（2026-08 時点・更新停止）</h2>' in head
    assert "過去の観測記録" in head
    for word in ("再評価候補", "Re-entry Watch", "Re-entry候補", "候補として保持"):
        assert word not in head
    # 説明は「今の候補ではない」と打ち消しで書く。肯定の「今の候補」「再評価」は出さない。
    assert "今の売買の候補ではなく" in head
    assert "再評価" not in head
    # 更新が止まっている理由を1行で出す。
    assert "この記録を更新する仕組みはまだありません。作り直しは保有データ（#1175）と価格の取得元（#1253）の判断後です。" in head
    # ページ説明（frontmatter）にも Re-entry 候補の言い方を残さない。
    assert "Re-entry候補" not in rendered.split("---", 2)[1]


def test_history_section_shows_data_date_from_w33_as_of():
    """#1229 D: 節の先頭に W33 の as_of で「観測日」と経過日数を出す。"""
    rendered = _real_rendered()
    head = _history_heading_and_notice(rendered)

    assert '<p class="codex-data-date">' in head
    assert '<span class="codex-data-date__label">観測日: </span>' in head
    assert '<time datetime="2026-08-15">2026-08-15</time>' in head
    assert '（<span class="codex-data-date__age">109日前</span>）' in head
    assert "生成日 2026-12-02 時点" in head


def test_history_section_data_date_follows_reentry_file_not_portfolio():
    """#1229 D: 観測日は W33 ファイルの as_of（保有データの as_of ではない）。"""
    evaluated = bmc.generate_market_compass_projection(
        portfolio={"as_of": "2026-11-30", "verification_status": "PROVISIONAL", "positions": []},
        reentry_watch={"as_of": "2026-08-15", "macro_state": "RED", "candidates": []},
        evidence_as_of="2026-11-30",
    )
    assert evaluated["reentry_watch_as_of"] == "2026-08-15"
    head = _history_heading_and_notice(bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON))
    assert '<time datetime="2026-08-15">2026-08-15</time>' in head
    assert "2026-11-30" not in head


@pytest.mark.parametrize("as_of", [None, "UNKNOWN", "2026-02-30", ""])
def test_history_section_missing_as_of_uses_unknown_pattern(as_of):
    """#1229 D: as_of が無い・読めないときは既存部品の不明表示（0 や今日で埋めない）。"""
    reentry = {"macro_state": "RED", "candidates": []}
    if as_of is not None:
        reentry["as_of"] = as_of
    evaluated = bmc.generate_market_compass_projection(
        portfolio={"as_of": "UNKNOWN", "verification_status": "PROVISIONAL", "positions": []},
        reentry_watch=reentry,
    )
    head = _history_heading_and_notice(bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON))

    assert "3. 売却済み銘柄の過去の観測記録（時点不明・更新停止）" in head
    assert '<span class="codex-status-chip" data-state="unknown">日付不明</span>' in head
    assert "観測日: </span>不明（新しいとは限りません）" in head
    assert "<time" not in head
    assert "今日" not in head and "0日前" not in head


def test_history_cards_are_collapsed_by_default_with_count_and_point_in_time():
    """#1229 D: 5件のカードは既定で閉じた <details> に入れ、summary に件数と時点を出す。"""
    rendered = _real_rendered()
    section = _history_section(rendered)

    assert section.count('<details class="mc-history-details codex-disclosure">') == 1
    opening = section.split('<details class="mc-history-details', 1)[1].split(">", 1)[0]
    assert "open" not in opening
    assert "<summary>5件 · 2026-08-15 時点の記録・更新されていません</summary>" in section
    # カードはすべて折りたたみの中にある。
    before_details = section.split("<details", 1)[0]
    assert '<article class="mc-card' not in before_details


def test_history_card_count_and_contents_unchanged():
    """#1229 D: 5件のカード数・中身（状態バッジ・点数）は変えない。"""
    evaluated = bmc.generate_market_compass_projection()
    rendered = bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON)
    section = _history_section(rendered)

    assert len(evaluated["reentry_watch"]) == 5
    assert section.count('<article class="mc-card codex-summary-card">') == 5
    for item in evaluated["reentry_watch"]:
        assert bmc._render_security_card(item, is_current_holding=False) in section


def test_history_section_empty_message_is_past_record():
    """#1229 D: 記録が無いときも「候補」と言わない。"""
    rendered = bmc.render_market_compass_page(_minimal_evaluated("2026-08-15"), generated_on=GENERATED_ON)
    section = _history_section(rendered)
    assert "<p>過去の観測記録はありません。</p>" in section
    assert "<details" not in section
    assert "候補銘柄" not in section


def test_card_details_summary_fallback_matches_merged_brass_token():
    """#1229 D（#1268 / #1269 持ち越し P3）: フォールバック値を #7f6436 に揃える。"""
    rendered = _real_rendered()
    assert ".mc-card-details summary { font-size: 0.8rem; cursor: pointer; color: var(--codex-accent-brass, #7f6436);" in rendered
    assert "#8c6f3d" not in rendered


def _write_portfolio_sources(tmp_path, margin):
    current = tmp_path / "current.json"
    current.write_text(
        '{"as_of": "2026-12-04", "verification_status": "VERIFIED", "positions": ['
        '{"security_code": "9999", "security_name": "現物", "quantity": 10, "position_type": "cash"},'
        '{"security_code": "8888", "security_name": "旧信用", "quantity": 900, "position_type": "margin_long"}]}',
        encoding="utf-8",
    )
    margin_path = tmp_path / "margin-positions.json"
    if margin is not None:
        margin_path.write_text(margin, encoding="utf-8")
    return current, margin_path


def test_margin_is_shown_as_derived_note_not_as_verified_holding(tmp_path, monkeypatch):
    """#1232: 推定の信用建玉を「確認済みの保有」にせず、出所と基準日つきの注記にする。"""
    current, margin_path = _write_portfolio_sources(
        tmp_path,
        '{"observed_at": "2026-12-01T08:03:00+09:00", "positions": ['
        '{"security_code": "6622", "security_name": "ダイヘン", "side": "BUY", "quantity": 100, "quantity_source": "DERIVED"},'
        '{"security_code": "6622", "security_name": "ダイヘン", "side": "BUY", "quantity": 200, "quantity_source": "DERIVED"},'
        '{"security_code": "3291", "security_name": "売建", "side": "SELL", "quantity": 100, "quantity_source": "DERIVED"},'
        '{"security_code": "3291", "security_name": "売建", "side": "BUY", "quantity": 100, "quantity_source": "DERIVED"}]}',
    )
    monkeypatch.setattr(bmc, "PORTFOLIO_FILE", current)
    monkeypatch.setattr(bmc, "MARGIN_POSITIONS_FILE", margin_path)
    portfolio = bmc.get_default_portfolio()
    assert [p["security_code"] for p in portfolio["positions"]] == ["9999"]
    assert portfolio["margin_observation"]["status"] == "DERIVED"
    assert portfolio["margin_observation"]["as_of"] == "2026-12-01"

    evaluated = bmc.generate_market_compass_projection(portfolio=portfolio, reentry_watch={"candidates": []})
    assert [i["security_code"] for i in evaluated["current_holdings"]] == ["9999"]
    rendered = bmc.render_market_compass_page(evaluated, generated_on="2026-12-19")
    assert "信用建玉（推定）:</strong> 2銘柄" in rendered
    assert "6622 ダイヘン（信用買 300株）" in rendered
    assert "3291 売建（信用売 100株）" in rendered
    assert "3291 売建（信用買 100株）" in rendered  # Rei P3-3: buy and sell of one code count as 1 security
    assert '<time datetime="2026-12-01">' in rendered
    assert "信用建玉がないという意味ではありません" in rendered
    assert "旧信用" not in rendered


def _margin_observation(*rows: tuple[str, str, str, object]) -> dict:
    return {
        "status": "DERIVED",
        "as_of": "2026-12-01",
        "positions": [
            {"security_code": c, "security_name": n, "position_type": k, "quantity": q} for c, n, k, q in rows
        ],
    }


def test_margin_items_are_unbreakable_units_and_sentence_names_the_broker_screen():
    """#1652 仕様1・2（⭐️ミナ D-P3-1 / D-P3-2）: 各項目を折れない単位にし、「画面」の主語を明示する。"""
    rendered = "\n".join(
        bmc._render_margin_observation(
            _margin_observation(
                ("7806", "MTG", "margin_long", 100),
                ("7011", "三菱重工業", "margin_long", 100),
                ("7011", "三菱重工業", "margin_long", 200),
            ),
            "2026-12-19",
        )
    )
    # ⭐️ミナ D-P2-1: 単位は inline-block + max-width（1行より長い項目でもページを横にはみ出させない）、
    # 区切り「、」は単位の内側の末尾（「、」だけが1行にならない）。nowrap は長い項目がはみ出すので使わない。
    assert (
        '<span style="display: inline-block; max-width: 100%">7806 MTG（信用買 100株）、</span>'
        '<span style="display: inline-block; max-width: 100%">7011 三菱重工業（信用買 300株）</span>'
    ) in rendered
    assert "white-space: nowrap" not in rendered
    assert "</span>、" not in rendered
    assert "証券会社の画面に株数が出ないため、数量は推定です。" in rendered
    assert "。画面に株数が出ないため" not in rendered
    assert "画面に株数が出ないため数量は推定で" not in rendered
    assert "2銘柄" in rendered


def test_margin_quantity_that_is_not_a_number_is_shown_as_unknown_not_zero():
    """#1652 仕様3: 株数が欠けた・文字列・負数・真偽値の行があれば、その項目は合計せず「株数不明」。"""
    for bad in (None, "100", -100, True, 1.5):
        rendered = "\n".join(
            bmc._render_margin_observation(
                _margin_observation(
                    ("6622", "ダイヘン", "margin_long", 100),
                    ("6622", "ダイヘン", "margin_long", bad),
                    ("3291", "売建", "margin_short", 200),
                ),
                "2026-12-19",
            )
        )
        assert "6622 ダイヘン（信用買 株数不明）" in rendered, bad
        assert "信用買 0株" not in rendered, bad
        assert "6622 ダイヘン（信用買 100株）" not in rendered, bad
        assert "3291 売建（信用売 200株）" in rendered, bad
        assert "2銘柄" in rendered, bad

    missing_first = "\n".join(
        bmc._render_margin_observation(
            _margin_observation(("6622", "ダイヘン", "margin_long", None), ("6622", "ダイヘン", "margin_long", 100)),
            "2026-12-19",
        )
    )
    assert "6622 ダイヘン（信用買 株数不明）" in missing_first


def test_margin_quantity_zero_is_a_number_and_is_summed():
    rendered = "\n".join(
        bmc._render_margin_observation(
            _margin_observation(("6622", "ダイヘン", "margin_long", 0), ("6622", "ダイヘン", "margin_long", 100)),
            "2026-12-19",
        )
    )
    assert "6622 ダイヘン（信用買 100株）" in rendered
    assert "株数不明" not in rendered


def test_unreadable_margin_is_not_shown_as_no_margin(tmp_path, monkeypatch):
    for margin in (None, '{"positions": []}'):
        current, margin_path = _write_portfolio_sources(tmp_path, margin)
        if margin is None and margin_path.exists():
            margin_path.unlink()
        monkeypatch.setattr(bmc, "PORTFOLIO_FILE", current)
        monkeypatch.setattr(bmc, "MARGIN_POSITIONS_FILE", margin_path)
        portfolio = bmc.get_default_portfolio()
        assert portfolio["margin_observation"]["status"] == "UNKNOWN"
        assert [p["security_code"] for p in portfolio["positions"]] == ["9999"]
        evaluated = bmc.generate_market_compass_projection(portfolio=portfolio, reentry_watch={"candidates": []})
        rendered = bmc.render_market_compass_page(evaluated, generated_on="2026-12-19")
        assert "ゼロ（信用建玉なし）とはみなしません" in rendered


def test_observed_zero_margin_says_none(tmp_path, monkeypatch):
    current, margin_path = _write_portfolio_sources(
        tmp_path, '{"observed_at": "2026-12-04T08:00:00+09:00", "positions": []}'
    )
    monkeypatch.setattr(bmc, "PORTFOLIO_FILE", current)
    monkeypatch.setattr(bmc, "MARGIN_POSITIONS_FILE", margin_path)
    evaluated = bmc.generate_market_compass_projection(
        portfolio=bmc.get_default_portfolio(), reentry_watch={"candidates": []}
    )
    rendered = bmc.render_market_compass_page(evaluated, generated_on="2026-12-19")
    assert "信用建玉:</strong> なし（観測で建玉が0件）" in rendered


# --- #1748: 節3の売却日なし表記と 320px の折りたたみ内の幅 ---------------------------


def _evaluated_with_one_exit_date_removed():
    import copy

    evaluated = copy.deepcopy(bmc.generate_market_compass_projection())
    target = evaluated["reentry_watch"][0]
    candidate = dict(target.get("reentry_candidate") or {})
    candidate.pop("exit_date", None)
    target["reentry_candidate"] = candidate
    return evaluated, target


def test_history_card_without_exit_date_says_exit_date_unknown_not_candidate():
    """#1748 AC1: 売却確定日が無い記録は「売却日不明」。「売却済み候補」は生成物のどこにも出さない。"""
    evaluated, target = _evaluated_with_one_exit_date_removed()
    card = bmc._render_security_card(target, is_current_holding=False)
    assert '<span class="mc-meta-item">売却日不明' in card
    assert "売却確定日" not in card

    rendered = bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON)
    assert card in _history_section(rendered)
    assert "売却済み候補" not in rendered
    # 実データの生成物にも出ない。
    assert "売却済み候補" not in _real_rendered()


def test_history_card_with_exit_date_keeps_exit_date_label():
    """#1748 AC2: 売却確定日がある記録は今までどおり「売却確定日: <日付>」。"""
    evaluated = bmc.generate_market_compass_projection()
    section = _history_section(bmc.render_market_compass_page(evaluated, generated_on=GENERATED_ON))
    for item in evaluated["reentry_watch"]:
        exit_date = (item.get("reentry_candidate") or {}).get("exit_date")
        assert exit_date, f"exit_date がない記録: {item.get('security_code')}"
        card = bmc._render_security_card(item, is_current_holding=False)
        assert f'<span class="mc-meta-item">売却確定日: {exit_date}' in card
        assert "売却日不明" not in card
        assert card in section


def test_history_cards_drop_frame_and_side_padding_only_inside_history_details():
    """#1748 AC3 の静的な裏付け: 枠と左右の余白をなくすのは節3の折りたたみの中のカードだけ。"""
    rendered = _real_rendered()
    style = rendered.split("<style>", 1)[1].split("</style>", 1)[0]
    rule = (
        ".mc-history-details .mc-card { border: 0; border-top: 1px solid var(--codex-border-subtle, #d4c8b6); "
        "border-radius: 0; padding-left: 0; padding-right: 0; }"
    )
    assert rule in style
    # 節1・節2のカード（.mc-card 全体）の規則は変えない。
    assert "\n.mc-card { min-width: 0; }\n" in style
    card_rules = [line for line in style.splitlines() if ".mc-card {" in line or ".mc-card{" in line]
    assert card_rules == [".mc-card { min-width: 0; }", rule]
    # 色は既存のトークンだけ（新しい --codex-* を定義しない）。
    assert "--codex-border-subtle" in rule
    assert "--codex-" not in style.replace("var(--codex-", "")


def test_page_breadcrumb_is_hidable_by_shared_shell_and_japanese():
    """#1750 Scope 2: ページ側パンくずは共通シェルの判定（main .breadcrumb）の対象で、文字は Home / 市場コンパス。"""
    rendered = _real_rendered()
    expected = '  <p class="mc-breadcrumb breadcrumb"><a href="{{ \'/\' | relative_url }}">Home</a> / 市場コンパス</p>'
    assert expected in rendered.splitlines()
    assert "Research / Market Compass" not in rendered
    breadcrumbs = [line for line in rendered.splitlines() if "breadcrumb" in line and "<p " in line]
    assert breadcrumbs == [expected]
    # 共通パンくず（Home / 判断する / 市場コンパス）と最後の項目・全項目が一致し、シェルの判定で隠れる。
    import json

    nav = json.loads((HERE / "navigation-v1.json").read_text(encoding="utf-8"))
    row = next(r for r in nav["routes"] if r.get("route") == "/research/market-compass/")
    stage = next(s for s in nav["navigation_groups"] if s["id"] == row["primary_journey_stage"])
    shared_labels = ["Home", stage["label_ja"], row["user_facing_label_ja"]]
    assert shared_labels == ["Home", "判断する", "市場コンパス"]
    page_segments = ["Home", "市場コンパス"]
    assert page_segments[-1] == shared_labels[-1]
    assert all(label in shared_labels for label in page_segments)


def test_security_code_chip_does_not_wrap():
    """#1750 Scope 3（⭐️ミナ D-P3-1）: 320px で銘柄コードのチップが「458 / 8」と折れない。"""
    rendered = _real_rendered()
    style = rendered.split("<style>", 1)[1].split("</style>", 1)[0]
    rules = [line for line in style.splitlines() if line.startswith(".mc-code ")]
    assert rules == [
        ".mc-code { font-weight: bold; background: var(--codex-border-subtle, #e5ded0); padding: 0.1rem 0.4rem; "
        "border-radius: 0.2rem; font-size: 0.85rem; white-space: nowrap; }"
    ]


def test_subtitle_and_section_headings_are_japanese_only():
    """#1755（⭐️ミナ D-P3-1）: 副題と節1・2・4の見出しから英語の括弧書き・内部識別子を外す。節3は不変。"""
    rendered = _real_rendered()
    assert '<p class="mc-subtitle">読み取り専用の観測記録（売買の推奨・発注はしない）</p>' in rendered
    titles = [
        line.strip()
        for line in rendered.splitlines()
        if line.strip().startswith('<h2 class="mc-section-title">')
    ]
    assert titles == [
        '<h2 class="mc-section-title">1. マクロリスク状況（日銀の早期警戒）</h2>',
        '<h2 class="mc-section-title">2. 現在保有の危険管理</h2>',
        '<h2 class="mc-section-title">3. 売却済み銘柄の過去の観測記録（2026-08 時点・更新停止）</h2>',
        '<h2 class="mc-section-title">4. 未確定状態・データ品質と原則</h2>',
    ]
    for old in (
        "Market Compass v0.1",
        "読み取り専用エビデンス",
        "BOJ Early Warning #512",
        "(Current Holdings)",
        "Data Quality & Fail-Closed",
    ):
        assert old not in rendered, old
    # Non-goals: Authority の行と重要ルールの行は残す
    assert "BOJ RED != 全銘柄AVOID" in rendered


def test_section1_and_section2_body_labels_are_japanese_only():
    """#1758（⭐️ミナ D-P3-1・❤️レイ P3-1）: 節1・節2の本文ラベルから英語の括弧書きを外す。意味は変えない。"""
    rendered = _real_rendered()
    lines = [line.strip() for line in rendered.splitlines()]
    assert "<p>日銀政策金利・マクロ先行リスク指標:" in lines
    assert "<strong>保有ポジション状態:</strong> <code>data/portfolio/current.json</code>" in lines
    for old in ("(BOJ Sensor State)", "(Canonical Portfolio)"):
        assert old not in rendered, old
    # Non-goals: 重要ルールの行と Authority の行は残す
    assert "<code>BOJ RED != 全銘柄AVOID</code>" in rendered
    assert '<p class="mc-meta">Authority: <code>READ_ONLY_EVIDENCE</code></p>' in rendered
