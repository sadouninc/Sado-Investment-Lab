"""Build owner-facing Market Compass Pages projection for #586 B4."""

from __future__ import annotations

import html
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

PAGES_DIR = Path(__file__).resolve().parent
if str(PAGES_DIR) not in sys.path:
    sys.path.insert(0, str(PAGES_DIR))

from data_date import parse_data_date, render_data_date

from scripts.market_compass_state_evaluator import (
    evaluate_market_compass_universe_states,
)
from scripts.market_compass_universe_projection import (
    project_market_compass_universe,
)
from scripts.portfolio_source_reader import (
    MARGIN_TYPES,
    read_cash_source,
    read_margin_source,
)

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site-src"
OUTPUT_FILE = SITE / "research" / "market-compass" / "index.md"

PORTFOLIO_FILE = ROOT / "data" / "portfolio" / "current.json"
MARGIN_POSITIONS_FILE = ROOT / "data" / "portfolio" / "margin-positions.json"
MARGIN_SIDE_LABELS = {"margin_long": "信用買", "margin_short": "信用売"}
REENTRY_WATCH_FILE = ROOT / "06_Research" / "market_compass" / "w33_reentry_watch_v0_1.json"
SUBSECTOR_MAPPING_FILE = ROOT / "data" / "masters" / "security-subsector-mapping-v1.json"

STATE_JAPANESE_LABELS = {
    "AVOID": "危険回避 (AVOID)",
    "WATCH": "要観察 (WATCH)",
    "BUY_WATCH": "買い候補を監視 (BUY WATCH)",
    "REENTRY_READY": "再参入準備 (RE-ENTRY READY)",
}

INTEGRITY_JAPANESE_LABELS = {
    "PASS": "適合 (PASS)",
    "REVIEW": "要確認 (REVIEW)",
    "FAIL": "不合格 (FAIL)",
    "UNKNOWN": "不明 (UNKNOWN)",
}

AUTHORITY_JAPANESE_LABELS = {
    "VERIFIED": "確認済み (VERIFIED)",
    "PROVISIONAL": "仮確定 (PROVISIONAL)",
    "MISMATCH": "不一致 (MISMATCH)",
    "STALE": "期限切れ (STALE)",
    "STALE_RELATIVE_TO_EXIT": "売却確定後更新待ち (STALE_RELATIVE_TO_EXIT)",
    "UNKNOWN": "不明 (UNKNOWN)",
}

STATE_VISUAL_ROLES = {
    "AVOID": "critical",
    "WATCH": "challenging",
    "BUY_WATCH": "normal",
    "REENTRY_READY": "supportive",
}

INTEGRITY_VISUAL_ROLES = {
    "PASS": "supportive",
    "REVIEW": "challenging",
    "FAIL": "critical",
    "UNKNOWN": "unknown",
}

AUTHORITY_VISUAL_ROLES = {
    "VERIFIED": "supportive",
    "PROVISIONAL": "challenging",
    "MISMATCH": "critical",
    "STALE": "stale",
    "STALE_RELATIVE_TO_EXIT": "stale",
    "UNKNOWN": "unknown",
}


def load_json_file(path: Path) -> dict[str, Any] | None:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
    return None


def get_default_portfolio() -> dict[str, Any]:
    """現物は ``current.json``（VERIFIED）、信用建玉は ``margin-positions.json``（DERIVED）から読む（#1232）。

    推定の信用数量を確認済みの保有として扱わないため、``positions`` には現物だけを入れ、
    信用建玉は ``margin_observation`` に出所と基準日つきで分けて持つ。``current.json`` に残る
    旧形式の信用行は使わない。信用建玉を読めないときも「信用なし」とはみなさない。
    """
    loaded = load_json_file(PORTFOLIO_FILE)
    if loaded is None:
        portfolio: dict[str, Any] = {
            "schema_version": 1,
            "as_of": "UNKNOWN",
            "verification_status": "PROVISIONAL",
            "positions": [],
        }
    else:
        portfolio = dict(loaded)
        try:
            portfolio["positions"] = read_cash_source(PORTFOLIO_FILE)["positions"]
        except (OSError, ValueError, TypeError):
            rows = loaded.get("positions")
            portfolio["positions"] = [
                row for row in (rows if isinstance(rows, list) else [])
                if not (isinstance(row, dict) and row.get("position_type") in MARGIN_TYPES)
            ]
    try:
        margin = read_margin_source(MARGIN_POSITIONS_FILE)
    except (OSError, ValueError, TypeError):
        portfolio["margin_observation"] = {"status": "UNKNOWN", "as_of": None, "positions": None}
    else:
        portfolio["margin_observation"] = {"status": "DERIVED", **margin}
    return portfolio


