"""Investor DNA: 元データ鮮度と生成鮮度を混同しないための回帰テスト（#1098）。

目的:
    Investor DNA レポートは、生成するたびに ``generated_at``（生成時刻）が新しくなる。
    一方、分析の元になった取引データの日付は ``source_updated_date`` として
    入力の ``updated_date`` をそのまま写すだけで、再生成では進まない。
    このテストは「古い元データを何度再生成しても、元データの日付は新しくならない」
    という既存の生成・保存契約を合成データで固定する。

範囲:
    - 既存の ``scripts/investor_dna.py`` / ``scripts/investor_dna_v2.py`` の挙動だけを確認する。
    - 実データの取得・更新、新しい閾値、判定ルールの変更は行わない。
    - Morning Dataset 読み取り側（``JsonFileProvider`` の既定 ``as_of``）は
      ``generated_at`` を基準日に使うため、本テストの対象外とし Issue #1098 に
      証跡を返している（共有 path の変更が必要なため HOLD）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import investor_dna  # noqa: E402
import investor_dna_v2  # noqa: E402
from init_decision_os_db import migrate_all  # noqa: E402

STALE_SOURCE_DATE = "2026-01-05"
JST = timezone(timedelta(hours=9))


def _trade(code: str, pnl: float, close_date: str) -> dict:
    return {
        "id": f"{code}-{close_date}-{pnl}",
        "security_code": code,
        "security_name": f"SEC-{code}",
        "open_date": "2025-12-01",
        "close_date": close_date,
        "average_close_price": 100.0,
        "holding_days": 4,
        "net_pnl": pnl,
        "return_rate": pnl / 10000.0,
    }


def _payload(**overrides) -> dict:
    payload = {
        "updated_date": STALE_SOURCE_DATE,
        "trades": [
            _trade("1111", 100, "2025-12-10"),
            _trade("1111", -40, "2025-12-20"),
            _trade("1111", 60, "2026-01-05"),
        ],
    }
    payload.update(overrides)
    return payload


class _FixedNow:
    """``investor_dna.datetime`` の代わり。``now()`` だけを固定時刻にする。"""

    def __init__(self, moment: datetime) -> None:
        self._moment = moment

    def now(self, tz=None):  # noqa: D401 - datetime.now と同じ呼び方
        return self._moment if tz is None else self._moment.astimezone(tz)


def _build_v1_at(moment: datetime, payload: dict) -> dict:
    with mock.patch.object(investor_dna, "datetime", _FixedNow(moment)):
        return investor_dna.build_report(payload)


def _build_v2_at(moment: datetime, payload: dict) -> dict:
    with mock.patch.object(investor_dna, "datetime", _FixedNow(moment)):
        return investor_dna_v2.build_report(payload, {}, {"environments": []})


FIRST_RUN = datetime(2026, 1, 6, 7, 0, tzinfo=JST)
LATER_RUN = datetime(2026, 11, 29, 7, 0, tzinfo=JST)


class RegenerationDoesNotRefreshSourceDateTest(unittest.TestCase):
    """正常系: 同じ古い入力を後日再生成しても、元データ日付は進まない。"""

    def test_v1_regeneration_advances_generated_at_only(self) -> None:
        first = _build_v1_at(FIRST_RUN, _payload())
        later = _build_v1_at(LATER_RUN, _payload())

        # 生成時刻は実行ごとに進む（生成鮮度）。
        self.assertLess(
            datetime.fromisoformat(first["generated_at"]),
            datetime.fromisoformat(later["generated_at"]),
        )
        # 元データ日付は入力のまま（観測鮮度は改善しない）。
        self.assertEqual(STALE_SOURCE_DATE, first["source_updated_date"])
        self.assertEqual(STALE_SOURCE_DATE, later["source_updated_date"])
        # 生成時刻が元データ日付に書き戻されない。
        self.assertNotEqual(later["generated_at"][:10], later["source_updated_date"])

    def test_v2_regeneration_keeps_v1_source_date(self) -> None:
        # 本番 workflow が使う v2 も、v1 の元データ日付をそのまま引き継ぐ。
        first = _build_v2_at(FIRST_RUN, _payload())
        later = _build_v2_at(LATER_RUN, _payload())

        self.assertEqual(2, later["schema_version"])
        self.assertEqual(STALE_SOURCE_DATE, first["source_updated_date"])
        self.assertEqual(STALE_SOURCE_DATE, later["source_updated_date"])
        self.assertNotEqual(first["generated_at"], later["generated_at"])

    def test_only_generation_metadata_changes_between_regenerations(self) -> None:
        # 同じ入力の再生成で変わるのは生成時刻だけ。分析内容が「新しくなった」ように見えない。
        first = _build_v2_at(FIRST_RUN, _payload())
        later = _build_v2_at(LATER_RUN, _payload())
        first.pop("generated_at")
        later.pop("generated_at")
        self.assertEqual(first, later)


class MissingSourceDateTest(unittest.TestCase):
    """欠損系: 元データ日付がない場合、生成時刻で埋めない。"""

    def test_missing_updated_date_stays_none(self) -> None:
        payload = _payload()
        del payload["updated_date"]
        for build in (_build_v1_at, _build_v2_at):
            with self.subTest(build=build.__name__):
                report = build(LATER_RUN, payload)
                self.assertIsNone(report["source_updated_date"])
                self.assertTrue(report["generated_at"])

    def test_explicit_null_updated_date_stays_none(self) -> None:
        report = _build_v2_at(LATER_RUN, _payload(updated_date=None))
        self.assertIsNone(report["source_updated_date"])

    def test_empty_trades_still_keep_source_date(self) -> None:
        # 取引0件でも、元データ日付は入力のまま（新しい日付を作らない）。
        report = _build_v1_at(LATER_RUN, _payload(trades=[]))
        self.assertEqual(STALE_SOURCE_DATE, report["source_updated_date"])
        self.assertEqual(0, report["investor_profile"]["sample_count"])


class BoundaryAndConflictTest(unittest.TestCase):
    """境界・矛盾系: 入力の日付表現を補正・推測しない。"""

    def test_same_day_generation_does_not_rewrite_source_date(self) -> None:
        # 元データ日付と同じ日に生成しても、値は入力の文字列のまま。
        same_day = datetime(2026, 1, 5, 23, 59, tzinfo=JST)
        report = _build_v1_at(same_day, _payload())
        self.assertEqual(STALE_SOURCE_DATE, report["source_updated_date"])
        # generated_at は実行環境のローカル時刻で表示されるため、瞬間として比べる。
        self.assertEqual(same_day, datetime.fromisoformat(report["generated_at"]))

    def test_source_date_is_copied_verbatim_not_normalized(self) -> None:
        # 日時付き・解析不能な値も書き換えない（鮮度を推測で作らない）。
        for raw in ("2026-01-05T15:00:00+09:00", "not-a-date", ""):
            with self.subTest(raw=raw):
                report = _build_v1_at(LATER_RUN, _payload(updated_date=raw))
                self.assertEqual(raw, report["source_updated_date"])

    def test_trades_newer_than_source_date_do_not_advance_it(self) -> None:
        # 取引日が元データ日付より新しい（矛盾した入力）でも、元データ日付を取引日から作り直さない。
        payload = _payload(trades=[_trade("2222", 100, "2026-03-01")])
        report = _build_v1_at(LATER_RUN, payload)
        self.assertEqual(STALE_SOURCE_DATE, report["source_updated_date"])


class PersistedSourceReferenceTest(unittest.TestCase):
    """保存: history.db の source_reference は生成時刻ではなく元データ日付。"""

    def test_regenerated_profiles_share_stale_source_reference(self) -> None:
        first = _build_v1_at(FIRST_RUN, _payload())
        later = _build_v1_at(LATER_RUN, _payload())
        with tempfile.TemporaryDirectory() as temp_dir:
            db_dir = Path(temp_dir)
            migrate_all(db_dir)
            db_path = db_dir / "history.db"
            investor_dna.persist_report(first, db_path)
            investor_dna.persist_report(later, db_path)
            with sqlite3.connect(db_path) as db:
                rows = db.execute(
                    "SELECT evaluated_at, source_reference FROM investor_dna_profiles ORDER BY evaluated_at"
                ).fetchall()

        self.assertEqual(2, len(rows))
        self.assertEqual([first["generated_at"], later["generated_at"]], [row[0] for row in rows])
        self.assertEqual({STALE_SOURCE_DATE}, {row[1] for row in rows})

    def test_missing_source_date_persists_as_null(self) -> None:
        payload = _payload()
        del payload["updated_date"]
        report = _build_v1_at(LATER_RUN, payload)
        with tempfile.TemporaryDirectory() as temp_dir:
            db_dir = Path(temp_dir)
            migrate_all(db_dir)
            db_path = db_dir / "history.db"
            investor_dna.persist_report(report, db_path)
            with sqlite3.connect(db_path) as db:
                (source_reference,) = db.execute(
                    "SELECT source_reference FROM investor_dna_profiles"
                ).fetchone()
        self.assertIsNone(source_reference)


if __name__ == "__main__":
    unittest.main()
