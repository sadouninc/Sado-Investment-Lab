"""#1530 E3: 💰ユメの日次実行（取得 → E1 → 日足 → E2 → 要約）。合成データのみ。

担当: 🪐ソラ（SORA_SCHEDULED）。handoff #1530 7733620309。
コメント・日足はすべて合成（コード 9xxx は合成用）。GitHub と Yahoo には接続しない。
"""
from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

import jsonschema
import pytest

from scripts.yume import run_daily as rd

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "yume" / "run_daily"
SUMMARY_SCHEMA = json.loads((REPO / "data" / "contracts" / "yume-summary-v1.schema.json").read_text(encoding="utf-8"))
LEDGER_SCHEMA = json.loads((REPO / "data" / "contracts" / "yume-ledger-v1.schema.json").read_text(encoding="utf-8"))
AS_OF = date(2026, 12, 18)


def _comments() -> list[dict]:
    return json.loads((FIXTURE / "comments.json").read_text(encoding="utf-8"))


class FakeGitHub:
    """Issue の件数とコメントのページを返す。``fail_page`` のページは例外にする。"""

    def __init__(self, comments: list[dict], reported: int | None = None, fail_page: int | None = None):
        self.comments = comments
        self.reported = len(comments) if reported is None else reported
        self.fail_page = fail_page
        self.urls: list[str] = []

    def __call__(self, url: str):
        self.urls.append(url)
        if url.endswith("/issues/1531"):
            return {"number": 1531, "comments": self.reported}
        assert "/issues/1531/comments?" in url
        query = dict(part.split("=") for part in url.split("?", 1)[1].split("&"))
        page, per_page = int(query["page"]), int(query["per_page"])
        if page == self.fail_page:
            raise OSError("HTTP 502")
        return self.comments[(page - 1) * per_page : page * per_page]


class FakeProvider(rd.fp.PriceProvider):
    """fixture の CSV から ``[start, end)`` の行を返す。``missing`` の銘柄は例外。"""

    def __init__(self, missing: tuple[str, ...] = ()):
        self.missing = missing
        self.calls: list[tuple[str, date, date]] = []

    def fetch(self, code, start, end):
        self.calls.append((code, start, end))
        if code in self.missing:
            raise RuntimeError("empty response")
        path = FIXTURE / "prices" / f"{code}.csv"
        if not path.is_file():
            raise RuntimeError("empty response")
        rows = []
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if start <= date.fromisoformat(row["Date"]) < end:
                    rows.append({
                        "Date": row["Date"],
                        **{key: float(row[key]) for key in ("Open", "High", "Low", "Close", "AdjustedClose")},
                        "Volume": int(row["Volume"]),
                    })
        if not rows:
            raise RuntimeError("empty response")
        return rows


def _run(tmp: Path, *, get=None, provider=None, previous: Path | None = None, as_of: date = AS_OF) -> dict:
    return rd.run(
        issue=1531,
        as_of=as_of,
        previous_decisions=previous,
        prices_cache_dir=tmp / "cache",
        full_output=tmp / "private" / "ledger.json",
        summary_output=tmp / "data" / "yume" / "summary.json",
        decisions_output=tmp / "data" / "yume" / "decisions.json",
        get=get or FakeGitHub(_comments()),
        provider=provider if provider is not None else FakeProvider(),
    )