def get_default_reentry_watch() -> dict[str, Any]:
    loaded = load_json_file(REENTRY_WATCH_FILE)
    if loaded is not None and isinstance(loaded, dict):
        return loaded
    return {
        "schema_version": "market_compass_reentry_watch_v0.1",
        "as_of": "UNKNOWN",
        "macro_state": "UNKNOWN",
        "candidates": [],
    }


def get_default_subsector_evidence() -> dict[str, dict[str, Any]]:
    """Production default: no intraday subsector evidence (#1229 slice B).

    The production builder must not read test-only data. Until a real,
    scheduled evidence supply exists, every security resolves fail-closed to
    UNKNOWN / MISSING_SUBSECTOR_EVIDENCE. Callers that hold real evidence pass
    it explicitly via ``subsector_evidence``.
    """
    return {}


def get_default_subsector_mapping() -> dict[str, Any] | None:
    return load_json_file(SUBSECTOR_MAPPING_FILE)


def generate_market_compass_projection(
    portfolio: dict[str, Any] | None = None,
    reentry_watch: dict[str, Any] | None = None,
    subsector_evidence: dict[str, dict[str, Any]] | None = None,
    subsector_mapping: dict[str, Any] | None = None,
    evidence_as_of: str | None = None,
    expected_taxonomy_version: str = "v1",
) -> dict[str, Any]:
    port = portfolio if portfolio is not None else get_default_portfolio()
    reentry = reentry_watch if reentry_watch is not None else get_default_reentry_watch()
    evidence = subsector_evidence if subsector_evidence is not None else get_default_subsector_evidence()
    mapping = subsector_mapping if subsector_mapping is not None else get_default_subsector_mapping()

    resolved_as_of = (
        evidence_as_of
        if evidence_as_of is not None
        else (reentry.get("as_of") or port.get("as_of") or "UNKNOWN")
    )

    universe = project_market_compass_universe(
        port,
        reentry,
        evidence,
        evidence_as_of=resolved_as_of,
        expected_taxonomy_version=expected_taxonomy_version,
        mapping=mapping,
    )

    evaluated = evaluate_market_compass_universe_states(universe)
    evaluated["macro_state"] = reentry.get("macro_state", "UNKNOWN")
    # #1229 D: 売却済み銘柄の記録（W33 ファイル）そのものの観測日。節の「データの日付」に使う。
    evaluated["reentry_watch_as_of"] = reentry.get("as_of")
    # #1232: 信用建玉（推定）は確認済みの保有と分けて、節2の注記にだけ出す。
    evaluated["margin_observation"] = port.get("margin_observation")
    return evaluated


def _render_state_badge(state: str | None, evaluation_status: str | None = None) -> str:
    if evaluation_status == "UNKNOWN" or state is None:
        return '<span class="mc-badge mc-badge-unknown codex-status-chip" data-state="unknown">未評価 / 不明 (UNKNOWN)</span>'
    label = STATE_JAPANESE_LABELS.get(state, f"{state}")
    css_class = f"mc-badge-{state.lower().replace('_', '-')}"
    visual_role = STATE_VISUAL_ROLES.get(state, "unknown")
    return f'<span class="mc-badge {css_class} codex-status-chip" data-state="{visual_role}">{html.escape(label)}</span>'


def _render_integrity_badge(integrity: str | None) -> str:
    val = (integrity or "UNKNOWN").upper()
    label = INTEGRITY_JAPANESE_LABELS.get(val, val)
    css_class = f"mc-integrity-{val.lower()}"
    visual_role = INTEGRITY_VISUAL_ROLES.get(val, "unknown")
    return f'<span class="mc-integrity-badge {css_class} codex-status-chip" data-state="{visual_role}">{html.escape(label)}</span>'


