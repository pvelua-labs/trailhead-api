"""The archive write — Brief N4, Contract §10 (2026-12-21).

An archived trail is not deleted: its observations, conditions and forecast
stay stored (contract §2's no-DELETE reasoning extends here — deletion
raises cascade questions this milestone does not answer, and archival exists
precisely so a trail can leave the default read and polling without those
questions becoming necessary). Archival only changes what `GET /api/v1/trails`
shows by default (`trails.py`) and what the worker's next re-list sees.

Authenticated since N4, same as N1's two write routes.
"""

from fastapi import APIRouter, Depends, HTTPException, status as http_status
from sqlalchemy.orm import Session

from ..auth import require_service_token
from ..db import get_session
from ..models import Trail
from ..schemas import TrailOut, trail_out
from .trails import trail_rows

router = APIRouter(prefix="/api/v1", tags=["archive"], dependencies=[Depends(require_service_token)])

UNKNOWN_TRAIL_DETAIL = "unknown trail"


@router.post(
    "/trails/{trail_id}/archive",
    response_model=TrailOut,
    status_code=http_status.HTTP_200_OK,
)
def archive_trail(trail_id: str, session: Session = Depends(get_session)) -> TrailOut:
    trail = session.get(Trail, trail_id)
    if trail is None:
        raise HTTPException(status_code=404, detail=UNKNOWN_TRAIL_DETAIL)

    # Idempotent: no un-archive exists in v3, so there is no second state to
    # conflict with. A re-run of an archival script against an already-
    # archived trail is not an error.
    if not trail.archived:
        trail.archived = True
        session.commit()
        session.refresh(trail)

    # include_archived=True: this trail may now be archived, and a direct
    # lookup (here, by id, right after archiving it) is not "the default
    # read" that excludes it.
    rows = trail_rows(session, include_archived=True)
    condition = next((c for t, c in rows if t.id == trail_id), None)
    return trail_out(trail, condition)
