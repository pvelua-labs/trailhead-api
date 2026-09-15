"""The write surface: creating a trail. Contract §2.

On its own router because §2 fixes the 422 body as `{"detail": "<what was
wrong>"}` — a string — while FastAPI's default puts a list of error objects
there. The override is scoped to this router, so the ingest surface keeps the
422 shape it already has.
"""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status as http_status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Surface, Trail
from ..schemas import TrailOut, trail_out

TRAIL_EXISTS_DETAIL = "trail exists"


def describe_errors(errors: list[dict[str, Any]]) -> str:
    """Render validation errors as the one string §2's 422 body carries."""
    parts = []
    for error in errors:
        where = ".".join(str(part) for part in error.get("loc", ()) if part != "body")
        parts.append(f"{where}: {error['msg']}" if where else error["msg"])
    return "; ".join(parts)


class ContractValidationRoute(APIRoute):
    """Turns FastAPI's request-validation 422 into §2's string-detail body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                return JSONResponse(
                    status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT,
                    content={"detail": describe_errors(list(exc.errors()))},
                )

        return route_handler


router = APIRouter(prefix="/api/v1", tags=["trails"], route_class=ContractValidationRoute)


class TrailIn(BaseModel):
    """All six fields, all required, no defaults — contract §2.

    A trail whose coordinates are absent or invented is worse than no trail,
    because it produces plausible observations for the wrong place. Strict
    types so that `"340"`, `340.5` or `true` are rejected rather than coerced,
    and `extra="forbid"` so a client cannot send a `condition` and believe it
    was honoured.
    """

    model_config = ConfigDict(extra="forbid")

    # Client-supplied, so a re-run of a seeding script gets 409, not a copy.
    id: Annotated[str, Field(pattern=r"^t_[a-z0-9_]{1,48}$", strict=True)]
    name: Annotated[str, Field(min_length=1, max_length=120, strict=True)]
    latitude: Annotated[float, Field(ge=-90, le=90, strict=True)]
    longitude: Annotated[float, Field(ge=-180, le=180, strict=True)]
    surface: Surface
    elevation_m: StrictInt


@router.post("/trails", response_model=TrailOut, status_code=http_status.HTTP_201_CREATED)
def create_trail(payload: TrailIn, session: Session = Depends(get_session)) -> TrailOut:
    if session.get(Trail, payload.id) is not None:
        raise HTTPException(status_code=409, detail=TRAIL_EXISTS_DETAIL)

    trail = Trail(**payload.model_dump())
    session.add(trail)
    try:
        session.commit()
    except IntegrityError:
        # Lost a race against a concurrent create of the same id.
        session.rollback()
        raise HTTPException(status_code=409, detail=TRAIL_EXISTS_DETAIL) from None

    # Never observed yet, so the condition is `unknown` — a routine state, not
    # an error (contract §1, v2 note).
    return trail_out(trail, None)
