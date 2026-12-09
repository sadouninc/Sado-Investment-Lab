"""#1319 M2: universe and fetch boundary of the full-market screener (synthetic only, no network).

担当: 🪐ソラ（SORA_SCHEDULED）
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
from pathlib import Path

import pytest

from scripts.boj_market_data import PROVIDER_CREDENTIAL_MISSING, PROVIDER_OK, PROVIDER_UNAVAILABLE
from scripts.full_market_screener.fetch_jquants import (
    BASIS_RAW,
    BASIS_SPLIT_ADJUSTED,
    JQuantsFullMarketFetcher,
    normalize_bar_row,
)
from scripts.full_market_screener.universe import (
    FIELD_MAPPING_STATUS,
    REASON_MALFORMED,
    REASON_NOT_COMMON_STOCK,
    build_universe,
)

FIXTURE = Path(__file__).parent / "fixtures" / "full_market_screener" / "master_synthetic.json"


def _master() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["rows"]


def test_universe_splits_members_and_reasons_and_reconciles():
    u = build_universe(_master())
    assert u["universe_count"] == 11
    assert [m["code"] for m in u["members"]] == ["Z0010", "Z0020", "Z0030", "Z0040", "Z0050", "Z0110"]
    assert u["excluded"][REASON_NOT_COMMON_STOCK] == ["Z0060", "Z0070", "Z0085"]
    assert u["excluded"][REASON_MALFORMED] == ["Z00", "Z0090"]
    assert u["target_count"] + sum(len(v) for v in u["excluded"].values()) == u["universe_count"]
    assert u["field_mapping_status"] == FIELD_MAPPING_STATUS == "UNCONFIRMED"


def test_universe_member_fields_and_v1_names():
    u = build_universe([{"Code": "Z1110", "CompanyName": "架空V1", "MarketCode": "0112",
                         "Sector33Code": "5250", "Sector17Code": "10"}])
    assert u["members"] == [{"code": "Z1110", "name": "架空V1", "market": "STANDARD", "sector33": "5250",
                             "sector33_name": None, "sector17": "10"}]


def test_universe_duplicate_code_excludes_every_row_and_non_object_rows_are_malformed():
    rows = [{"Code": "Z0010", "Mkt": "0111", "S33": "3200"}, {"Code": "Z0010", "Mkt": "0111", "S33": "3300"},
            {"Code": "Z0020", "Mkt": "0111", "S33": "3200"}, "x"]
    u = build_universe(rows)
    assert [m["code"] for m in u["members"]] == ["Z0020"]
    assert u["excluded"][REASON_MALFORMED] == ["Z0010", "Z0010", "row#3"]
    assert u["universe_count"] == 4


def test_normalize_prefers_adjusted_and_keeps_missing_close_as_none():
    row = {"Code": "Z0010", "Date": "2026-12-08", "O": 10, "H": 11, "L": 9, "C": 10, "Vo": 100,
           "AdjO": 5, "AdjH": 5.5, "AdjL": 4.5, "AdjC": 5, "AdjVo": 200, "Va": 1000}
    n = normalize_bar_row(row)
    assert (n["close"], n["volume"], n["turnover"], n["adjustment_basis"]) == (5.0, 200.0, 1000.0, BASIS_SPLIT_ADJUSTED)
    only_raw = normalize_bar_row({"Code": "Z0010", "Date": "2026-12-08", "C": 10, "Vo": 0})
    assert only_raw["close"] == 10.0 and only_raw["adjustment_basis"] == BASIS_RAW


def test_normalize_no_trade_day_keeps_adjusted_basis_and_none_close():
    # 売買不成立: J-Quants returns null for both raw and adjusted prices (review P2-1)
    row = {"Code": "Z0010", "Date": "2026-12-08", "O": None, "H": None, "L": None, "C": None, "Vo": 0,
           "AdjFactor": 1.0, "AdjO": None, "AdjH": None, "AdjL": None, "AdjC": None, "AdjVo": 0, "Va": 0}
    n = normalize_bar_row(row)
    assert n["close"] is None and n["adjustment_basis"] == BASIS_SPLIT_ADJUSTED


class FakeClient:
    def __init__(self, *, fail: Exception | None = None, with_master: bool = True):
        self.fail = fail
        self.calls: list[tuple] = []
        if with_master:
            self.get_eq_master = self._master

    def _master(self):
        self.calls.append(("master",))
        if self.fail:
            raise self.fail
        return [{"Code": "Z0010", "Mkt": "0111", "S33": "3200"}]

    def get_eq_bars_daily(self, *, from_yyyymmdd, to_yyyymmdd):
        self.calls.append(("bars", from_yyyymmdd, to_yyyymmdd))
        return [{"Code": "Z0010", "Date": "2026-12-08", "AdjO": 1, "AdjH": 1, "AdjL": 1, "AdjC": 1, "AdjVo": 1, "Va": 1}]

    def get_idx_bars_daily_topix(self, *, from_yyyymmdd, to_yyyymmdd):
        self.calls.append(("topix", from_yyyymmdd, to_yyyymmdd))
        return [{"Date": "2026-12-08", "C": 2000.0}]


def test_fetch_without_key_stops_before_building_a_client(monkeypatch):
    monkeypatch.delenv("JQUANTS_API_KEY", raising=False)
    built = []
    fetcher = JQuantsFullMarketFetcher(client_factory=lambda key: built.append(key) or FakeClient())
    result = fetcher.fetch(date(2026, 12, 8))
    assert result.status == PROVIDER_CREDENTIAL_MISSING
    assert result.reasons == ("JQUANTS_API_KEY",)
    assert built == [] and result.bar_rows == []


def test_fetch_with_fake_client_normalizes_and_records_range():
    client = FakeClient()
    fetcher = JQuantsFullMarketFetcher(api_key="synthetic", client_factory=lambda key: client,
                                       clock=lambda: datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc))
    result = fetcher.fetch(date(2026, 12, 8))
    assert result.status == PROVIDER_OK
    assert (result.requested_from, result.requested_to) == ("2025-11-23", "2026-12-08")
    assert result.fetched_at == "2026-12-08T09:00:00+00:00"
    assert result.bar_rows[0]["adjustment_basis"] == BASIS_SPLIT_ADJUSTED
    assert result.topix_rows == [{"date": "2026-12-08", "close": 2000.0}]
    assert result.field_mapping_status == "UNCONFIRMED"
    assert [c[0] for c in client.calls] == ["master", "bars", "topix"]


@pytest.mark.parametrize("client, reason", [
    (FakeClient(fail=ConnectionError("down")), "provider_error:ConnectionError"),
    (FakeClient(with_master=False), "adapter_error:master_method_missing"),
])
def test_fetch_failures_are_unavailable_without_data(client, reason):
    result = JQuantsFullMarketFetcher(api_key="synthetic", client_factory=lambda key: client).fetch(date(2026, 12, 8))
    assert result.status == PROVIDER_UNAVAILABLE
    assert result.reasons == (reason,)
    assert result.bar_rows == [] and result.master_rows == []
