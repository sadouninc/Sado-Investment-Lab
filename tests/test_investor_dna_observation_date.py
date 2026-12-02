"""#1111: Investor DNA の観測日を生成日時と混同しない（合成 fixture のみ）。

再生成された Investor DNA の ``generated_at`` は毎回進むが、元データ日付
``source_updated_date`` は進まない（#1098 / #1109）。Morning Dataset の
``source_status.investor_dna.as_of`` は元データ日付だけを使い、欠損・不正・
未来日は fail-closed（OK にせず as_of を出さない）にする。CLI の両分岐
（provider 混在分岐 / 素のファイル分岐）を検査する。新しい鮮度閾値はない。
"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import generate_morning_dataset as gmd  # noqa: E402

TARGET = date(2026, 11, 30)
OLD_SOURCE = "2026-01-05"
REGENERATED_AT = "2026-11-30T07:00:00+09:00"


def _dna(**overrides):
    payload = {
        "schema_version": 1,
        "model_version": "synthetic",
        "generated_at": REGENERATED_AT,
        "source_updated_date": OLD_SOURCE,
        "investor_profile": {"sample_count": 3},
        "securities": [],
    }
    payload.update(overrides)
    return payload


def _without_source_date():
    payload = _dna()
    del payload["source_updated_date"]
    return payload


def _run(tmp_path, monkeypatch, payload, *, mixed: bool):
    monkeypatch.chdir(tmp_path)
    dna_path = tmp_path / "investor-dna.json"
    dna_path.write_text(json.dumps(payload), encoding="utf-8")
    output = tmp_path / "out" / "morning-dataset.json"
    argv = [
        "generate_morning_dataset.py",
        "--as-of",
        TARGET.isoformat(),
        "--investor-dna",
        str(dna_path),
        "--output",
        str(output),
    ]
    if mixed:
        # repo 系フラグで provider 混在分岐に入る。合成 cwd には calendar.json が
        # ないので events は MISSING のまま（実データは読まない）。
        argv.append("--repo-events")
    monkeypatch.setattr(sys, "argv", argv)
    gmd.main()
    dataset = json.loads(output.read_text(encoding="utf-8"))
    row = next(r for r in dataset["source_status"] if r["name"] == "investor_dna")
    return dataset, row


BRANCHES = [pytest.param(True, id="mixed-provider-branch"), pytest.param(False, id="pure-file-branch")]


@pytest.mark.parametrize("mixed", BRANCHES)
def test_regenerated_old_dna_reports_source_date_not_generated_at(tmp_path, monkeypatch, mixed):
    dataset, row = _run(tmp_path, monkeypatch, _dna(), mixed=mixed)
    # #1233: data 329 days old exceeds the 7-day Investor DNA limit, so it is STALE
    # (previously OK). The observation date is still the source date, not generated_at.
    assert row["status"] == "STALE"
    assert (row["age_days"], row["freshness_limit_days"], row["reason_code"]) == (329, 7, "age_exceeds_limit")
    assert row["as_of"] == OLD_SOURCE
    assert row["as_of"] != REGENERATED_AT[:10]
    # generated_at は DNA 本体にそのまま残し、観測日とは別物として扱う。
    assert dataset["investor_dna"]["generated_at"] == REGENERATED_AT
    assert dataset["investor_dna"]["source_updated_date"] == OLD_SOURCE
    assert dataset["as_of"] == TARGET.isoformat()


@pytest.mark.parametrize("mixed", BRANCHES)
@pytest.mark.parametrize(
    "payload, reason_part",
    [
        pytest.param(_without_source_date(), "missing", id="absent"),
        pytest.param(_dna(source_updated_date=None), "missing", id="null"),
        pytest.param(_dna(source_updated_date=""), "missing", id="empty"),
        pytest.param(_dna(source_updated_date="2026/01/05"), "invalid", id="slash"),
        pytest.param(_dna(source_updated_date="２０２６-０１-０５"), "invalid", id="fullwidth-digits"),
        pytest.param(_dna(source_updated_date="2026-02-30"), "invalid", id="impossible-date"),
        pytest.param(_dna(source_updated_date="2026-01-05T09:00:00+09:00"), "invalid", id="datetime"),
        pytest.param(_dna(source_updated_date=20260105), "invalid", id="number"),
        pytest.param(_dna(source_updated_date="2026-12-01"), "after dataset as_of", id="future"),
    ],
)
def test_missing_invalid_or_future_source_date_fails_closed(tmp_path, monkeypatch, mixed, payload, reason_part):
    dataset, row = _run(tmp_path, monkeypatch, payload, mixed=mixed)
    assert row["status"] == "PARTIAL"
    assert row["as_of"] is None
    assert reason_part in row["reason"]
    # generated_at で埋めない（as_of が None であることを上で確認済み）。
    assert any(w.startswith("investor_dna source is partial") for w in dataset["warnings"])
    assert dataset["data_quality"]["status"] != "OK"


@pytest.mark.parametrize("mixed", BRANCHES)
def test_same_day_source_date_is_accepted(tmp_path, monkeypatch, mixed):
    _, row = _run(tmp_path, monkeypatch, _dna(source_updated_date=TARGET.isoformat()), mixed=mixed)
    assert row["status"] == "OK"
    assert row["as_of"] == TARGET.isoformat()


def test_no_freshness_threshold_is_applied():
    # 観測日の取り出し（investor_dna_observation）自体は古さで判定しない。
    # 7日の上限（#1233）は investor_dna_metadata 側で適用する。
    observed, reason = gmd.investor_dna_observation(
        _dna(source_updated_date="2000-01-01"), target_date=TARGET
    )
    assert (observed, reason) == ("2000-01-01", None)


def test_non_object_payload_fails_closed():
    observed, reason = gmd.investor_dna_observation([_dna()], target_date=TARGET)
    assert observed is None
    assert "not an object" in reason


def test_provider_keeps_existing_read_failure_meaning(tmp_path):
    missing = gmd.InvestorDnaFileProvider(tmp_path / "absent.json", target_date=TARGET).collect()
    assert missing.status == "MISSING"
    assert missing.reason == "source file does not exist"

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    unreadable = gmd.InvestorDnaFileProvider(broken, target_date=TARGET).collect()
    assert unreadable.status == "PARTIAL"
    assert unreadable.reason.startswith("source file could not be read")


def test_provider_preserves_payload_when_failing_closed(tmp_path):
    path = tmp_path / "dna.json"
    path.write_text(json.dumps(_without_source_date()), encoding="utf-8")
    result = gmd.InvestorDnaFileProvider(path, target_date=TARGET).collect()
    assert result.status == "PARTIAL"
    assert result.as_of is None
    assert result.data["generated_at"] == REGENERATED_AT


def test_other_json_sources_keep_generic_as_of(tmp_path, monkeypatch):
    # investor_dna 以外の JsonFileProvider の既定（as_of → generated_at）は変えない。
    monkeypatch.chdir(tmp_path)
    market = tmp_path / "market.json"
    market.write_text(json.dumps({"generated_at": "2026-11-29T15:00:00+09:00"}), encoding="utf-8")
    output = tmp_path / "out.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "generate_morning_dataset.py",
            "--as-of",
            TARGET.isoformat(),
            "--market",
            str(market),
            "--repo-events",
            "--output",
            str(output),
        ],
    )
    gmd.main()
    dataset = json.loads(output.read_text(encoding="utf-8"))
    row = next(r for r in dataset["source_status"] if r["name"] == "market")
    assert row["as_of"] == "2026-11-29T15:00:00+09:00"
