"""The ingest surface: the worker reports weather, the API judges the trail.

Contract §3 (ingest), §3.2 (timestamp bounds) and §4.1 (which observation a
condition derives from). The worker sends facts; this module turns them into a
judgement, so the rules stay on this side of the boundary.

Authenticated since N1 (Contract §10, 2026-12-21): a missing or wrong service
token is 401, enforced by `require_service_token` before anything else runs —
before the timestamp-bounds check, before the trail lookup, before anything
that would otherwise touch the database.

N4 (Contract §10, 2026-12-21): an archived trail rejects a posted observation
with 409, checked after the auth guard and the timestamp-bounds check, before
anything is stored or derived for it.
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status as http_status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import require_service_token
from ..db import get_session
from ..freshness import iso_z, to_storage, utc_now
from ..models import Condition, Observation, Trail
from ..rules import Weather, derive

router = APIRouter(prefix="/api/v1", tags=["observations"], dependencies=[Depends(require_service_token)])

# Contract §3. The worker discriminates this exact string from FastAPI's own
# {"detail": "Not Found"} to tell "unknown trail, skip it" apart from "the
# endpoint is missing, stop and raise". Changing it needs a contract change.
UNKNOWN_TRAIL_DETAIL = "unknown trail"

# Contract §10 (N4, 2026-12-21). Distinct from UNKNOWN_TRAIL_DETAIL: the
# trail exists and the route is correctly addressed -- it is the trail's
# state, not the request, that is refused.
ARCHIVED_TRAIL_DETAIL = "trail is archived"

# Contract §3.2. Five minutes of future tolerance absorbs clock skew between
# hosts; anything further ahead is a provider or parsing error. Seven days back
# stops a replayed backlog from rewriting recent history.
FUTURE_TOLERANCE = timedelta(minutes=5)
PAST_LIMIT = timedelta(days=7)
OUT_OF_BOUNDS_DETAIL = "observed_at out of bounds"


class ObservationIn(BaseModel):
    """One weather reading. Exactly five fields — see contract §3.

    `extra="forbid"` enforces §4's "the worker must never send a `status`".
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
    and §3 both state this shape carries no `stale`, because staleness is a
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


def _within_bounds(observed_at: datetime, now: datetime) -> bool:
    """Both arguments in storage form (naive UTC)."""
    return now - PAST_LIMIT <= observed_at <= now + FUTURE_TOLERANCE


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
    observed_at = to_storage(payload.observed_at)

    # Bounds before anything is looked up or stored: an out-of-range reading is
    # a malformed body, and §4.1's newest-held rule is only safe because a
    # future-stamped reading can never be stored to become "newest".
    if not _within_bounds(observed_at, to_storage(utc_now())):
        raise HTTPException(status_code=422, detail=OUT_OF_BOUNDS_DETAIL)

    trail = session.get(Trail, trail_id)
    if trail is None:
        # One bad id must not stop a polling cycle, so this is a skip signal,
        # not a failure. The body is contractual — see UNKNOWN_TRAIL_DETAIL.
        raise HTTPException(status_code=404, detail=UNKNOWN_TRAIL_DETAIL)

    # N4: the trail exists but has been archived. Distinct from 404 (the
    # trail is real and the route is correctly addressed) and from 422 (the
    # body is well-formed) -- it is the trail's state that refuses this,
    # hence 409. Checked before anything is stored or derived.
    if trail.archived:
        raise HTTPException(status_code=409, detail=ARCHIVED_TRAIL_DETAIL)

    # Idempotency, contract §3: the worker retries, and a retried observation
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

    # Contract §4.1: derive from the newest observed_at held for this trail,
    # not from whatever arrived last. Read before the insert, so the new
    # reading is compared only against what was already held.
    newest_held = session.execute(
        select(func.max(Observation.observed_at)).where(Observation.trail_id == trail_id)
    ).scalar()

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

    if newest_held is not None and observed_at <= newest_held:
        # An older reading: stored, but it derives nothing. Re-deriving "now"
        # from the unchanged newest reading would advance derived_at and reset
        # `stale` without any newer weather — v1's confidently fresh wrong
        # answer. The 201 says "stored", not "this is the trail's condition".
        standing = _current_condition(session, trail_id)
        if standing is None:
            session.rollback()
            raise HTTPException(status_code=500, detail="observation stored without a condition")
        session.commit()
        return _as_out(standing)

    # Derive synchronously, from the reading just posted: contract §3 says a
    # successful response means the condition is already updated. Conditions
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
        # this endpoint, whose first observation for a trail always derives;
        # treat it as a server fault rather than inventing a status the rules
        # never produced.
        raise HTTPException(status_code=500, detail="observation stored without a condition")
    return _as_out(condition)
