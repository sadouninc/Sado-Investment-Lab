from __future__ import annotations

import html
import json
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from scripts.cockpit_ref_resolver import resolve_cockpit_ref
from scripts.daihen_operational_read_model import build_daihen_operational_read_model
from scripts.investment_hypotheses import (
    DISCLAIMER,
    HYPOTHESES_DIR,
    LEDGER_PATH,
    STATUS_SCHEMA,
    HypothesisValidationError,
    build_hypothesis_status,
    load_hypotheses,
)

PAGES_DIR = Path(__file__).resolve().parent
if str(PAGES_DIR) not in sys.path:
    sys.path.insert(0, str(PAGES_DIR))

from data_date import parse_data_date, render_data_date
from live_cockpit_shell import LiveCockpitFirstView, render_first_view
from scenario_delta import ScenarioSnapshot, build_scenario_delta


ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site-src"
FIXTURE = ROOT / "data" / "fixtures" / "acceptance" / "6622-daihen-operational-v1.json"
GENERATED_AT = "2026-08-09T19:30:00+09:00"


STATUS_JA = {
    "OK": "確認可能",
    "PARTIAL": "一部情報不足",
    "NEEDS_REVIEW": "要確認",
    "UNAVAILABLE": "現在取得できません",
    "NOT_RUN": "まだ確認を実行していません",
    "STALE": "情報が古いため再確認が必要",
    "UNKNOWN": "鮮度を確認できません",
}

DIRECTION_JA = {
    "IMPROVED": "改善",
    "UNCHANGED": "維持",
    "DETERIORATED": "悪化",
    "EXPANDED": "拡大",
    "NARROWED": "縮小",
    "UNKNOWN": "比較情報不足",
}


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _status(value: Any) -> str:
    text = str(value or "UNKNOWN").upper()
    return f"{_e(STATUS_JA.get(text, text))} <code>{_e(text)}</code>"


def _list(items: Any, empty: str = "情報なし") -> str:
    values = list(items or [])
    if not values:
        return f'<p class="muted">{_e(empty)}</p>'
    return "<ul>" + "".join(f"<li>{_e(item)}</li>" for item in values) + "</ul>"


def _refs(items: Any) -> str:
    values = list(items or [])
    if not values:
        return '<span class="muted">参照なし</span>'
    rendered: list[str] = []
    for ref in values:
        text = str(ref)
        if text.startswith("issue:") and text.split(":", 1)[1].isdigit():
            number = text.split(":", 1)[1]
            rendered.append(f'<a href="https://github.com/sadouninc/Sado-Investment-Lab/issues/{number}">{_e(text)}</a>')
        else:
            rendered.append(f"<code>{_e(text)}</code>")
    return " / ".join(rendered)


# #1435（#1336 D2・D3）: 固定の記録を「今の状態」に見せないための表示。計算・判定は足さない。
def _date_text(value: Any) -> str:
    parsed = parse_data_date(value)
    return parsed.isoformat() if parsed else "日付不明"


def _freshness_text(code: Any, price_as_of: Any) -> str:
    """鮮度の表示。固定データの ``CURRENT`` は今日から見た判定ではないので、株価の日付だけを出す。

    ``CURRENT`` 以外（古い・不明など）は注意なので、今までどおり並べて残す。
    経過日数は生成日に依存するため、ページ先頭の共通部品（株価基準日）だけに出す。
    """
    text = f"株価は {_date_text(price_as_of)} 時点の記録（経過日数はページ先頭の「株価基準日」）"
    code_text = str(code or "UNKNOWN").upper()
    return text if code_text == "CURRENT" else f"{text} / {_status(code_text)}"


def _later_observation_notice(status: Mapping[str, Any], price_as_of: Any) -> str:
    """株価の日付より後に、仮説台帳の観測があるか。なければ空文字、分からなければそう書く。

    台帳の read model にあるのは仮説ごとの最新日だけなので、件数は出さない。
    """
    unknown = ("この記録より後に仮説の観測があるかは、確認できませんでした。"
               '<a href="#hypothesis-status">第4節を見る</a>')
    if status.get("status") != "OK":
        return unknown
    raw = [row.get("latest_observation_date")
           for row in ((status.get("securities") or {}).get(SECURITY_CODE) or [])]
    raw = [value for value in raw if value is not None]
    if not raw:
        return ""
    base = parse_data_date(price_as_of)
    dates = [parse_data_date(value) for value in raw]
    if base is None:
        return unknown
    later = [value for value in dates if value is not None and value > base]
    if later:
        return (f"この記録より後に、仮説の観測があります（最新 {max(later).isoformat()}）。"
                'ページの数値には反映されていません。<a href="#hypothesis-status">第4節を見る</a>')
    return unknown if None in dates else ""


def _record_basis(model: Mapping[str, Any], hypothesis_status: Mapping[str, Any]) -> str:
    price_as_of = model["valuation"].get("price_as_of")
    previous = model["decision_history"].get("previous_snapshot") or {}
    notice = _later_observation_notice(hypothesis_status, price_as_of)
    notice_html = f"<br>{notice}" if notice else ""
    return ('<div class="notice-card cockpit-record-basis">'
            "<strong>このページの数値は固定の記録で、自動では更新されません。</strong><br>"
            # #1520: 「ラベル＋日付」を1単位にし、スマホ幅でラベルの途中で折らない（区切り「 / 」は単位の外）。
            f"{_nowrap_date('株価の日付:', _date_text(price_as_of))} / "
            f"{_nowrap_date('前回の判断の日付:', _date_text(previous.get('as_of')))}"
            f"{notice_html}</div>")


CHECKPOINT_RE = re.compile(r"^company-research:[0-9A-Z]{4}:(FY\d{4})-(Q[1-4])$")


def _recorded_checkpoints(model: Mapping[str, Any]) -> str:
    """「次に確認すること」。記録にある確認点だけを出し、公表済みかどうかは断定しない。"""
    refs = [str(ref) for section in ("review_context", "hypothesis")
            for ref in list(model[section].get("next_checkpoint_refs") or []) if str(ref).strip()]
    if not refs:
        return "記録なし"
    labels: list[str] = []
    for ref in dict.fromkeys(refs):
        match = CHECKPOINT_RE.match(ref)
        labels.append(f"{match.group(1)} {match.group(2)} の決算" if match else f"<code>{_e(ref)}</code>")
    return (f"記録上の確認点: {'、'.join(labels)}"
            "（公表済みかどうかは、このページのデータでは分かりません）")


# #1501（#1336）: 「次に確認すること」に、業績の変化データの最新の決算開示と、決算予定データの次回の決算日を
# 確認点とは分けて添える。どちらもリポジトリの構造化データを読むだけで、確認点との結び付けや推測はしない。
# 業績の変化データの reason / signal_reasons / signals は保有に触れる文言を含むので読まない・出さない。
EARNINGS_CHANGE_PATH = ROOT / "data" / "candidates" / "earnings-change.json"
EARNINGS_EVENTS_PATH = ROOT / "data" / "events" / "sources" / "earnings.json"
RISK_CHECK_PATH = "/risk-check/"
# #1555: 購入前リスクチェックを 6622 入りで開く（フラグメントはサーバーへ送られない）。
RISK_CHECK_FRAGMENT = "#code=6622"


