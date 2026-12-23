"""Trailhead API — application entrypoint."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .db import Base, engine
from .routers import archive, forecast, observations, outlook, status, trail_create, trails, ui


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Deliberately not at import time: importing the app should not create a
    # database file. Tests build their own in-memory schema and never run this.
    init_db()
    yield


app = FastAPI(title="Trailhead API", version="1.0.0", lifespan=lifespan)

app.include_router(trails.router)
app.include_router(trail_create.router)
app.include_router(observations.router)
app.include_router(forecast.router)
app.include_router(outlook.router)
app.include_router(status.router)
app.include_router(archive.router)
# The UI last: it owns "/" only, and reads the same rows the JSON surface
# serves (Brief §4.2).
app.include_router(ui.router)


@app.get("/health")
def health() -> dict[str, str]:
    """Own liveness only.

    Deliberately touches nothing downstream: the contract's reasoning is that a
    third party must not be able to turn your monitoring red.
    """
    return {"status": "ok"}
