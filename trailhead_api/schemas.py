"""Wire shapes, exactly as Trailhead — API Contract §1 defines them.

Timestamps are typed as `str` rather than `datetime` on purpose: the contract
requires a `Z` suffix, and Pydantic's default datetime serialisation emits
`+00:00`. Formatting happens in `iso_z` so there is one place that decides.
"""

from datetime import datetime

from pydantic import BaseModel

from .freshness import is_stale, iso_z
from .models import Condition, Trail

# The contract's literal for a trail that has never been derived. Not a
# fallback and not an error: `unknown` is a legitimate answer.
NEVER_DERIVED_REASON = "no observations yet"


class ConditionOut(BaseModel):
    status: str
    reason: str
    derived_at: str | None
    stale: bool


class TrailOut(BaseModel):
    id: str
    name: str
    surface: str
    elevation_m: int
    condition: ConditionOut


class TrailListOut(BaseModel):
    trails: list[TrailOut]


def condition_out(condition: Condition | None, now: datetime | None = None) -> ConditionOut:
    """Build the condition object, which is present on every trail, always.

    The never-derived case is handled here and nowhere else, so the invariant
    "condition is never null" has exactly one implementation to get wrong.
    """
    if condition is None:
        return ConditionOut(
            status="unknown",
            reason=NEVER_DERIVED_REASON,
            derived_at=None,
            stale=True,
        )
    return ConditionOut(
        status=condition.status.value,
        reason=condition.reason,
        derived_at=iso_z(condition.derived_at),
        stale=is_stale(condition.derived_at, now),
    )


def trail_out(trail: Trail, condition: Condition | None, now: datetime | None = None) -> TrailOut:
    """Serialise a trail for the read surface.

    `latitude` and `longitude` are stored but not serialised: the contract's
    shape omits them. Adding them later is an additive optional field and needs
    no version bump (contract §6).
    """
    return TrailOut(
        id=trail.id,
        name=trail.name,
        surface=trail.surface.value,
        elevation_m=trail.elevation_m,
        condition=condition_out(condition, now),
    )
