"""#1867 / #1675 Pages の作り方の実証（Markdown 直接記述）。

文章と図は pilot/pages/*.md に人（AI）が直接書く。
更新が要る数字だけを共通のデータから集めて site-src/_data/pilot/daihen.json に置き、
ページからは Liquid（{{ site.data.pilot.daihen.... }}）で差し込む。

このスクリプトは「数字を集めて表示用の文字にする」ことだけを行い、文章は作らない。
保有数量・建玉・損益などの個人の取引情報は読まない・出さない。
"""

from __future__ import annotations

import json
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site-src"
PILOT_PAGES = ROOT / "pilot" / "pages"

HYPOTHESIS = ROOT / "data" / "research" / "hypotheses" / "hyp-6622-multi-driver-profit.json"
COMPANY = ROOT / "data" / "research" / "company" / "6622" / "company-research-v1.json"
EARNINGS_CHANGE = ROOT / "data" / "candidates" / "earnings-change.json"
EXPECTATIONS = ROOT / "data" / "expectations" / "6622" / "history.jsonl"
VALUATION = ROOT / "data" / "fixtures" / "acceptance" / "6622-daihen-operational-v1.json"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _age(as_of: str | None, today: date) -> dict:
    if not as_of:
        return {"as_of": None, "days": None, "label": "日付不明", "stale": True}
    day = date.fromisoformat(as_of[:10])
    days = (today - day).days
    return {
        "as_of": day.isoformat(),
        "days": days,
        "label": f"{day.month}/{day.day}時点（{days}日前）",
        "stale": days > 31,
    }


def _oku(million_jpy: float) -> str:
    """百万円 → 「1,261億円」の表示。"""
    return f"{million_jpy / 100:,.0f}億円"


def build_daihen_data(today: date) -> dict:
    hyp = _load(HYPOTHESIS)
    company = _load(COMPANY)
    valuation = _load(VALUATION)["valuation"]
    change = next(
        c for c in _load(EARNINGS_CHANGE)["candidates"] if c.get("security_code") == "6622"
    )
    consensus = json.loads(EXPECTATIONS.read_text(encoding="utf-8").strip().splitlines()[-1])

    price = float(valuation["reference_price"])
    guidance_eps = float(_load(VALUATION)["expectations"]["company_guidance_value"])
    base_eps = float(valuation["base"]["eps"])
    consensus_eps = float(consensus["value"])

    seg = company["facts"]["earnings_engine"]["segment_q1"]
    pillars = []
    for key, name in (
        ("material_processing", "材料加工（AI・データセンター向けの半導体設備など）"),
        ("energy_management", "電力インフラ・蓄電池"),
        ("factory_automation", "工場の自動化（ロボット）"),
    ):
        s = seg[key]
        pillars.append(
            {
                "name": name,
                "orders": _oku(s["orders_million_jpy"]),
                "revenue": _oku(s["revenue_million_jpy"]),
                "profit": _oku(s["operating_profit_million_jpy"]),
                "book_to_bill": f"{s['orders_million_jpy'] / s['revenue_million_jpy']:.2f}",
            }
        )

    return {
        "generated_on": today.isoformat(),
        "hypothesis": {
            "status": hyp["status"],
            "summary": hyp["owner_summary"],
        },
        "midterm": {
            "disclosed": _age(change["disclosed_at"], today),
            "source_url": change["source_url"],
        },
        "price": {
            "value": f"{price:,.0f}円",
            "freshness": _age(valuation["price_as_of"], today),
        },
        "eps": {
            "guidance": f"{guidance_eps:.1f}円",
            "consensus": f"{consensus_eps:.1f}円",
            "consensus_analysts": consensus["coverage"]["analyst_count"],
            "consensus_freshness": _age(consensus["as_of"], today),
            "sado_base": f"{base_eps:.1f}円",
            "sado_base_freshness": _age(company["scenarios"]["base"]["as_of"], today),
        },
        "per": {
            "guidance": f"{price / guidance_eps:.1f}倍",
            "consensus": f"{price / consensus_eps:.1f}倍",
            "sado_base": f"{price / base_eps:.1f}倍",
        },
        "pillars_q1": {
            "freshness": _age(company["facts"]["earnings_engine"]["as_of"], today),
            "rows": pillars,
        },
    }


def build_pilot(today: date | None = None, site: Path = SITE) -> None:
    today = today or datetime.now(timezone(timedelta(hours=9))).date()
    data_dir = site / "_data" / "pilot"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "daihen.json").write_text(
        json.dumps(build_daihen_data(today), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    target = site / "pilot"
    target.mkdir(parents=True, exist_ok=True)
    for page in sorted(PILOT_PAGES.glob("*.md")):
        shutil.copy2(page, target / page.name)


if __name__ == "__main__":
    build_pilot()
