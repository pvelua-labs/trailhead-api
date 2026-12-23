"""The outlook read — Brief N5, Contract §14.

Hikers plan for tomorrow or the weekend, not today (Brief N5). The data to
answer that already exists — today's condition (§1) and the held forecast
(§9) — but a consumer wanting "is tomorrow good, is the weekend good" had to
fetch the full per-day forecast and do calendar-date arithmetic itself. This
route does that arithmetic once, in the one place the rules already live.

**This is a read-only aggregation over existing data.** It derives nothing new
and stores nothing: `today` is the same current condition `GET /trails/{id}`
serves, and `tomorrow`/`weekend` are specific days lifted out of whatever
forecast is already held (§9.2's `POST .../forecast`). Posting, replacing or
holding no forecast at all works exactly as §9 already defines; this route
adds no new write and no new rule.

Deliberately NOT a change to the UI (v2 Brief §4.2's fence is untouched) and
not a new field on the §1 trail object or the §9.3 forecast object — a trail
or a forecast read means exactly what it meant before. This is its own
resource, the same shape of decision §9.1 made for the forecast itself.
"""

from datetime import date as date_type, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_session
from ..freshness import utc_now
from ..models import Forecast, Trail
from ..schemas import ConditionOut, condition_out
from .observations import UNKNOWN_TRAIL_DETAIL
from .trails import _current_condition
from sqlalchemy import select

router = APIRouter(prefix="/api/v1", tags=["outlook"])

# Monday=0 .. Sunday=6 in Python's date.weekday().
SATURDAY = 5
SUNDAY = 6


class OutlookDayOut(BaseModel):
    date: str
    status: str
    reason: str


def _outlook_day(forecast_day) -> OutlookDayOut:
    return OutlookDayOut(
        date=forecast_day.date.isoformat(),
        status=forecast_day.status.value,
        reason=forecast_day.reason,
    )


class OutlookOut(BaseModel):
    trail_id: str
    today: ConditionOut
    tomorrow: OutlookDayOut | None
    weekend: list[OutlookDayOut] | None


def _next_weekend(today: date_type) -> tuple[date_type, date_type]:
    """The next Saturday/Sunday pair starting from `today`.

    If today is itself Saturday or Sunday, that weekend is "next" — a hiker
    asking on Saturday morning means this weekend, not next one.
    """
    days_to_saturday = (SATURDAY - today.weekday()) % 7
    saturday = today + timedelta(days=days_to_saturday)
    return saturday, saturday + timedelta(days=1)


@router.get("/trails/{trail_id}/outlook", response_model=OutlookOut)
def get_outlook(trail_id: str, session: Session = Depends(get_session)) -> OutlookOut:
    trail = session.get(Trail, trail_id)
    if trail is None:
        raise HTTPException(status_code=404, detail=UNKNOWN_TRAIL_DETAIL)

    now = utc_now()
    today = now.date()

    current = _current_condition()
    condition_row = session.execute(
        select(current).where(current.trail_id == trail_id)
    ).scalars().first()
    today_out = condition_out(condition_row, now)

    forecast = session.get(Forecast, trail_id)
    by_date = {day.date: day for day in forecast.days} if forecast is not None else {}

    tomorrow_date = today + timedelta(days=1)
    tomorrow_out = _outlook_day(by_date[tomorrow_date]) if tomorrow_date in by_date else None

    saturday, sunday = _next_weekend(today)
    weekend_out: list[OutlookDayOut] | None = None
    if saturday in by_date and sunday in by_date:
        weekend_out = [_outlook_day(by_date[saturday]), _outlook_day(by_date[sunday])]

    return OutlookOut(
        trail_id=trail_id,
        today=today_out,
        tomorrow=tomorrow_out,
        weekend=weekend_out,
    )