def _rows_for_code(path: Path, key: str) -> list[Mapping[str, Any]]:
    """``path`` の JSON の ``key`` 配列から 6622 の行を返す。形が違えば ``ValueError``。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get(key) if isinstance(data, Mapping) else None
    if not isinstance(rows, list):
        raise ValueError(f"{key} がありません")
    return [row for row in rows if isinstance(row, Mapping) and str(row.get("security_code")) == SECURITY_CODE]


def _load_rows(path: Path, key: str) -> dict[str, Any]:
    try:
        return {"status": "OK", "rows": _rows_for_code(path, key)}
    except json.JSONDecodeError:
        # _short_reason() は JSON の失敗を仮説台帳のパスで書くので、ここでは読んだファイルの名前を出す。
        return {"status": "ERROR", "reason": f"JSONDecodeError: {path.name}", "rows": []}
    except Exception as exc:  # noqa: BLE001 - ページ生成を止めないための境界
        return {"status": "ERROR", "reason": _short_reason(exc), "rows": []}


def load_earnings_context(change_path: Path | None = None, events_path: Path | None = None) -> dict[str, Any]:
    """「次に確認すること」に添える2つのデータ。読めないときも例外を外へ出さない。"""
    return {
        "change": _load_rows(change_path or EARNINGS_CHANGE_PATH, "candidates"),
        "events": _load_rows(events_path or EARNINGS_EVENTS_PATH, "events"),
    }


def _checked_date_text(value: Any) -> str:
    """確認日は ``YYYY-MM-DD``。時刻付き（``...Z`` など）は日本時間の日付にする。読めなければ「日付不明」。"""
    if parse_data_date(value):
        return _date_text(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return "日付不明"
        if parsed.tzinfo is not None:
            return parsed.astimezone(JST).date().isoformat()
    return "日付不明"


def _nowrap_date(label: str, text: str) -> str:
    """ラベルと日付をひとまとまりにし、スマートフォン幅でも途中で折らない（⭐️ミナ B1、#1447 と同じ扱い）。

    日付として読めるときだけ ``<time datetime>`` を付ける。ページ専用の CSS が無いので style 属性で指定する。
    """
    parsed = parse_data_date(text)
    value = f'<time datetime="{parsed.isoformat()}">{parsed.isoformat()}</time>' if parsed else _e(text)
    prefix = f"{_e(label)} " if label else ""
    return f'<span class="cockpit-date" style="white-space: nowrap">{prefix}{value}</span>'


def _latest_disclosure_text(change: Mapping[str, Any]) -> str:
    if change.get("status") != "OK":
        return f"業績の変化データを読み込めませんでした（{_e(change.get('reason') or '理由不明')}）"
    rows = list(change.get("rows") or [])
    if not rows:
        return "業績の変化データに記録なし"
    dated = [row for row in rows if parse_data_date(row.get("disclosed_at"))]
    row = max(dated, key=lambda r: parse_data_date(r.get("disclosed_at"))) if dated else rows[0]
    url = str(row.get("source_url") or "")
    # https の URL も Liquid の中を通るので、波括弧・% を含むものはリンクにしない（❤️レイ P3）。
    linkable = url and _is_linkable_href(url) and not url.startswith("/") and not re.search(r"[{}%]", url)
    source = (f'<a href="{_e(url)}">出典を開く</a>' if linkable
              else '<span class="muted">出典リンクなし</span>')
    return (f"{_nowrap_date('公表日', _date_text(row.get('disclosed_at')))} / {source} / "
            f"{_nowrap_date('確認日', _checked_date_text(row.get('source_checked_at')))}"
            '<span class="muted">（上の確認点を済ませたかどうかは、このページでは結び付けていません）</span>')


def _next_earnings_text(events: Mapping[str, Any], today: date) -> str:
    """生成日（JST）以降の日付だけを「次回」とする。過去の予定しかなければ今後の記録なしと書く（❤️レイ P2）。"""
    if events.get("status") != "OK":
        return f"決算予定データを読み込めませんでした（{_e(events.get('reason') or '理由不明')}）"
    dates = sorted({parsed for row in (events.get("rows") or []) if (parsed := parse_data_date(row.get("date")))})
    if not dates:
        return "決算予定データに記録なし（未確認）"
    upcoming = [value for value in dates if value >= today]
    if not upcoming:
        return "決算予定データに今後の記録なし（未確認）"
    return "、".join(_nowrap_date("", value.isoformat()) for value in upcoming) + "（決算予定データの記録）"


def _next_check_sources(earnings: Mapping[str, Any] | None) -> str:
    """「次に確認すること」の下に添える3行（最新の決算開示・次回の決算日・購入前リスクチェックへの導線）。"""
    if earnings is None:
        earnings = load_earnings_context()
    today = earnings.get("generated_on") or _today_jst()
    risk_href = f"{{{{ '{RISK_CHECK_PATH}' | relative_url }}}}{RISK_CHECK_FRAGMENT}"
    return ('<ul class="cockpit-next-check-sources">'
            f"<li><strong>最新の決算開示（業績の変化データ）:</strong> {_latest_disclosure_text(earnings.get('change') or {})}</li>"
            f"<li><strong>次回の決算日:</strong> {_next_earnings_text(earnings.get('events') or {}, today)}</li>"
            f'<li><a href="{risk_href}">購入前リスクチェックで 6622 の直接の根拠を確認する</a></li>'
            "</ul>")


# 節ごとの名前と、その情報が足りないときに影響するページ内の場所。
SECTION_IMPACT_JA = (
    ("review_context", "今日見る理由", "先頭の「30秒で分かる判断材料」と第7節"),
    ("earnings_driver", "利益予想", "第1節の Base 純利益・EPS と、第2節の予想PER"),
    ("valuation", "予想PER", "第2節と、前回との比較"),
    ("expectations", "市場期待", "第3節の市場予想との差"),
    ("hypothesis", "投資仮説", "第4節"),
    ("portfolio_preflight", "保有資産への影響", "第5節"),
    ("decision_history", "前回の判断", "第6節と、前回との比較"),
)
MISSING_JA = {
    "DRIVER_COVERAGE_PARTIAL": "利益予想を説明する事業別の根拠の一部",
    "SECONDARY_SOURCE": "市場予想の一次資料（今の値は二次情報）",
    "CONSENSUS_IS_PROXY_NOT_TRUTH": "市場全体の期待値そのもの（今の値は参考値）",
    "PRICE_STALE_FOR_E2E": "新しい株価",
    "trade_intent_not_supplied": "検討中の売買の条件（数量など）",
}


def _codes(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        value = [value]
    return [str(item) for item in value if str(item).strip()]


def _section_breakdown(model: Mapping[str, Any]) -> str:
    """「一部情報不足」の内訳（D2）: 節ごとの状態・足りないもの・影響する場所。理由は推測しない。

    理由の記録がない項目は、同じ文を繰り返さず最後に1つにまとめる（#1435 S2）。
    """
    items, unexplained = [], []
    for key, name, impact in SECTION_IMPACT_JA:
        section = model.get(key) or {}
        status = str(section.get("status") or "UNKNOWN").upper()
        codes = dict.fromkeys(code for field in ("warnings", "reason_codes", "unknown_dimensions")
                              for code in _codes(section.get(field)))
        if codes:
            missing = "、".join(_e(MISSING_JA[code]) if code in MISSING_JA else f"その他（<code>{_e(code)}</code>）"
                               for code in codes)
        elif status == "OK":
            missing = "記録なし"
        else:
            unexplained.append(f"<li><strong>{_e(name)}</strong>: {_status(status)}"
                               f"<br>影響する場所: {_e(impact)}</li>")
            continue
        items.append(f"<li><strong>{_e(name)}</strong>: {_status(status)}"
                     f"<br>足りないもの: {missing}<br>影響する場所: {_e(impact)}</li>")
    parts = ['<div class="cockpit-section-breakdown">', "<p><strong>情報不足の内訳</strong></p>"]
    if items:
        parts += ["<ul>", *items, "</ul>"]
    if unexplained:
        parts += [f"<p><strong>理由の記録がない項目（{len(unexplained)}件）</strong><br>"
                  "何が足りないのかは、データに記録されていません。</p>", "<ul>", *unexplained, "</ul>"]
    return "\n".join([*parts, "</div>"])


def _scenario_card(label: str, scenario: Mapping[str, Any]) -> str:
    eps = scenario.get("eps")
    per = scenario.get("forward_per")
    eps_text = "取得できません" if eps is None else f"{float(eps):,.2f}円"
    per_text = "取得できません" if per is None else f"{float(per):,.2f}倍"
    return '<div class="content-card scenario-card">' f"<strong>{_e(label)}</strong>" f"<span>EPS: {_e(eps_text)}</span>" f"<span>Forward PER: {_e(per_text)}</span>" "</div>"


def _scenario_delta(model: Mapping[str, Any]):
    valuation = model["valuation"]
    base = valuation.get("base") or {}
    previous_raw = (model.get("decision_history") or {}).get("previous_snapshot") or {}
    if previous_raw.get("basis") != "split_adjusted_2026-10-01":
        previous_raw = {}
    previous = ScenarioSnapshot(
        scenario=previous_raw.get("scenario") if previous_raw.get("scenario") in {"Bear", "Base", "Bull"} else "UNKNOWN",
        eps=previous_raw.get("eps"),
        price=previous_raw.get("price"),
        forward_per=previous_raw.get("forward_per"),
        premise=previous_raw.get("note"),
    )
    current = ScenarioSnapshot(
        scenario="Base" if base else "UNKNOWN",
        eps=base.get("eps"),
        price=valuation.get("reference_price"),
        forward_per=base.get("forward_per"),
    )
    return build_scenario_delta(previous, current)


def _scenario_delta_html(model: Mapping[str, Any]) -> str:
    delta = _scenario_delta(model)
    history = model["decision_history"]
    previous_eps = "取得できません" if delta.previous.eps is None else f"{delta.previous.eps:,.2f}円"
    current_eps = "取得できません" if delta.current.eps is None else f"{delta.current.eps:,.2f}円"
    previous_as_of = _date_text((history.get("previous_snapshot") or {}).get("as_of"))
    price_as_of = _date_text(model["valuation"].get("price_as_of"))
    target_year = model["valuation"].get("target_fiscal_year") or "対象年度不明"
    previous_per = "取得できません" if delta.previous.forward_per is None else f"{delta.previous.forward_per:,.2f}倍"
    current_per = "取得できません" if delta.current.forward_per is None else f"{delta.current.forward_per:,.2f}倍"
    return f"""
