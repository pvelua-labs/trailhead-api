"""The public read surface: the trail catalogue with current conditions."""

import enum

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from ..db import get_session
from ..models import Condition, Trail
from ..schemas import TrailListOut, TrailOut, trail_out

router = APIRouter(prefix="/api/v1", tags=["trails"])


class StatusFilter(str, enum.Enum):
    """Accepted values of `?status=`.

    Includes `unknown`, which the four derived statuses do not — filtering for
    it means selecting trails with no condition at all. Typing the parameter as
    this enum is what turns an unrecognised value into a 422.
    """

    good = "good"
    muddy = "muddy"
    snow = "snow"
    impassable = "impassable"
    unknown = "unknown"


def _current_condition():
    """An alias over each trail's current condition — the latest derivation.

    Conditions are append-only, so "current" is the greatest `derived_at`, with
    the id as tie-break: two derivations can share a timestamp at second
    resolution, and without the tie-break the row chosen would be arbitrary.
    """
    ranked = select(
        Condition.id,
        func.row_number()
        .over(
            partition_by=Condition.trail_id,
            order_by=(Condition.derived_at.desc(), Condition.id.desc()),
        )
        .label("rank"),
    ).subquery()

    current = (
        select(Condition)
        .join(ranked, Condition.id == ranked.c.id)
        .where(ranked.c.rank == 1)
        .subquery()
    )
    return aliased(Condition, current)


def trail_rows(
    session: Session,
    status: StatusFilter | None = None,
    include_archived: bool = False,
) -> list[tuple[Trail, Condition | None]]:
    """Every trail with its current condition, optionally filtered.

    Shared with the web UI (Brief §4.2) so that the page and the JSON surface
    cannot disagree about what the catalogue contains: one query, one filter,
    one ordering. The UI serialises these rows through `trail_out` exactly as
    this module does, which is what keeps it a consumer of the §1 shape rather
    than of the database.

    N4 (Contract §10, 2026-12-21): archived trails are excluded from this,
    "the default read", unless `include_archived` is set. Status.py's catalogue
    counters and the UI both call this with the default, so an archived trail
    silently drops out of both without either needing to know why.
    """
    current = _current_condition()

    # OUTER join, not inner: a trail with no condition is `unknown`, and must
    # still appear in the unfiltered list. An inner join would silently drop
    # exactly the trails the design cares most about not losing.
    stmt = select(Trail, current).outerjoin(current, Trail.id == current.trail_id)

    if not include_archived:
        stmt = stmt.where(Trail.archived.is_(False))

    if status is StatusFilter.unknown:
        stmt = stmt.where(current.id.is_(None))
    elif status is not None:
        stmt = stmt.where(current.status == status.value)

    # The contract does not specify an order. Picking a stable one anyway, so
    # the list does not reshuffle between identical requests.
    stmt = stmt.order_by(Trail.name, Trail.id)

    return list(session.execute(stmt).all())


@router.get("/trails", response_model=TrailListOut)
def list_trails(
    status: StatusFilter | None = Query(default=None),
    include_archived: bool = Query(default=False),
    session: Session = Depends(get_session),
) -> TrailListOut:
    rows = trail_rows(session, status, include_archived)
    return TrailListOut(trails=[trail_out(trail, condition) for trail, condition in rows])


@router.get("/trails/{trail_id}", response_model=TrailOut)
def get_trail(trail_id: str, session: Session = Depends(get_session)) -> TrailOut:
    # N4: a direct lookup by id always returns the trail, archived or not --
    # it is not "the default read" the Brief restricts, and the data was never
    # deleted.
    current = _current_condition()

    stmt = (
        select(Trail, current)
        .outerjoin(current, Trail.id == current.trail_id)
        .where(Trail.id == trail_id)
    )
    row = session.execute(stmt).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="unknown trail")

    trail, condition = row
    return trail_out(trail, condition)