def _render_authority_badge(status: str | None) -> str:
    val = status or "UNKNOWN"
    label = AUTHORITY_JAPANESE_LABELS.get(val, val)
    css_class = f"mc-authority-{val.lower().replace('_', '-')}"
    visual_role = AUTHORITY_VISUAL_ROLES.get(val, "unknown")
    return f'<span class="mc-authority-badge {css_class} codex-status-chip" data-state="{visual_role}">{html.escape(label)}</span>'


def _render_score_value(val: float | int | None) -> str:
    if val is None:
        return '<span class="mc-score-unknown">UNKNOWN</span>'
    return f"<strong>{val}</strong>"


def _render_security_card(item: dict[str, Any], is_current_holding: bool) -> str:
    code = html.escape(str(item.get("security_code", "")))
    name = html.escape(str(item.get("security_name", "") or "名称未設定"))
    state = item.get("market_compass_state")
    eval_status = item.get("evaluation_status")
    integrity = item.get("fundamental_integrity")
    authority = item.get("portfolio_authority_status")
    score_total = item.get("score_total")
    scores = item.get("scores") or {}
    position = item.get("position") or {}
    reentry = item.get("reentry_candidate") or {}

    quantity = position.get("quantity") if is_current_holding else None
    pos_type = position.get("position_type") if is_current_holding else None
    exit_date = reentry.get("exit_date") if not is_current_holding else None

    lines: list[str] = []
    lines.append('<article class="mc-card codex-summary-card">')

    # Card header: Security Code & Name + Badges
    lines.append('  <div class="mc-card-header">')
    lines.append('    <div class="mc-card-title">')
    lines.append(f'      <span class="mc-code">{code}</span>')
    lines.append(f'      <h3 class="mc-name">{name}</h3>')
    lines.append("    </div>")
    lines.append('    <div class="mc-badges">')
    lines.append(f"      {_render_state_badge(state, eval_status)}")
    lines.append(f"      {_render_integrity_badge(integrity)}")
    lines.append("    </div>")
    lines.append("  </div>")

    # Card meta: Position/Candidate details + Authority
    lines.append('  <div class="mc-card-meta">')
    if is_current_holding:
        pos_type_str = f" ({html.escape(str(pos_type))})" if pos_type else ""
        qty_str = f"保有数: {quantity}株{pos_type_str}" if quantity is not None else "現在保有"
        lines.append(f'    <span class="mc-meta-item">{qty_str}</span>')
    else:
        # #1748: 売却確定日が無い記録は「売却日不明」と書く（「候補」は今の売買の候補と読めるため使わない）。
        exit_str = f"売却確定日: {html.escape(str(exit_date))}" if exit_date else "売却日不明"
        exit_price = reentry.get("exit_price")
        benchmark = reentry.get("benchmark")
        meta_items = [exit_str]
        if exit_price is not None:
            meta_items.append(f"売却価格: {exit_price}円")
        if benchmark:
            meta_items.append(f"ベンチマーク: {html.escape(str(benchmark))}")
        lines.append(f'    <span class="mc-meta-item">{" | ".join(meta_items)}</span>')

    if authority:
        lines.append(f'    <span class="mc-meta-item">権限状態: {_render_authority_badge(authority)}</span>')
    lines.append("  </div>")

    # Warning banner if REENTRY_READY
    if state == "REENTRY_READY":
        lines.append('  <div class="mc-warning-banner codex-alert" data-state="critical">')
        lines.append('    <strong>⚠️ RE-ENTRY READY (再参入準備)</strong>')
        lines.append('    <p>スクリーニング条件への合致を示しています。実際の購入決定や売買発注を意味するものではありません。</p>')
        lines.append("  </div>")

    # Summary score bar
    lines.append('  <div class="mc-score-summary">')
    lines.append(f'    <span class="mc-score-label">総合スコア:</span>')
    lines.append(f'    <span class="mc-score-total">{_render_score_value(score_total)}</span>')
    lines.append("  </div>")

    # Collapsible Details for Score Components and Evidence (Progressive Disclosure)
    lines.append('  <details class="mc-card-details codex-disclosure">')
    lines.append("    <summary>スコア内訳・詳細エビデンス表示</summary>")
    lines.append('    <div class="mc-details-body">')
    lines.append('      <ul class="mc-score-breakdown">')
    lines.append(f'        <li><span>過度下落 (Excess Decline):</span> {_render_score_value(scores.get("excess_decline"))}</li>')
    lines.append(f'        <li><span>バリュエーションリセット (Valuation Reset):</span> {_render_score_value(scores.get("valuation_reset"))}</li>')
    lines.append(f'        <li><span>ファンダメンタル強度 (Fundamental Strength):</span> {_render_score_value(scores.get("fundamental_strength"))}</li>')
    lines.append(f'        <li><span>リスク安定化 (Risk Stabilization):</span> {_render_score_value(scores.get("risk_stabilization"))}</li>')
    lines.append("      </ul>")

    intraday = item.get("intraday_evidence") or {}
    if intraday:
        ev_status = html.escape(str(intraday.get("status", "UNKNOWN")))
        ev_reason = html.escape(str(intraday.get("reason", "N/A")))
        lines.append('      <div class="mc-evidence-info">')
        lines.append(f'        <small>日中エビデンス状態: {ev_status} (理由: {ev_reason})</small>')
        lines.append("      </div>")

    lines.append("    </div>")
    lines.append("  </details>")

    lines.append("</article>")
    return "\n".join(lines)