<div class="content-card scenario-delta-summary">
  <strong>前回から何が変わった？</strong>
  <span class="status-chip">シナリオ: {_e(delta.scenario_transition)}</span>
  <span>{_e(delta.summary_ja)}</span>
  <div class="content-grid scenario-delta-directions">
    <div><strong>業績見通し</strong><span class="delta-indicator">{_e(DIRECTION_JA[delta.earnings_direction])} <code>{_e(delta.earnings_direction)}</code></span></div>
    <div><strong>割安余地</strong><span class="delta-indicator">{_e(DIRECTION_JA[delta.valuation_direction])} <code>{_e(delta.valuation_direction)}</code></span></div>
  </div>
  <details class="progressive-disclosure"><summary>前回と今回の記録の詳細値</summary><div class="table-scroll"><table>
    <thead><tr><th>指標</th><th>前回（{_e(previous_as_of)} の判断）</th><th>今回の記録（株価 {_e(price_as_of)}）</th></tr></thead><tbody>
      <tr><th>シナリオ</th><td>{_e(delta.previous.scenario)}</td><td>{_e(delta.current.scenario)}</td></tr>
      <tr><th>EPS（{_e(target_year)}）</th><td>{_e(previous_eps)}</td><td>{_e(current_eps)}</td></tr>
      <tr><th>予想PER</th><td>{_e(previous_per)}</td><td>{_e(current_per)}</td></tr>
    </tbody></table></div><p>今回は最新の株価ではありません。</p></details>
  <span class="muted">前回の値は、元データに記録がある場合だけ表示します。現在値から過去値を逆算しません。比較に使った記録: {_refs([history.get('comparison_ref')] if history.get('comparison_ref') else [])}</span>
