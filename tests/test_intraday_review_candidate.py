import json
from datetime import date, datetime, timezone, timedelta

import pytest

from scripts.intraday_market_snapshot import SESSION_SLOTS, build_snapshot
from scripts.intraday_review_candidate import project_review_candidate
from scripts.morning_dataset.providers.base import ProviderResult


def snapshot(*, source_status="OK", meaningful_delta=False, review_reasons=None):
    return {
        "identity": "2026-08-13:MIDDAY",
        "business_date": "2026-08-13",
        "session_slot": "MIDDAY",
        "observed_at": "2026-08-13T11:40:00+09:00",
        "source_status": source_status,
        "meaningful_delta": meaningful_delta,
        "review_reasons": [] if review_reasons is None else review_reasons,
        "delta_from_previous": {"fields": {}},
        "delta_from_morning": {"fields": {}},
    }


def test_explicit_meaningful_delta_with_reason_projects_review_required():
    result = project_review_candidate(
        snapshot(meaningful_delta=True, review_reasons=["existing-threshold-transition"])
    )
    assert result["state"] == "REVIEW_REQUIRED"
    assert result["review_required"] is True
    assert result["mutation_performed"] is False


def test_meaningful_delta_without_explicit_reason_does_not_invent_trigger():
    result = project_review_candidate(snapshot(meaningful_delta=True, review_reasons=[]))
    assert result["state"] == "NO_REVIEW_REQUIRED"
    assert result["review_required"] is False


def test_invalid_reason_values_do_not_invent_trigger():
    invalid_reasons = [None, 0, 1.5, {}, [], "", "   "]
    for reason in invalid_reasons:
        result = project_review_candidate(
            snapshot(meaningful_delta=True, review_reasons=[reason])
        )
        assert result["state"] == "NO_REVIEW_REQUIRED"
        assert result["review_required"] is False
        assert result["review_reasons"] == []


def test_valid_reason_is_trimmed_and_invalid_values_are_dropped():
    result = project_review_candidate(
        snapshot(
            meaningful_delta=True,
            review_reasons=[None, "  existing-threshold-transition  ", 42, "   "],
        )
    )
    assert result["state"] == "REVIEW_REQUIRED"
    assert result["review_required"] is True
    assert result["review_reasons"] == ["existing-threshold-transition"]


def test_non_list_reasons_fail_closed():
    for reasons in (None, "existing-threshold-transition", {"reason": "x"}, 42):
        result = project_review_candidate(
            snapshot(meaningful_delta=True, review_reasons=reasons)
        )
        assert result["state"] == "NO_REVIEW_REQUIRED"
        assert result["review_required"] is False
        assert result["review_reasons"] == []


def test_non_ok_source_fails_closed_even_when_upstream_flag_is_true():
    for status in ("PARTIAL", "STALE", "MISSING"):
        result = project_review_candidate(
            snapshot(
                source_status=status,
                meaningful_delta=True,
                review_reasons=["existing-threshold-transition"],
            )
        )
        assert result["state"] == "DATA_QUALITY_BLOCKED"
        assert result["review_required"] is False


def test_no_change_is_read_only_noop():
    result = project_review_candidate(snapshot())
    assert result["state"] == "NO_REVIEW_REQUIRED"
    assert result["review_required"] is False
    assert "trade_action" not in result
    assert "buy" not in result
    assert "sell" not in result


def test_projection_preserves_delta_evidence_without_recalculation():
    source = snapshot()
    result = project_review_candidate(source)
    assert result["delta_from_previous"] is source["delta_from_previous"]
    assert result["delta_from_morning"] is source["delta_from_morning"]


def review_ready(**overrides):
    source = snapshot(meaningful_delta=True, review_reasons=["existing-threshold-transition"])
    for key, value in overrides.items():
        if value is _DROP:
            source.pop(key, None)
        else:
            source[key] = value
    return source


_DROP = object()


def assert_blocked(result, reason):
    assert result["state"] == "DATA_QUALITY_BLOCKED"
    assert result["review_required"] is False
    assert result["blocked_reason"] == reason
    assert result["mutation_performed"] is False


def test_valid_identity_has_no_blocked_reason():
    result = project_review_candidate(review_ready())
    assert result["state"] == "REVIEW_REQUIRED"
    assert result["blocked_reason"] is None
    assert result["snapshot_ref"] == "2026-08-13:MIDDAY"


