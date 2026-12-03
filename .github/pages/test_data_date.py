"""#1189 slice I1: 共通部品「データの日付と経過日数」のテスト（生成日は引数で固定する）。"""

from __future__ import annotations

import importlib.util
import re
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("data_date", HERE / "data_date.py")
data_date = importlib.util.module_from_spec(spec)
spec.loader.exec_module(data_date)
render_data_date = data_date.render_data_date

GENERATED_ON = date(2026, 12, 2)
JST = timezone(timedelta(hours=9))


def _text(fragment: str) -> str:
    return re.sub(r"<[^>]+>", "", fragment)


class DatedPatternTest(unittest.TestCase):
    def test_market_compass_pattern_1(self):
        html_out = render_data_date("2026-08-15", GENERATED_ON, label="観測基準日")
        self.assertEqual(
            html_out,
            '<p class="codex-data-date">'
            '<span class="codex-data-date__fact"><span class="codex-data-date__label">観測基準日: </span>'
            '<time datetime="2026-08-15">2026-08-15</time>'
            '（<span class="codex-data-date__age">109日前</span>）</span>'
            '<span class="codex-data-date__basis">生成日 2026-12-02 時点</span>'
            "</p>",
        )
        self.assertNotIn("codex-status-chip", html_out)

    def test_default_label(self):
        self.assertIn("データの日付: ", render_data_date("2026-08-08", GENERATED_ON))

    def test_today(self):
        html_out = render_data_date("2026-12-02", GENERATED_ON, label="最新記録の日付")
        self.assertIn('<span class="codex-data-date__age">今日</span>', html_out)
        self.assertIn("最新記録の日付: ", html_out)

    def test_future_date_is_flagged_not_hidden(self):
        html_out = render_data_date("2026-12-05", GENERATED_ON)
        self.assertIn('<span class="codex-data-date__age">生成日より3日後（要確認）</span>', html_out)

    def test_generated_on_accepts_iso_string(self):
        self.assertEqual(
            render_data_date("2026-08-15", "2026-12-02"),
            render_data_date("2026-08-15", GENERATED_ON),
        )

    def test_no_judgement_words(self):
        for as_of in ("2020-01-01", "2026-12-02", "bad"):
            text = _text(render_data_date(as_of, GENERATED_ON))
            self.assertNotIn("古い", text)
            self.assertNotIn("注意", text)

    def test_label_is_escaped(self):
        html_out = render_data_date("2026-08-15", GENERATED_ON, label="<b>x</b>")
        self.assertIn("&lt;b&gt;x&lt;/b&gt;: ", html_out)


class UnknownPatternTest(unittest.TestCase):
    def assert_unknown(self, as_of):
        html_out = render_data_date(as_of, GENERATED_ON)
        self.assertIn('<span class="codex-status-chip" data-state="unknown">日付不明</span>', html_out, as_of)
        self.assertIn(
            '<span class="codex-data-date__label">データの日付: </span>不明（新しいとは限りません）', html_out, as_of
        )
        self.assertNotIn("<time", html_out)
        self.assertIn("生成日 2026-12-02 時点", html_out)

    def test_missing_and_unknown(self):
        for as_of in (None, "", "UNKNOWN", "   "):
            self.assert_unknown(as_of)

    def test_nonexistent_calendar_dates_are_unknown(self):
        # レイ P2 / ミナ 7349211912 の1: date.fromisoformat で例外になる暦日は「不明」。
        for as_of in ("2026-02-30", "2026-13-01", "2026-04-31", "2025-02-29", "0000-01-01"):
            self.assert_unknown(as_of)

    def test_non_yyyy_mm_dd_forms_are_unknown(self):
        # JST の推測はしない。時刻つき・区切りなし・スラッシュなどはすべて「不明」。
        for as_of in (
            "20261202",
            "2026/12/02",
            "2026-12-02T09:00:00+09:00",
            "2026-12-02 09:00",
            "2026-W49-3",
            "26-12-02",
            date(2026, 12, 2),
            datetime(2026, 12, 2, 9, 0, tzinfo=JST),
            20261202,
        ):
            self.assert_unknown(as_of)

    def test_leap_day_is_a_real_date(self):
        html_out = render_data_date("2024-02-29", "2024-03-01")
        self.assertIn('<span class="codex-data-date__age">1日前</span>', html_out)


