"""#1090: 品質監視 — 生成時刻と元データ観測時刻の遅延を区別する（読み取り専用）。

データソースのスナップショットには、元データを観測した時刻（``observed_at``）と、
それを加工して出力を作った時刻（``generated_at``）の2つがある。生成が新しくても
観測が古ければ、中身は古いままである。この関数は2つを別々に保持し、

- 観測から生成までの遅延（日数・秒数）
- 同じ観測からの再生成（新しい観測としては数えない）
- 観測日で見た鮮度と、生成日で見た鮮度

を並べて返す。生成日で見ると期限内なのに観測日で見ると期限切れのものは
``masked_by_regeneration`` として示す。

鮮度の閾値はここで新しく決めない。既存の Morning provider
（``scripts/morning_dataset/providers``）の ``max_age_days`` 既定値を参照し、
provider と同じ比較（基準日との日数差が負なら未来、上限を超えれば STALE）を
観測日と生成日のそれぞれに当てる。参照できる閾値がないソースは ``UNKNOWN``。
参照するのは dataclass の既定値であり、実行時に provider へ渡された実効設定
ではない。出力では ``freshness_limit_basis = PROVIDER_DEFAULT`` と
``effective_limit_verified = False`` で区別する。

観測の前後は、精度が揃うときだけ決める。日付だけの観測（取引日）と時刻付きの
観測が同じ JST 日にあるときは前後が分からないので、``OBSERVATION_ORDER_UNKNOWN``
とし、後退・更新とは判定しない。

件数は「入力に現れた件数」（``observed_*``）と、生成順・観測順が確定している
ときだけ出す「確定件数」（``observation_count`` / ``generation_count`` /
``regeneration_count``）に分ける。順序が確定しないときの確定件数は ``None``。

入力は呼び出し側が渡す合成済みの記録だけで、ファイル・ネットワークは読まない。
入力は書き換えない。判定に使えない値は推測せず、UNKNOWN と理由で返す。

担当: 🪐ソラ（SORA_SCHEDULED）
"""
from __future__ import annotations

import copy
import dataclasses
import functools
from datetime import date, datetime, timedelta, timezone
import re
from typing import Any, Iterable, Mapping

JST = timezone(timedelta(hours=9), "JST")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})$"
)

FRESHNESS_OK = "OK"
FRESHNESS_STALE = "STALE"
FRESHNESS_FUTURE = "FUTURE"
FRESHNESS_UNKNOWN = "UNKNOWN"

# The limit is the dataclass default of an existing provider, not a verified
# effective runtime setting.
LIMIT_BASIS_PROVIDER_DEFAULT = "PROVIDER_DEFAULT"

_PROVIDER_MODULES = ("candidates", "candidate_selector", "capital", "portfolio", "watchlist", "events")


@dataclasses.dataclass(frozen=True)
class _Moment:
    """A parsed timestamp. ``instant`` is None for a date-only value."""

    jst_date: date
    instant: datetime | None
    text: str


