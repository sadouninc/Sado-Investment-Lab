from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from scripts.cockpit_ref_resolver import first_resolved_href


ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "site-src" / "decision-cockpit" / "daihen" / "index.md"
CONCEPT_GUIDE_ROUTE = "/concepts/investment-decision-cockpit/"
CONCEPT_GUIDE_SOURCE = ROOT / "site-src" / "concepts" / "investment-decision-cockpit" / "index.md"
START = "<!-- cockpit-drilldown:start -->"
END = "<!-- cockpit-drilldown:end -->"
# Existing anchor emitted by build_daihen_cockpit.py (section 4); no new id is added here.
HYPOTHESIS_ANCHOR = "hypothesis-status"


def _cta(label: str, refs: object, *, unavailable_text: str) -> str:
    href = first_resolved_href(refs)
    if href:
        return _link(label, href)
    return f'<span class="muted">{unavailable_text}</span>'


def _link(label: str, href: str) -> str:
    return f"[{label}]({{{{ '{href}' | relative_url }}}})" if href.startswith("/") else f"[{label}]({href})"


def _guide_with_optional_link(guide: str, label: str, refs: object) -> str:
    """Always say where the evidence is on this page.

    A link to a dedicated page is added only when the ref resolves to a
    published route; unpublished routes are never guessed (#1605).
    """
    href = first_resolved_href(refs)
    if href:
        return f"{guide} / {_link(label, href)}"
    return guide


def _refs_with_prefix(refs: object, prefix: str) -> list[str]:
    return [str(ref) for ref in list(refs or []) if str(ref).startswith(prefix)]


def _concept_help_link() -> str:
    if not CONCEPT_GUIDE_SOURCE.is_file():
        return '<span class="muted">見方ガイドは現在利用できません</span>'
    return (
        "[この画面の見方・判断コックピットの読み方]"
        f"({{{{ '{CONCEPT_GUIDE_ROUTE}' | relative_url }}}})"
    )


def _block(model: Mapping[str, Any]) -> str:
    earnings = model["earnings_driver"]
    valuation = model["valuation"]
    hypothesis = model["hypothesis"]
    history = model["decision_history"]

    earnings_refs = list(earnings.get("driver_refs") or []) + list(earnings.get("source_refs") or [])
    # Do not silently fall back from a dedicated Forward PER ref to generic
    # Company Research. If the dedicated route does not exist, point to the
    # section of this page that already shows it.
    valuation_refs = _refs_with_prefix(valuation.get("source_refs"), "forward-per:6622:")
    hypothesis_refs = list(hypothesis.get("source_refs") or [])
    history_refs = list(history.get("source_refs") or [])

    return "\n".join(
        [
            START,
            "## 🔎 根拠を確かめる",
            "",
            "各項目の根拠を見られる場所です。まだ用意されていないページへのリンクは作りません。",
            "",
            "- 画面の見方: " + _concept_help_link(),
            "- 利益予想の根拠: " + _cta("ダイヘン企業研究を開く", earnings_refs, unavailable_text="企業研究のページは現在ありません"),
            "- 株価の割高・割安（予想PER）の根拠: "
            + _guide_with_optional_link(
                "このページの第2節（Bear / Base / Bull とForward PER）にあります",
                "予想PERの詳細を開く",
                valuation_refs,
            ),
            "- 投資仮説: "
            + _guide_with_optional_link(
                f'このページの第4節にあります（成立条件・反証条件は節の冒頭、最新の観測は<a href="#{HYPOTHESIS_ANCHOR}">仮説の状態</a>）',
                "仮説の詳細を開く",
                hypothesis_refs,
            ),
            "- 過去判断: "
            + _guide_with_optional_link(
                "このページの第6節にあります",
                "過去判断の記録を開く",
                history_refs,
            ),
            "",
            END,
        ]
    )


def enhance_page(page: str, model: Mapping[str, Any]) -> str:
    if START in page or END in page:
        if page.count(START) != 1 or page.count(END) != 1:
            raise ValueError("invalid cockpit drilldown marker state")
        before, rest = page.split(START, 1)
        _, after = rest.split(END, 1)
        page = before.rstrip() + "\n\n" + after.lstrip()

    # Keep the enhancer compatible with both legacy blank-line spacing and
    # the current builder's compact separator before the 30-second checklist.
    anchors = ("\n---\n\n## 30秒チェック", "\n---\n## 30秒チェック")
    anchor = next((candidate for candidate in anchors if candidate in page), None)
    if anchor is None:
        raise ValueError("cockpit 30-second anchor not found")
    return page.replace(anchor, "\n\n" + _block(model) + anchor, 1)


def enhance_file(model: Mapping[str, Any]) -> None:
    if not TARGET.is_file():
        raise FileNotFoundError(TARGET)
    page = TARGET.read_text(encoding="utf-8")
    TARGET.write_text(enhance_page(page, model).rstrip() + "\n", encoding="utf-8")