def test_non_ok_source_reports_explicit_blocked_reason():
    assert_blocked(project_review_candidate(review_ready(source_status="STALE")), "SOURCE_STATUS_NOT_OK")
    assert_blocked(project_review_candidate(review_ready(source_status=_DROP)), "SOURCE_STATUS_NOT_OK")


@pytest.mark.parametrize("identity", [_DROP, None, "", "   ", 20260813, ["2026-08-13:MIDDAY"]])
def test_missing_identity_cannot_become_review_required(identity):
    assert_blocked(project_review_candidate(review_ready(identity=identity)), "IDENTITY_MISSING")


@pytest.mark.parametrize(
    "business_date",
    [_DROP, None, "", "2026-8-13", "20260813", "2026-02-30", "2026-08-13T00:00:00+09:00", date(2026, 8, 13), 20260813],
)
def test_malformed_business_date_cannot_become_review_required(business_date):
    assert_blocked(project_review_candidate(review_ready(business_date=business_date)), "BUSINESS_DATE_INVALID")


@pytest.mark.parametrize("slot", [_DROP, None, "", "midday", "LUNCH", " MIDDAY", 1])
def test_unknown_session_slot_cannot_become_review_required(slot):
    assert_blocked(project_review_candidate(review_ready(session_slot=slot)), "SESSION_SLOT_INVALID")


@pytest.mark.parametrize(
    "identity",
    ["2026-08-12:MIDDAY", "2026-08-13:AFTERNOON", "2026-08-13", "2026-08-13:MIDDAY ", "2026-08-13-MIDDAY"],
)
def test_contradictory_identity_cannot_become_review_required(identity):
    assert_blocked(project_review_candidate(review_ready(identity=identity)), "IDENTITY_MISMATCH")


def test_identity_consistent_with_other_slot_and_date_is_accepted():
    result = project_review_candidate(
        review_ready(identity="2026-08-14:CLOSE", business_date="2026-08-14", session_slot="CLOSE")
    )
    assert result["state"] == "REVIEW_REQUIRED"
    assert result["blocked_reason"] is None


@pytest.mark.parametrize(
    "observed_at",
    [_DROP, None, "", "   ", "2026-08-13T11:40:00", "2026-08-13", "not-a-time", "2026-08-13T25:00:00+09:00", 1755052800],
)
def test_missing_or_naive_observation_cannot_become_review_required(observed_at):
    assert_blocked(project_review_candidate(review_ready(observed_at=observed_at)), "OBSERVED_AT_INVALID")


@pytest.mark.parametrize("observed_at", ["2026-08-13T11:40:00+09:00", "2026-08-13T02:40:00Z", "2026-08-13T02:40:00+00:00"])
def test_offset_aware_observation_is_accepted(observed_at):
    result = project_review_candidate(review_ready(observed_at=observed_at))
    assert result["state"] == "REVIEW_REQUIRED"
    assert result["blocked_reason"] is None


def test_identity_failure_without_trigger_is_still_blocked_not_noop():
    source = snapshot(meaningful_delta=False)
    source["identity"] = "2026-08-12:MIDDAY"
    assert_blocked(project_review_candidate(source), "IDENTITY_MISMATCH")


def test_blocked_projection_keeps_delta_evidence_and_reasons_unchanged():
    source = review_ready(identity="2026-08-12:MIDDAY")
    result = project_review_candidate(source)
    assert result["delta_from_previous"] is source["delta_from_previous"]
    assert result["delta_from_morning"] is source["delta_from_morning"]
    assert result["review_reasons"] == ["existing-threshold-transition"]
    assert result["meaningful_delta"] is True
    assert "trade_action" not in result


def test_upstream_build_snapshot_output_passes_identity_check():
    jst = timezone(timedelta(hours=9))
    for slot in SESSION_SLOTS:
        built = build_snapshot(
            ProviderResult(
                name="market",
                status="OK",
                data={"indices": {"nikkei225": {"value": 40000.0}}},
                as_of="2026-08-13T11:39:00+09:00",
            ),
            business_date=date(2026, 8, 13),
            session_slot=slot,
            observed_at=datetime(2026, 8, 13, 11, 40, tzinfo=jst),
        )
        result = project_review_candidate(json.loads(json.dumps(built)))
        assert built["source_status"] == "OK", slot
        assert result["blocked_reason"] is None, slot
        assert result["state"] in {"REVIEW_REQUIRED", "NO_REVIEW_REQUIRED"}
