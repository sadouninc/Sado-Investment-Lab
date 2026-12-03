from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re

from .base import ProviderResult

SECTION_AS_OF_RE = re.compile(r"^>\s*as_of:\s*(20\d{2}-\d{2}-\d{2})\s*$", re.IGNORECASE)
SECTION_AS_OF_PREFIX_RE = re.compile(r"^>\s*as_of:\s*(.*?)\s*$", re.IGNORECASE)
HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
BULLET_RE = re.compile(r"^[-*]\s+(.+?)\s*$")


@dataclass
class WatchlistProvider:
    path: Path = Path("Current_Status.md")
    max_age_days: int = 3
    today: date | None = None
    name: str = "watchlist"

    def collect(self) -> ProviderResult:
        try:
            exists = self.path.is_file()
        except OSError:
            exists = False
        if not exists:
            return ProviderResult.unavailable(self.name, reason="canonical watchlist source not found", source_reference=str(self.path))
        try:
            text = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return ProviderResult.unavailable(
                self.name,
                status="MISSING",
                source_reference=str(self.path),
                reason="canonical watchlist source could not be read as UTF-8",
            )
        lines = self._section_lines(text, "current focus")
        as_of_lines = [m.group(1) for line in lines if (m := SECTION_AS_OF_PREFIX_RE.match(line))]
        section_date = as_of_lines[0] if len(as_of_lines) == 1 else None
        date_reason = None
        if len(as_of_lines) > 1:
            date_reason = "Current Focus section has duplicate or conflicting as_of dates"
        elif len(as_of_lines) == 1 and not SECTION_AS_OF_RE.match(f"> as_of: {section_date}"):
            date_reason = "Current Focus section has an invalid as_of date"
        elif section_date is not None:
            try:
                datetime.strptime(section_date, "%Y-%m-%d")
            except ValueError:
                date_reason = "Current Focus section has an invalid as_of calendar date"
                section_date = None
        as_of = section_date
        if not lines:
            return ProviderResult.unavailable(self.name, status="MISSING", as_of=as_of, source_reference=str(self.path), reason="Current Focus section contains no active watch items")

        items = []
        malformed = 0
        for line in lines:
            if not line.strip() or line.startswith(">"):
                continue
            match = BULLET_RE.match(line)
            if not match:
                malformed += 1
                continue
            value = match.group(1).strip()
            if value:
                items.append({"text": value, "security_code": None, "name": None, "theme": None, "reason": value, "priority": None})
        if not items:
            return ProviderResult.unavailable(self.name, status="MISSING", as_of=as_of, source_reference=str(self.path), reason="Current Focus section could not be parsed into watch items")
        payload = {"items": items}
        if date_reason is not None:
            return ProviderResult.unavailable(self.name, status="PARTIAL", source_reference=str(self.path), reason=date_reason, data=payload)
        if as_of is None:
            return ProviderResult.unavailable(self.name, status="PARTIAL", source_reference=str(self.path), reason="watchlist parsed but section has no freshness date", data=payload)
        age = (self.today or date.today()) - datetime.strptime(as_of, "%Y-%m-%d").date()
        if age.days < 0:
            return ProviderResult.unavailable(self.name, status="PARTIAL", as_of=as_of, source_reference=str(self.path), reason="watchlist as_of date is in the future", data=payload)
        if malformed:
            return ProviderResult.unavailable(self.name, status="PARTIAL", as_of=as_of, source_reference=str(self.path), reason=f"{malformed} Current Focus line(s) were not parseable", data=payload)
        if age.days > self.max_age_days:
            return ProviderResult.stale_by_age(self.name, age_days=age.days, freshness_limit_days=self.max_age_days, as_of=as_of, source_reference=str(self.path), reason=f"watchlist snapshot is {age.days} days old (freshness limit {self.max_age_days})", data=payload)
        return ProviderResult.ok(self.name, payload, as_of=as_of, source_reference=str(self.path))

    @staticmethod
    def _section_lines(text: str, target: str) -> list[str]:
        in_section = False
        found = False
        result = []
        for line in text.splitlines():
            heading = HEADING_RE.match(line)
            if heading:
                if in_section:
                    break
                in_section = heading.group(1).strip().lower() == target
                found = found or in_section
                continue
            if in_section:
                result.append(line)
        return result if found else []



# --- #1244: watchlist derived from holdings, margin positions and morning candidates ----------

