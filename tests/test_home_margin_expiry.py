"""#795 統合 I2 slice A: 公開 Home の信用期日カード。"""
from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / ".github" / "pages"
if str(PAGES) not in sys.path:
    sys.path.insert(0, str(PAGES))
SPEC = importlib.util.spec_from_file_location("enrich_home_margin", PAGES / "enrich_home_margin.py")
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

AS_OF = date(2026, 12, 1)
HOME_TEMPLATE = (
    "# Home\n\n"
    '  <section class="home-os-section home-today-focus" aria-labelledby="today-focus-title">\n'
    "    focus\n  </section>\n\n"
    '  <section class="home-os-section" aria-labelledby="map-title">\n'
    "    map\n  </section>\n"
)


def _position(code, name, deadline, quantity=100, source="DERIVED", **extra):
    row = {
        "security_code": code,
        "security_name": name,
        "side": "BUY",
        "quantity": quantity,
        "quantity_source": source,
        "repayment_deadline": deadline,
    }
    row.update(extra)
    return row


def _projection(positions, observed_at="2026-12-01T08:03:00+09:00"):
    return {
        "schema_version": 1,
        "kind": "margin_positions_public_projection",
        "observed_at": observed_at,
        "source": {"type": "broker_screen_observation"},
        "positions": positions,
    }


def _d(day: str) -> str:
    """#1324: 日付を折り返さない塊（#1309 と同じ規則）。#1328 で残り日数の表記にも使う。"""
    return f'<span style="white-space:nowrap;">{day}</span>'


_NOWRAP_DATE = re.compile(r'<span style="white-space:nowrap;">(\d{4}-\d{2}-\d{2})</span>')
_ANY_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")


def _visible(fragment: str) -> str:
    """タグを除いた見える文言（エスケープは戻さない）。"""
    return re.sub(r"<[^>]+>", "", fragment)


def _chips(section: str) -> list[str]:
    return re.findall(r'<span class="codex-status-chip" data-state="([a-z]+)">([^<]*)</span>', section)


