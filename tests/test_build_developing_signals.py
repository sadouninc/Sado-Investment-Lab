from datetime import datetime, timezone

from scripts.developing_signal_store import StoreReadResult

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / ".github" / "pages" / "build_developing_signals.py"
PUBLISH_PHASE = ROOT / ".github" / "pages" / "build_ai_morning_reports.py"


def load_builder():
    spec = importlib.util.spec_from_file_location("build_developing_signals", BUILDER)
    if spec is None or spec.loader is None:
        raise RuntimeError("builder unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def signal(**overrides):
    base = {
        "signal_id": "signal:test:2026-08-13:abc",
        "signal_key": "test",
        "title": "AI/DC設備投資の先行兆候",
        "status": "STRENGTHENING",
        "direction": "STRENGTHENING",
        "summary": "受注へ近づく兆候を継続確認する。",
        "why_it_may_matter": "Company Researchへ昇格する前に利益Transmissionを確認するため。",
        "last_observed_at": "2026-08-12T00:00:00+00:00",
        "next_checkpoint": None,
        "checkpoint_reason": "次回決算で受注を確認する。",
        "related_entities": [{"type": "THEME", "id": "AI_DC"}],
        "source_refs": ["primary:test"],
        "observations": [{"observed_at": "2026-08-12T00:00:00+00:00", "observation": "一次Evidenceを確認。"}],
    }
    base.update(overrides)
    return base


def test_owner_hierarchy_and_non_trade_boundary():
    builder = load_builder()
    page = builder.render(
        StoreReadResult("OK", (signal(),), ()),
        now=datetime(2026, 8, 13, tzinfo=timezone.utc),
    )
    assert "Active WATCH: 1" in page
    assert "↑ 強まっている" in page
    assert "AI/DC設備投資の先行兆候" in page
    assert "なぜ見るか" in page
    assert "関連" in page
    assert "最終観測 1日前" in page
    assert "次回決算で受注を確認する" in page
    assert "BUY / SELL推奨ではありません" in page
    assert "観測履歴・Source" in page


def test_unknown_direction_is_not_rendered_as_negative():
    builder = load_builder()
    page = builder.render(StoreReadResult("OK", (signal(direction="UNKNOWN", status="WATCHING"),), ()))
    assert "? 方向不明" in page
    assert "UNKNOWNはnegativeへ丸めません" in page
    assert "SELL推奨" in page


def test_future_last_observed_at_fails_closed():
    builder = load_builder()
    page = builder.render(
        StoreReadResult(
            "OK",
            (signal(last_observed_at="2026-08-14T00:00:00+00:00"),),
            (),
        ),
        now=datetime(2026, 8, 13, tzinfo=timezone.utc),
    )
    assert "最終観測 UNKNOWN — future timestamp" in page
    assert "最終観測 0日前" not in page


def test_naive_last_observed_at_fails_closed():
    builder = load_builder()
    page = builder.render(
        StoreReadResult("OK", (signal(last_observed_at="2026-08-12T00:00:00"),), ()),
        now=datetime(2026, 8, 13, tzinfo=timezone.utc),
    )
    assert "最終観測 UNKNOWN — timezone未設定" in page


def test_terminal_signal_is_not_in_active_watch():
    builder = load_builder()
    page = builder.render(StoreReadResult("OK", (signal(status="PROMOTED"),), ()))
    assert "Active WATCH: 0" in page
    assert "Active WATCHはありません" in page
    assert "AI/DC設備投資の先行兆候" not in page


def test_partial_store_fails_closed_without_inventing_signal():
    builder = load_builder()
    page = builder.render(StoreReadResult("PARTIAL", (), ("line 2 invalid",)))
    assert "Data status: PARTIAL" in page
    assert "line 2 invalid" in page
    assert "欠損を正常値・negative signalへ変換しません" in page
    assert "Active WATCH: 0" in page


def test_standalone_builder_generates_canonical_route_source(tmp_path, monkeypatch):
    builder = load_builder()
    expected = StoreReadResult("OK", (signal(),), ())
    monkeypatch.setattr(builder, "read_store", lambda _path: expected)

    target = tmp_path / "research" / "developing-signals" / "index.md"
    generated = builder.build(target)
    page = generated.read_text(encoding="utf-8")

    assert generated == target
    assert "permalink: /research/developing-signals/" in page
    assert "Active WATCH: 1" in page
    assert "AI/DC設備投資の先行兆候" in page


def test_pages_post_build_phase_invokes_developing_signals_builder():
    text = PUBLISH_PHASE.read_text(encoding="utf-8")
    assert 'build_developing_signals.py' in text
    assert "publish_developing_signals()" in text
    assert text.index("build()\n    publish_developing_signals()") > 0


def test_builder_consumes_canonical_reader_only():
    text = BUILDER.read_text(encoding="utf-8")
    assert "from scripts.developing_signal_store import" in text
    assert "read_store(" in text
    assert "developing-signals.jsonl" in text
    assert "write_signal(" not in text
    assert "BUY / SELL推奨ではありません" in text


# --- #1051 slice E: timestamps shown in JST (same rule as slice D) ---------------

import pytest


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-12-01T23:47:45Z", "2026-12-02 08:47 JST（2026-12-01T23:47:45Z）"),
        ("2026-12-01T23:47:45+00:00", "2026-12-02 08:47 JST（2026-12-01T23:47:45+00:00）"),
        ("2026-12-01T18:47:45-05:00", "2026-12-02 08:47 JST（2026-12-01T18:47:45-05:00）"),
        ("2026-12-01T23:47:45", "2026-12-01T23:47:45"),
        ("2026-12-02", "2026-12-02"),
        ("not-a-date", "not-a-date"),
        ("", "UNKNOWN"),
        (None, "UNKNOWN"),
    ],
)
def test_display_time_rule(raw, expected):
    assert load_builder()._display_time(raw) == expected


