"""#1089: 注目銘柄の根拠日付と市場観測日（データ基準日 as_of）の時系列整合の回帰。

既存の公開関数 ``candidate_focus_verification``（#949 / PR #960）の契約だけを使い、
判定ルールは変えない。合成 fixture のみ（実データ・ネットワークなし）。

確認すること:
- 根拠日（last_researched_at）が基準日と同じ日なら検証済みにできる。
- 基準日より1日でも後の根拠（観測後根拠）や遠い未来の根拠は検証済みにしない。
- 過去の基準日で作り直すとき、その日より後に調べた根拠で遡って検証済みにしない。
- 月末・年末・閏日の境界でも同じ規則になる。
- 根拠日の欠損（キーなし・None・空文字・文字列以外）は検証済みにしない。
- 日付が合わない行は落とすが、同じデータ内の正しい行は巻き込まない（並び順にも依存しない）。
- 候補ソース側の as_of でデータの基準日を補ったり広げたりしない。
- 入力を書き換えない。

担当: 🪐ソラ（SORA_SCHEDULED）
"""
from __future__ import annotations

import copy
from datetime import date
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.ai_morning_analyst import candidate_focus_verification  # noqa: E402

AS_OF = "2026-11-28"
DATE_REASON = "優先度のある候補の根拠がすべて古いか、日付・銘柄コード・会社名を確認できません"
MISSING_AS_OF_REASON = "データの基準日（as_of）を確認できません"
_UNSET = object()


def _row(code="6622", name="ダイヘン", *, last=_UNSET, rank=1, priority=80.0):
    row = {
        "security_code": code,
        "company_name": name,
        "rank": rank,
        "status": "CURRENT",
        "total_priority": priority,
        "candidate_sources": ["RESEARCH_INDEX"],
    }
    if last is not _UNSET:
        row["last_researched_at"] = last
    return row


def _dataset(rows, *, as_of=AS_OF, source_as_of=_UNSET):
    source = {"name": "candidates", "status": "OK", "as_of": as_of if source_as_of is _UNSET else source_as_of}
    dataset = {"source_status": [source], "candidates": rows}
    if as_of is not _UNSET:
        dataset["as_of"] = as_of
    return dataset


def _codes(rows, **kwargs):
    return candidate_focus_verification(_dataset(rows, **kwargs))["verified_security_codes"]


class EvidenceDateBoundaryTests(unittest.TestCase):
    def test_evidence_on_the_observation_day_is_accepted(self):
        focus = candidate_focus_verification(_dataset([_row(last=AS_OF)]))
        self.assertTrue(focus["verified_focus_available"])
        self.assertEqual(focus["verified_security_codes"], ["6622"])
        self.assertEqual(focus["as_of"], AS_OF)
        self.assertIsNone(focus["reason"])

    def test_evidence_one_day_before_the_observation_day_is_accepted(self):
        self.assertEqual(_codes([_row(last="2026-11-27")]), ["6622"])

    def test_evidence_one_day_after_the_observation_day_is_rejected(self):
        focus = candidate_focus_verification(_dataset([_row(last="2026-11-29")]))
        self.assertFalse(focus["verified_focus_available"])
        self.assertEqual(focus["verified_security_codes"], [])
        self.assertEqual(focus["verified_candidates"], [])
        # 優先度は付いているので「優先度なし」ではなく日付・根拠側の理由になる。
        self.assertEqual(focus["scored_count"], 1)
        self.assertEqual(focus["reason"], DATE_REASON)

    def test_far_future_evidence_is_rejected_without_raising(self):
        for last in ("2099-01-01", "9999-12-31"):
            self.assertEqual(_codes([_row(last=last)]), [], last)

    def test_rebuilding_a_past_day_does_not_use_later_evidence(self):
        # 2026-11-20 のレポートを後日作り直す場合、11-27 に調べた根拠は当時は存在しない。
        later = _row(last="2026-11-27")
        self.assertEqual(_codes([later], as_of="2026-11-20"), [])
        self.assertEqual(_codes([_row(last="2026-11-20")], as_of="2026-11-20"), ["6622"])

    def test_month_and_year_boundaries(self):
        cases = [
            ("2026-11-30", "2026-11-30", ["6622"]),
            ("2026-11-30", "2026-12-01", []),
            ("2026-12-01", "2026-11-30", ["6622"]),
            ("2026-12-31", "2027-01-01", []),
            ("2027-01-01", "2026-12-31", ["6622"]),
            ("2027-01-01", "2027-01-01", ["6622"]),
        ]
        for as_of, last, expected in cases:
            self.assertEqual(_codes([_row(last=last)], as_of=as_of), expected, (as_of, last))

    def test_leap_day_boundaries(self):
        self.assertEqual(_codes([_row(last="2028-02-29")], as_of="2028-02-29"), ["6622"])
        self.assertEqual(_codes([_row(last="2028-02-28")], as_of="2028-02-29"), ["6622"])
        self.assertEqual(_codes([_row(last="2028-03-01")], as_of="2028-02-29"), [])
        self.assertEqual(_codes([_row(last="2028-02-29")], as_of="2028-03-01"), ["6622"])
        # 閏年でない年の 02-29 は日付として存在しないので根拠日にならない。
        self.assertEqual(_codes([_row(last="2027-02-29")], as_of="2027-03-01"), [])
        # 同じく、存在しない基準日では何も検証済みにしない。
        focus = candidate_focus_verification(_dataset([_row(last="2027-02-28")], as_of="2027-02-29"))
        self.assertFalse(focus["verified_focus_available"])
        self.assertIsNone(focus["as_of"])
        self.assertEqual(focus["reason"], MISSING_AS_OF_REASON)