class MarginViewTests(unittest.TestCase):
    def _view(self, projection, as_of=AS_OF):
        return MODULE.build_margin_view(projection, as_of)

    def test_notice_within_30_days_is_active_alert(self):
        view = self._view(_projection([_position("1111", "近い", "2026-12-20")]))
        row = view.rows[0]
        self.assertEqual(row.days_to_due, 19)
        self.assertEqual(row.due_status, MODULE.DueStatus.NOTICE)
        self.assertTrue(row.is_active_alert)
        section = MODULE.render_margin_section(view)
        self.assertEqual(_chips(section), [("challenging", "30日以内 / NOTICE")])
        self.assertIn('<div class="codex-alert" data-state="challenging">', section)
        self.assertIn("30日以内に返済期限を迎える建玉: 1件", section)

    def test_due_today_and_overdue(self):
        view = self._view(
            _projection([
                _position("2222", "当日", "2026-12-01"),
                _position("3333", "超過", "2026-11-28"),
            ])
        )
        statuses = {r.security_code: (r.due_status, r.days_to_due) for r in view.rows}
        self.assertEqual(statuses["2222"], (MODULE.DueStatus.DUE, 0))
        self.assertEqual(statuses["3333"], (MODULE.DueStatus.OVERDUE, -3))
        self.assertEqual(view.rows[0].security_code, "3333")  # 残り日数の少ない順
        section = MODULE.render_margin_section(view)
        self.assertIn("期日当日 / DUE", section)
        self.assertIn("期日超過 / OVERDUE", section)
        self.assertIn("期日から3日超過", section)
        self.assertIn('<div class="codex-alert" data-state="critical">', section)

    def test_observation_older_than_7_days_has_no_alert_and_note(self):
        projection = _projection(
            [_position("1111", "近い", "2026-12-05")], observed_at="2026-11-23T08:00:00+09:00"
        )
        view = self._view(projection)
        self.assertEqual(view.freshness, MODULE.SourceFreshness.STALE)
        self.assertFalse(any(r.is_active_alert for r in view.rows))
        section = MODULE.render_margin_section(view)
        self.assertIn(f"期日データは {_d('2026-11-23')} 時点。最新の建玉は未確認", section)
        self.assertNotIn('data-state="critical"', section)
        self.assertNotIn('data-state="challenging"', section)
        self.assertNotIn("30日以内に返済期限を迎える建玉:", section)

    def test_observation_exactly_7_days_is_current(self):
        projection = _projection(
            [_position("1111", "近い", "2026-12-05")], observed_at="2026-11-24T23:59:00+09:00"
        )
        self.assertEqual(self._view(projection).freshness, MODULE.SourceFreshness.CURRENT)

    def test_missing_or_invalid_observed_at_is_unknown_without_alert(self):
        for observed in (None, "", "not-a-date", "2026-12-01T08:00:00", "2026-12-09T08:00:00+09:00"):
            with self.subTest(observed=observed):
                projection = _projection([_position("1111", "近い", "2026-12-05")], observed_at=observed)
                view = self._view(projection)
                self.assertEqual(view.freshness, MODULE.SourceFreshness.UNKNOWN)
                self.assertFalse(any(r.is_active_alert for r in view.rows))
                section = MODULE.render_margin_section(view)
                self.assertIn("最新の建玉は未確認", section)
                self.assertNotIn('data-state="critical"', section)

    def test_missing_or_broken_file_shows_unverified_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "none.json"
            broken = Path(tmp) / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            wrong_kind = Path(tmp) / "kind.json"
            wrong_kind.write_text(json.dumps({"kind": "other", "positions": []}), encoding="utf-8")
            empty = Path(tmp) / "empty.json"
            empty.write_text(json.dumps(_projection([])), encoding="utf-8")
            for path in (missing, broken, wrong_kind, empty):
                with self.subTest(path=path.name):
                    view = self._view(MODULE.load_projection(path))
                    self.assertEqual(view.status, "UNVERIFIED")
                    section = MODULE.render_margin_section(view)
                    self.assertIn("信用期日データ未確認", section)
                    self.assertIn('data-state="unavailable"', section)
                    self.assertNotIn("home-margin-position", section)

    def test_same_security_same_deadline_is_summed(self):
        view = self._view(
            _projection([
                _position("6622", "ダイヘン", "2027-01-14", quantity=100),
                _position("6622", "ダイヘン", "2027-01-14", quantity=200),
                _position("6622", "ダイヘン", "2027-02-01", quantity=100),
            ])
        )
        self.assertEqual(len(view.rows), 2)
        self.assertEqual(view.rows[0].quantity, 300)
        self.assertEqual(view.rows[0].repayment_deadline, "2027-01-14")
        self.assertEqual(view.rows[1].quantity, 100)

    def test_derived_quantity_note(self):
        # カード（30日以内）と折りたたみ一覧（30日超）の両方で推定を明記する。
        section = MODULE.render_margin_section(
            self._view(_projection([_position("1111", "A", "2026-12-20"), _position("2222", "B", "2027-03-01")]))
        )
        self.assertIn("株数: 100株（推定）", section)
        self.assertIn(f"B（2222）買建 — {_d('2027-03-01')}・{_d('残り90日')}・100株（推定）", section)
        self.assertIn("株数は推定です", section)
        exact = MODULE.render_margin_section(
            self._view(_projection([_position("1111", "A", "2026-12-20", source="EXACT")]))
        )
        self.assertIn("株数: 100株</p>", exact)
        self.assertNotIn("株数は推定です", exact)

    def test_missing_deadline_is_unknown_and_sorted_last(self):
        view = self._view(
            _projection([_position("1111", "期限なし", None), _position("2222", "期限あり", "2027-03-01")])
        )
        self.assertEqual([r.security_code for r in view.rows], ["2222", "1111"])
        self.assertEqual(view.rows[1].due_status, MODULE.DueStatus.UNKNOWN)
        self.assertIn("返済期限: 未確認", MODULE.render_margin_section(view))

    def test_unknown_source_type_fails_closed(self):
        projection = _projection([_position("1111", "近い", "2026-12-10")])
        projection["source"] = {"type": "rumor"}
        view = self._view(projection)
        self.assertEqual(view.rows[0].due_status, MODULE.DueStatus.UNKNOWN)
        self.assertFalse(view.rows[0].is_active_alert)

    def test_no_trade_recommendation_language(self):
        section = MODULE.render_margin_section(
            self._view(_projection([_position("1111", "近い", "2026-12-03")]))
        )
        body = section.replace(MODULE.DISCLAIMER, "")
        for word in ("BUY", "SELL", "HOLD", "推奨", "すべき", "しましょう", "現引", "ロール"):
            self.assertNotIn(word, body)