def _visible(page: str) -> str:
    """#1528: タグを除いた見える文字（日付の単位 span/time を入れても文言が変わらないことの確認用）。"""
    import re

    return re.sub(r"<[^>]+>", "", page)


def render_one(**overrides):
    return load_builder().render(
        StoreReadResult("OK", (signal(**overrides),), ()),
        now=datetime(2026, 8, 13, tzinfo=timezone.utc),
    )


def test_last_observed_and_history_are_jst_with_original():
    page = render_one(
        last_observed_at="2026-08-12T00:00:00Z",
        observations=[{"observed_at": "2026-08-11T18:30:00-05:00", "observation": "x"}],
    )
    # #1528 B: 日付・時刻は nowrap の単位（span/time）に入ったので、見える文字はタグを除いて比べる（文字は不変）。
    assert "最終観測 1日前 / 2026-08-12 09:00 JST（2026-08-12T00:00:00Z）" in _visible(page)
    assert "<strong>2026-08-12 08:30 JST（2026-08-11T18:30:00-05:00）</strong>" in page


def test_age_calculation_is_unchanged_by_display():
    page = render_one(last_observed_at="2026-08-12T23:00:00+00:00")
    # 08-13 00:00 UTC is 1h later -> 0 days; JST date (08-13) must not change the age.
    assert "最終観測 0日前 / 2026-08-13 08:00 JST（2026-08-12T23:00:00+00:00）" in _visible(page)


@pytest.mark.parametrize("raw", ["2026-08-12T00:00:00", "2026-08-12", "bad<value>"])
def test_naive_date_only_and_invalid_values_stay_verbatim(raw):
    page = render_one(last_observed_at=raw, observations=[{"observed_at": raw, "observation": "x"}])
    escaped = raw.replace("<", "&lt;").replace(">", "&gt;")
    assert f" / {escaped}</dd>" in page
    assert f"<strong>{escaped}</strong>" in page
    assert "JST" not in page.split("<h3>", 1)[1].split("</article>", 1)[0]
    assert "bad<value>" not in page


def test_empty_timestamps_keep_unknown_placeholder():
    page = render_one(last_observed_at="", observations=[{"observation": "x"}])
    assert "最終観測 UNKNOWN / UNKNOWN</dd>" in page
    assert "<strong>UNKNOWN</strong>" in page


def test_no_utc_timestamp_without_jst_in_same_block():
    import re

    page = render_one(
        last_observed_at="2026-08-12T00:00:00+00:00",
        observations=[{"observed_at": "2026-08-12T00:00:00Z", "observation": "x"}],
    )
    utc = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\+00:00|Z)")
    for block in re.findall(r"<(?:dd|li)>(.*?)</(?:dd|li)>", page, re.S):
        if utc.search(block):
            assert "JST" in block


# --- #1189 I3: ページ先頭の「最新の観測日」と経過日数（共通部品 data_date） ---

DATA_DATE_OPEN = '<p class="codex-data-date">'


def _data_date_block(page: str) -> str:
    start = page.index(DATA_DATE_OPEN)
    return page[start:page.index("</p>", start) + len("</p>")]


def test_latest_observed_date_and_age_follow_the_header():
    builder = load_builder()
    page = builder.render(
        StoreReadResult(
            "OK",
            (
                signal(last_observed_at="2026-08-10T00:00:00+00:00"),
                signal(signal_id="b", last_observed_at="2026-08-12T00:00:00+00:00"),
                signal(signal_id="c", last_observed_at="2026-08-11T23:00:00+00:00"),
            ),
            (),
        ),
        now=datetime(2026, 8, 13, 0, 30, tzinfo=timezone.utc),
    )
    assert page.count(DATA_DATE_OPEN) == 1
    # 位置: ヘッダー（codex-page-header）の直後、「継続観測中」より前。
    assert page.index("</header>") < page.index(DATA_DATE_OPEN) < page.index('id="active-watch"')
    assert _data_date_block(page) == (
        '<p class="codex-data-date"><span class="codex-data-date__fact">'
        '<span class="codex-data-date__label">最新の観測日: </span>'
        '<time datetime="2026-08-12">2026-08-12</time>'
        '（<span class="codex-data-date__age">1日前</span>）</span>'
        '<span class="codex-data-date__basis">生成日 2026-08-13 時点</span></p>'
    )
    # カード内の既存の「鮮度」表示は変えない。
    assert "最終観測 1日前" in page


