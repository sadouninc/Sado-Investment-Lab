from __future__ import annotations

from copy import deepcopy

from scripts.home_portfolio_impact import project_portfolio_impact


def test_projects_canonical_holdings_without_inventing_impact():
    dataset = {
        "source_status": [
            {
                "name": "portfolio",
                "status": "OK",
                "as_of": "2026-08-12",
                "source_reference": "data/canonical/portfolio-state.json",
            }
        ],
        "portfolio": {
            "positions": [
                {"security_code": "6622", "name": "ダイヘン", "quantity": 100},
                {"security_code": "3110", "name": "日東紡", "quantity": 200},
            ]
        },
    }
    before = deepcopy(dataset)

    result = project_portfolio_impact(dataset)

    assert result["status"] == "OK"
    assert result["as_of"] == "2026-08-12"
    assert [row["security_code"] for row in result["positions"]] == ["6622", "3110"]
    assert result["impact_state"] == "UNKNOWN"
    # 意味を保って日本語の文に合わせた（#1763）: 未接続であること
    assert "まだ接続していません" in result["impact_reason"]
    # #1769: 「売買の判断を出さない」約束は節末尾に一本化した（節末尾の文と1回だけ出ることは
    # tests/test_home_portfolio_labels_japanese.py で確かめる）。1行目には重ねて書かない。
    assert "売買の判断" not in result["impact_reason"]
    assert dataset == before


def test_stale_holdings_remain_visible_but_not_promoted_to_current():
    dataset = {
        "source_status": [
            {"name": "portfolio", "status": "STALE", "as_of": "2026-08-01", "reason": "snapshot is stale"}
        ],
        "portfolio": {"positions": [{"security_code": "6622", "name": "ダイヘン"}]},
    }

    result = project_portfolio_impact(dataset)

    assert result["status"] == "STALE"
    assert result["positions"][0]["security_code"] == "6622"
    assert result["impact_state"] == "UNKNOWN"
    assert result["reason"] == "snapshot is stale"


def test_missing_portfolio_fails_closed_without_empty_means_no_holdings():
    dataset = {
        "source_status": [
            {"name": "portfolio", "status": "MISSING", "reason": "canonical portfolio source not found"}
        ],
        "portfolio": None,
    }

    result = project_portfolio_impact(dataset)

    assert result["status"] == "MISSING"
    assert result["positions"] == []
    assert result["impact_state"] == "UNAVAILABLE"
    assert "判定しません" in result["impact_reason"]


def test_missing_source_status_fails_closed():
    result = project_portfolio_impact({"portfolio": {"positions": [{"name": "ダイヘン"}]}})

    assert result["status"] == "MISSING"
    assert result["positions"] == []
    assert result["impact_state"] == "UNAVAILABLE"


def test_usable_holdings_reason_is_japanese_without_internal_terms():
    # #1763: 注意枠の説明文に内部の呼び名・英語を出さない。判定は UNKNOWN のまま。
    dataset = {
        "source_status": [{"name": "portfolio", "status": "OK", "as_of": "2026-12-25"}],
        "portfolio": {"positions": [{"security_code": "6622", "security_name": "ダイヘン"}]},
    }

    result = project_portfolio_impact(dataset)

    assert result["impact_state"] == "UNKNOWN"
    reason = result["impact_reason"]
    # #1769: 「影響スコア・売買の判断を出さない」約束は節末尾に一本化し、1行目は状態の説明だけにする。
    assert reason == (
        "保有銘柄は確認できますが、銘柄ごとの市場・研究・シグナルとのひも付けはまだ接続していません。"
    )
    assert "影響スコア" not in reason
    for term in ("Canonical Portfolio", "security-level", "join", "BUY/SELL", "score", "Home"):
        assert term not in reason


def test_unavailable_reason_is_unchanged():
    result = project_portfolio_impact({"portfolio": {"positions": [{"name": "ダイヘン"}]}})

    assert result["impact_reason"] == "保有銘柄を確認できないため、自分への影響を判定しません。"