</div>
"""


def _expectation_first_view(expectations: Mapping[str, Any]) -> str:
    status = str(expectations.get("status") or "UNKNOWN").upper()
    consensus = expectations.get("consensus_value")
    company = expectations.get("company_guidance_value")
    sado = expectations.get("sado_base_value")
    company_gap = expectations.get("company_vs_consensus_pct")
    sado_gap = expectations.get("sado_vs_consensus_pct")
    has_comparison = (
        expectations.get("external_consensus_ref")
        and all(value is not None for value in (consensus, company, sado, company_gap, sado_gap))
    )
    if status == "UNAVAILABLE" or not has_comparison:
        message = "市場期待データは現在取得できません。差なし・0として扱いません。"
    else:
        message = (
            f"FY2027 EPS: 市場予想 {float(consensus):,.2f}円 / "
            f"会社予想 {float(company):,.2f}円 ({float(company_gap) * 100:+.1f}%) / "
            f"サドの基本シナリオ（Sado Base） {float(sado):,.2f}円 ({float(sado_gap) * 100:+.1f}%)。"
        )
    caveat = "二次データから観測できる代わりの指標で、市場全体の本当の期待とは断定しません。"
    return (
        '<div class="content-card cockpit-expectation-summary">'
        f"<strong>市場期待との差は？</strong><span class=\"status-chip\">{_status(status)}</span>"
        f"<span>{_e(message)} {_e(caveat)}</span>"
        '<a href="#market-expectations">市場予想・会社予想との比較を見る</a></div>'
    )


def _judgment_summary(model: Mapping[str, Any], earnings: Mapping[str, Any] | None = None) -> str:
    review = model["review_context"]
    valuation = model["valuation"]
    history = model["decision_history"]
    hypothesis = model["hypothesis"]
    why_now = list(review.get("why_now") or [])
    focus = why_now[0] if why_now else "確認理由を取得できません。"
    price_as_of = valuation.get("price_as_of")
    # #1516（⭐️ミナ #1502 N2）: 「株価基準日: <日付>」をひとまとまりにし、スマートフォン幅で日付の途中で折らない。
    # 区切り「 / 」と「最新株価は要確認」は単位の外（そこで行が変わってよい）。この値は HTML（各部品でエスケープ済み）。
    freshness = (
        f"{_nowrap_date('株価基準日:', str(price_as_of))} / 最新株価は要確認"
        if price_as_of
        else _e("株価基準日を取得できないため、最新株価は要確認")
    )

    delta = _scenario_delta(model)
    previous_raw = history.get("previous_snapshot") or {}
    comparable = all(
        value is not None
        for value in (
            delta.previous.eps,
            delta.current.eps,
            delta.previous.forward_per,
            delta.current.forward_per,
        )
    )
    if comparable:
        eps_change = float(delta.current.eps) - float(delta.previous.eps)
        per_change = float(delta.current.forward_per) - float(delta.previous.forward_per)
        change_summary = (
            f"EPSは前回比 {eps_change:+.2f}円、Forward PERは {per_change:+.2f}倍。"
        )
        change = (
            f"EPS {float(delta.previous.eps):,.2f}→{float(delta.current.eps):,.2f}円 "
            f"({eps_change:+.2f}円)、Forward PER "
            f"{float(delta.previous.forward_per):,.2f}→{float(delta.current.forward_per):,.2f}倍 "
            f"({per_change:+.2f}倍)。前回 {previous_raw.get('as_of') or '日付不明'} / "
            f"今回株価基準 {price_as_of or '日付不明'}、同一分割調整basis。"
        )
    else:
        change_summary = "同一basisの前回snapshotがなく、前回差は比較できません。"
        change = "同一basisの前回snapshotがないため、前回との差は比較できません。"

    must_happen = list(hypothesis.get("must_happen") or [])
    invalidation = list(hypothesis.get("invalidation_conditions") or [])
    thesis = (
        f"仮説の成立条件（達成確認ではありません）: {must_happen[0]}"
        if must_happen
        else "仮説の成立条件は未取得です。"
    )
    if invalidation:
        thesis += f" / 主な無効化条件: {invalidation[0]}"
    warning_count = sum(
        len(model[name].get("warnings") or [])
        for name in ("earnings_driver", "valuation", "expectations")
    )
    next_check = _recorded_checkpoints(model)
    return f"""
<section class="notice-card cockpit-judgment-summary" aria-labelledby="judgment-summary-title">
  <h2 id="judgment-summary-title">30秒で分かる判断材料</h2>
  <p><strong>前回からの変化:</strong> {_e(change_summary)}</p>
  <p><strong>情報の古さ:</strong> {freshness} / 全体状態: {_status(model.get("overall_status"))}</p>
  <p><strong>次に確認すること:</strong> {next_check} <a href="#market-expectations">市場期待の比較へ</a></p>
  {_next_check_sources(earnings)}
  <details>
    <summary>確認理由・数値basis・投資仮説の詳細</summary>
    <p><strong>今回の注目点（なぜ今日見る？）:</strong> {_e(focus)} <span class="muted">これは日付付き既存資料の確認理由であり、今日の新事実ではありません。</span></p>
    <p><strong>前回差の詳細:</strong> {_e(change)}</p>
    <p><strong>今の投資仮説:</strong> {_e(thesis)} / 警告 {_e(warning_count)}件</p>
  </details>
</section>
"""


def _decision_history_summary(model: Mapping[str, Any], earnings: Mapping[str, Any] | None = None) -> str:
    history = model["decision_history"]
    previous = history.get("previous_snapshot") or {}
    delta = _scenario_delta(model)
    comparable = all(
        value is not None
        for value in (
            delta.previous.eps,
            delta.current.eps,
            delta.previous.forward_per,
            delta.current.forward_per,
        )
    )
    if comparable:
        previous_decision = (
            f"{previous.get('as_of') or '日付不明'}時点の"
            f"{previous.get('scenario') or 'シナリオ不明'}判断です。"
        )
        per_change = float(delta.current.forward_per) - float(delta.previous.forward_per)
        current_change = (
            f"{delta.scenario_transition}。EPSは "
            f"{float(delta.previous.eps):,.2f}→{float(delta.current.eps):,.2f}円、"
            f"Forward PERは {float(delta.previous.forward_per):,.2f}→"
            f"{float(delta.current.forward_per):,.2f}倍（{per_change:+.2f}倍）です。"
        )
    else:
        previous_decision = "同一条件で比較できる前回判断を取得できません。"
        current_change = "前回との差は比較できません。現在値から過去値を推測しません。"

    return f"""
<div class="content-card cockpit-decision-history-summary">
  <p><strong>前回の判断:</strong> {_e(previous_decision)}</p>
  <p><strong>今回変わった点:</strong> {_e(current_change)}</p>
  <p><strong>次に確認すること:</strong> {_recorded_checkpoints(model)}</p>
  {_next_check_sources(earnings)}
</div>
<details class="cockpit-decision-history-evidence">
  <summary>判断履歴の根拠IDを見る</summary>
  <ul>
    <li>最新判断の参照先: {_refs([history.get('latest_decision_ref')] if history.get('latest_decision_ref') else [])}</li>
    <li>現在の検討期間: {_refs([history.get('latest_episode_ref')] if history.get('latest_episode_ref') else [])}</li>
    <li>前回比較の参照先: {_refs([history.get('comparison_ref')] if history.get('comparison_ref') else [])}</li>
    <li>変更しない過去snapshot: {_refs([history.get('historical_snapshot_ref')] if history.get('historical_snapshot_ref') else [])}</li>
  </ul>
</details>
過去の記録（snapshot）を、今の研究や株価評価で書き換えません。
"""


def _attention_summary(model: Mapping[str, Any]) -> str:
    freshness = model["freshness"]
    overall_status = str(model.get("overall_status") or "UNKNOWN")
    freshness_status = str(freshness.get("overall") or "UNKNOWN")
    warning_messages = {
        "DRIVER_COVERAGE_PARTIAL": (
            "利益予想を説明する事業別の根拠が一部不足しています。"
            "利益予想の根拠欄で取得済み資料と未確認部分を確認してください。"
        ),
        "SECONDARY_SOURCE": "市場予想は二次情報を使った参考値です。一次資料の確定値ではありません。",
        "CONSENSUS_IS_PROXY_NOT_TRUTH": (
            "表示中の市場予想は観測可能な参考値で、市場全体の確定的な期待値ではありません。"
        ),
    }
    component_messages = {
        "portfolio_preflight": (
            "売買条件が未入力のため、保有資産への影響はまだ確認していません。"
            "売買を検討するときに数量などを入力して確認してください。"
        ),
    }
    warnings = [
        (section, str(code))
        for section in ("earnings_driver", "valuation", "expectations")
        for code in (model[section].get("warnings") or [])
    ]
    unknown = [str(component) for component in (freshness.get("unknown_components") or [])]
    stale = [str(component) for component in (freshness.get("stale_components") or [])]
    has_attention = bool(
        warnings
        or unknown
        or stale
        or overall_status != "OK"
        or freshness_status != "CURRENT"
    )
    summary_items = []
    if overall_status == "PARTIAL" or freshness_status == "PARTIAL":
        summary_items.append("一部の情報が不足しているため、画面全体を確定済みとは扱いません。")
    elif has_attention:
        summary_items.append("取得状態を確認できない情報があります。表示内容と基準日を確認してください。")
    summary_items.extend(
        component_messages.get(component, "情報鮮度を確認できない項目があります。")
        for component in unknown
    )
    summary_items.extend(
        "古い情報があるため、最新情報の確認が必要です。"
        for component in stale
    )
    summary_items.extend(
        warning_messages.get(code, "追加の未確認事項があります。")
        for section, code in warnings
    )
    raw_items = [f"記録上の鮮度 全体: {freshness_status}"]
    raw_items.extend(
        f"記録上の鮮度 {key}: {model[key].get('freshness') or 'UNKNOWN'}" for key, _, _ in SECTION_IMPACT_JA
    )
    raw_items.extend(f"鮮度不明: {component}" for component in unknown)
    raw_items.extend(f"古い情報: {component}" for component in stale)
    raw_items.extend(f"{section}: {code}" for section, code in warnings)
    codes_html = f"""
