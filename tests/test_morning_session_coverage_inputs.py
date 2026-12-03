"""#1143 slice B1: session coverage inputs for the Morning Dataset.

担当: 🪐ソラ（SORA_SCHEDULED）

Synthetic fixtures only: a small trading-session list (B0 shape) and sector
history lines. Nothing is fetched; repository data is not read.
"""
from __future__ import annotations

import json
import re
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


# --- #1143 slice A-1: per-theme coverage (theme_coverage_by_id) ----------------

THEME_IDS = ("theme:ai-dc", "theme:drone", "theme:robotics")


def theme_row(day: str, theme_id: str, state: str = "WARMING", **extra) -> dict:
    return {"as_of": day, "id": theme_id, "kind": "THEME", "state": state, **extra}


def theme_lines(days_by_theme: dict[str, list[str]]) -> list[str]:
    return [json.dumps(theme_row(day, tid)) for tid, days in days_by_theme.items() for day in days]


def theme_coverage(tmp_path: Path, payload, lines, as_of: date = AS_OF) -> dict:
    sessions, history = write(tmp_path, payload, lines)
    return sci.build_theme_coverage_by_id(as_of=as_of, sessions_path=sessions, history_path=history)


def test_theme_coverage_reports_only_the_theme_that_stopped(tmp_path):
    # (a) one of three themes misses days; the others stay COMPLETE (not merged away).
    gaps = {"2026-11-11", "2026-11-19"}
    lines = theme_lines(
        {
            "theme:ai-dc": list(WINDOW),
            "theme:drone": [d for d in WINDOW if d not in gaps],
            "theme:robotics": list(WINDOW),
        }
    )
    result = theme_coverage(tmp_path, sessions_payload(), lines)
    assert list(result) == sorted(THEME_IDS)
    assert result["theme:ai-dc"]["status"] == "COMPLETE"
    assert result["theme:robotics"]["status"] == "COMPLETE"
    drone = result["theme:drone"]
    assert drone["status"] == "INCOMPLETE"
    assert {s for s, st in states(drone).items() if st == "MISSING"} == gaps
    assert drone["counts"]["OBSERVED"] == 18
    assert drone["input_problem"] is None


def test_theme_with_old_history_only_is_all_missing(tmp_path):
    # The B2-A shape: last observation months before the window.
    lines = theme_lines({"theme:ai-dc": list(WINDOW), "theme:drone": ["2026-10-01"]})
    result = theme_coverage(tmp_path, sessions_payload(), lines)
    assert result["theme:drone"]["counts"]["MISSING"] == 20
    assert result["theme:drone"]["counts"]["OBSERVED"] == 0
    assert result["theme:drone"]["counts"]["OUT_OF_RANGE"] == 0  # before the window: outside this check


def test_theme_same_day_repeats_are_duplicate_or_conflict(tmp_path):
    # (b) same id twice on one day: identical -> DUPLICATE, different -> CONFLICT. Never dropped.
    day_dup, day_conf = WINDOW[-1], WINDOW[-2]
    lines = theme_lines({tid: list(WINDOW) for tid in THEME_IDS}) + [
        json.dumps(theme_row(day_dup, "theme:ai-dc")),
        json.dumps(theme_row(day_conf, "theme:drone", state="INFLOW")),
    ]
    result = theme_coverage(tmp_path, sessions_payload(), lines)
    assert states(result["theme:ai-dc"])[day_dup] == "DUPLICATE"
    assert states(result["theme:drone"])[day_conf] == "CONFLICT"
    assert result["theme:robotics"]["status"] == "COMPLETE"


def test_theme_closure_is_not_missing(tmp_path):
    # (c) 2026-11-23 is a closure in the list: never counted as a missing session.
    lines = theme_lines({"theme:ai-dc": list(WINDOW) + ["2026-11-23"]})
    result = theme_coverage(tmp_path, sessions_payload(), lines)["theme:ai-dc"]
    assert "2026-11-23" not in states(result)
    assert result["counts"]["MISSING"] == 0
    assert result["counts"]["NON_SESSION_OBSERVATION"] == 1


def test_theme_rows_without_theme_are_passed_to_every_theme(tmp_path):
    lines = theme_lines({tid: list(WINDOW) for tid in THEME_IDS[:2]}) + [
        "{not json",
        json.dumps({"as_of": WINDOW[0], "id": "", "kind": "THEME"}),
        json.dumps({"as_of": "2026-13-01", "id": "theme:ai-dc", "kind": "THEME"}),
        json.dumps({"as_of": WINDOW[0], "id": "sector:a", "kind": "SECTOR"}),  # other kind: skipped
    ]
    result = theme_coverage(tmp_path, sessions_payload(), lines)
    assert list(result) == ["theme:ai-dc", "theme:drone"]
    assert result["theme:ai-dc"]["counts"]["INVALID_OBSERVATION"] == 3
    assert result["theme:drone"]["counts"]["INVALID_OBSERVATION"] == 2
    assert result["theme:drone"]["counts"]["OBSERVED"] == 20