class UnknownSummaryTests(unittest.TestCase):
    """❤️レイ review 6133423925 P1: UNKNOWN を「該当なし」として見せない。"""

    def _section(self, projection):
        return MODULE.render_margin_section(MODULE.build_margin_view(projection, AS_OF))

    def test_case_a_unknown_source_type_is_not_shown_as_none(self):
        projection = _projection([_position("1111", "近い", "2026-12-05"), _position("2222", "遠い", "2027-03-01")])
        projection["source"] = {"type": "manual_entry"}
        section = self._section(projection)
        self.assertNotIn("30日以内に返済期限を迎える建玉はありません", section)
        self.assertNotIn('<div class="codex-alert" data-state="normal">', section)
        self.assertIn('<div class="codex-alert" data-state="unavailable"><strong>信用期日データ未確認 / UNKNOWN</strong>', section)
        self.assertIn("0件ではありません", section)

    def test_case_b_one_missing_deadline_is_not_shown_as_none(self):
        projection = _projection([_position("1111", "期限なし", None), _position("2222", "遠い", "2027-03-01")])
        section = self._section(projection)
        self.assertNotIn("30日以内に返済期限を迎える建玉はありません", section)
        self.assertNotIn('<div class="codex-alert" data-state="normal">', section)
        self.assertIn('<div class="codex-alert" data-state="unknown"><strong>返済期限を確認できない建玉: 1件</strong>', section)
        self.assertIn("期限なし。期日の警告は、返済期限を確認できた建玉だけが対象です。", section)

    def test_alert_and_unknown_are_shown_together(self):
        projection = _projection([_position("1111", "期限なし", "bad-date"), _position("2222", "近い", "2026-12-20")])
        section = self._section(projection)
        self.assertIn('<div class="codex-alert" data-state="challenging"><strong>30日以内に返済期限を迎える建玉: 1件</strong>', section)
        self.assertIn("返済期限を確認できない建玉: 1件", section)
        self.assertNotIn("30日以内に返済期限を迎える建玉はありません", section)

    def test_non_current_rows_do_not_expose_computed_stage_attribute(self):
        projection = _projection(
            [_position("1111", "近い", "2026-12-05")], observed_at="2026-11-20T08:00:00+09:00"
        )
        section = self._section(projection)
        self.assertIn('data-due-status="STALE"', section)
        self.assertNotIn('data-due-status="URGENT"', section)
        self.assertNotIn('data-due-status="NOTICE"', section)
        current = self._section(_projection([_position("1111", "近い", "2026-12-05")]))
        self.assertIn('data-due-status="URGENT"', current)


