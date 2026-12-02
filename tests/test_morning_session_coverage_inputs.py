"""#1143 slice B1: session coverage inputs for the Morning Dataset.

担当: 🪐ソラ（SORA_SCHEDULED）

Synthetic fixtures only: a small trading-session list (B0 shape) and sector
history lines. Nothing is fetched; repository data is not read.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts import generate_morning_dataset as gmd
from scripts.morning_dataset import session_coverage_inputs as sci

AS_OF = date(2026, 11, 26)
SECTOR_IDS = ("sector:a", "sector:b", "sector:c")


def weekday_sessions(start: date, end: date, closures: set[date] = frozenset()) -> list[str]:
    days, day = [], start
    while day <= end:
        if day.weekday() < 5 and day not in closures:
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


CLOSURES = {date(2026, 11, 3), date(2026, 11, 23)}
SESSIONS = weekday_sessions(date(2026, 10, 1), date(2026, 12, 31), CLOSURES)
WINDOW = [d for d in SESSIONS if d < AS_OF.isoformat()][-sci.COVERAGE_WINDOW_SESSIONS:]


def sessions_payload(**overrides) -> dict:
    payload = {
        "schema": "jpx_trading_sessions_v1",
        "as_of": "2026-10-01",
        "range": {"start": "2026-10-01", "end": "2026-12-31"},
        "coverage_confirmed": True,
        "closures": [{"date": d.isoformat(), "name": "fixture"} for d in sorted(CLOSURES)],
        "sessions": list(SESSIONS),
    }
    payload.update(overrides)
    return payload


def sector_row(day: str, sector_id: str, score: float = 50.0) -> dict:
    return {"as_of": day, "id": sector_id, "kind": "SECTOR", "flow_score": score}


def history_lines(days: list[str]) -> list[str]:
    return [json.dumps(sector_row(day, sid)) for day in days for sid in SECTOR_IDS]


def write(tmp_path: Path, payload: dict | str | None, lines: list[str] | None) -> tuple[Path, Path]:
    sessions = tmp_path / "jpx-trading-sessions.json"
    history = tmp_path / "sector-history.jsonl"
    if payload is not None:
        sessions.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
    if lines is not None:
        history.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sessions, history


def coverage(tmp_path: Path, payload, lines, as_of: date = AS_OF) -> dict:
    sessions, history = write(tmp_path, payload, lines)
    return sci.build_sector_coverage(as_of=as_of, sessions_path=sessions, history_path=history)


def states(result: dict) -> dict[str, str]:
    return {item["session"]: item["state"] for item in result["sessions"]}


def test_window_is_the_20_sessions_strictly_before_as_of():
    window, problem = sci.expected_window(sessions_payload(), as_of=AS_OF)
    assert problem is None
    assert window == WINDOW
    assert len(window) == 20
    assert AS_OF.isoformat() not in window
    assert "2026-11-23" not in window  # closure from the list, not inferred


def test_all_sessions_observed_is_complete(tmp_path):
    result = coverage(tmp_path, sessions_payload(), history_lines(SESSIONS[:5] + WINDOW))
    assert result["status"] == "COMPLETE"
    assert set(states(result).values()) == {"OBSERVED"}
    assert result["counts"]["OBSERVED"] == 20
    # history older than the window is outside this check, not OUT_OF_RANGE
    assert result["counts"]["OUT_OF_RANGE"] == 0
    assert result["input_problem"] is None


def test_one_missing_day_is_reported_as_that_session_missing(tmp_path):
    gap = "2026-11-19"
    result = coverage(tmp_path, sessions_payload(), history_lines([d for d in WINDOW if d != gap]))
    assert result["status"] == "INCOMPLETE"
    assert states(result)[gap] == "MISSING"
    assert result["counts"]["MISSING"] == 1


def test_rows_on_a_closure_are_non_session_not_missing(tmp_path):
    result = coverage(tmp_path, sessions_payload(), history_lines(WINDOW + ["2026-11-23"]))
    assert result["counts"]["MISSING"] == 0
    assert result["counts"]["NON_SESSION_OBSERVATION"] == 1
    assert {e["date"] for e in result["extra_observations"]} == {"2026-11-23"}


def test_identical_repeated_day_is_duplicate(tmp_path):
    day = WINDOW[-1]
    lines = history_lines(WINDOW) + history_lines([day])
    result = coverage(tmp_path, sessions_payload(), lines)
    assert states(result)[day] == "DUPLICATE"
    assert result["status"] == "INCOMPLETE"


def test_same_id_twice_with_other_content_is_conflict(tmp_path):
    day = WINDOW[-1]
    lines = history_lines(WINDOW) + [json.dumps(sector_row(day, "sector:a", score=99.0))]
    result = coverage(tmp_path, sessions_payload(), lines)
    assert states(result)[day] == "CONFLICT"


def test_one_row_per_id_is_one_observation_even_when_contents_differ():
    lines = [
        json.dumps(sector_row("2026-11-25", "sector:a", 1.0)),
        json.dumps(sector_row("2026-11-25", "sector:b", 2.0)),
    ]
    observations = sci.sector_day_observations(lines)
    assert len(observations) == 1
    assert observations[0]["row_count"] == 2


def test_row_after_as_of_is_future_observation(tmp_path):
    result = coverage(tmp_path, sessions_payload(), history_lines(WINDOW + ["2026-11-27"]))
    assert result["counts"]["FUTURE_OBSERVATION"] == 1
    assert result["status"] == "INCOMPLETE"


def test_invalid_rows_are_passed_on_not_skipped(tmp_path):
    lines = history_lines(WINDOW) + [
        "{not json",
        json.dumps({"as_of": "2026-13-01", "id": "sector:a", "kind": "SECTOR"}),
        json.dumps({"as_of": WINDOW[0], "id": "", "kind": "SECTOR"}),
        json.dumps({"as_of": WINDOW[0], "id": "theme:x", "kind": "THEME"}),  # not a sector row
    ]
    result = coverage(tmp_path, sessions_payload(), lines)
    assert result["counts"]["INVALID_OBSERVATION"] == 3
    assert result["counts"]["OBSERVED"] == 20


@pytest.mark.parametrize(
    ("payload", "problem"),
    [
        (None, sci.SESSIONS_FILE_MISSING),
        ("{broken", sci.SESSIONS_FILE_INVALID),
        (sessions_payload(schema="other"), sci.SESSIONS_FILE_INVALID),
        (sessions_payload(sessions=["2026-11-02", "2026-11-02"]), sci.SESSIONS_FILE_INVALID),
        (sessions_payload(sessions=["2026/11/02"]), sci.SESSIONS_FILE_INVALID),
        (sessions_payload(coverage_confirmed=False), sci.SESSIONS_NOT_CONFIRMED),
        (sessions_payload(coverage_confirmed="true"), sci.SESSIONS_NOT_CONFIRMED),
        (sessions_payload(range={"start": "2026-11-01", "end": "2026-11-20"},
                          sessions=weekday_sessions(date(2026, 11, 2), date(2026, 11, 20))),
         sci.AS_OF_OUT_OF_SESSIONS_RANGE),
        (sessions_payload(range={"start": "2026-11-10", "end": "2026-12-31"},
                          sessions=[d for d in SESSIONS if d >= "2026-11-10"]),
         sci.SESSIONS_WINDOW_SHORT),
    ],
)
def test_unusable_session_list_is_unknown_with_reason(tmp_path, payload, problem):
    result = coverage(tmp_path, payload, history_lines(WINDOW))
    assert result["status"] == "UNKNOWN"
    assert result["unknown_reason"] == "EXPECTED_SESSIONS_INVALID"
    assert result["input_problem"] == problem
    assert result["sessions"] == []


def test_missing_history_is_unknown_not_every_session_missing(tmp_path):
    result = coverage(tmp_path, sessions_payload(), None)
    assert result["status"] == "UNKNOWN"
    assert result["unknown_reason"] == "OBSERVATIONS_INVALID"
    assert result["input_problem"] == sci.HISTORY_FILE_MISSING


def test_coverage_is_keyed_by_the_dataset_source_name(tmp_path):
    sessions, history = write(tmp_path, sessions_payload(), history_lines(WINDOW))
    mapping = sci.build_coverage_by_source(as_of=AS_OF, sessions_path=sessions, history_path=history)
    assert list(mapping) == ["sector_rotation"]
    assert mapping["sector_rotation"]["as_of"] == AS_OF.isoformat()
    json.dumps(mapping, allow_nan=False)


def test_generator_attaches_coverage_only_with_repo_sector_rotation(tmp_path):
    sessions, history = write(tmp_path, sessions_payload(), history_lines(WINDOW))
    dataset = {"as_of": AS_OF.isoformat(), "source_status": []}
    gmd.attach_coverage_by_source(
        dataset, target_date=AS_OF, include_sector=True, sessions_path=sessions, history_path=history
    )
    assert dataset["coverage_by_source"]["sector_rotation"]["status"] == "COMPLETE"
    other = {"as_of": AS_OF.isoformat()}
    gmd.attach_coverage_by_source(other, target_date=AS_OF, include_sector=False)
    assert other["coverage_by_source"] == {}


def test_coverage_feeds_the_1117_read_model_for_the_sector_row(tmp_path):
    from scripts.cockpit_source_alignment import explain_source_alignment
    from scripts.cockpit_source_quality_read_model import build_source_quality_read_model

    gap = "2026-11-19"
    sessions, history = write(tmp_path, sessions_payload(), history_lines([d for d in WINDOW if d != gap]))
    dataset = {
        "as_of": AS_OF.isoformat(),
        "source_status": [{"name": "sector_rotation", "status": "OK", "as_of": WINDOW[-1]}],
    }
    gmd.attach_coverage_by_source(
        dataset, target_date=AS_OF, include_sector=True, sessions_path=sessions, history_path=history
    )
    model = build_source_quality_read_model(
        alignment=explain_source_alignment(dataset), coverage_by_source=dataset["coverage_by_source"]
    )
    (entry,) = model["sources"]
    assert entry["source"] == "sector_rotation"
    assert entry["coverage"]["state"] == "INCOMPLETE"
    assert entry["coverage"]["unobserved_sessions"] == [gap]
    assert "SESSION_UNOBSERVED" in entry["reasons"]
    assert "BASE_DATE_UNOBSERVED" not in entry["reasons"]