def _render_margin_observation(observation: dict[str, Any] | None, generated_on: date | str) -> list[str]:
    """節2の注記: 信用建玉は推定のため確認済みの保有に入れていないこと（#1232）。"""
    if not isinstance(observation, dict):
        return []
    rows = observation.get("positions")
    if observation.get("status") != "DERIVED" or not isinstance(rows, list):
        return [
            (
                '      <p><strong>信用建玉:</strong> 観測を確認できません。この節に信用建玉が出ていなくても、'
                'ゼロ（信用建玉なし）とはみなしません。</p>'
            )
        ]
    date_line = "      " + render_data_date(observation.get("as_of"), generated_on, label="信用建玉の観測基準日")
    if not rows:
        return ['      <p><strong>信用建玉:</strong> なし（観測で建玉が0件）。</p>', date_line]
    # None = 株数不明。1行でも数値でない株数があれば、その項目は合計しない（0株や一部だけの合計を出さない、#1652）。
    totals: dict[tuple[str, str, str], int | None] = {}
    for row in rows:
        key = (str(row.get("security_code")), str(row.get("security_name")), str(row.get("position_type")))
        quantity = row.get("quantity")
        valid = isinstance(quantity, int) and not isinstance(quantity, bool) and quantity >= 0
        previous = totals.get(key, 0)
        totals[key] = None if previous is None or not valid else previous + quantity
    # 各項目は行内で折れない単位（inline-block）。1行より長い項目だけは単位の中で折り返し、
    # ページを横にはみ出させない（max-width、⭐️ミナ D-P2-1）。区切り「、」は単位の内側の末尾に置く。
    entries = [
        f"{html.escape(code)} {html.escape(name)}（{MARGIN_SIDE_LABELS.get(kind, '信用')} "
        f"{'株数不明' if quantity is None else f'{quantity}株'}）"
        for (code, name, kind), quantity in totals.items()
    ]
    items = "".join(
        f'<span style="display: inline-block; max-width: 100%">{entry}{"、" if index < len(entries) - 1 else ""}</span>'
        for index, entry in enumerate(entries)
    )
    return [
        (
            f'      <p><strong>信用建玉（推定）:</strong> {len({code for code, _, _ in totals})}銘柄。'
            '証券会社の画面に株数が出ないため、数量は推定です。この節の「確認済みの保有」には入れていません'
            '（信用建玉がないという意味ではありません）。'
            '出所: <code>data/portfolio/margin-positions.json</code></p>'
        ),
        f'      <p>{items}</p>',
        date_line,
    ]