class CollapseOkRowsTests(unittest.TestCase):
    """⭐️ミナ review 6142235218 B1: 30日超（OK）の建玉は折りたたみ、対応が要るものはカードのまま。"""

    def _section(self, projection):
        return MODULE.render_margin_section(MODULE.build_margin_view(projection, AS_OF))

    def test_ok_rows_collapsed_and_others_stay_cards(self):
        section = self._section(
            _projection([
                _position("1111", "近い", "2026-12-20"),
                _position("2222", "期限なし", None),
                _position("3333", "遠い", "2027-03-01"),
                _position("4444", "もっと遠い", "2027-04-01"),
            ])
        )
        cards = re.findall(r'data-due-status="([A-Z]+)"><span class="codex-status-chip"', section)
        self.assertEqual(cards, ["NOTICE", "UNKNOWN"])
        self.assertIn('<details class="codex-disclosure home-margin-ok">', section)
        self.assertNotIn("<details open", section)
        self.assertIn("<summary>30日超の建玉（2件）を見る</summary>", section)
        details = section[section.index("<details"):section.index("</details>")]
        self.assertIn("遠い（3333）", details)
        self.assertIn("もっと遠い（4444）", details)
        self.assertNotIn("近い（1111）", details)
        self.assertNotIn("期限なし", details)
        # 注記は折りたたみの外
        tail = section[section.index("</details>"):]
        self.assertIn("出典: 証券会社画面の観測", tail)
        self.assertIn(MODULE.DISCLAIMER, tail)

    def test_no_ok_rows_means_no_details(self):
        section = self._section(_projection([_position("1111", "近い", "2026-12-20")]))
        self.assertNotIn("<details", section)
        self.assertIn("home-margin-grid", section)

    def test_all_ok_rows_means_no_card_grid(self):
        section = self._section(_projection([_position("3333", "遠い", "2027-03-01")]))
        self.assertNotIn("home-margin-grid", section)
        self.assertIn("<summary>30日超の建玉（1件）を見る</summary>", section)

    def test_stale_observation_keeps_all_cards(self):
        section = self._section(
            _projection([_position("3333", "遠い", "2027-03-01")], observed_at="2026-11-20T08:00:00+09:00")
        )
        self.assertNotIn("<details", section)
        self.assertIn('data-due-status="STALE"', section)


class DateNoWrapTests(unittest.TestCase):
    """#1324: 信用期日セクション内の日付をスマートフォン幅で途中で折らない（#1309 と同じ規則）。"""

    def _section(self, projection):
        return MODULE.render_margin_section(MODULE.build_margin_view(projection, AS_OF))

    def _assert_every_date_is_wrapped(self, section):
        bare = _NOWRAP_DATE.sub("", section)
        self.assertEqual(_ANY_DATE.findall(bare), [], "折り返し防止の塊に入っていない日付がある")

    def test_current_cards_list_summary_and_source_dates_are_wrapped(self):
        section = self._section(
            _projection([
                _position("1111", "近い", "2026-12-20"),
                _position("3333", "遠い", "2027-03-01"),
            ])
        )
        self._assert_every_date_is_wrapped(section)
        # 30日以内のカードの返済期限
        self.assertIn(f"<p>返済期限: {_d('2026-12-20')}</p>", section)
        # 30日超の一覧（折りたたみの中）
        details = section[section.index("<details"):section.index("</details>")]
        self.assertIn(f"遠い（3333）買建 — {_d('2027-03-01')}・{_d('残り90日')}・100株（推定）", details)
        # 要約（30日以内の警告の銘柄と期限）・基準日・出典の観測日
        self.assertIn(f"<p>近い（{_d('2026-12-20')}）</p>", section)
        self.assertIn(f"建玉ごとの返済期限と、{_d('2026-12-01')} 時点の残り日数", section)
        self.assertIn(f"出典: 証券会社画面の観測（{_d('2026-12-01')}）", section)

    def test_nearest_summary_and_stale_note_dates_are_wrapped(self):
        ok_only = self._section(_projection([_position("3333", "遠い", "2027-03-01")]))
        self._assert_every_date_is_wrapped(ok_only)
        self.assertIn(f"最も近い期限は 遠い の {_d('2027-03-01')}（{_d('残り90日')}）です。", ok_only)
        stale = self._section(
            _projection([_position("3333", "遠い", "2027-03-01")], observed_at="2026-11-20T08:00:00+09:00")
        )
        self._assert_every_date_is_wrapped(stale)
        self.assertIn(f"期日データは {_d('2026-11-20')} 時点。", stale)
        self.assertIn(f"<p>返済期限: {_d('2027-03-01')}</p>", stale)

    def test_visible_text_is_unchanged(self):
        section = self._section(
            _projection([
                _position("1111", "近い", "2026-12-20"),
                _position("2222", "期限なし", None),
                _position("3333", "遠い", "2027-03-01"),
            ])
        )
        visible = _visible(section)
        for text in (
            "返済期限: 2026-12-20",
            "返済期限: 未確認",
            "遠い（3333）買建 — 2027-03-01・残り90日・100株（推定）",
            "近い（2026-12-20）",
            "建玉ごとの返済期限と、2026-12-01 時点の残り日数を期限の近い順に表示します。",
            "出典: 証券会社画面の観測（2026-12-01）。建単価・損益・資金は表示しません。",
        ):
            self.assertIn(text, visible)
        self.assertIn("観測日不明", _visible(self._section(_projection([_position("3333", "遠い", "2027-03-01")], observed_at=None))))

    def test_dates_inside_names_are_escaped_before_wrapping(self):
        projection = _projection(
            [_position("1111", "<b>2027-01-01</b>{{ x }}", "2026-12-20"), _position("3333", "<i>遠い</i>", "2027-03-01")]
        )
        section = self._section(projection)
        self.assertNotIn("<b>", section)
        self.assertNotIn("<i>", section)
        self.assertNotIn("{{", section)
        self.assertIn(f"&lt;b&gt;{_d('2027-01-01')}&lt;/b&gt;&#123;&#123; x &#125;&#125;", section)
        self.assertIn(f"&lt;i&gt;遠い&lt;/i&gt;（3333）買建 — {_d('2027-03-01')}", section)


