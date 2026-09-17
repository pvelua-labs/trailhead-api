"""The web UI — Brief §4.2, one page, server-rendered.

**The scope fence is a requirement, not a guideline.** In: one page, a list of
trails showing name, surface, current condition and how stale that condition
is, and one control — a status filter. Out, and each of these would be a
visible scope change rather than a judgement call: maps, charts,
authentication, trail editing (creation included — §2 belongs to `curl`), a
detail page, auto-refresh, client-side state, any JS framework, any build step,
any remote asset. `tests/test_ui.py` asserts the rendered page carries no
`<script>` tag and no external URL, so "just a tiny bit of JavaScript" fails
the suite rather than relying on someone catching it in review.

**Where the data comes from.** The page reads the §1 read surface's own shape
in process: the same `trail_rows` query and the same `trail_out` serialisation
`GET /api/v1/trails` uses. It never opens its own queries against the models,
and never reads a column the contract does not serialise — `based_on_observation_at`
is stored and deliberately unserialised, and the UI must not be the thing that
quietly starts depending on it. If the page ever needs more, that is a contract
question (§1, Consumers), not a template change.

No self-HTTP call: a server calling its own endpoint needs a live base URL and
a second connection, can deadlock under a single worker, and would buy nothing
because the shapes are identical.
"""

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_session
from ..freshness import as_utc, utc_now
from ..schemas import trail_out
from .trails import StatusFilter, trail_rows

router = APIRouter(tags=["ui"])

TEMPLATES = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)

# `all` is the filter's "no filter" value. It submits as a real option so the
# form round-trips, but it is never a status.
NO_FILTER = "all"


def age_phrase(derived_at: datetime | None, now: datetime | None = None) -> str:
    """How long ago the API judged this trail, in words.

    Computed server-side, because "2 h ago" in the browser's clock would need
    JavaScript. `stale` itself is never recomputed here — it is the API's
    judgement (§1: older than six hours or null), and the page shows it.

    The phrase does not repeat the column header: the "Judged" column reads
    "9 min ago", not "judged 9 min ago".
    """
    if derived_at is None:
        # Not "stale": nothing has happened yet, which is a different thing
        # from a judgement that has gone off.
        return "never"

    minutes = int((as_utc(now or utc_now()) - as_utc(derived_at)).total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} h ago"
    days = hours // 24
    return f"{days} day{'s' if days != 1 else ''} ago"


@router.get("/", response_class=HTMLResponse)
def trails_page(
    request: Request,
    status: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> HTMLResponse:
    options = [member.value for member in StatusFilter]
    selected: StatusFilter | None = None

    if status not in (None, "", NO_FILTER):
        try:
            selected = StatusFilter(status)
        except ValueError:
            # 422, the same code the JSON surface returns for the same mistake
            # (§1). Ignoring the value and showing everything would be exactly
            # the quiet disagreement a third consumer should expose.
            return TEMPLATES.TemplateResponse(
                request=request,
                name="error.html",
                context={"value": status, "options": options},
                status_code=422,
            )

    now = utc_now()
    rows = []
    for trail, condition in trail_rows(session, selected):
        # Flattened deliberately: exactly the §1 trail object's fields the
        # fence asks for, plus one derived display string. Nothing else
        # reaches the template, so a future field cannot arrive by accident.
        served = trail_out(trail, condition, now)
        rows.append(
            {
                "name": served.name,
                "surface": served.surface,
                "status": served.condition.status,
                "reason": served.condition.reason,
                "derived_at": served.condition.derived_at,
                "stale": served.condition.stale,
                "age": age_phrase(condition.derived_at if condition else None, now),
            }
        )

    return TEMPLATES.TemplateResponse(
        request=request,
        name="trails.html",
        context={
            "rows": rows,
            "options": options,
            "selected": selected.value if selected else None,
            "filtered": selected is not None,
        },
    )
