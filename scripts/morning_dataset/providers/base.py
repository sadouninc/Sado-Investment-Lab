from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from scripts.morning_dataset.schema import (
    REASON_CODE_AGE_EXCEEDS_LIMIT,
    STATUS_VALUES,
    freshness_field_errors,
)


@dataclass(frozen=True)
class ProviderResult:
    """Normalized result returned by a deterministic Morning Dataset provider."""

    name: str
    data: Any = None
    status: str = "MISSING"
    as_of: str | None = None
    source_reference: str | None = None
    reason: str | None = None
    # Structured freshness facts (#1051 slice C). Set only when the provider
    # judged STALE because days since as_of exceeded its limit; otherwise null.
    age_days: int | None = None
    freshness_limit_days: int | None = None
    reason_code: str | None = None

    def __post_init__(self) -> None:
        if self.status not in STATUS_VALUES:
            raise ValueError(f"Unsupported provider status: {self.status}")
        if self.status == "OK" and self.data is None:
            raise ValueError("OK provider result must contain data")
        if self.status != "OK" and not self.reason:
            raise ValueError(f"{self.status} provider result must include a reason")
        errors = freshness_field_errors({"name": self.name, "status": self.status, **self._freshness()})
        if errors:
            raise ValueError("; ".join(errors))

    @classmethod
    def ok(
        cls,
        name: str,
        data: Any,
        *,
        as_of: str | None = None,
        source_reference: str | None = None,
    ) -> "ProviderResult":
        return cls(
            name=name,
            data=data,
            status="OK",
            as_of=as_of,
            source_reference=source_reference,
        )

    @classmethod
    def unavailable(
        cls,
        name: str,
        *,
        status: str = "MISSING",
        as_of: str | None = None,
        source_reference: str | None = None,
        reason: str,
        data: Any = None,
    ) -> "ProviderResult":
        return cls(
            name=name,
            data=data,
            status=status,
            as_of=as_of,
            source_reference=source_reference,
            reason=reason,
        )

    @classmethod
    def stale_by_age(
        cls,
        name: str,
        *,
        age_days: int,
        freshness_limit_days: int,
        as_of: str | None = None,
        source_reference: str | None = None,
        reason: str,
        data: Any = None,
    ) -> "ProviderResult":
        """STALE because days since as_of exceeded the limit; keep the exact numbers used."""
        return cls(
            name=name,
            data=data,
            status="STALE",
            as_of=as_of,
            source_reference=source_reference,
            reason=reason,
            age_days=age_days,
            freshness_limit_days=freshness_limit_days,
            reason_code=REASON_CODE_AGE_EXCEEDS_LIMIT,
        )

    def _freshness(self) -> dict[str, Any]:
        return {
            "age_days": self.age_days,
            "freshness_limit_days": self.freshness_limit_days,
            "reason_code": self.reason_code,
        }

    def metadata(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "as_of": self.as_of,
            "source_reference": self.source_reference,
            "reason": self.reason,
            **self._freshness(),
        }


class MorningSourceProvider(Protocol):
    """Provider interface. Implementations must be deterministic and must not use AI."""

    name: str

    def collect(self) -> ProviderResult:
        ...