def test_theme_row_without_kind_counts_as_theme(tmp_path):
    lines = [json.dumps({"as_of": d, "id": "theme:ai-dc", "state": "COLD"}) for d in WINDOW]
    result = theme_coverage(tmp_path, sessions_payload(), lines)
    assert result["theme:ai-dc"]["status"] == "COMPLETE"


@pytest.mark.parametrize(
    ("payload", "problem"),
    [
        (None, sci.SESSIONS_FILE_MISSING),
        ("{broken", sci.SESSIONS_FILE_INVALID),
        (sessions_payload(coverage_confirmed=False), sci.SESSIONS_NOT_CONFIRMED),
        (sessions_payload(coverage_confirmed=None), sci.SESSIONS_NOT_CONFIRMED),
    ],
)
def test_theme_coverage_unusable_session_list_is_unknown_per_theme(tmp_path, payload, problem):
    # (d) B0 missing / broken / not confirmed: every theme UNKNOWN with the reason.
    result = theme_coverage(tmp_path, payload, theme_lines({tid: list(WINDOW) for tid in THEME_IDS}))
    assert list(result) == sorted(THEME_IDS)
    for entry in result.values():
        assert entry["status"] == "UNKNOWN"
        assert entry["unknown_reason"] == "EXPECTED_SESSIONS_INVALID"
        assert entry["input_problem"] == problem
        assert entry["sessions"] == []


def test_theme_coverage_missing_history_is_one_unknown_entry(tmp_path):
    # (d) history missing: a whole-history UNKNOWN entry, never an empty mapping.
    result = theme_coverage(tmp_path, sessions_payload(), None)
    assert list(result) == [sci.THEME_COVERAGE_ALL_THEMES]
    entry = result[sci.THEME_COVERAGE_ALL_THEMES]
    assert entry["status"] == "UNKNOWN"
    assert entry["unknown_reason"] == "OBSERVATIONS_INVALID"
    assert entry["input_problem"] == sci.HISTORY_FILE_MISSING


def test_theme_coverage_unreadable_history_is_one_unknown_entry(tmp_path):
    sessions, history = write(tmp_path, sessions_payload(), None)
    history.write_bytes(b"\xff\xfe\xfa")
    result = sci.build_theme_coverage_by_id(as_of=AS_OF, sessions_path=sessions, history_path=history)
    assert result[sci.THEME_COVERAGE_ALL_THEMES]["input_problem"] == sci.HISTORY_FILE_UNREADABLE


def test_theme_coverage_missing_history_and_sessions_is_unknown(tmp_path):
    result = theme_coverage(tmp_path, None, None)
    entry = result[sci.THEME_COVERAGE_ALL_THEMES]
    assert entry["status"] == "UNKNOWN"
    assert entry["input_problem"] == sci.SESSIONS_FILE_MISSING


def test_theme_coverage_history_without_theme_rows_is_not_empty(tmp_path):
    lines = [json.dumps(sector_row(d, "sector:a")) for d in WINDOW]
    result = theme_coverage(tmp_path, sessions_payload(), lines)
    assert list(result) == [sci.THEME_COVERAGE_ALL_THEMES]
    assert result[sci.THEME_COVERAGE_ALL_THEMES]["counts"]["MISSING"] == 20


def test_generator_attaches_theme_coverage_only_with_repo_sector_rotation(tmp_path):
    sessions, history = write(tmp_path, sessions_payload(), theme_lines({"theme:ai-dc": list(WINDOW)}))
    dataset = {"as_of": AS_OF.isoformat(), "source_status": []}
    gmd.attach_theme_coverage_by_id(
        dataset, target_date=AS_OF, include_sector=True, sessions_path=sessions, history_path=history
    )
    assert dataset["theme_coverage_by_id"]["theme:ai-dc"]["status"] == "COMPLETE"
    assert "coverage_by_source" not in dataset  # never mixed into the Home-facing mapping
    json.dumps(dataset, allow_nan=False)
    other = {"as_of": AS_OF.isoformat()}
    gmd.attach_theme_coverage_by_id(other, target_date=AS_OF, include_sector=False)
    assert other["theme_coverage_by_id"] == {}