def _parse_moment(value: Any, *, allow_date: bool) -> tuple[_Moment | None, str | None]:
    """Return (moment, problem). problem is ``MISSING`` / ``INVALID`` / None."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "MISSING"
    if not isinstance(value, str):
        return None, "INVALID"
    if allow_date and _DATE_RE.fullmatch(value):
        try:
            return _Moment(date.fromisoformat(value), None, value), None
        except ValueError:
            return None, "INVALID"
    if not _DATETIME_RE.fullmatch(value):
        return None, "INVALID"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None, "INVALID"
    if parsed.tzinfo is None:  # pragma: no cover - the pattern already requires an offset
        return None, "INVALID"
    try:
        instant = parsed.astimezone(timezone.utc)
        jst_date = parsed.astimezone(JST).date()
    except (OverflowError, ValueError):  # year-1 / year-9999 cannot be shifted
        return None, "INVALID"
    return _Moment(jst_date, instant, value), None


def _strict_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def existing_freshness_limits() -> dict[str, dict[str, Any]]:
    """Read ``max_age_days`` defaults from the existing Morning providers.

    Returns ``{source_name: {"max_age_days": int | None, "conflict": bool,
    "references": [...], "basis": "PROVIDER_DEFAULT",
    "effective_limit_verified": False}}``. The values are dataclass defaults,
    not the limit a caller may have passed to a provider at run time. When two providers share a source name with
    different limits, ``conflict`` is true and the limit is ``None`` (ambiguous,
    never guessed). The table is read once per process; callers get a copy.
    """

    return copy.deepcopy(_load_freshness_limits())


@functools.lru_cache(maxsize=1)
def _load_freshness_limits() -> dict[str, dict[str, Any]]:
    import importlib

    found: dict[str, dict[str, Any]] = {}
    for module_name in _PROVIDER_MODULES:
        try:
            module = importlib.import_module(f"scripts.morning_dataset.providers.{module_name}")
        except Exception:  # pragma: no cover - a broken provider just yields no limit
            continue
        for attr, obj in sorted(vars(module).items()):
            if not (isinstance(obj, type) and dataclasses.is_dataclass(obj) and obj.__module__ == module.__name__):
                continue
            defaults = {f.name: f.default for f in dataclasses.fields(obj)}
            name, limit = defaults.get("name"), defaults.get("max_age_days")
            if not isinstance(name, str) or isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                continue
            entry = found.setdefault(name, {"values": set(), "references": []})
            entry["values"].add(limit)
            entry["references"].append(f"scripts/morning_dataset/providers/{module_name}.py:{attr}.max_age_days")
    return {
        name: {
            "max_age_days": next(iter(entry["values"])) if len(entry["values"]) == 1 else None,
            "conflict": len(entry["values"]) > 1,
            "references": sorted(entry["references"]),
            "basis": LIMIT_BASIS_PROVIDER_DEFAULT,
            "effective_limit_verified": False,
        }
        for name, entry in found.items()
    }


def _freshness(age_days: int | None, limit: int | None) -> str:
    if age_days is None:
        return FRESHNESS_UNKNOWN
    if age_days < 0:
        return FRESHNESS_FUTURE
    if limit is None:
        return FRESHNESS_UNKNOWN
    return FRESHNESS_STALE if age_days > limit else FRESHNESS_OK


def _record_list(records: Any) -> list[Any] | None:
    if isinstance(records, (str, bytes, Mapping)) or records is None:
        return None
    try:
        return list(records)
    except TypeError:
        return None


def analyze_generation_lag(
    records: Iterable[Any],
    *,
    as_of: Any,
) -> dict[str, Any]:
    """Compare generation and observation time per source.

    ``records``: iterable of mappings with ``source`` (str), ``observed_at``
    (timezone-aware ISO date-time, or ``YYYY-MM-DD`` session date) and
    ``generated_at`` (timezone-aware ISO date-time). ``as_of`` is the strict
    ``YYYY-MM-DD`` evaluation day (JST). Limits always come from
    :func:`existing_freshness_limits`; callers cannot supply a new threshold.
    """

    evaluation_day = _strict_date(as_of)
    raw_records = _record_list(records)
    result: dict[str, Any] = {
        "as_of": evaluation_day.isoformat() if evaluation_day else None,
        "as_of_valid": evaluation_day is not None,
        "read_only": True,
        "freshness_limit_basis": LIMIT_BASIS_PROVIDER_DEFAULT,
        "effective_limit_verified": False,
        "input_valid": raw_records is not None,
        "invalid_records": [],
        "sources": [],
        "summary": {},
    }
    if raw_records is None:
        result["summary"] = _summary([])
        return result

    limit_table = _load_freshness_limits()  # read-only use; never mutated here
    grouped: dict[str, list[dict[str, Any]]] = {}
    for index, raw in enumerate(raw_records):
        if not isinstance(raw, Mapping):
            result["invalid_records"].append({"index": index, "reason": "RECORD_NOT_OBJECT"})
            continue
        source = raw.get("source")
        if not isinstance(source, str) or not source.strip():
            result["invalid_records"].append({"index": index, "reason": "SOURCE_MISSING"})
            continue
        observed, observed_problem = _parse_moment(raw.get("observed_at"), allow_date=True)
        generated, generated_problem = _parse_moment(raw.get("generated_at"), allow_date=False)
        grouped.setdefault(source.strip(), []).append(
            {
                "index": index,
                "observed": observed,
                "observed_problem": observed_problem,
                "generated": generated,
                "generated_problem": generated_problem,
            }
        )

    for source in sorted(grouped):
        result["sources"].append(_analyze_source(source, grouped[source], evaluation_day, limit_table))
    result["summary"] = _summary(result["sources"])
    return result


def _observed_key(moment: _Moment) -> tuple[date, datetime | None]:
    return (moment.jst_date, moment.instant)


def _compare_observed(a: _Moment, b: _Moment) -> int | None:
    """Return -1 / 0 / 1, or None when the order cannot be known.

    Two date-times compare by instant and two session dates by day. A session
    date and a date-time on the same JST day have no known order: the session
    day carries no time, so neither is assumed older.
    """

    if a.instant is not None and b.instant is not None:
        return (a.instant > b.instant) - (a.instant < b.instant)
    if a.jst_date != b.jst_date:
        return 1 if a.jst_date > b.jst_date else -1
    if a.instant is None and b.instant is None:
        return 0
    return None


def _analyze_source(
    source: str,
    entries: list[dict[str, Any]],
    evaluation_day: date | None,
    limit_table: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    issues: set[str] = set()
    limit_entry = limit_table.get(source) if isinstance(limit_table, Mapping) else None
    limit = limit_entry.get("max_age_days") if isinstance(limit_entry, Mapping) else None
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        limit = None
    references = list(limit_entry.get("references", [])) if isinstance(limit_entry, Mapping) else []
    if isinstance(limit_entry, Mapping) and limit_entry.get("conflict") is True:
        issues.add("FRESHNESS_LIMIT_CONFLICT")
    elif limit is None:
        issues.add("FRESHNESS_LIMIT_UNKNOWN")

    for entry in entries:
        if entry["observed_problem"]:
            issues.add(f"OBSERVED_AT_{entry['observed_problem']}")
        if entry["generated_problem"]:
            issues.add(f"GENERATED_AT_{entry['generated_problem']}")

    # Exact duplicates (same observation and generation) collapse to one.
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for entry in entries:
        if entry["generated"] is None:
            continue
        key = (
            entry["generated"].instant,
            _observed_key(entry["observed"]) if entry["observed"] else ("?", entry["observed_problem"]),
        )
        if key in unique:
            issues.add("DUPLICATE_RECORD")
            continue
        unique[key] = entry
    timed = sorted(unique.values(), key=lambda e: (e["generated"].instant, e["index"]))

    by_generation: dict[datetime, set[Any]] = {}
    for entry in timed:
        observed_key = _observed_key(entry["observed"]) if entry["observed"] else None
        by_generation.setdefault(entry["generated"].instant, set()).add(observed_key)
    conflict = any(len(keys) > 1 for keys in by_generation.values())
    if conflict:
        issues.add("GENERATION_CONFLICT")

    # Walk generations in order: a repeated observation is a regeneration, an
    # older observation after a newer one is a regression.
    seen_observations: set[Any] = set()
    newest_observed: _Moment | None = None
    observation_order_known = True
    repeat_count = 0
    for entry in timed:
        observed = entry["observed"]
        if observed is None:
            continue
        if (observed.instant is not None and observed.instant > entry["generated"].instant) or (
            observed.instant is None and observed.jst_date > entry["generated"].jst_date
        ):
            # A contradictory pair is reported but never counted as an observation.
            issues.add("GENERATED_BEFORE_OBSERVATION")
            continue
        key = _observed_key(observed)
        if key in seen_observations:
            repeat_count += 1
        seen_observations.add(key)
        if newest_observed is None:
            newest_observed = observed
            continue
        order = _compare_observed(observed, newest_observed)
        if order is None:
            # Mixed precision on the same day: neither newer nor a regression.
            issues.add("OBSERVATION_ORDER_UNKNOWN")
            observation_order_known = False
        elif order < 0:
            issues.add("OBSERVATION_REGRESSED")
        elif order > 0:
            newest_observed = observed

    latest = timed[-1] if timed else None
    latest_generated: _Moment | None = latest["generated"] if latest else None
    latest_observed: _Moment | None = latest["observed"] if latest else None
    ordering_known = "GENERATED_AT_INVALID" not in issues and "GENERATED_AT_MISSING" not in issues and not conflict
    counts_confirmed = ordering_known and observation_order_known
    if latest is not None and latest_observed is None:
        issues.add("LATEST_OBSERVATION_UNKNOWN")

    lag_days: int | None = None
    lag_seconds: int | None = None
    contradictory_latest = False
    if latest_generated is not None and latest_observed is not None:
        if latest_observed.instant is not None:
            delta = latest_generated.instant - latest_observed.instant
            contradictory_latest = delta < timedelta(0)
            if not contradictory_latest:
                lag_seconds = int(delta.total_seconds())
        else:
            contradictory_latest = latest_observed.jst_date > latest_generated.jst_date
        if not contradictory_latest:
            lag_days = (latest_generated.jst_date - latest_observed.jst_date).days

    observation_known = ordering_known and latest_observed is not None and not contradictory_latest
    observation_age = (
        (evaluation_day - latest_observed.jst_date).days
        if evaluation_day is not None and observation_known
        else None
    )
    generation_age = (
        (evaluation_day - latest_generated.jst_date).days
        if evaluation_day is not None and ordering_known and latest_generated is not None
        else None
    )
    observation_freshness = _freshness(observation_age, limit)
    generation_freshness = _freshness(generation_age, limit)
    if evaluation_day is None:
        issues.add("AS_OF_INVALID")
    masked = generation_freshness == FRESHNESS_OK and observation_freshness == FRESHNESS_STALE

    return {
        "source": source,
        "record_count": len(entries),
        "freshness_limit_days": limit,
        "freshness_limit_basis": LIMIT_BASIS_PROVIDER_DEFAULT if limit is not None else None,
        "effective_limit_verified": False,
        "freshness_limit_references": references,
        "latest_generated_at": latest_generated.text if latest_generated and ordering_known else None,
        "latest_observed_at": latest_observed.text if latest_observed and observation_known else None,
        "newest_observed_at": (
            newest_observed.text if newest_observed and ordering_known and observation_order_known else None
        ),
        # Counts seen in the input, regardless of order.
        "observed_observation_count": len(seen_observations),
        "observed_generation_count": len(by_generation),
        "observed_repeat_count": repeat_count,
        # Counts that depend on a known generation / observation order.
        "counts_confirmed": counts_confirmed,
        "observation_count": len(seen_observations) if counts_confirmed else None,
        "generation_count": len(by_generation) if counts_confirmed else None,
        "regeneration_count": repeat_count if counts_confirmed else None,
        "lag_days": lag_days if ordering_known else None,
        "lag_seconds": lag_seconds if ordering_known else None,
        "observation_age_days": observation_age,
        "generation_age_days": generation_age,
        "observation_freshness": observation_freshness,
        "generation_freshness": generation_freshness,
        "masked_by_regeneration": masked,
        "issues": sorted(issues),
    }


def _summary(sources: list[dict[str, Any]]) -> dict[str, Any]:
    def names(predicate) -> list[str]:
        return [s["source"] for s in sources if predicate(s)]

    return {
        "source_count": len(sources),
        "observation_stale": names(lambda s: s["observation_freshness"] == FRESHNESS_STALE),
        "observation_unknown": names(lambda s: s["observation_freshness"] == FRESHNESS_UNKNOWN),
        "masked_by_regeneration": names(lambda s: s["masked_by_regeneration"]),
        "regenerated_without_new_observation": names(lambda s: (s["regeneration_count"] or 0) > 0),
        "counts_unconfirmed": names(lambda s: not s["counts_confirmed"]),
        "with_issues": names(lambda s: bool(s["issues"])),
    }