def render_market_compass_page(
    evaluated_universe: dict[str, Any],
    boj_status: str | None = None,
    *,
    generated_on: date | str,
) -> str:
    """市場コンパスのページ本文。``generated_on`` は Pages の生成日（JST）で、呼び出し側が1回だけ決めて渡す（#1189）。"""
    as_of = evaluated_universe.get("as_of", "UNKNOWN")
    macro_state = boj_status if boj_status is not None else evaluated_universe.get("macro_state", "UNKNOWN")

    current_holdings = evaluated_universe.get("current_holdings", [])
    reentry_watch = evaluated_universe.get("reentry_watch", [])
    membership_unknown = evaluated_universe.get("membership_unknown", [])

    page: list[str] = []
    page.append("---")
    page.append("layout: site")
    page.append("title: 市場コンパス")
    page.append("description: 市場の先行リスク変化・保有株の危険管理・売却済み銘柄の過去の観測記録をread-only投影")
    page.append("permalink: /research/market-compass/")
    page.append("---")
    page.append("")

    # Custom styles inline for mobile density (390px/320px support) & clear visual hierarchy
    page.append("<style>")
    page.append("""
.mc-container { max-width: 100%; box-sizing: border-box; word-break: break-word; }
.mc-header { margin-bottom: 1.5rem; }
.mc-breadcrumb { font-size: 0.85rem; color: var(--codex-text-muted, #666); margin-bottom: 0.5rem; }
.mc-section { margin-top: 2rem; margin-bottom: 2rem; }
.mc-section-title { font-size: 1.25rem; border-bottom: 2px solid var(--codex-border-emphasis, #a79678); padding-bottom: 0.3rem; margin-bottom: 1rem; }
.mc-grid { display: grid; grid-template-columns: 1fr; gap: 1rem; }
@media (min-width: 768px) { .mc-grid { grid-template-columns: repeat(2, 1fr); } }
.mc-card { min-width: 0; }
/* #1748: 節3の折りたたみの中だけ、カードの枠と左右の余白をなくして 320px でも本文の幅を確保する（区切りは上の線1本）。 */
.mc-history-details .mc-card { border: 0; border-top: 1px solid var(--codex-border-subtle, #d4c8b6); border-radius: 0; padding-left: 0; padding-right: 0; }
.mc-card-header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 0.5rem; margin-bottom: 0.5rem; }
.mc-card-title { display: flex; align-items: center; gap: 0.5rem; }
.mc-code { font-weight: bold; background: var(--codex-border-subtle, #e5ded0); padding: 0.1rem 0.4rem; border-radius: 0.2rem; font-size: 0.85rem; white-space: nowrap; }
.mc-name { margin: 0; font-size: 1.05rem; }
.mc-badges { display: flex; flex-wrap: wrap; gap: 0.3rem; }
.mc-badge, .mc-integrity-badge, .mc-authority-badge { font-size: 0.75rem; }
.mc-card-meta { font-size: 0.8rem; color: var(--codex-text-muted, #555); margin-bottom: 0.5rem; display: flex; flex-wrap: wrap; gap: 0.8rem; }
.mc-warning-banner { font-size: 0.8rem; margin: 0.5rem 0; }
.mc-warning-banner p { margin: 0.2rem 0 0 0; }
.mc-score-summary { display: flex; align-items: center; justify-content: space-between; font-size: 0.9rem; border-top: 1px dashed var(--codex-border-subtle, #d4c8b6); padding-top: 0.4rem; margin-top: 0.4rem; }
.mc-score-total { font-size: 1.1rem; }
.mc-card-details summary { font-size: 0.8rem; cursor: pointer; color: var(--codex-accent-brass, #7f6436); margin-top: 0.4rem; }
.mc-details-body { font-size: 0.8rem; margin-top: 0.4rem; padding-top: 0.4rem; border-top: 1px dotted var(--codex-border-subtle, #ccc); }
.mc-score-breakdown { list-style: none; padding-left: 0; margin: 0 0 0.4rem 0; }
.mc-score-breakdown li { display: flex; justify-content: space-between; margin-bottom: 0.2rem; }
.mc-macro-panel { margin-bottom: 1.5rem; }
.mc-macro-status { font-weight: bold; }
.mc-notice-box { font-size: 0.85rem; margin-bottom: 1rem; }
""")
    page.append("</style>")
    page.append("")

    page.append('<div class="mc-container codex-page-shell">')

    # Breadcrumb & Page Header
    page.append('  <p class="mc-breadcrumb breadcrumb"><a href="{{ \'/\' | relative_url }}">Home</a> / 市場コンパス</p>')
    page.append('  <div class="mc-header codex-page-header">')
    page.append('    <h1>🧭 市場コンパス</h1>')
    page.append('    <p class="mc-subtitle">Market Compass v0.1 · 読み取り専用エビデンス</p>')
    # #1189 I1: 観測基準日と「何日前か」を共通部品で出す（上流の判定なし＝パターン1。判定はしない）。
    page.append("    " + render_data_date(as_of, generated_on, label="観測基準日"))
    page.append('    <p class="mc-meta">Authority: <code>READ_ONLY_EVIDENCE</code></p>')
    page.append('  </div>')

    # Macro Risk Context Section (#512 BOJ Early Warning)
    page.append('  <section class="mc-section">')
    page.append('    <h2 class="mc-section-title">1. マクロリスク状況 (BOJ Early Warning #512)</h2>')
    page.append('    <div class="mc-macro-panel">')

    boj_upper = (macro_state or "UNKNOWN").upper()
    boj_label_map = {
        "GREEN": "GREEN (緑 / 観測非活性)",
        "ORANGE": "ORANGE (橙 / シャドー観測)",
        "RED": "RED (赤 / アクティブ観測)",
        "UNKNOWN": "UNKNOWN (不明)",
    }
    boj_label = boj_label_map.get(boj_upper, boj_upper)
    boj_visual_role = {
        "GREEN": "supportive",
        "ORANGE": "challenging",
        "RED": "critical",
        "UNKNOWN": "unknown",
    }.get(boj_upper, "unknown")
    css_boj = f"mc-macro-{boj_upper.lower()}"

    page.append('      <p>日銀政策金利・マクロ先行リスク指標 (BOJ Sensor State):')
    page.append(f'        <span class="mc-macro-status {css_boj} codex-status-chip" data-state="{boj_visual_role}">{html.escape(boj_label)}</span>')
    page.append('      </p>')
    page.append('      <small style="color: var(--codex-text-muted, #555);">')
    page.append('        ※ <strong>重要ルール:</strong> <code>BOJ RED != 全銘柄AVOID</code>、<code>RE-ENTRY READY != BOJリスク消失</code>。')
    page.append('        BOJシグナルはポートフォリオ全体のマクロ環境コンテキストであり、個別銘柄のAVOID/BUY判定を単体で生成しません。')
    page.append('      </small>')
    page.append('    </div>')
    page.append('  </section>')

    # Section A: Current Holdings (現在保有の危険管理)
    page.append('  <section class="mc-section">')
    page.append('    <h2 class="mc-section-title">2. 現在保有の危険管理 (Current Holdings)</h2>')
    page.append('    <div class="mc-notice-box codex-alert">')
    page.append('      <strong>保有ポジション状態 (Canonical Portfolio):</strong> <code>data/portfolio/current.json</code>')
    has_provisional = any(
        item.get("portfolio_authority_status") == "PROVISIONAL"
        for item in current_holdings + membership_unknown
    )
    if has_provisional:
        page.append('      <p>⚠️ <strong>注意:</strong> 現在のポートフォリオ状態は <code>PROVISIONAL</code> (仮確定) です。最新の約定明細照合まで <code>VERIFIED</code> として扱われません。</p>')
    page.extend(_render_margin_observation(evaluated_universe.get("margin_observation"), generated_on))
    page.append('    </div>')

    if current_holdings:
        page.append('    <div class="mc-grid codex-summary-grid">')
        for item in current_holdings:
            page.append(_render_security_card(item, is_current_holding=True))
        page.append('    </div>')
    else:
        page.append('    <p>現在保有中の銘柄はありません。</p>')
    page.append('  </section>')

    # Section B: 売却済み銘柄の過去の観測記録（#1229 D）。
    # W33 の記録は更新経路がなく 2026-08 時点で止まっているため、今の候補ではなく過去の記録として出す。
    # カードの中身（状態・点数）と判定ロジックは変えない。
    reentry_as_of = evaluated_universe.get("reentry_watch_as_of")
    reentry_date = parse_data_date(reentry_as_of)
    period = f"{reentry_date.year}-{reentry_date.month:02d} 時点" if reentry_date else "時点不明"
    record_point = f"{reentry_date.isoformat()} 時点の記録" if reentry_date else "観測日が不明な記録"
    page.append('  <section class="mc-section mc-history-section">')
    page.append(f'    <h2 class="mc-section-title">3. 売却済み銘柄の過去の観測記録（{period}・更新停止）</h2>')
    page.append("    " + render_data_date(reentry_as_of, generated_on, label="観測日"))
    page.append('    <div class="mc-notice-box codex-alert">')
    page.append('      <p style="margin:0;">※ ここに並ぶのは、売却した銘柄をその後どう動いたか確かめるために残している<strong>過去の観測記録</strong>です。今の売買の候補ではなく、「買い推奨」でもありません。現在保有銘柄とは分けて表示しています。</p>')
    page.append('      <p style="margin:0.4rem 0 0 0;">この記録を更新する仕組みはまだありません。作り直しは保有データ（#1175）と価格の取得元（#1253）の判断後です。</p>')
    page.append('    </div>')

    if reentry_watch:
        page.append('    <details class="mc-history-details codex-disclosure">')
        page.append(
            f'      <summary>{len(reentry_watch)}件 · {html.escape(record_point)}・更新されていません</summary>'
        )
        page.append('      <div class="mc-grid codex-summary-grid">')
        for item in reentry_watch:
            page.append(_render_security_card(item, is_current_holding=False))
        page.append('      </div>')
        page.append('    </details>')
    else:
        page.append('    <p>過去の観測記録はありません。</p>')
    page.append('  </section>')

    # Section C: Membership Unknown / Data Quality & Semantics
    page.append('  <section class="mc-section">')
    page.append('    <h2 class="mc-section-title">4. 未確定状態・データ品質と原則 (Data Quality & Fail-Closed)</h2>')

    if membership_unknown:
        page.append('    <div class="mc-notice-box codex-alert" data-state="unknown">')
        page.append('      <strong>未確定銘柄 (Membership UNKNOWN):</strong>')
        page.append('      <p>以下の銘柄はポートフォリオ権限不確定または売却確定日照合待ちのため、Fail-Closed セマンティクスにより <code>BUY_WATCH</code> / <code>REENTRY_READY</code> に昇格せず <code>UNKNOWN</code> として保護されています。</p>')
        page.append('      <ul>')
        for item in membership_unknown:
            c = html.escape(str(item.get("security_code")))
            n = html.escape(str(item.get("security_name", "名称不明")))
            m = html.escape(str(item.get("membership")))
            page.append(f'        <li>銘柄 {c} ({n}) - 区分: <code>{m}</code></li>')
        page.append('      </ul>')
        page.append('    </div>')

    page.append('    <div class="mc-notice-box codex-alert">')
    page.append('      <h3>🔒 Read-Only & Fail-Closed セマンティクス保証</h3>')
    page.append('      <ul>')
    page.append('        <li><strong>同一基準日照合:</strong> 株価とベンチマークの下落率比較は同一終値ベースで行います。</li>')
    page.append('        <li><strong>予想PER非補完:</strong> Forward PERが取得不能な場合、Valuation Reset スコアは <code>UNKNOWN</code> とし、推定値補完を行いません。</li>')
    page.append('        <li><strong>UNKNOWN保護:</strong> <code>UNKNOWN</code> スコアは 0 や中立値に変換されず、条件非充足として安全側に倒れます。</li>')
    page.append('        <li><strong>非推奨・非発注:</strong> 自動売買推奨（BUY/SELL/HOLD）、注文発注、ポートフォリオ状態の自動変更は一切行いません。</li>')
    page.append('      </ul>')
    page.append('    </div>')
    page.append('  </section>')

    page.append('</div>')
    return "\n".join(page) + "\n"


def _jst_today() -> date:
    """単独実行（``__main__``）のときだけ使う生成日（JST）。通常は build_site.main() から渡される。"""
    from datetime import datetime, timedelta, timezone

    return datetime.now(timezone(timedelta(hours=9))).date()


def build(generated_on: date | str) -> None:
    evaluated = generate_market_compass_projection()
    content = render_market_compass_page(evaluated, generated_on=generated_on)

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    build(_jst_today())

