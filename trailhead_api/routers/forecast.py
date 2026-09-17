"""The forecast surface — contract §9, settled 2026-09-17.

A forecast is a separate resource from an observation, deliberately: §4.1 is a
rule about which *observation* wins, and a forecast day is not a competing
observation. Nothing here touches a trail's current condition, which stays
derived from observations (§9.5, guarantee f5).
"""

from datetime import UTC, date as date_type, datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status as http_status
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..freshness import iso_z, to_storage, utc_now
from ..models import Forecast, ForecastDay, Observation, Trail
from ..rules import ForecastWeather, derive_forecast_day
from .observations import UNKNOWN_TRAIL_DETAIL
from .validation import ContractValidationRoute

router = APIRouter(prefix="/api/v1", tags=["forecast"], route_class=ContractValidationRoute)

# §9.2. A maximum, not an expectation: with today excluded, Open-Meteo yields
# 14 complete future days today, so a conforming worker sends 14.
MAX_DAYS = 15

# §9.2, bounded as §3.2 bounds observed_at and for the same reason: a
# client-supplied ordering key needs a cap on what a skewed clock can do.
FUTURE_TOLERANCE = timedelta(minutes=5)
PAST_LIMIT = timedelta(days=2)
OUT_OF_BOUNDS_DETAIL = "retrieved_at out of bounds"

# The three-day window the rain rules read (§9.4): the day and its two
# predecessors.
WINDOW_DAYS = 3


class ForecastDayIn(BaseModel):
    """One day. Every field is one the provider actually returns (§9.2).

    All required: `extra="forbid"` plus no defaults makes a null day
    unrepresentable rather than merely discouraged.
    """

    model_config = ConfigDict(extra="forbid")

    date: date_type
    precipitation_mm: Annotated[float, Field(ge=0)]
    precipitation_probability_max_pct: Annotated[StrictInt, Field(ge=0, le=100)]
    temperature_min_c: float
    temperature_max_c: float
    snowfall_cm: Annotated[float, Field(ge=0)]


class ForecastIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retrieved_at: datetime
    days: Annotated[list[ForecastDayIn], Field(min_length=1, max_length=MAX_DAYS)]


class ForecastDayOut(BaseModel):
    date: str
    status: str
    reason: str
    precipitation_mm: float
    precipitation_probability_max_pct: int
    temperature_min_c: float
    temperature_max_c: float
    snowfall_cm: float


class ForecastOut(BaseModel):
    """§9.3. No `stale`, anywhere.

    A forecast row has two independent ages — how long ago the forecast was
    retrieved, and how far ahead the day it describes is — and one boolean
    cannot carry both. The surface serves `retrieved_at` and `date` and lets a
    consumer decide what counts as old.
    """

    trail_id: str
    retrieved_at: str | None
    days: list[ForecastDayOut]


def _day_out(day: ForecastDay) -> ForecastDayOut:
    return ForecastDayOut(
        date=day.date.isoformat(),
        status=day.status.value,
        reason=day.reason,
        precipitation_mm=day.precipitation_mm,
        precipitation_probability_max_pct=day.precipitation_probability_max_pct,
        temperature_min_c=day.temperature_min_c,
        temperature_max_c=day.temperature_max_c,
        snowfall_cm=day.snowfall_cm,
    )


def _forecast_out(trail_id: str, forecast: Forecast | None) -> ForecastOut:
    """The read shape, including the "nothing held yet" case.

    A trail with no forecast is a legitimate answer with an empty series, like
    `unknown` on the §1 read surface — never a 404 (guarantee f4).
    """
    if forecast is None:
        return ForecastOut(trail_id=trail_id, retrieved_at=None, days=[])
    return ForecastOut(
        trail_id=trail_id,
        retrieved_at=iso_z(forecast.retrieved_at),
        days=[_day_out(day) for day in sorted(forecast.days, key=lambda d: d.date)],
    )


def _observed_day_total(session: Session, trail_id: str, day: date_type) -> float | None:
    """That day's rainfall as the observations record it, or None.

    The newest observation whose `observed_at` falls on this UTC date, read as
    `precipitation_mm_24h`. It is the closest thing the observation surface has
    to a calendar day's total, and using it is what lets the window span the
    boundary between observed and forecast days (§9.4).
    """
    start = datetime.combine(day, time.min)
    stmt = (
        select(Observation.precipitation_mm_24h)
        .where(
            Observation.trail_id == trail_id,
            Observation.observed_at >= start,
            Observation.observed_at < start + timedelta(days=1),
        )
        .order_by(Observation.observed_at.desc(), Observation.id.desc())
        .limit(1)
    )
    return session.execute(stmt).scalars().first()


