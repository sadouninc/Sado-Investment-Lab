"""#1423 S1: 価格 CSV の基準（株式分割）が変わったら全期間を取り直す。

外部通信はしない。取得元は合成データの偽物。
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from scripts.market_phase import fetch_prices as fp

CODE = "9999"
FIRST = date(2026, 1, 1)


def day(index):
    return (FIRST + timedelta(days=index)).isoformat()


def make(closes, first=0):
    return [
        {"Date": day(first + i), "Open": c, "High": c, "Low": c, "Close": c,
         "AdjustedClose": c, "Volume": 100}
        for i, c in enumerate(closes)
    ]


class Fake(fp.PriceProvider):
    """history: 取得元が今持っている全期間。full: 全期間の取り直しだけ差し替える値。"""

    def __init__(self, history, full=None):
        self.history, self.full, self.calls = history, full, []

    def fetch(self, code, start, end):
        self.calls.append((code, start.isoformat()))
        rows = self.history
        if self.full is not None and start == FIRST:
            rows = self.full
        if isinstance(rows, Exception):
            raise rows
        return [dict(r) for r in rows if start.isoformat() <= r["Date"] < end.isoformat()]


@pytest.fixture
def lab(tmp_path):
    universe = tmp_path / "data/market/universes/ai-semiconductor-40.json"
    universe.parent.mkdir(parents=True)
    universe.write_text(json.dumps({"symbols": [{"code": CODE}]}), encoding="utf-8")
    return tmp_path


def csv_path(lab, code=CODE):
    return lab / "data/market/prices" / f"{code}.csv"


def store(lab, rows, code=CODE):
    fp.write_atomic(csv_path(lab, code), rows)
    return csv_path(lab, code).read_bytes()


def run(lab, provider, *extra):
    """終了コード（正常は 0）。"""
    try:
        fp.main(["--continue-on-error", *extra], provider=provider, root=lab)
    except SystemExit as stop:
        return stop.code
    return 0


def stored(lab, code=CODE):
    with csv_path(lab, code).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def closes(lab):
    return [float(r["Close"]) for r in stored(lab)]


# 分割前 100 円台が 8 日、その後 1:5 に分割
OLD = [100, 101, 102, 103, 104, 105, 106, 107]
ADJUSTED = [c / 5 for c in OLD]
AFTER = [21.5, 21.6]


def test_same_basis_only_appends_new_days(lab, capsys):
    before = store(lab, make(OLD))
    # 2% 以内の差は食い違いとせず、既存行も書き換えない
    provider = Fake(make([c * 1.015 for c in OLD] + [108, 109]))
    assert run(lab, provider) == 0
    assert provider.calls == [(CODE, day(3))]  # 末尾 5 行を重ねる
    assert closes(lab) == [*OLD, 108, 109]
    assert csv_path(lab).read_bytes().startswith(before)
    assert "::warning::" not in capsys.readouterr().out


def test_no_new_day_keeps_bytes(lab):
    before = store(lab, make(OLD))
    assert run(lab, Fake(make(OLD))) == 0
    assert csv_path(lab).read_bytes() == before


@pytest.mark.parametrize("factor, refetched", [(1.0199, False), (1.0201, True),
                                               (0.9801, False), (0.9799, True)])
def test_two_percent_boundary(lab, factor, refetched):
    store(lab, make([100.0] * 8))
    history = make([100.0] * 8)
    history[5] = make([100.0 * factor], first=5)[0]  # 重なりの 1 日だけ違う
    provider = Fake(history)
    assert run(lab, provider) == 0
    assert (len(provider.calls) == 2) is refetched
    assert closes(lab)[5] == pytest.approx(100 * factor if refetched else 100)


def test_gap_days_inside_existing_are_not_filled(lab):
    rows = make(OLD)
    store(lab, rows[:6] + rows[7:])
    run(lab, Fake(make(OLD)))
    assert [r["Date"] for r in stored(lab)] == [day(i) for i in (0, 1, 2, 3, 4, 5, 7)]


def test_overlap_mismatch_refetches_whole_history(lab, capsys):
    store(lab, make(OLD))
    provider = Fake(make(ADJUSTED + AFTER))
    assert run(lab, provider) == 0
    assert provider.calls == [(CODE, day(3)), (CODE, day(0))]
    assert closes(lab) == pytest.approx(ADJUSTED + AFTER)
    assert fp.find_step(stored(lab)) is None
    assert "::warning::" not in capsys.readouterr().out


@pytest.mark.parametrize("mixed, good", [
    (OLD + AFTER, ADJUSTED + AFTER),                       # 分割
    ([10, 10] + [20] * 8, [20, 20] + [20] * 8),            # 併合
])
def test_step_already_in_file_refetches(lab, capsys, mixed, good):
    store(lab, make(mixed))
    assert fp.find_step(stored(lab))
    provider = Fake(make(good + [good[-1]]))
    assert run(lab, provider) == 0
    assert provider.calls == [(CODE, day(0))]
    assert closes(lab) == pytest.approx(good + [good[-1]])
    assert fp.find_step(stored(lab)) is None
    assert "::warning::" not in capsys.readouterr().out


@pytest.mark.parametrize("second, step", [(60, False), (59.9, True), (166, False), (167, True)])
def test_step_boundary(second, step):
    assert bool(fp.find_step(make([100, second]))) is step


def bad_close(value, column="Close"):
    rows = make(ADJUSTED + AFTER)
    rows[2][column] = value
    return rows


BAD_REFETCH = {
    "missing_date": make(ADJUSTED + AFTER)[:2] + make(ADJUSTED + AFTER)[3:],
    "nan": bad_close(float("nan")),
    "inf": bad_close(float("inf")),
    "zero": bad_close(0),
    "negative": bad_close(-1),
    "adjusted_nan": bad_close(float("nan"), "AdjustedClose"),
    "adjusted_inf": bad_close(float("inf"), "AdjustedClose"),
    "adjusted_zero": bad_close(0, "AdjustedClose"),
    "adjusted_negative": bad_close(-1, "AdjustedClose"),
    "adjusted_missing": bad_close(None, "AdjustedClose"),
    "volume_nan": bad_close(float("nan"), "Volume"),
    "volume_negative": bad_close(-1, "Volume"),
    "volume_none": bad_close(None, "Volume"),
    "volume_blank": bad_close("", "Volume"),
    "empty": [],
    "error": RuntimeError("boom\nsecond line 100%"),
}


@pytest.mark.parametrize("trigger", ["overlap", "step"])
@pytest.mark.parametrize("kind", BAD_REFETCH)
def test_bad_refetch_leaves_file_untouched(lab, capsys, trigger, kind):
    before = store(lab, make(OLD if trigger == "overlap" else OLD + AFTER))
    provider = Fake(make(ADJUSTED + AFTER), full=BAD_REFETCH[kind])
    assert run(lab, provider) == 0  # 終了コードは変えない
    assert csv_path(lab).read_bytes() == before
    assert [p.name for p in csv_path(lab).parent.iterdir()] == [f"{CODE}.csv"]
    warnings = [x for x in capsys.readouterr().out.splitlines() if x.startswith("::warning::")]
    assert len(warnings) == 1 and CODE in warnings[0]
    if kind == "error":
        assert "boom%0Asecond line 100%25" in warnings[0]


@pytest.mark.parametrize("column", ["Close", "AdjustedClose"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), 0, -1, None])
@pytest.mark.parametrize("position", [0, 1])
def test_bad_new_row_leaves_file_untouched(lab, capsys, column, value, position):
    """追記する行が1つでも不正なら、良い行も含めて足さない。"""
    before = store(lab, make(OLD))
    history = make(OLD + [108, 109])
    history[len(OLD) + position][column] = value
    assert run(lab, Fake(history)) == 0
    assert csv_path(lab).read_bytes() == before
    out = capsys.readouterr().out
    assert out.count("::warning::") == 1
    assert CODE in out and day(8 + position) in out
    # 次の更新で正しい値が返れば、そのまま追記される
    assert run(lab, Fake(make(OLD + [108, 109]))) == 0
    assert closes(lab) == [*OLD, 108, 109]


def test_bad_refetch_without_continue_on_error_does_not_stop(lab, capsys):
    before = store(lab, make(OLD))
    provider = Fake(make(ADJUSTED), full=RuntimeError("boom"))
    fp.main([], provider=provider, root=lab)
    assert csv_path(lab).read_bytes() == before
    out = capsys.readouterr().out
    assert out.count("::warning::") == 1 and CODE in out and "boom" in out


def test_one_bad_symbol_does_not_stop_the_others(lab):
    universe = lab / "data/market/universes/ai-semiconductor-40.json"
    universe.write_text(json.dumps({"symbols": [{"code": "1111"}, {"code": CODE}]}))
    before = store(lab, make(OLD), code="1111")
    store(lab, make(ADJUSTED))

    class Two(Fake):
        def fetch(self, code, start, end):
            if code == "1111" and start == FIRST:
                raise RuntimeError("boom")
            return super().fetch(code, start, end)

    assert run(lab, Two(make(ADJUSTED + AFTER))) == 0
    assert csv_path(lab, "1111").read_bytes() == before
    assert closes(lab) == pytest.approx(ADJUSTED + AFTER)


def test_step_that_survives_refetch_is_adopted_with_warning(lab, capsys):
    store(lab, make(OLD + AFTER))
    real = [c + 0.5 for c in OLD] + AFTER + [21.7]
    assert run(lab, Fake(make(real))) == 0
    assert closes(lab) == real
    out = capsys.readouterr().out
    assert out.count("::warning::") == 1 and day(8) in out


def test_unverifiable_overlap_is_not_appended_blindly(lab, capsys):
    """重なる日が 1 日も返らなければ基準を確かめられない → 全期間の取り直しへ。"""
    before = store(lab, make(OLD))
    assert run(lab, Fake(make(AFTER, first=8))) == 0
    assert csv_path(lab).read_bytes() == before
    assert "::warning::" in capsys.readouterr().out


def test_invalid_stored_close_in_overlap_heals(lab):
    rows = make(OLD)
    rows[-1]["Close"] = float("nan")
    store(lab, rows)
    assert run(lab, Fake(make(OLD + [108]))) == 0
    assert closes(lab) == [*OLD, 108]


def test_file_shorter_than_overlap(lab):
    store(lab, make([100, 101]))
    provider = Fake(make([100, 101, 102]))
    assert run(lab, provider) == 0
    assert provider.calls == [(CODE, day(0))]
    assert closes(lab) == [100, 101, 102]


@pytest.mark.parametrize("header_only", [False, True])
def test_new_symbol_fetches_the_default_period(lab, header_only):
    if header_only:
        store(lab, [])
    today = date.today()
    rows = make([100])
    rows[0]["Date"] = today.isoformat()
    provider = Fake(rows)
    assert run(lab, provider) == 0
    assert provider.calls == [(CODE, (today - timedelta(days=740)).isoformat())]
    assert closes(lab) == [100]


def test_ordinary_fetch_failure_still_fails_the_run(lab):
    before = store(lab, make(OLD))
    assert run(lab, Fake(RuntimeError("empty response"))) == 1
    assert csv_path(lab).read_bytes() == before
    with pytest.raises(RuntimeError):
        fp.main([], provider=Fake(RuntimeError("empty response")), root=lab)


def test_import_needs_no_market_data_package():
    code = "import sys, scripts.market_phase.fetch_prices; assert 'yfinance' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True, cwd=fp.Path(__file__).resolve().parents[1])


# --- #1423 S3: 出来高の不正 -------------------------------------------------

BAD_VOLUMES = [float("nan"), float("inf"), -1, None, "", "n/a"]


def volumes(rows, **by_index):
    for index, value in by_index.items():
        rows[int(index[1:])]["Volume"] = value
    return rows


@pytest.mark.parametrize("value", BAD_VOLUMES)
@pytest.mark.parametrize("position", [0, 1])
def test_bad_volume_in_a_new_row_leaves_file_untouched(lab, capsys, value, position):
    before = store(lab, make(OLD))
    history = volumes(make(OLD + [108, 109]), **{f"i{len(OLD) + position}": value})
    assert run(lab, Fake(history)) == 0
    assert csv_path(lab).read_bytes() == before
    out = capsys.readouterr().out
    assert out.count("::warning::") == 1
    assert CODE in out and day(8 + position) in out and "出来高" in out
    assert run(lab, Fake(make(OLD + [108, 109]))) == 0  # 次の更新で直る
    assert closes(lab) == [*OLD, 108, 109]


@pytest.mark.parametrize("value", BAD_VOLUMES)
def test_bad_volume_in_a_refetch_is_not_adopted(lab, capsys, value):
    before = store(lab, make(OLD))
    assert run(lab, Fake(make(ADJUSTED + AFTER), full=bad_close(value, "Volume"))) == 0
    assert csv_path(lab).read_bytes() == before
    out = capsys.readouterr().out
    assert out.count("::warning::") == 1 and day(2) in out and "出来高" in out


def test_zero_volume_is_valid(lab, capsys):
    store(lab, make(OLD))
    assert run(lab, Fake(volumes(make(OLD + [108]), i8=0))) == 0
    assert stored(lab)[-1]["Volume"] == "0"
    assert run(lab, Fake(volumes(make(ADJUSTED + AFTER), i0=0))) == 0  # 取り直し
    assert stored(lab)[0]["Volume"] == "0"
    assert "::warning::" not in capsys.readouterr().out


def test_bad_volume_in_the_overlap_is_ignored(lab, capsys):
    store(lab, make(OLD))
    history = volumes(make(OLD + [108]), i5=float("nan"), i7=None)
    assert run(lab, Fake(history)) == 0
    assert closes(lab) == [*OLD, 108]
    assert [r["Volume"] for r in stored(lab)] == ["100"] * 9
    assert "::warning::" not in capsys.readouterr().out


@pytest.mark.parametrize("value", BAD_VOLUMES)
def test_bad_volume_for_a_new_symbol_fails_as_before(lab, value):
    rows = make([100])
    rows[0]["Date"] = date.today().isoformat()
    rows[0]["Volume"] = value
    assert run(lab, Fake(rows)) == 1
    assert not csv_path(lab).exists()


class FakeFrame:
    """yfinance が返す表の、fetch が使う部分だけ。"""

    def __init__(self, rows):
        self.rows, self.empty = rows, not rows

    def iterrows(self):
        for row in self.rows:
            yield datetime.fromisoformat(row["Date"]), {
                **{k: row[k] for k in ("Open", "High", "Low", "Close", "Volume")},
                "Adj Close": row["AdjustedClose"],
            }


@pytest.fixture
def yahoo(monkeypatch):
    """銘柄コード -> 行 を差し込んだ yfinance の代わりで動く YahooFinanceProvider。"""
    frames = {}

    def download(ticker, start, end, **_):
        rows = frames[ticker.removesuffix(".T")]
        if isinstance(rows, Exception):
            raise rows
        return FakeFrame([r for r in rows if start <= r["Date"] < end])

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(download=download))
    return frames


class Cell:
    """複数銘柄形式で返る値（1要素の Series）の代わり。"""

    def __init__(self, value):
        self.iloc = [value]


@pytest.mark.parametrize("wrap", [lambda v: v, Cell])
@pytest.mark.parametrize("value, expected", [
    (1234.0, 1234), (0, 0), *[(value, None) for value in BAD_VOLUMES],
])
def test_yahoo_returns_a_bad_volume_row_instead_of_raising(yahoo, wrap, value, expected):
    yahoo[CODE] = [{k: v if k == "Date" else wrap(v) for k, v in row.items()}
                   for row in volumes(make([100, 101]), i0=value)]
    rows = fp.YahooFinanceProvider().fetch(CODE, FIRST, FIRST + timedelta(days=9))
    assert [r["Volume"] for r in rows] == [expected, 100]
    assert [r["Close"] for r in rows] == [100, 101]


def test_yahoo_bad_price_still_raises(yahoo):
    yahoo[CODE] = make([100])
    yahoo[CODE][0]["Close"] = "n/a"
    with pytest.raises(ValueError):
        fp.YahooFinanceProvider().fetch(CODE, FIRST, FIRST + timedelta(days=9))


@pytest.mark.parametrize("value", BAD_VOLUMES)
@pytest.mark.parametrize("argv", [[], ["--continue-on-error"]])
def test_one_bad_volume_does_not_stop_the_others(lab, yahoo, capsys, value, argv):
    universe = lab / "data/market/universes/ai-semiconductor-40.json"
    universe.write_text(json.dumps({"symbols": [{"code": "1111"}, {"code": CODE}]}))
    before = store(lab, make(OLD), code="1111")
    store(lab, make(OLD))
    yahoo["1111"] = volumes(make(OLD + [108]), i8=value)
    yahoo[CODE] = make(OLD + [108])
    fp.main(argv, provider=fp.YahooFinanceProvider(), root=lab)  # 終了コード 0
    assert csv_path(lab, "1111").read_bytes() == before
    assert closes(lab) == [*OLD, 108]
    assert "1111" in capsys.readouterr().out.split("::warning::")[1]


@pytest.mark.parametrize("response", [ConnectionError("down"), []])
def test_yahoo_failure_or_empty_response_still_fails(lab, yahoo, response):
    before = store(lab, make(OLD))
    yahoo[CODE] = response
    assert run(lab, fp.YahooFinanceProvider()) == 1
    assert csv_path(lab).read_bytes() == before
