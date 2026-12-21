"""The API reports its own health honestly — Brief N3, Contract §12.

`/health` (contract §7) stays a liveness check: it answers "is this process up"
and nothing more. This module answers a different question — "what does the
catalogue actually look like" — which `/health` was never meant to carry and
which the Brief asks for as its own read.

Unauthenticated, like every other read route: N1 (§11) named only the two
write routes, and this is additive to the read surface, not the write one.
"""

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_session
from ..freshness import is_stale, utc_now
from .trails import trail_rows

router = APIRouter(prefix="/api/v1", tags=["status"])


class StatusOut(BaseModel):
    catalogue_size: int
    newest_derivation_age_seconds: float | None
    stale_count: int


@router.get("/status", response_model=StatusOut)
def catalogue_status(session: Session = Depends(get_session)) -> StatusOut:
    """Every figure here is a legitimate answer for an empty catalogue.

    Reuses `trail_rows` from the read surface (trails.py) rather than issuing
    a second, independently-written query against the models — the same
    reason the web UI shares it (Brief §4.2): one query, one source of truth
    for what "the catalogue" means, so this status read and `GET /trails`
    cannot quietly disagree about which trails exist or which condition is
    current for each.
    """
    now = utc_now()
    rows = trail_rows(session)

    catalogue_size = len(rows)

    derived_ats = [condition.derived_at for _, condition in rows if condition is not None]
    newest_derivation_age_seconds: float | None = None
    if derived_ats:
        newest = max(derived_ats)
        newest_derivation_age_seconds = _age_seconds(newest, now)

    stale_count = sum(
        1 for _, condition in rows if is_stale(condition.derived_at if condition else None, now)
    )

    return StatusOut(
        catalogue_size=catalogue_size,
        newest_derivation_age_seconds=newest_derivation_age_seconds,
        stale_count=stale_count,
    )


def _age_seconds(derived_at: datetime, now: datetime) -> float:
    """Seconds between a derivation and now, using the same UTC normalisation
    `is_stale` relies on (SQLite hands back naive datetimes; everything stored
    is UTC by contract)."""
    from ..freshness import as_utc

    return (as_utc(now) - as_utc(derived_at)).total_seconds()