def _window_total(
    session: Session,
    trail_id: str,
    day: date_type,
    forecast_totals: dict[date_type, float],
) -> float:
    """This day plus its two predecessors, forecast or observed.

    The API computes this, never the worker: blending the two sides of the
    observed/forecast boundary is a rule, and rules are the API's under §6. A
    predecessor with neither a forecast day nor an observation contributes
    nothing — the window is over what is known, and a missing day is not
    evidence of rain.
    """
    total = 0.0
    for back in range(WINDOW_DAYS):
        this_day = day - timedelta(days=back)
        if this_day in forecast_totals:
            total += forecast_totals[this_day]
            continue
        observed = _observed_day_total(session, trail_id, this_day)
        if observed is not None:
            total += observed
    return total


@router.post(
    "/trails/{trail_id}/forecast",
    response_model=ForecastOut,
    status_code=http_status.HTTP_201_CREATED,
)
def post_forecast(
    trail_id: str,
    payload: ForecastIn,
    response: Response,
    session: Session = Depends(get_session),
) -> ForecastOut:
    retrieved_at = to_storage(payload.retrieved_at)
    now = to_storage(utc_now())

    # Bounds before anything is looked up or stored, as on the §3 surface.
    if not (now - PAST_LIMIT <= retrieved_at <= now + FUTURE_TOLERANCE):
        raise HTTPException(status_code=422, detail=OUT_OF_BOUNDS_DETAIL)

    dates = [day.date for day in payload.days]
    if len(set(dates)) != len(dates):
        raise HTTPException(status_code=422, detail="days: dates must be unique")

    # Tomorrow onward. One day has one source: today's judgement comes from
    # observations under §4.1, so a forecast for today would give the same day
    # two sources. Rejecting it makes "which one wins" unrepresentable.
    today = datetime.now(UTC).date()
    too_early = sorted(day for day in dates if day <= today)
    if too_early:
        raise HTTPException(
            status_code=422,
            detail=f"days: {too_early[0].isoformat()} is not after today; a forecast starts tomorrow",
        )

    trail = session.get(Trail, trail_id)
    if trail is None:
        raise HTTPException(status_code=404, detail=UNKNOWN_TRAIL_DETAIL)

    held = session.get(Forecast, trail_id)
    if held is not None and retrieved_at <= held.retrieved_at:
        # Not newer, or a repeat: stored state stands untouched. The same
        # discipline §4.1 settled for observations, applied per whole forecast.
        response.status_code = http_status.HTTP_200_OK
        return _forecast_out(trail_id, held)

    forecast_totals = {day.date: day.precipitation_mm for day in payload.days}

    if held is None:
        held = Forecast(trail_id=trail_id, retrieved_at=retrieved_at)
        session.add(held)
    else:
        # Replacement, not accumulation (§9.2): the previous days go with the
        # forecast they belonged to.
        held.days.clear()
        session.flush()
        held.retrieved_at = retrieved_at

    for day in payload.days:
        status, reason = derive_forecast_day(
            trail.surface,
            ForecastWeather(
                precipitation_mm=day.precipitation_mm,
                precipitation_mm_72h=_window_total(
                    session, trail_id, day.date, forecast_totals
                ),
                snowfall_cm=day.snowfall_cm,
            ),
        )
        held.days.append(
            ForecastDay(
                trail_id=trail_id,
                date=day.date,
                precipitation_mm=day.precipitation_mm,
                precipitation_probability_max_pct=day.precipitation_probability_max_pct,
                temperature_min_c=day.temperature_min_c,
                temperature_max_c=day.temperature_max_c,
                snowfall_cm=day.snowfall_cm,
                status=status,
                reason=reason,
            )
        )

    session.commit()
    return _forecast_out(trail_id, held)


@router.get("/trails/{trail_id}/forecast", response_model=ForecastOut)
def get_forecast(trail_id: str, session: Session = Depends(get_session)) -> ForecastOut:
    if session.get(Trail, trail_id) is None:
        raise HTTPException(status_code=404, detail=UNKNOWN_TRAIL_DETAIL)
    return _forecast_out(trail_id, session.get(Forecast, trail_id))