def test_sector_coverage_is_unchanged_by_theme_coverage(tmp_path):
    sector_lines = history_lines([d for d in WINDOW if d != "2026-11-19"])
    sessions, history = write(tmp_path, sessions_payload(), sector_lines)
    theme_history = tmp_path / "history.jsonl"
    theme_history.write_text("\n".join(theme_lines({"theme:drone": ["2026-10-01"]})) + "\n", encoding="utf-8")
    dataset = {"as_of": AS_OF.isoformat()}
    gmd.attach_coverage_by_source(
        dataset, target_date=AS_OF, include_sector=True, sessions_path=sessions, history_path=history
    )
    before = json.loads(json.dumps(dataset["coverage_by_source"]))
    gmd.attach_theme_coverage_by_id(
        dataset, target_date=AS_OF, include_sector=True, sessions_path=sessions, history_path=theme_history
    )
    assert dataset["coverage_by_source"] == before
    assert list(dataset["coverage_by_source"]) == ["sector_rotation"]


def _home_source_rows(html: str) -> list[str]:
    """The source summary chips and source rows of the Home freshness card."""
    return re.findall(r'<ul class="home-freshness-(?:summary|sources)".*?</ul>', html, flags=re.S)


def test_home_theme_coverage_adds_rows_without_changing_source_rows(tmp_path):
    """#1286 (A-2b) shows theme rows; the A-1 invariant kept: source rows never change.

    Replaces A-1's ``test_home_does_not_read_theme_coverage`` (🎐リン #1286 comment
    7368171446). Both (a) the old invalid input and (b) a #1066-format INCOMPLETE
    entry leave the sector_rotation / market rows identical to the plain render.
    """
    import importlib.util
    import sys

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "enrich_home_today_a1", root / ".github" / "pages" / "enrich_home_today.py"
    )
    assert spec and spec.loader
    home = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = home
    spec.loader.exec_module(home)

    # Synthetic dataset (this file reads no repository data): a sector row with B1 coverage.
    sessions, history = write(tmp_path, sessions_payload(), history_lines(WINDOW))
    dataset = {
        "as_of": AS_OF.isoformat(),
        "generated_at": "2026-11-25T23:47:33+00:00",
        "source_status": [
            {"name": "sector_rotation", "status": "OK", "as_of": WINDOW[-1], "reason": None},
            {"name": "market", "status": "PARTIAL", "as_of": WINDOW[-1], "reason": "fixture"},
        ],
    }
    gmd.attach_coverage_by_source(
        dataset, target_date=AS_OF, include_sector=True, sessions_path=sessions, history_path=history
    )
    text = "before\n" + home.STATUS_SECTION_START + "\nold\n" + home.STATUS_SECTION_END + "\nafter\n"
    expected_as_of = AS_OF
    plain = home.enrich_text(text, dataset, expected_as_of=expected_as_of)
    assert home.STATUS_SECTION_START in plain and "\nold\n" not in plain  # the section was rendered
    plain_rows = _home_source_rows(plain)
    assert len(plain_rows) >= 2 and any("sector_rotation" in row for row in plain_rows)
    assert any("market" in row for row in plain_rows)

    # (a) the old invalid input: INCOMPLETE without a session list -> a 未確認 theme row.
    invalid = dict(dataset)
    invalid["theme_coverage_by_id"] = {
        "theme:drone": {"status": "INCOMPLETE", "counts": {"MISSING": 20}, "sessions": []},
    }
    rendered = home.enrich_text(text, invalid, expected_as_of=expected_as_of)
    assert rendered != plain
    assert _home_source_rows(rendered) == plain_rows
    (themes,) = re.findall(r'<ul class="home-freshness-themes".*?</ul>', rendered, flags=re.S)
    assert "theme:drone" in themes and "未確認" in themes
    assert "欠けた営業日" not in themes

    # (b) a #1066-format INCOMPLETE entry (built by A-1) -> the missing session is shown.
    gap = "2026-11-19"
    theme_dir = tmp_path / "theme"
    theme_dir.mkdir()
    theme_sessions, theme_history = write(
        theme_dir, sessions_payload(), theme_lines({"theme:drone": [d for d in WINDOW if d != gap]})
    )
    incomplete = dict(dataset)
    gmd.attach_theme_coverage_by_id(
        incomplete,
        target_date=AS_OF,
        include_sector=True,
        sessions_path=theme_sessions,
        history_path=theme_history,
    )
    assert incomplete["theme_coverage_by_id"]["theme:drone"]["status"] == "INCOMPLETE"
    assert incomplete["coverage_by_source"] == dataset["coverage_by_source"]
    rendered = home.enrich_text(text, incomplete, expected_as_of=expected_as_of)
    assert rendered != plain
    assert _home_source_rows(rendered) == plain_rows
    (themes,) = re.findall(r'<ul class="home-freshness-themes".*?</ul>', rendered, flags=re.S)
    assert "theme:drone" in themes and "欠けた営業日" in themes
    assert gap in rendered  # listed in full in the disclosure