def _outputs(tmp: Path) -> dict[str, Path]:
    return {
        "ledger": tmp / "private" / "ledger.json",
        "summary": tmp / "data" / "yume" / "summary.json",
        "decisions": tmp / "data" / "yume" / "decisions.json",
    }


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_same_input_same_output(tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    _run(first)
    _run(second)
    for name, path in _outputs(first).items():
        assert path.read_bytes() == _outputs(second)[name].read_bytes(), name


def test_end_to_end_fills_and_summary(tmp_path):
    result = _run(tmp_path)
    assert result["codes"] == ["1306", "9001", "9002"]
    assert result["price_failures"] == {}
    ledger = _load(_outputs(tmp_path)["ledger"])
    summary = _load(_outputs(tmp_path)["summary"])
    jsonschema.validate(ledger, LEDGER_SCHEMA)
    jsonschema.validate(summary, SUMMARY_SCHEMA)
    assert ledger["status"] == "OK"
    assert summary["status"] == "OK"
    assert summary["market_data_as_of"] == "2026-12-18"
    orders = {order["decision_id"]: order for order in summary["orders"]}
    # 成行の買い: 12/14 の寄り。指値の買い 480: 12/17 の安値 470 で到達。指値の売り 1050: 12/16 の高値 1060 で到達。
    assert orders["YD-20261213-01"] == {
        "decision_id": "YD-20261213-01", "side": "BUY", "code": "9001", "quantity": 300,
        "order_type": "MARKET_NEXT_OPEN", "status": "FILLED", "effective_from": "2026-12-14",
        "closed_on": "2026-12-14", "fill_date": "2026-12-14", "fill_quantity": 300,
    }
    assert (orders["YD-20261213-02"]["status"], orders["YD-20261213-02"]["fill_date"]) == ("FILLED", "2026-12-17")
    assert (orders["YD-20261215-01"]["status"], orders["YD-20261215-01"]["effective_from"]) == ("FILLED", "2026-12-16")
    assert orders["YD-20261215-01"]["fill_date"] == "2026-12-16"
    # 🎐リン判断 #1588 7865787615 (E): 日々の成績・保有は公開要約に出さない（台帳には残る）。
    assert "daily" not in summary and "holdings" not in summary
    assert [row["date"] for row in ledger["daily"]] == ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
    assert [h["code"] for h in ledger["holdings"]] == ["9001", "9002"]
    assert summary["order_counts"] == {"total": 3, "by_status": {"FILLED": 3}}
    # 公開側の E1 出力は運用記録（🎐リン）を取り込まず、判断の記録だけ。
    decisions = _load(_outputs(tmp_path)["decisions"])
    assert [r["decision_id"] for r in decisions["records"]] == [
        "YD-20261212-01", "YD-20261213-01", "YD-20261213-02", "YD-20261215-01",
    ]


def test_order_before_start_waits_for_first_trading_day(tmp_path):
    """start_date（12/14）より前の記録の注文は、start_date 以降の最初の取引日から有効（E2 の決め方）。"""
    _run(tmp_path)
    ledger = _load(_outputs(tmp_path)["ledger"])
    assert ledger["start"]["start_trading_day"] == "2026-12-14"
    first = next(o for o in ledger["orders"] if o["decision_id"] == "YD-20261213-01")
    assert first["effective_from"] == "2026-12-14"


def test_prices_fetched_only_for_order_codes_and_benchmark(tmp_path):
    provider = FakeProvider()
    _run(tmp_path, provider=provider)
    codes = sorted({call[0] for call in provider.calls})
    assert codes == ["1306", "9001", "9002"]
    # 運用開始の 14 日前から as_of の翌日（end は含まない）まで。
    assert {(call[1], call[2]) for call in provider.calls} == {(date(2026, 11, 30), date(2026, 12, 19))}


@pytest.mark.parametrize(
    "github",
    [
        pytest.param(lambda c: FakeGitHub(c, reported=len(c) + 1), id="fewer-than-reported"),
        pytest.param(lambda c: FakeGitHub(c, fail_page=2), id="page-error"),
    ],
)
def test_partial_comment_fetch_writes_nothing(tmp_path, monkeypatch, github):
    monkeypatch.setattr(rd, "PER_PAGE", 2)  # 5件を3ページに分ける
    with pytest.raises(rd.RunError):
        _run(tmp_path, get=github(_comments()))
    for path in _outputs(tmp_path).values():
        assert not path.exists()


def test_pagination_reads_every_page(tmp_path, monkeypatch):
    monkeypatch.setattr(rd, "PER_PAGE", 2)
    github = FakeGitHub(_comments())
    result = _run(tmp_path, get=github)
    assert result["comments"] == 5
    assert sum("/comments?" in url for url in github.urls) == 3


def test_duplicate_comment_across_pages_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(rd, "PER_PAGE", 2)
    comments = _comments()
    shifted = comments[:2] + comments[1:]  # 読んでいる間にページがずれた
    with pytest.raises(rd.RunError):
        _run(tmp_path, get=FakeGitHub(shifted, reported=len(comments)))
    assert not _outputs(tmp_path)["summary"].exists()


def test_benchmark_unavailable_fails_and_writes_nothing(tmp_path):
    with pytest.raises(rd.RunError, match="1306"):
        _run(tmp_path, provider=FakeProvider(missing=("1306",)))
    for path in _outputs(tmp_path).values():
        assert not path.exists()


def test_stock_price_unavailable_is_left_to_price_missing(tmp_path):
    result = _run(tmp_path, provider=FakeProvider(missing=("9002",)))
    assert set(result["price_failures"]) == {"9002"}
    summary = _load(_outputs(tmp_path)["summary"])
    jsonschema.validate(summary, SUMMARY_SCHEMA)
    order = next(o for o in summary["orders"] if o["decision_id"] == "YD-20261213-02")
    assert order["status"] == "PRICE_MISSING"
    assert order["fill_date"] is None
    assert summary["status"] == "PARTIAL"


def test_previous_decisions_keep_first_version(tmp_path):
    first = tmp_path / "first"
    _run(first)
    comments = _comments()
    edited = next(c for c in comments if c["id"] == 2003)
    edited["body"] = edited["body"].replace('"limit_price": 480', '"limit_price": 400')
    edited["updated_at"] = "2026-12-16T00:00:00Z"
    second = tmp_path / "second"
    _run(second, get=FakeGitHub(comments), previous=_outputs(first)["decisions"])
    decisions = _load(_outputs(second)["decisions"])
    record = next(r for r in decisions["records"] if r["comment_id"] == 2003)
    assert record["status"] == "EDITED"
    assert record["decision"]["order"]["limit_price"] == 480


def test_missing_previous_file_is_first_run(tmp_path):
    _run(tmp_path, previous=tmp_path / "does-not-exist.json")
    assert _outputs(tmp_path)["decisions"].exists()


def test_needed_codes_skips_rejected_and_malformed():
    decisions = {
        "records": [
            {"status": "OK", "type": "ORDER", "decision": {"order": {"code": "9001"}}},
            {"status": "EDITED", "type": "ORDER", "decision": {"order": {"code": "9003"}}},
            {"status": "OK", "type": "ORDER", "decision": {"order": {"code": "../x"}}},
            {"status": "OK", "type": "SKIP", "decision": {}},
        ]
    }
    assert rd.needed_codes(decisions) == ["1306", "9001"]


def test_main_cli(tmp_path, capsys):
    argv = [
        "--prices-cache-dir", str(tmp_path / "cache"),
        "--full-output", str(tmp_path / "ledger.json"),
        "--summary-output", str(tmp_path / "summary.json"),
        "--decisions-output", str(tmp_path / "decisions.json"),
        "--as-of", AS_OF.isoformat(),
    ]
    assert rd.main(argv, get=FakeGitHub(_comments()), provider=FakeProvider()) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["summary_status"] == "OK"
    assert rd.main(argv, get=FakeGitHub(_comments(), reported=99), provider=FakeProvider()) == 2


def test_no_fetch_uses_cache_only(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    for path in (FIXTURE / "prices").glob("*.csv"):
        (cache / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    argv = [
        "--prices-cache-dir", str(cache),
        "--full-output", str(tmp_path / "ledger.json"),
        "--summary-output", str(tmp_path / "summary.json"),
        "--decisions-output", str(tmp_path / "decisions.json"),
        "--as-of", AS_OF.isoformat(),
        "--no-fetch-prices",
    ]
    provider = FakeProvider()
    assert rd.main(argv, get=FakeGitHub(_comments()), provider=provider) == 0
    assert provider.calls == []
    assert _load(tmp_path / "summary.json")["status"] == "OK"


def test_workflow_publishes_only_summary_and_decisions():
    import yaml

    text = (REPO / ".github" / "workflows" / "yume-daily.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    triggers = workflow.get("on", workflow.get(True))
    assert sorted(item["cron"] for item in triggers["schedule"]) == ["5 12 * * 1-5", "5 7 * * 1-5"]
    assert "workflow_dispatch" in triggers
    assert workflow["permissions"] == {"contents": "write"}
    assert workflow["concurrency"]["group"] == "yume-daily"
    steps = workflow["jobs"]["ledger"]["steps"]
    assert not any("upload-artifact" in str(step.get("uses", "")) for step in steps)
    commit = next(step for step in steps if step["name"] == "Commit public summary")["run"]
    added = [line.strip() for line in commit.splitlines() if line.strip().startswith("git add")]
    assert added == ["git add data/yume/summary.json data/yume/decisions.json"]
    build = next(step for step in steps if step["name"] == "Build ledger and public summary")["run"]
    assert '--full-output "$RUNNER_TEMP/yume-private/ledger.json"' in build
    assert '--prices-cache-dir "$RUNNER_TEMP/yume-private/prices"' in build
    cleanup = next(step for step in steps if step["name"] == "Remove private ledger and daily bars")
    assert cleanup["if"] == "always()"