JST = timezone(timedelta(hours=9))
REASON_HOLDING = "HOLDING"
REASON_MARGIN = "MARGIN"
REASON_CANDIDATE = "CANDIDATE"
REASON_OWNER_PICK = "OWNER_PICK"
# Candidate rows that only come from the hand-written Current_Status.md sections are not used:
# the point of #1244 is to stop depending on that hand-maintained list.
HAND_WRITTEN_CANDIDATE_SOURCES = frozenset({"PORTFOLIO", "WATCHLIST"})


@dataclass
class DerivedWatchlistProvider:
    """Morning watchlist assembled from published holdings and the morning candidates (#1244).

    Rows = holdings ∪ margin positions ∪ candidates (Owner Picks included). A security that
    appears in several inputs is one row with several reasons. Only codes, names and share
    quantities are published; no prices, amounts, P&L or cash.
    """

    holdings_path: Path = Path("data/portfolio/current.json")
    margin_path: Path = Path("data/portfolio/margin-positions.json")
    candidates_path: Path = Path("data/generated/public/candidate-selector.json")
    candidate_limit: int = 10
    max_age_days: int = 3
    today: date | None = None
    name: str = "watchlist"

    def collect(self) -> ProviderResult:
        # Merge order is the display order (Home shows the first rows): Owner Picks and candidates in
        # Candidate Selector rank order, then margin positions, then cash holdings. No new ranking.
        inputs = {
            "candidates": (self.candidates_path, lambda raw: _candidate_rows(raw, self.candidate_limit)),
            "margin_positions": (self.margin_path, _margin_rows),
            "holdings": (self.holdings_path, _holdings_rows),
        }
        rows: dict[str, dict] = {}
        input_as_of: dict[str, str] = {}
        problems: dict[str, str] = {}
        for input_name, (path, extract) in inputs.items():
            raw, as_of, problem = _load_input(path)
            if problem is None:
                try:
                    extracted = extract(raw)
                except (TypeError, ValueError, AttributeError) as exc:
                    problem = f"unexpected structure ({exc.__class__.__name__})"
                else:
                    input_as_of[input_name] = as_of
                    for row in extracted:
                        _merge(rows, row, as_of)
            if problem is not None:
                problems[input_name] = problem

        reference = ", ".join(str(path) for path, _ in inputs.values())
        if not input_as_of:
            reason = "; ".join(f"{k}: {v}" for k, v in problems.items())
            return ProviderResult.unavailable(self.name, status="MISSING", source_reference=reference,
                                              reason=f"no watchlist input is available ({reason})")

        items = [_with_display_text(item) for item in rows.values()]
        payload = {"items": items, "inputs": {k: {"as_of": v} for k, v in input_as_of.items()},
                   "derivation": "holdings ∪ margin_positions ∪ candidates (#1244)"}
        oldest = min(input_as_of.values())
        today = self.today or datetime.now(JST).date()
        ages = {k: (today - date.fromisoformat(v)).days for k, v in input_as_of.items()}
        old = {k: d for k, d in ages.items() if d > self.max_age_days}
        notes = [f"{k} unavailable ({v})" for k, v in problems.items()]
        notes += [f"{k} is dated in the future ({input_as_of[k]})" for k, d in ages.items() if d < 0]
        if old:
            notes.append("old input(s): " + ", ".join(f"{k} {input_as_of[k]} ({d} days)" for k, d in old.items()))
        if not items:
            notes.append("no watch items could be derived from the available inputs")

        if problems or not items or any(d < 0 for d in ages.values()):
            return ProviderResult.unavailable(self.name, status="PARTIAL", as_of=oldest, source_reference=reference,
                                              reason="; ".join(notes), data=payload)
        age = ages[min(input_as_of, key=lambda k: input_as_of[k])]
        if old:
            return ProviderResult.stale_by_age(
                self.name, age_days=age, freshness_limit_days=self.max_age_days, as_of=oldest,
                source_reference=reference,
                reason=f"watchlist input is {age} days old (freshness limit {self.max_age_days}); " + "; ".join(notes),
                data=payload)
        return ProviderResult.ok(self.name, payload, as_of=oldest, source_reference=reference)


def _load_input(path: Path) -> tuple[dict | None, str | None, str | None]:
    try:
        if not path.is_file():
            return None, None, "not found"
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None, None, "could not be read as JSON"
    if not isinstance(raw, dict):
        return None, None, "is not a JSON object"
    as_of = _observation_date(raw)
    if as_of is None:
        return None, None, "has no valid observation date"
    return raw, as_of, None


def _observation_date(raw: dict) -> str | None:
    """`as_of` (YYYY-MM-DD) or, for broker observations, the JST date of `observed_at`."""
    value = raw.get("as_of")
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()).isoformat() if len(value.strip()) == 10 else None
        except ValueError:
            return None
    value = raw.get("observed_at")
    if isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if moment.tzinfo is None:
            return None
        return moment.astimezone(JST).date().isoformat()
    return None