class DaysNoWrapTests(unittest.TestCase):
    """#1328: 残り日数の表記を「残り」と数字・数字と「日」の間で折らない（#1324 と同じ規則）。"""

    _NOWRAP_DAYS = re.compile(r'<span style="white-space:nowrap;">(残り日数: \d+日|期日から\d+日超過|残り\d+日)</span>')
    _ANY_DAYS = re.compile(r"残り日数: \d+日|期日から\d+日超過|残り\d+日")

    def _section(self, projection):
        return MODULE.render_margin_section(MODULE.build_margin_view(projection, AS_OF))

    def _assert_every_days_term_is_wrapped(self, section):
        bare = self._NOWRAP_DAYS.sub("", section)
        self.assertEqual(self._ANY_DAYS.findall(bare), [], "折り返し防止の塊に入っていない残り日数の表記がある")

    def _mixed(self):
        return _projection([
            _position("1111", "近い", "2026-12-20"),
            _position("2222", "当日", "2026-12-01"),
            _position("3333", "超過", "2026-11-28"),
            _position("4444", "遠い", "2027-03-01"),
        ])

    def test_card_list_and_overdue_terms_are_wrapped(self):
        section = self._section(self._mixed())
        self._assert_every_days_term_is_wrapped(section)
        self.assertIn(f"<p>{_d('残り日数: 19日')}</p>", section)
        self.assertIn(f"<p>{_d('残り日数: 0日')}</p>", section)
        self.assertIn(f"<p>残り日数: {_d('期日から3日超過')}</p>", section)
        details = section[section.index("<details"):section.index("</details>")]
        self.assertIn(f"・{_d('残り90日')}・", details)

    def test_nearest_summary_and_stale_cards_are_wrapped(self):
        ok_only = self._section(_projection([_position("4444", "遠い", "2027-03-01")]))
        self._assert_every_days_term_is_wrapped(ok_only)
        self.assertIn(f"（{_d('残り90日')}）です。", ok_only)
        stale = self._section(
            _projection(
                [_position("1111", "近い", "2026-12-20"), _position("3333", "超過", "2026-11-28")],
                observed_at="2026-11-20T08:00:00+09:00",
            )
        )
        self._assert_every_days_term_is_wrapped(stale)
        self.assertIn(f"<p>{_d('残り日数: 19日')}（観測時点の建玉での参考値）</p>", stale)
        self.assertIn(f"<p>残り日数: {_d('期日から3日超過')}（観測時点の建玉での参考値）</p>", stale)

    def test_dates_stay_wrapped_and_not_nested(self):
        section = self._section(self._mixed())
        bare = _NOWRAP_DATE.sub("", section)
        self.assertEqual(_ANY_DATE.findall(bare), [], "#1324 の日付の塊が壊れている")
        self.assertNotIn('<span style="white-space:nowrap;"><span', section)

    def test_visible_text_is_unchanged(self):
        visible = _visible(self._section(self._mixed()))
        for text in (
            "残り日数: 19日",
            "残り日数: 0日",
            "残り日数: 期日から3日超過",
            "遠い（4444）買建 — 2027-03-01・残り90日・100株（推定）",
        ):
            self.assertIn(text, visible)
        self.assertIn(
            "最も近い期限は 遠い の 2027-03-01（残り90日）です。",
            _visible(self._section(_projection([_position("4444", "遠い", "2027-03-01")]))),
        )
        self.assertIn("残り日数: 未確認", _visible(self._section(_projection([_position("5555", "期限なし", None)]))))

    def test_names_are_escaped_before_wrapping(self):
        section = self._section(_projection([_position("4444", "<b>残り5日</b>{{ x }}", "2027-03-01")]))
        self.assertNotIn("<b>", section)
        self.assertNotIn("{{", section)
        self.assertIn(f"&lt;b&gt;{_d('残り5日')}&lt;/b&gt;&#123;&#123; x &#125;&#125;（4444）", section)