<details class="cockpit-attention-codes">
  <summary>内部状態コードを見る</summary>
  <p>調査・保守用の識別子です。投資判断の結論ではありません。</p>
  {_list(raw_items, "内部コードなし")}
</details>
"""
    if not has_attention:
        return f"""
<div class="notice-card cockpit-attention-summary">
  <strong>現在、重要な未確認事項はありません。</strong>
</div>{codes_html}"""
    heading = (
        "この表示はエラーではなく、未確認情報を隠さないための注意です。"
        if overall_status == "PARTIAL" or freshness_status == "PARTIAL"
        else "取得状態に確認が必要な項目があります。"
    )
    return f"""
<div class="notice-card cockpit-attention-summary">
  <strong>{heading}</strong>
  {_list(summary_items, "現在、重要な未確認事項はありません。")}
</div>{codes_html}"""


# 第7節「次に確認する場所」（#1375 / #1336 D4）。
# 本文は「何を・なぜ」とリンクだけを出し、内部参照と URL の全件は閉じた <details> に残す。
# リンクは resolve_cockpit_ref() が href を返したものと https:// の一次資料だけ。日付は推測しない。
PRIMARY_SOURCE_NAMES = (
    # (ドメイン, パスの末尾が .pdf のときの名前, それ以外の名前)
    ("www.daihen.co.jp", "会社開示 PDF", "会社サイト"),
    ("finance.yahoo.co.jp", "株価履歴（Yahoo!ファイナンス）", "株価履歴（Yahoo!ファイナンス）"),
    ("twelvedata.com", "Twelve Data", "Twelve Data"),
)
NEXT_CHECK_DATE_KEYS = ("next_checkpoint_at", "next_checkpoint_date")


SITE_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/-]*$")


def _is_linkable_href(href: str | None) -> bool:
    # サイト内パスは Liquid の文字列リテラルに埋め込むため、引用符や波括弧を含むものはリンクにしない（fail-closed）。
    if not href:
        return False
    if href.startswith("/"):
        return bool(SITE_PATH_RE.match(href))
    return href.startswith("https://")


def _ref_links(refs: Any, section_hint: str | None = None) -> str:
    """参照をリンクにする。専用の画面が無い参照だけの行は、section_hint（例: 「第4節」）で
    このページのどの節で見られるかを名指しする。節が分からないときは存在しない節を案内しない（#1609）。"""
    values = [str(ref) for ref in list(refs or []) if str(ref).strip()]
    if not values:
        return '<span class="muted">参照なし</span>'
    links: list[str] = []
    seen: set[str] = set()
    has_unrouted = False
    for ref in values:
        resolved = resolve_cockpit_ref(ref)
        if not _is_linkable_href(resolved.href):
            has_unrouted = True
            continue
        if resolved.href in seen:
            continue
        seen.add(resolved.href)
        href = f"{{{{ '{resolved.href}' | relative_url }}}}" if resolved.href.startswith("/") else _e(resolved.href)
        links.append(f'<a href="{href}">{_e(resolved.label)}を開く</a>')
    if has_unrouted and not links:
        # #1607 / #1609: no dedicated page exists for these refs; name the
        # section of this page where the content can be seen. Without a
        # section, do not point at a section that may not exist.
        if section_hint:
            links.append(f'<span class="muted">このページの{_e(section_hint)}で確認できます</span>')
        else:
            links.append('<span class="muted">参照なし（専用の画面は未接続）</span>')
    return " / ".join(links)


def _primary_source_name(url: str, index: int) -> str:
    parsed = urlparse(url)
    for domain, pdf_name, other_name in PRIMARY_SOURCE_NAMES:
        if parsed.netloc == domain:
            return pdf_name if parsed.path.lower().endswith(".pdf") else other_name
    return f"外部資料 {index}"


def _primary_source_links(refs: Any) -> str:
    urls = [str(ref) for ref in list(refs or []) if str(ref).startswith("https://")]
    if not urls:
        return '<span class="muted">一次資料の URL はありません</span>'
    names = [_primary_source_name(url, number) for number, url in enumerate(urls, start=1)]
    links: list[str] = []
    seen: dict[str, int] = {}
    for url, name in zip(urls, names):
        seen[name] = seen.get(name, 0) + 1
        label = f"{name} {seen[name]}" if names.count(name) > 1 else name
        links.append(f'<a href="{_e(url)}">{_e(label)}</a>')
    return " / ".join(links)


def _next_check_date(review: Mapping[str, Any]) -> str:
    for key in NEXT_CHECK_DATE_KEYS:
        value = review.get(key)
        if value:
            return f"予定日 {_e(value)}"
    return '<span class="muted">予定日はデータにありません</span>'


def _raw_ref_items(label: str, refs: Any) -> str:
    values = [str(ref) for ref in list(refs or [])]
    body = " / ".join(f"<code>{_e(ref)}</code>" for ref in values) if values else '<span class="muted">参照なし</span>'
    return f"<li>{_e(label)}（{len(values)}件）: {body}</li>"


def _next_check_places(model: Mapping[str, Any]) -> str:
    review = model["review_context"]
    earnings = model["earnings_driver"]
    hypothesis = model["hypothesis"]
    return f"""
- **利益予想の根拠** — 何を: Base 純利益・EPS の前提にした利益ドライバー。なぜ: 第1節の数字がどの前提から来ているかを確かめるため。 {_ref_links(earnings.get('driver_refs'), '第1節')}
- **次の決算で確かめること** — 何を: 次の決算で予想と実績を比べる項目。なぜ: 利益予想と投資仮説を見直す必要があるかを判断するため。 {_next_check_date(review)} / {_ref_links(review.get('next_checkpoint_refs'), '第6節')}
- **投資仮説** — 何を: 第4節の『起きる必要があること』と反証条件の出所。なぜ: 仮説が何に基づくかを確かめ、崩れていないかを判断するため。 {_ref_links(hypothesis.get('source_refs'), '第4節')}
- **一次資料** — 会社開示や株価など、元になった外部の資料。 {_primary_source_links(model.get('source_refs'))}

<details class="cockpit-next-check-refs">
  <summary>出典・監査用の参照（内部ID）</summary>
  <p>調査・保守用の識別子と URL の全件です。投資判断の結論ではありません。</p>
  <ul>
    {_raw_ref_items("利益予想の根拠", earnings.get('driver_refs'))}
    {_raw_ref_items("次の決算", review.get('next_checkpoint_refs'))}
    {_raw_ref_items("投資仮説", hypothesis.get('source_refs'))}
    {_raw_ref_items("全 source refs", model.get('source_refs'))}
  </ul>
</details>
""".strip()


