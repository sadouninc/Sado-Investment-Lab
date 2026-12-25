"""#1760: ホームの保有カードの本文と読み上げラベルを日本語にする。"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / ".github" / "pages" / "enrich_home_today.py"
spec = importlib.util.spec_from_file_location("enrich_home_today", MODULE_PATH)
if spec is None or spec.loader is None:
    raise ImportError(f"Cannot load module from {MODULE_PATH}")
module = sys.modules.get(spec.name)
if module is None:
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)


OLD_BODY = "Canonical Portfolioに記録された保有銘柄"
OLD_ARIA = 'aria-label="Canonical Portfolio holdings"'


def _grid(html: str) -> str:
    # 保有カードの一覧（#1760 の対象）だけを取り出す。
    # 節の上部の説明文は scripts/home_portfolio_impact.py が作り、本 Issue の対象外。
    start = html.index('<div class="home-portfolio-grid"')
    end = html.index("</div>", start)
    return html[start:end]


def _dataset() -> dict:
    # 数量・詳細の無い保有1件を含む最小の入力
    return {
        "source_status": [
            {
                "name": "portfolio",
                "status": "OK",
                "as_of": "2026-12-25",
                "source_reference": "data/canonical/portfolio-state.json",
            }
        ],
        "portfolio": {"positions": [{"security_code": "6622", "name": "ダイヘン"}]},
    }


def test_position_without_details_uses_japanese_body_and_aria_label():
    html = module.render_portfolio_impact(_dataset())

    assert '<article class="home-portfolio-position" role="listitem">' in html
    assert "<p>確認済みの保有に記録された銘柄</p>" in html
    assert 'aria-label="保有銘柄の一覧"' in html
    assert OLD_BODY not in html
    assert OLD_ARIA not in html
    assert "Canonical Portfolio" not in _grid(html)
    assert "影響判定: 未接続 / UNKNOWN" in html


def test_position_with_quantity_keeps_quantity_detail():
    data = _dataset()
    data["portfolio"]["positions"][0]["quantity"] = 100

    html = module.render_portfolio_impact(data)

    assert "<p>数量: 100</p>" in html
    assert "確認済みの保有に記録された銘柄" not in html
    assert 'aria-label="保有銘柄の一覧"' in html
    assert "Canonical Portfolio" not in _grid(html)


# --- #1762: 見出しを銘柄名にし、一覧を読み上げで一覧として伝える ---


def _dataset_with(position: dict) -> dict:
    data = _dataset()
    data["portfolio"]["positions"] = [position]
    return data


def _card(html: str) -> str:
    start = html.index('<article class="home-portfolio-position"')
    end = html.index("</article>", start)
    return html[start:end]


def test_security_name_only_position_uses_name_heading_and_code_only_in_tag():
    html = module.render_portfolio_impact(
        _dataset_with({"security_code": "6622", "security_name": "ダイヘン"})
    )
    card = _card(html)

    assert "<h3>ダイヘン</h3>" in card
    assert '<span class="home-portfolio-position__code">6622</span>' in card
    # 銘柄コードは小札にだけ出る（見出しで重複しない）
    assert card.count("6622") == 1
    assert "<h3>6622</h3>" not in card


def test_name_takes_priority_over_security_name():
    html = module.render_portfolio_impact(
        _dataset_with({"security_code": "6622", "name": "表示名", "security_name": "ダイヘン"})
    )

    assert "<h3>表示名</h3>" in _card(html)
    assert "<h3>ダイヘン</h3>" not in html


def test_without_any_name_falls_back_to_code_then_unknown():
    html = module.render_portfolio_impact(_dataset_with({"security_code": "6622"}))
    assert "<h3>6622</h3>" in _card(html)

    html = module.render_portfolio_impact(_dataset_with({"quantity": 100}))
    assert "<h3>名称不明</h3>" in _card(html)


def test_grid_has_list_role_and_each_card_has_listitem_role():
    data = _dataset()
    data["portfolio"]["positions"] = [
        {"security_code": "6622", "security_name": "ダイヘン"},
        {"security_code": "7203", "security_name": "トヨタ自動車"},
    ]
    html = module.render_portfolio_impact(data)

    assert '<div class="home-portfolio-grid" role="list" aria-label="保有銘柄の一覧">' in html
    grid = _grid(html)
    assert grid.count('<article class="home-portfolio-position" role="listitem">') == 2
    assert grid.count("<article") == 2


def test_grid_slice_is_not_shortened_by_inner_div():
    # _grid() は最初の </div> までを切り出す。カード内に <div> が入ると黙って縮むので、
    # 全カードの終わりまで届いていることを確かめる（❤️レイ P3）。
    data = _dataset()
    data["portfolio"]["positions"] = [
        {"security_code": "6622", "security_name": "ダイヘン"},
        {"security_code": "7203", "security_name": "トヨタ自動車"},
    ]
    html = module.render_portfolio_impact(data)
    grid = _grid(html)

    assert "<div" not in grid[len('<div class="home-portfolio-grid"'):]
    assert grid.count("</article>") == 2
    assert grid.rstrip().endswith("</article>")