class PublicScopeTests(unittest.TestCase):
    """AC3: 非公開項目が公開HTMLに出ないことを固定する。"""

    SECRET_VALUES = {
        "avg_open_price": 98765.4,
        "unrealized_pnl": -4321987,
        "cash": 55554444,
        "buying_power": 77776666,
        "margin_deposit": 33332222,
        "maintenance_ratio": 287.65,
        "restraints": "SECRET-RESTRAINT",
    }

    def test_private_fields_are_never_rendered(self):
        positions = [_position("6622", "ダイヘン", "2027-01-14", **self.SECRET_VALUES)]
        projection = _projection(positions)
        projection.update(copy.deepcopy(self.SECRET_VALUES))
        projection["source"]["private_reference"] = "Sado-Investment-Data manifests/PRIVATE-PATH.json"
        section = MODULE.render_margin_section(MODULE.build_margin_view(projection, AS_OF))
        for key, value in self.SECRET_VALUES.items():
            self.assertNotIn(key, section)
            self.assertNotIn(str(value), section)
            if isinstance(value, (int, float)):
                self.assertNotIn(f"{value:,}", section)
        self.assertNotIn("PRIVATE-PATH", section)
        for word in ("建単価:", "損益:", "評価損益", "保証金", "維持率", "買付余力"):
            self.assertNotIn(word, section)

    def test_names_are_escaped_including_liquid_braces(self):
        projection = _projection([_position("1111", "<script>{{ site.secret }}</script>", "2027-03-01")])
        section = MODULE.render_margin_section(MODULE.build_margin_view(projection, AS_OF))
        self.assertNotIn("<script>", section)
        self.assertNotIn("{{", section)