class UpstreamStatusTest(unittest.TestCase):
    def test_upstream_status_chip_comes_first_with_raw_code(self):
        html_out = render_data_date("2026-08-08", GENERATED_ON, upstream_status="STALE")
        self.assertTrue(
            html_out.startswith(
                '<p class="codex-data-date"><span class="codex-status-chip" data-state="stale">鮮度不足 / STALE</span>'
            )
        )
        self.assertIn('<span class="codex-data-date__age">116日前</span>', html_out)

    def test_upstream_ok_is_shown_as_is_next_to_age(self):
        # 上流の判定と日数が食い違って見えても、両方を事実として並べる（判定しない）。
        html_out = render_data_date("2026-08-06", GENERATED_ON, upstream_status="OK")
        self.assertIn('<span class="codex-status-chip" data-state="normal">正常 / OK</span>', html_out)
        self.assertIn('<span class="codex-data-date__age">118日前</span>', html_out)

    def test_known_status_tokens(self):
        expected = {
            "OK": ("normal", "正常"),
            "PARTIAL": ("challenging", "一部欠損"),
            "STALE": ("stale", "鮮度不足"),
            "MISSING": ("unavailable", "未取得"),
            "UNKNOWN": ("unknown", "未確認"),
        }
        for code, (state, label) in expected.items():
            html_out = render_data_date("2026-08-08", GENERATED_ON, upstream_status=code)
            self.assertIn(f'<span class="codex-status-chip" data-state="{state}">{label} / {code}</span>', html_out)

    def test_unrecognised_status_is_never_ok(self):
        html_out = render_data_date("2026-08-08", GENERATED_ON, upstream_status="<WEIRD>")
        self.assertIn('<span class="codex-status-chip" data-state="unknown">状態不明 / &lt;WEIRD&gt;</span>', html_out)

    def test_upstream_status_with_unknown_date_shows_one_chip_only(self):
        # ミナ 7349211912 の2: 上流の状態チップ1つだけ。「日付不明」チップは出さない。
        html_out = render_data_date("2026-02-30", GENERATED_ON, upstream_status="MISSING")
        self.assertEqual(html_out.count("codex-status-chip"), 1)
        self.assertIn('data-state="unavailable">未取得 / MISSING</span>', html_out)
        self.assertNotIn("日付不明", html_out)
        self.assertIn("不明（新しいとは限りません）", html_out)

    def test_blank_upstream_status_counts_as_absent(self):
        html_out = render_data_date(None, GENERATED_ON, upstream_status="")
        self.assertEqual(html_out.count("codex-status-chip"), 1)
        self.assertIn("日付不明", html_out)


class GeneratedOnContractTest(unittest.TestCase):
    def test_invalid_generated_on_raises(self):
        for bad in ("2026-02-30", "UNKNOWN", ""):
            with self.assertRaises(ValueError):
                render_data_date("2026-08-15", bad)

    def test_datetime_generated_on_is_rejected(self):
        with self.assertRaises(TypeError):
            render_data_date("2026-08-15", datetime(2026, 12, 2, 9, 0, tzinfo=JST))

    def test_module_does_not_read_today(self):
        source = (HERE / "data_date.py").read_text(encoding="utf-8")
        self.assertNotIn("date.today", source)
        self.assertNotIn("datetime.now", source)
        self.assertNotIn(".now(", source)


class DataDateCssTest(unittest.TestCase):
    """design-system.css の .codex-data-date（試作どおり・既存トークンだけ・muted 文字のコントラスト）。"""

    @classmethod
    def setUpClass(cls) -> None:
        import sys

        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
        from test_design_system import _css_rules, _resolve, _tokens, contrast_ratio

        cls.helpers = (_resolve, _tokens, contrast_ratio)
        cls.rules = _css_rules((HERE / "design-system.css").read_text(encoding="utf-8"))
        cls.by_selector = {}
        for selector, declarations in cls.rules:
            cls.by_selector.setdefault(selector, {}).update(declarations)

    def test_rules_follow_prototype(self):
        rule = self.by_selector[".codex-data-date"]
        self.assertEqual(rule["display"], "flex")
        self.assertEqual(rule["flex-wrap"], "wrap")
        self.assertEqual(self.by_selector[".codex-data-date__fact"]["display"], "inline-block")
        self.assertEqual(self.by_selector[".codex-data-date__label"]["color"], "var(--codex-text-muted)")
        self.assertEqual(self.by_selector[".codex-data-date__age"]["font-weight"], "700")
        basis = self.by_selector[".codex-data-date__basis"]
        self.assertEqual(basis["color"], "var(--codex-text-muted)")
        self.assertEqual(self.by_selector[".codex-data-date time"]["white-space"], "nowrap")

    def test_age_does_not_break_mid_phrase(self):
        # ⭐️ミナ P3①: 未来日付の「生成日より3日後（要確認）」が 390px で途中改行しないこと。
        self.assertEqual(self.by_selector[".codex-data-date__age"]["white-space"], "nowrap")

    def test_no_new_colors_or_tokens(self):
        for selector, declarations in self.rules:
            if "codex-data-date" not in selector:
                continue
            for name, value in declarations.items():
                with self.subTest(selector=selector, prop=name):
                    self.assertFalse(name.startswith("--"), "新しいトークンを作らない")
                    self.assertNotRegex(value, r"#[0-9a-fA-F]{3,8}\b|rgb|hsl", "新しい色を作らない")

    def test_muted_text_meets_wcag_aa_on_canvas_and_panel(self):
        _resolve, _tokens, contrast_ratio = self.helpers
        for theme in ("light", "dark"):
            tokens = _tokens(self.rules, theme)
            text = _resolve("var(--codex-text-muted)", tokens)
            for surface in ("--codex-surface-canvas", "--codex-surface-panel"):
                with self.subTest(theme=theme, surface=surface):
                    self.assertGreaterEqual(contrast_ratio(text, _resolve(tokens[surface], tokens)), 4.5)


if __name__ == "__main__":
    unittest.main()