class MissingEvidenceDateTests(unittest.TestCase):
    def test_missing_evidence_date_in_any_form_is_rejected(self):
        for last in (_UNSET, None, "", "   ", date(2026, 11, 27), 20261127, ["2026-11-27"], {"date": "2026-11-27"}):
            focus = candidate_focus_verification(_dataset([_row(last=last)]))
            self.assertFalse(focus["verified_focus_available"], repr(last))
            self.assertEqual(focus["reason"], DATE_REASON, repr(last))

    def test_missing_observation_day_rejects_even_valid_evidence(self):
        for as_of in (_UNSET, None, "", date(2026, 11, 28)):
            focus = candidate_focus_verification(_dataset([_row(last="2026-11-27")], as_of=as_of, source_as_of=AS_OF))
            self.assertFalse(focus["verified_focus_available"], repr(as_of))
            self.assertIsNone(focus["as_of"], repr(as_of))
            self.assertEqual(focus["reason"], MISSING_AS_OF_REASON, repr(as_of))


class SourceObservationDateTests(unittest.TestCase):
    def test_source_as_of_never_replaces_the_dataset_observation_day(self):
        # ソース側 as_of があっても、データの基準日が無ければ検証済みにしない。
        focus = candidate_focus_verification(_dataset([_row(last="2026-11-27")], as_of=None, source_as_of=AS_OF))
        self.assertFalse(focus["verified_focus_available"])
        self.assertEqual(focus["candidate_source_as_of"], AS_OF)

    def test_later_source_as_of_does_not_widen_the_acceptance_window(self):
        focus = candidate_focus_verification(
            _dataset([_row(last="2026-11-29")], as_of=AS_OF, source_as_of="2026-11-30")
        )
        self.assertFalse(focus["verified_focus_available"])
        self.assertEqual(focus["as_of"], AS_OF)
        self.assertEqual(focus["candidate_source_as_of"], "2026-11-30")


class MixedRowsTests(unittest.TestCase):
    def test_future_row_does_not_block_a_correctly_dated_row(self):
        rows = [
            _row("6758", "Sony Group", last="2026-11-29", rank=1, priority=90.0),
            _row("6622", "ダイヘン", last="2026-11-28", rank=2, priority=80.0),
            _row("3110", "日東紡", last=None, rank=3, priority=70.0),
        ]
        for ordered in (rows, list(reversed(rows))):
            focus = candidate_focus_verification(_dataset(ordered))
            self.assertEqual(focus["verified_security_codes"], ["6622"])
            self.assertEqual(focus["verified_candidates"], [{"security_code": "6622", "company_name": "ダイヘン"}])
            self.assertEqual(focus["verified_count"], 1)
            self.assertEqual(focus["candidate_count"], 3)
            self.assertEqual(focus["scored_count"], 3)

    def test_same_pair_with_one_future_and_one_valid_row_is_shown_once(self):
        rows = [_row(last="2026-11-29"), _row(last="2026-11-27")]
        for ordered in (rows, list(reversed(rows))):
            self.assertEqual(_codes(ordered), ["6622"])

    def test_future_dated_row_under_another_name_still_makes_the_code_ambiguous(self):
        # 日付で落ちる行でも、同じコードに別の会社名があれば識別が矛盾しているので検証済みにしない。
        rows = [_row(last="2026-11-27"), _row(name="別会社", last="2026-11-29")]
        focus = candidate_focus_verification(_dataset(rows))
        self.assertFalse(focus["verified_focus_available"])
        self.assertEqual(focus["conflicting_security_codes"], ["6622"])

    def test_all_rows_after_the_observation_day_gives_no_verified_focus(self):
        rows = [_row("6622", "ダイヘン", last="2026-11-29"), _row("6758", "Sony Group", last="2026-12-05", rank=2)]
        focus = candidate_focus_verification(_dataset(rows))
        self.assertFalse(focus["verified_focus_available"])
        self.assertEqual(focus["reason"], DATE_REASON)

    def test_input_is_not_modified(self):
        dataset = _dataset([_row(last="2026-11-29"), _row("6758", "Sony Group", last="2026-11-27", rank=2)])
        before = copy.deepcopy(dataset)
        candidate_focus_verification(dataset)
        self.assertEqual(dataset, before)


if __name__ == "__main__":
    unittest.main()