class HomeInsertionTests(unittest.TestCase):
    def test_inserted_before_focus_section_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "index.md"
            data = Path(tmp) / "margin.json"
            home.write_text(HOME_TEMPLATE, encoding="utf-8")
            data.write_text(json.dumps(_projection([_position("1111", "A", "2027-03-01")])), encoding="utf-8")
            MODULE.enrich_home_margin(home, data, as_of=AS_OF)
            MODULE.enrich_home_margin(home, data, as_of=AS_OF)
            text = home.read_text(encoding="utf-8")
        self.assertEqual(text.count(MODULE.MARGIN_MARKER), 1)
        self.assertLess(text.index(MODULE.MARGIN_MARKER), text.index(MODULE.FOCUS_MARKER))

    def test_falls_back_to_map_marker_and_raises_without_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "index.md"
            home.write_text(HOME_TEMPLATE.replace(MODULE.FOCUS_MARKER, ""), encoding="utf-8")
            MODULE.enrich_home_margin(home, Path(tmp) / "missing.json", as_of=AS_OF)
            text = home.read_text(encoding="utf-8")
            self.assertLess(text.index(MODULE.MARGIN_MARKER), text.index(MODULE.MAP_MARKER))
            self.assertIn("信用期日データ未確認", text)
            home.write_text("# no markers\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                MODULE.enrich_home_margin(home, Path(tmp) / "missing.json", as_of=AS_OF)

    def test_today_jst_uses_tokyo_date(self):
        self.assertEqual(MODULE.today_jst(datetime(2026, 11, 30, 15, 30, tzinfo=timezone.utc)), date(2026, 12, 1))


class RealProjectionTests(unittest.TestCase):
    """AC2: 公開投影での表示。

    12/1 観測時点の内容（ダイヘン 100株+200株、2027-01-14）は固定 fixture で検証し、
    main の実ファイルは観測日を基準日として構造上の不変条件だけを確認する
    （実ファイルが更新されても壊れないようにする）。
    """

    SNAPSHOT_2026_12_01 = [
        _position("6622", "ダイヘン", "2027-01-14", quantity=100),
        _position("6622", "ダイヘン", "2027-01-14", quantity=200),
        _position("4063", "信越化学工業", "2027-01-26"),
        _position("4204", "積水化学工業", "2027-02-04"),
    ]

    def test_snapshot_2026_12_01_daihen_first(self):
        view = MODULE.build_margin_view(_projection(self.SNAPSHOT_2026_12_01), AS_OF)
        self.assertEqual(view.freshness, MODULE.SourceFreshness.CURRENT)
        first = view.rows[0]
        self.assertEqual((first.security_code, first.repayment_deadline, first.quantity), ("6622", "2027-01-14", 300))
        self.assertEqual(first.days_to_due, 44)
        self.assertEqual(first.due_status, MODULE.DueStatus.OK)
        section = MODULE.render_margin_section(view)
        self.assertEqual(_chips(section), [])  # 全件 30日超 → カードなし
        self.assertIn(f"最も近い期限は ダイヘン の {_d('2027-01-14')}（{_d('残り44日')}）です。", section)
        self.assertIn("<summary>30日超の建玉（3件）を見る</summary>", section)
        items = re.findall(r'<li data-due-status="OK">(.*?)</li>', section)
        self.assertEqual(items[0], f"ダイヘン（6622）買建 — {_d('2027-01-14')}・{_d('残り44日')}・300株（推定）")
        self.assertEqual(len(items), 3)

    def test_real_file_invariants(self):
        projection = MODULE.load_projection(MODULE.MARGIN_POSITIONS)
        self.assertIsNotNone(projection)
        observed_on = MODULE._parse_observed_on(projection.get("observed_at"))
        self.assertIsNotNone(observed_on)
        view = MODULE.build_margin_view(projection, observed_on)
        self.assertEqual(view.status, "OK")
        self.assertEqual(view.freshness, MODULE.SourceFreshness.CURRENT)
        keys = [(r.security_code, r.side, r.repayment_deadline) for r in view.rows]
        self.assertEqual(len(keys), len(set(keys)))
        days = [r.days_to_due for r in view.rows if r.days_to_due is not None]
        self.assertEqual(days, sorted(days))
        section = MODULE.render_margin_section(view)
        for key in projection.get("publication_scope", {}).get("never_public", []):
            self.assertNotIn(key, section)


if __name__ == "__main__":
    unittest.main()