JST = timezone(timedelta(hours=9))
SECURITY_CODE = "6622"

# #130 H-B2: 台帳の値をそのまま日本語にするだけ。仮説の当否・売買の判定はしない。
HYPOTHESIS_STATUS_JA = {
    "ACTIVE": "監視中",
    "PAUSED": "監視を一時停止",
    "INVALIDATED": "無効化の記録あり",
    "RETIRED": "監視を終了",
    "UNKNOWN": "状態を確認できません",
}
EVIDENCE_STATE_JA = {
    "SUPPORTING_ONLY": "支持の観測のみ",
    "CONTRADICTING_ONLY": "反証の観測のみ",
    "BOTH_PRESENT": "支持・反証の両方あり",
    "UNDETERMINED": "分類済みの観測なし",
    "CONFLICT": "同じ記事が支持・反証の両方に分類されている",
    "UNKNOWN": "観測を確認できません",
}
INCOMPLETE_FIELD_JA = {
    "leading_indicators": "先行指標",
    "must_happen": "起きるべきこと",
    "time_horizon": "時間軸",
    "discovery.by": "発見者",
    "discovery.at": "発見日",
    "discovery.origin_ref": "発見の出典",
    "discovery.why_now": "今見る理由",
}


def _today_jst() -> date:
    return datetime.now(JST).date()


def hypothesis_as_of(generated_on: date) -> datetime:
    """Pages の生成日（JST）の終わりを、+09:00 付きの時刻にする（❤️レイ H-B1 P3-2）。

    CLI の既定（UTC の現在時刻）は使わない。JST 0:00〜9:00 に生成しても、
    read model の「今日」は生成日と同じ日になる。
    """
    return datetime.combine(generated_on, time(23, 59, 59), tzinfo=JST)


def _short_reason(exc: BaseException) -> str:
    """公開ページ向けの失敗理由: 例外の型名と、分かればリポジトリ相対パス（runner の絶対パスは出さない）。"""
    def rel(path: Any) -> str:
        path = Path(str(path))
        try:
            return path.resolve().relative_to(ROOT).as_posix()
        except ValueError:
            return path.name  # リポジトリ外のパスはファイル名だけ

    name = type(exc).__name__
    filename = getattr(exc, "filename", None)
    if isinstance(exc, OSError) and filename:
        return f"{name}: {rel(filename)}"
    if isinstance(exc, json.JSONDecodeError):
        return f"{name}: {rel(LEDGER_PATH)}"
    message = str(exc).replace(f"{ROOT.as_posix()}/", "").replace(str(ROOT), "")
    return f"{name}: {message}" if message else name


def load_hypothesis_status(generated_on: date) -> dict[str, Any]:
    """仮説台帳の read model（#130 H-B1）。読めないときも例外を外へ出さず ``status: ERROR`` で返す。

    仕様4「ページ全体の生成は止めない」のため、ここだけはすべての例外を ERROR に落とす（❤️レイ P3-1）。
    """
    as_of = hypothesis_as_of(generated_on)
    try:
        hypotheses = load_hypotheses(HYPOTHESES_DIR)
        ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
        return build_hypothesis_status(ledger, hypotheses, as_of=as_of)
    except Exception as exc:  # noqa: BLE001 - ページ生成を止めないための境界
        # read model と同じキー（STATUS_KEYS）で返す
        return {"schema": STATUS_SCHEMA, "status": "ERROR", "reason": _short_reason(exc),
                "as_of": as_of.isoformat(), "securities": {}, "unlinked": [], "disclaimer": DISCLAIMER}


def _ja_code(table: Mapping[str, str], value: Any) -> str:
    text = str(value or "UNKNOWN")
    return f"{_e(table.get(text, text))} <code>{_e(text)}</code>"


# 仮説の状態の表の行見出し列の幅（#1413、⭐️ミナ P3-1）。最長の見出し「支持・反証の件数」が
# スマートフォン幅でも2行に収まり、値の列を圧迫しない幅。
HYPOTHESIS_LABEL_COL_WIDTH = "8em"


def _has_observations(row: Mapping[str, Any]) -> bool:
    return bool(row.get("supporting") or 0) or bool(row.get("contradicting") or 0)


def _observation_counts_text(row: Mapping[str, Any]) -> str:
    """仮説1件の支持・反証の件数の語。第4節の表と1枚目の仮説カードで同じ語を使う（#1625）。"""
    if not _has_observations(row):
        return "観測なし（0件）"
    return f"支持 {int(row.get('supporting') or 0)}件 / 反証 {int(row.get('contradicting') or 0)}件"


NO_DATED_CHECK_TEXT = "日付の決まった確認点なし"


def _first_view_observation_summary(status: Mapping[str, Any]) -> str:
    """1枚目の仮説カードに添える台帳の観測の要約（#1625、🌙ルナ #1247 7833306506）。

    第4節と同じ read model から作る。read model が OK でない・6622 の行がないときは「0件」と書かない。
    仮説が複数のときは支持・反証の件数を合算・相殺しない（#130 H-B2）。仮説の数と観測のある仮説の数だけを出し、
    仮説ごとの件数・次の確認日は第4節の表に任せる（1枚目のカードをスマートフォン幅で長くしないため）。
    """
    rows = list((status.get("securities") or {}).get(SECURITY_CODE) or []) if status.get("status") == "OK" else []
    if not rows:
        return "台帳の観測: 観測の有無を確認できません"
    if len(rows) == 1:
        row = rows[0]
        next_check = row.get("next_check_date")
        return (f"台帳の観測: {_e(_observation_counts_text(row))}<br>"
                f"次の確認日: {_e(next_check) if next_check else NO_DATED_CHECK_TEXT}")
    observed = sum(1 for row in rows if _has_observations(row))
    return f"台帳の仮説: {len(rows)}件（観測あり {observed}件）"


def _hypothesis_table(row: Mapping[str, Any]) -> str:
    """仮説1件 = 「項目 | 値」の2列の表（⭐️ミナ P2-1: スマートフォン幅で7列の表が1文字ずつ折れるため）。"""
    counts = _observation_counts_text(row)
    latest = row.get("latest_observation_date")
    age = row.get("evidence_age_days")
    next_check = row.get("next_check_date")
    missing = list(row.get("incomplete_fields") or [])
    missing_text = ("未設定: " + "、".join(f"{INCOMPLETE_FIELD_JA.get(f, f)}（{f}）" for f in missing)
                    if missing else "未設定の項目なし")
    items = [
        ("状態", _ja_code(HYPOTHESIS_STATUS_JA, row.get("status"))),
        ("支持・反証の件数", f"{_e(counts)}<br>{_ja_code(EVIDENCE_STATE_JA, row.get('evidence_state'))}"),
        ("最新の観測日", _e(latest) if latest else "観測なし"),
        ("根拠の古さ", f"{int(age)}日" if age is not None else "観測なし"),
        ("次の確認日", _e(next_check) if next_check else NO_DATED_CHECK_TEXT),
        ("未設定の項目", _e(missing_text)),
    ]
    body = "\n".join(f'<tr><th scope="row">{label}</th><td>{value}</td></tr>' for label, value in items)
    caption = f"仮説 <code>{_e(row.get('hypothesis_id'))}</code> 第{_e(row.get('version'))}版"
    # #1413（⭐️ミナ P3-1）: 行見出し列を固定幅にし、仮説ごとの表で列幅が揃うようにする。
    return f"""<div class="table-scroll"><table>
<caption>{caption}</caption>
<colgroup><col style="width: {HYPOTHESIS_LABEL_COL_WIDTH}"><col></colgroup>
<tbody>
{body}
</tbody></table></div>"""