def test_latest_observed_date_is_the_jst_date():
    builder = load_builder()
    # 2026-08-12T16:00Z は JST では 08-13 01:00。生成日も now の JST の日付（08-13 09:00 JST）。
    page = builder.render(
        StoreReadResult("OK", (signal(last_observed_at="2026-08-12T16:00:00Z"),), ()),
        now=datetime(2026, 8, 13, 0, 0, tzinfo=timezone.utc),
    )
    block = _data_date_block(page)
    assert '<time datetime="2026-08-13">2026-08-13</time>' in block
    assert "今日" in block
    assert "生成日 2026-08-13 時点" in block


def test_no_usable_observation_is_unknown():
    builder = load_builder()
    now = datetime(2026, 8, 13, tzinfo=timezone.utc)
    cases = {
        "no active": StoreReadResult("OK", (signal(status="PROMOTED"),), ()),
        "store partial": StoreReadResult("PARTIAL", (), ("line 2 invalid",)),
        "naive": StoreReadResult("OK", (signal(last_observed_at="2026-08-12T00:00:00"),), ()),
        "date only": StoreReadResult("OK", (signal(last_observed_at="2026-08-12"),), ()),
        "unreadable": StoreReadResult("OK", (signal(last_observed_at="not a date"),), ()),
        "missing": StoreReadResult("OK", (signal(last_observed_at=None),), ()),
    }
    for label, result in cases.items():
        block = _data_date_block(builder.render(result, now=now))
        assert '<span class="codex-status-chip" data-state="unknown">日付不明</span>' in block, label
        assert "最新の観測日: </span>不明（新しいとは限りません）" in block, label
        assert "<time" not in block, label
        assert "生成日 2026-08-13 時点" in block, label


def test_unusable_values_are_skipped_not_guessed():
    builder = load_builder()
    page = builder.render(
        StoreReadResult(
            "OK",
            (
                signal(last_observed_at="2026-08-12T23:00:00"),  # タイムゾーンなし（JST と推測しない）
                signal(signal_id="b", last_observed_at="2026-08-05T00:00:00+00:00"),
                signal(signal_id="c", status="PROMOTED", last_observed_at="2026-08-12T00:00:00+00:00"),
            ),
            (),
        ),
        now=datetime(2026, 8, 13, tzinfo=timezone.utc),
    )
    block = _data_date_block(page)
    assert '<time datetime="2026-08-05">2026-08-05</time>' in block
    assert "8日前" in block


def test_future_observation_is_left_to_the_component():
    builder = load_builder()
    page = builder.render(
        StoreReadResult("OK", (signal(last_observed_at="2026-08-16T00:00:00+00:00"),), ()),
        now=datetime(2026, 8, 13, tzinfo=timezone.utc),
    )
    block = _data_date_block(page)
    assert '<time datetime="2026-08-16">2026-08-16</time>' in block
    assert "生成日より3日後（要確認）" in block


# --- #1528 B: カードの「鮮度」行で日付・時刻をスマートフォン幅で途中で折らない ---

NOWRAP_DATE = '<span class="developing-signal-date" style="white-space: nowrap">'


def _freshness_dd(page: str) -> str:
    return page.split("<dt>鮮度</dt><dd>", 1)[1].split("</dd>", 1)[0]


def test_freshness_date_and_time_are_one_nowrap_unit():
    dd = _freshness_dd(render_one(last_observed_at="2026-08-12T12:24:28+00:00"))
    # 「日付 時刻 JST」が1単位。区切り「 / 」と元の値の括弧書きは単位の外（そこで行が変わってよい）。
    assert dd == (
        "最終観測 0日前 / "
        f'{NOWRAP_DATE}<time datetime="2026-08-12T21:24:28+09:00">2026-08-12 21:24 JST</time></span>'
        "（2026-08-12T12:24:28+00:00）"
    )
    assert dd.count(NOWRAP_DATE) == 1


@pytest.mark.parametrize("raw", ["2026-08-12T00:00:00Z", "2026-08-11T18:30:00-05:00"])
def test_freshness_visible_text_equals_display_time(raw):
    builder = load_builder()
    dd = _freshness_dd(render_one(last_observed_at=raw))
    assert _visible(dd).split(" / ", 1)[1] == builder._display_time(raw)


@pytest.mark.parametrize("raw", ["2026-08-12T00:00:00", "2026-08-12", "bad<value>", "", None])
def test_freshness_without_timezone_has_no_unit_and_stays_escaped(raw):
    dd = _freshness_dd(render_one(last_observed_at=raw))
    assert "developing-signal-date" not in dd
    assert "<time" not in dd
    assert "bad<value>" not in dd


def test_observation_history_is_unchanged_by_freshness_unit():
    page = render_one(observations=[{"observed_at": "2026-08-12T00:00:00Z", "observation": "x"}])
    assert "<strong>2026-08-12 09:00 JST（2026-08-12T00:00:00Z）</strong>" in page
