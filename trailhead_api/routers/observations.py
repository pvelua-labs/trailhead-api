"""The ingest surface: the worker reports weather, the API judges the trail.

Contract §2 and §3. The worker sends facts; this module turns them into a
judgement, so the rules stay on this side of the boundary.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status as http_status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_session
from ..freshness import iso_z, to_storage, utc_now
from ..models import Condition, Observation, Trail
from ..rules import Weather, derive

router = APIRouter(prefix="/api/v1", tags=["observations"])

# Contract §2. The worker discriminates this exact string from FastAPI's own
# {"detail": "Not Found"} to tell "unknown trail, skip it" apart from "the
# endpoint is missing, stop and raise". Changing it needs a contract change.
UNKNOWN_TRAIL_DETAIL = "unknown trail"


class ObservationIn(BaseModel):
    """One weather reading. Exactly five fields — see contract §2.

    `extra="forbid"` enforces §3's "the worker must never send a `status`".
    Silently ignoring one would let a worker violate the contract forever
    without ever finding out; a 422 tells it immediately.
    """

    model_config = ConfigDict(extra="forbid")

    observed_at: datetime
    # Precipitation and snow depth cannot be negative. A provider glitch that
    # sent -5 mm would otherwise derive cleanly to `good`.
    precipitation_mm_24h: float = Field(ge=0)
    precipitation_mm_72h: float = Field(ge=0)
    temperature_c: float
    snow_depth_cm: float = Field(ge=0)


class IngestConditionOut(BaseModel):
    """The condition as returned by ingest.

    Deliberately separate from the read surface's `ConditionOut`: contract §1
    and §2 both state this shape carries no `stale`, because staleness is a
    property of the read.
    """

    status: str
    reason: str
    derived_at: str


class IngestOut(BaseModel):
    trail_id: str
    condition: IngestConditionOut


def _as_out(condition: Condition) -> IngestOut:
    return IngestOut(
        trail_id=condition.trail_id,
        condition=IngestConditionOut(
            status=condition.status.value,
            reason=condition.reason,
            derived_at=iso_z(condition.derived_at),
        ),
    )


def _current_condition(session: Session, trail_id: str) -> Condition | None:
    stmt = (
        select(Condition)
        .where(Condition.trail_id == trail_id)
        .order_by(Condition.derived_at.desc(), Condition.id.desc())
        .limit(1)
    )
    return session.execute(stmt).scalars().first()


@router.post(
    "/trails/{trail_id}/observations",
    response_model=IngestOut,
    status_code=http_status.HTTP_201_CREATED,
)
def post_observation(
    trail_id: str,
    payload: ObservationIn,
    response: Response,
    session: Session = Depends(get_session),
) -> IngestOut:
    trail = session.get(Trail, trail_id)
    if trail is None:
        # One bad id must not stop a polling cycle, so this is a skip signal,
        # not a failure. The body is contractual — see UNKNOWN_TRAIL_DETAIL.
        raise HTTPException(status_code=404, detail=UNKNOWN_TRAIL_DETAIL)

    observed_at = to_storage(payload.observed_at)

    # Idempotency, contract §2: the worker retries, and a retried observation
    # must not skew anything. Re-posting the same (trail_id, observed_at)
    # returns 200 with the existing condition and derives nothing new.
    #
    # This lookup is an optimisation, not the guarantee — the unique constraint
    # below is what actually enforces it, and removing this block changes no
    # behaviour. It earns its place because retries are the common case for
    # this caller, and raising and rolling back on every routine retry is
    # wasteful and noisy.
    existing = session.execute(
        select(Observation).where(
            Observation.trail_id == trail_id,
            Observation.observed_at == observed_at,
        )
    ).scalars().first()
    if existing is not None:
        return _replay(session, trail_id, response)

    session.add(
        Observation(
            trail_id=trail_id,
            observed_at=observed_at,
            precipitation_mm_24h=payload.precipitation_mm_24h,
            precipitation_mm_72h=payload.precipitation_mm_72h,
            temperature_c=payload.temperature_c,
            snow_depth_cm=payload.snow_depth_cm,
        )
    )
    try:
        session.flush()
    except IntegrityError:
        # Lost a race against a concurrent identical post. The unique
        # constraint is the authority, not the SELECT above.
        session.rollback()
        return _replay(session, trail_id, response)

    # Derive synchronously, from the observation just posted: contract §2 says
    # a successful response means the condition is already updated. Conditions
    # are append-only, so this supersedes rather than edits.
    derived_status, reason = derive(
        trail.surface,
        Weather(
            precipitation_mm_24h=payload.precipitation_mm_24h,
            precipitation_mm_72h=payload.precipitation_mm_72h,
            snow_depth_cm=payload.snow_depth_cm,
        ),
    )
    condition = Condition(
        trail_id=trail_id,
        status=derived_status,
        reason=reason,
        derived_at=to_storage(utc_now()),
        based_on_observation_at=observed_at,
    )
    session.add(condition)
    session.commit()

    return _as_out(condition)


def _replay(session: Session, trail_id: str, response: Response) -> IngestOut:
    """Answer a duplicate post with 200 and whatever condition already stands."""
    response.status_code = http_status.HTTP_200_OK
    condition = _current_condition(session, trail_id)
    if condition is None:
        # An observation exists with no condition behind it. Not reachable by
        # this endpoint, which always writes both; treat it as a server fault
        # rather than inventing a status the rules never produced.
        raise HTTPException(status_code=500, detail="observation stored without a condition")
    return _as_out(condition)