HYPOTHESIS_STATUS_ANCHOR = '<div id="hypothesis-status"></div>\n\n'


def _hypothesis_status_html(status: Mapping[str, Any]) -> str:
    """4節「仮説の状態（台帳）」。仮説ごとに1つの表で、合算・相殺しない（#130 H-B2）。"""
    note = ("<p class=\"muted\">仮説の状態の表は、人や Research が分類済みの観測を仮説ごとに並べたものです。"
            "仮説が正しいかどうかは判定せず、投資推奨でもありません。"
            f"集計の基準: {_e(str(status.get('as_of') or '不明')[:10])}（日本時間）の終わりまでに記録された観測。</p>")
    if status.get("status") != "OK":
        reason = status.get("reason") or "理由不明"
        # ⭐️ミナ P3-1: 読み込み失敗（ERROR）と、読めたが状態を判定できない（UNKNOWN 等）を分ける
        lead = "仮説台帳を読み込めませんでした" if status.get("status") == "ERROR" else "仮説の状態を確認できませんでした"
        return ("### 仮説の状態（台帳）\n"
                f"<div class=\"notice-card\">{lead}（{_e(reason)}）。"
                "観測の有無・件数は確認できません。</div>")
    rows = list((status.get("securities") or {}).get(SECURITY_CODE) or [])
    if not rows:
        return ("### 仮説の状態（台帳）\n"
                f"<p>ダイヘン（{SECURITY_CODE}）に紐づく仮説は台帳にまだ登録されていません。"
                "登録がないことは、仮説に問題がないことを意味しません。</p>\n" + note)
    tables = "\n".join(_hypothesis_table(row) for row in rows)
    return f"""### 仮説の状態（台帳）
{tables}
{note}"""