def _code(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _quantity(value) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _holdings_rows(raw: dict) -> list[dict]:
    positions = raw.get("positions")
    if not isinstance(positions, list):
        raise TypeError("positions is not a list")
    rows = []
    for position in positions:
        # Cash (現物) holdings only; margin positions come from the dedicated margin snapshot.
        if not isinstance(position, dict) or position.get("position_type") != "cash":
            continue
        code = _code(position.get("security_code"))
        if code:
            rows.append({"security_code": code, "name": _code(position.get("security_name")),
                         "reason": REASON_HOLDING, "detail": {"quantity": _quantity(position.get("quantity"))}})
    return rows


def _margin_rows(raw: dict) -> list[dict]:
    positions = raw.get("positions")
    if not isinstance(positions, list):
        raise TypeError("positions is not a list")
    rows = []
    for position in positions:
        code = _code(position.get("security_code")) if isinstance(position, dict) else None
        if code:
            side = position.get("side") if position.get("side") in ("BUY", "SELL") else None
            rows.append({"security_code": code, "name": _code(position.get("security_name")),
                         "reason": REASON_MARGIN,
                         "detail": {"side": side, "quantity": _quantity(position.get("quantity"))}})
    return rows


def _candidate_rows(raw: dict, limit: int) -> list[dict]:
    rows = []
    for pick in raw.get("owner_picks") or []:
        code = _code(pick.get("security_code")) if isinstance(pick, dict) else None
        if code:
            rows.append({"security_code": code, "name": _code(pick.get("company_name")),
                         "reason": REASON_OWNER_PICK, "detail": {}})
    ranked = raw.get("ranked_candidates")
    if ranked is None:
        ranked = raw.get("candidates")
    if not isinstance(ranked, list):
        raise TypeError("ranked_candidates is not a list")
    taken = 0
    for row in ranked:
        if taken >= limit:
            break
        if not isinstance(row, dict):
            continue
        code = _code(row.get("security_code"))
        sources = row.get("candidate_sources")
        sources = {s for s in sources if isinstance(s, str)} if isinstance(sources, list) else set()
        if not code or (sources and sources <= HAND_WRITTEN_CANDIDATE_SOURCES):
            continue
        reason = REASON_OWNER_PICK if row.get("owner_pick") is True else REASON_CANDIDATE
        rows.append({"security_code": code, "name": _code(row.get("company_name")), "reason": reason, "detail": {}})
        if reason == REASON_CANDIDATE:  # Owner Picks never use up the candidate limit
            taken += 1
    return rows


REASON_LABELS = {REASON_OWNER_PICK: "オーナー指定（Owner Pick）", REASON_CANDIDATE: "注目候補", REASON_MARGIN: "信用建玉",
                 REASON_HOLDING: "保有"}
MARGIN_SIDE_LABELS = {"BUY": "買", "SELL": "売"}


def _with_display_text(item: dict) -> dict:
    """Add the `text` / `reason` fields the Home "今日見る" projection reads (enrich_home_focus.py)."""
    labels = []
    for reason in item["reasons"]:
        label = REASON_LABELS[reason]
        if reason == REASON_MARGIN:
            sides = [MARGIN_SIDE_LABELS[m["side"]] for m in item["margin"] if m.get("side") in MARGIN_SIDE_LABELS]
            label += f"（{'・'.join(dict.fromkeys(sides))}）" if sides else ""
        labels.append(label)
    text = f"{item['security_code']} {item['name']}" if item["name"] else item["security_code"]
    return {**item, "text": text, "reason": "・".join(labels)}


def _merge(rows: dict[str, dict], row: dict, as_of: str) -> None:
    code = row["security_code"]
    item = rows.setdefault(code, {"security_code": code, "name": None, "reasons": [], "as_of": {},
                                  "holding_quantity": None, "margin": []})
    if item["name"] is None and row["name"] and row["name"] != code:
        item["name"] = row["name"]
    reason = row["reason"]
    if reason not in item["reasons"]:
        item["reasons"].append(reason)
    # Each reason comes from a single input, so its date is fixed; keep the oldest if that ever changes.
    item["as_of"][reason] = min(item["as_of"].get(reason, as_of), as_of)
    if reason == REASON_HOLDING and row["detail"].get("quantity") is not None:
        item["holding_quantity"] = row["detail"]["quantity"]
    if reason == REASON_MARGIN:
        item["margin"].append({"side": row["detail"].get("side"), "quantity": row["detail"].get("quantity")})