def page_content(
    model: Mapping[str, Any],
    generated_on: date | None = None,
    hypothesis_status: Mapping[str, Any] | None = None,
    earnings_context: Mapping[str, Any] | None = None,
) -> str:
    """ダイヘン投資判断コックピットのページ本文。

    ``generated_on`` は Pages の生成日（JST）で、``build()`` が1回だけ決めて渡す（#1189 I4）。
    read model の固定時刻 ``GENERATED_AT`` は生成日に使わない。省略は既存の呼び出し（テスト）
    との互換のためだけで、そのときに限りここで JST の今日を使う。
    ``earnings_context`` は「次に確認すること」に添えるデータ（#1501）。省略時はリポジトリの構造化データを読む。
    """
    if generated_on is None:
        generated_on = _today_jst()
    if hypothesis_status is None:
        hypothesis_status = load_hypothesis_status(generated_on)
    hypothesis_status_html = _hypothesis_status_html(hypothesis_status)
    review = model["review_context"]
    earnings = model["earnings_driver"]
    valuation = model["valuation"]
    expectations = model["expectations"]
    hypothesis = model["hypothesis"]
    portfolio = model["portfolio_preflight"]
    history = model["decision_history"]
    freshness = model["freshness"]
    why_now = list(review.get("why_now") or [])
    why_now_text = why_now[0] if why_now else "今日見る理由を取得できません"
    last_change = review.get("last_material_change_at") or "時刻不明"
    health_value = hypothesis.get("health")
    # 判定日は read model にないので、今の判定に見せない。
    health = f"{health_value}（記録上の値・判定日の記録なし）" if health_value else "取得できません"
    warnings = [f"{section}: {warning}" for section in ("earnings_driver", "valuation", "expectations") for warning in (model[section].get("warnings") or [])]
    base_profit = earnings.get("base_profit") or {}
    base_eps = earnings.get("base_eps") or {}
    guidance = earnings.get("company_guidance") or {}
    base_profit_text = "取得できません" if base_profit.get("value") is None else f"{float(base_profit['value']):,.0f}百万円"
    base_eps_text = "取得できません" if base_eps.get("value") is None else f"{float(base_eps['value']):,.2f}円"
    guidance_text = "取得できません" if guidance.get("net_income_million_jpy") is None else f"{float(guidance['net_income_million_jpy']):,.0f}百万円"
    scenario_html = "".join([_scenario_card("Bear", valuation.get("bear") or {}), _scenario_card("Base", valuation.get("base") or {}), _scenario_card("Bull", valuation.get("bull") or {})])
    delta_html = _scenario_delta_html(model)
    expectation_html = _expectation_first_view(expectations)
    attention_html = _attention_summary(model)
    price_as_of = valuation.get("price_as_of") or "取得できません"
    warning_count = len(warnings)
    if earnings_context is None:
        earnings_context = load_earnings_context()
    earnings_context = {**earnings_context, "generated_on": generated_on}
    judgment_summary_html = _judgment_summary(model, earnings_context)
    decision_history_html = _decision_history_summary(model, earnings_context)
    # #1189 I4: 事実（株価基準日と生成日からの日数）だけ。upstream_status は渡さない
    # （この read model の鮮度は固定の GENERATED_AT 基準で、今日から見た状態ではないため）。
    data_date_html = render_data_date(valuation.get("price_as_of"), generated_on, label="株価基準日")
    first_view_html = render_first_view(
        LiveCockpitFirstView(
            company_name="ダイヘン",
            security_code=str(model.get("security_code") or "UNKNOWN"),
            freshness_html=_freshness_text(freshness.get("overall"), valuation.get("price_as_of")),
            price_as_of=str(price_as_of),
            decision_delta_html=delta_html,
            expectation_html=expectation_html,
            thesis_health=str(health),
            hypothesis_status_html=(
                f"{_status(hypothesis.get('status'))}<br>"
                # #1625: 健全性（記録上の値）の隣で、台帳の観測が0件かどうかを第4節まで下りずに読めるようにする。
                # 新しいクラス・CSS は足さず、項目ごとに <br> で改行してスマートフォン幅でも見出し語から読めるようにする。
                f"{_first_view_observation_summary(hypothesis_status)}"
                # #1627（⭐️ミナ D-P4-6）: 「詳しくは第4節」を1つの keep-all 単位にし、320/390px で
                # 「詳／しくは」「第4／節」と語の途中で折れないようにする（#1621 と同じインライン style、新しいクラスなし）。
                '。<span style="display:inline-block;word-break:keep-all;overflow-wrap:anywhere;">'
                '詳しくは<a href="#hypothesis-status">第4節</a></span>'
            ),
            warning_count=warning_count,
        )
    )

    return f"""---
layout: site
title: ダイヘン 投資判断コックピット
description: ダイヘンについて今日見る理由、利益予想、割安度、仮説、ポートフォリオ、前回判断を1画面で確認する
permalink: /decision-cockpit/daihen/
---

<p class="breadcrumb"><a href="{{{{ '/' | relative_url }}}}">Home</a> / ダイヘン 投資判断コックピット</p>

# 🎯 ダイヘン 投資判断コックピット

{data_date_html}

{_record_basis(model, hypothesis_status)}

{judgment_summary_html}
<div class="notice-card"><strong>この画面は売買指示を生成しません。</strong><br>既存の記録を読み取り専用でまとめ、判断に必要な不足・古さ・要確認事項を隠さず表示します。</div>
{first_view_html}

## ⚠ 先に確認する注意点
- 全体状態: {_status(model.get('overall_status'))}
- 情報鮮度: {_freshness_text(freshness.get('overall'), valuation.get('price_as_of'))}
{attention_html}
{_section_breakdown(model)}

## 1. 利益予想 — なぜこのBase？
<div class="content-grid"><div class="content-card"><strong>Base純利益</strong><span>{_e(base_profit_text)}</span><span>{_status(earnings.get('status'))}</span></div><div class="content-card"><strong>Base EPS</strong><span>{_e(base_eps_text)}</span><span>対象: {_e(base_eps.get('target_fiscal_year') or '不明')}</span></div><div class="content-card"><strong>会社予想 純利益</strong><span>{_e(guidance_text)}</span><span>説明coverage: <code>{_e(earnings.get('explanation_coverage') or 'UNKNOWN')}</code></span></div></div>
根拠driver: {_refs(earnings.get('driver_refs'))}  
出典: {_refs(earnings.get('source_refs'))}
> `PARTIAL` は完全導出を意味しません。説明できない部分をAIが補完していません。

## 2. Bear / Base / Bull とForward PER
<div class="content-grid scenario-grid">{scenario_html}</div>
- 株価基準日: **{_e(valuation.get('price_as_of') or '取得できません')}**
- 対象年度: **{_e(valuation.get('target_fiscal_year') or '取得できません')}**
- 状態: {_status(valuation.get('status'))} / 鮮度: {_freshness_text(valuation.get('freshness'), valuation.get('price_as_of'))}
- 出典: {_refs(valuation.get('source_refs'))}
**株価情報が古い場合、現在の割安度として無警告では使用しません。**

<div id="market-expectations"></div>

## 3. 市場期待との差
状態: {_status(expectations.get('status'))}
<div class="table-scroll"><table>
<thead><tr><th>比較軸</th><th>FY2027 EPS</th><th>市場予想との差</th></tr></thead>
<tbody>
<tr><th>市場予想</th><td>{_e(f"{float(expectations['consensus_value']):,.2f}円" if expectations.get('consensus_value') is not None else "取得できません")}</td><td>基準</td></tr>
<tr><th>会社予想</th><td>{_e(f"{float(expectations['company_guidance_value']):,.2f}円" if expectations.get('company_guidance_value') is not None else "取得できません")}</td><td>{_e(f"{float(expectations['company_vs_consensus_pct']) * 100:+.1f}%" if expectations.get('company_vs_consensus_pct') is not None else "比較できません")}</td></tr>
<tr><th>サドの基本シナリオ</th><td>{_e(f"{float(expectations['sado_base_value']):,.2f}円" if expectations.get('sado_base_value') is not None else "取得できません")}</td><td>{_e(f"{float(expectations['sado_vs_consensus_pct']) * 100:+.1f}%" if expectations.get('sado_vs_consensus_pct') is not None else "比較できません")}</td></tr>
</tbody></table></div>
- 市場予想の人数: **{_e(expectations.get('analyst_count') or '不明')}名** / 幅 **{_e(f"{float(expectations['consensus_low']):,.2f}〜{float(expectations['consensus_high']):,.2f}円" if expectations.get('consensus_low') is not None and expectations.get('consensus_high') is not None else "取得できません")}**
- 予想の修正方向: **{_e(expectations.get('direction') or 'UNKNOWN')}**
- 会社予想: {_refs([expectations.get('company_guidance_ref')] if expectations.get('company_guidance_ref') else [])}
- 市場予想: {_refs([expectations.get('external_consensus_ref')] if expectations.get('external_consensus_ref') else [])}
- サドの基本シナリオ: {_refs([expectations.get('sado_base_ref')] if expectations.get('sado_base_ref') else [])}
- 直近の実績: {_refs([expectations.get('latest_actual_ref')] if expectations.get('latest_actual_ref') else [])}
**市場予想（コンセンサス）は二次データから観測できる代わりの指標で、市場全体の本当の期待とは断定しません。取得できない場合も、差を0や「差なし」とは表示しません。**

## 4. 投資仮説は生きているか
### 起きる必要があること（Must happen）
{_list(hypothesis.get('must_happen'), '取得できません')}
### 反証・無効化条件
{_list(hypothesis.get('invalidation_conditions'), '取得できません')}
支える根拠: {_refs(hypothesis.get('supporting_evidence_refs'))}  
反する根拠: {_refs(hypothesis.get('challenging_evidence_refs'))}

{HYPOTHESIS_STATUS_ANCHOR}{hypothesis_status_html}

## 5. 売買前のポートフォリオ影響
状態: {_status(portfolio.get('status'))}
{_list(portfolio.get('unknown_dimensions'), '不明dimensionなし')}
[売買前のポートフォリオ確認を開く]({{{{ '/risk-preflight/' | relative_url }}}})
未設定ルールや未実行preflightから安全/危険を推測しません。

## 6. 前回判断と現在を分けて確認
{decision_history_html}

## 7. 次に確認する場所
{_next_check_places(model)}

---
## 30秒チェック
この画面の最初のviewportと警告を見て、次を確認します。
1. なぜ今日ダイヘンを見るのか
2. 前回から何が変わったか
3. Base EPSの主な根拠は何か
4. Bear / Base / BullのForward PERはどうか
5. 市場期待データは利用可能か
6. 何が起きたら仮説が崩れるか
7. 次にどこを確認するか
<p class="muted">この画面は記録の表示だけで、元のデータは書き換えません。</p>
"""


def load_model() -> dict[str, Any]:
    upstream = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return build_daihen_operational_read_model(upstream, generated_at=GENERATED_AT)


def build(generated_on: date | None = None) -> None:
    # このページは publish-site.yml の別ステップで生成されるため、build_site.main() の生成日を受け取れない。
    # 引数が無いときだけ、ここで JST の今日を1回決める（I2 Investor DNA と同じ例外、⭐️ミナ #1189 7349211912 の3）。
    if generated_on is None:
        generated_on = _today_jst()
    model = load_model()
    target = SITE / "decision-cockpit" / "daihen" / "index.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page_content(model, generated_on), encoding="utf-8")

    home = SITE / "index.md"
    home_text = home.read_text(encoding="utf-8")
    marker = "<!-- daihen-cockpit-link -->"
    block = f"{marker}\n- [ダイヘン 投資判断コックピットを開く]({{{{ '/decision-cockpit/daihen/' | relative_url }}}})\n"
    if marker not in home_text:
        home.write_text(home_text.rstrip() + "\n\n" + block, encoding="utf-8")


if __name__ == "__main__":
    build()

