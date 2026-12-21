from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from trailhead_api.db import Base, get_session
from trailhead_api.main import app
from trailhead_api.models import Condition, Status, Surface, Trail

# A fixed "now" for unit-level freshness assertions, so the six-hour boundary
# is not a function of when the suite runs. The HTTP layer uses the real clock,
# so endpoint tests build timestamps relative to `recent()` instead.
NOW = datetime(2026, 8, 10, 12, 0, 0, tzinfo=UTC)

# N1 (Contract §10, 2026-12-21): an obviously-fake placeholder, agreed with the
# Worker builder — never anything resembling a real secret, never read from
# the environment the lead actually sets. Exported so test_auth.py can refer
# to the exact same value rather than retyping it.
TEST_SERVICE_TOKEN = "test-token-not-a-secret"


def recent(hours: float = 1.0) -> datetime:
    """A real-clock timestamp `hours` in the past."""
    return datetime.now(UTC) - timedelta(hours=hours)


@pytest.fixture(autouse=True)
def service_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure the one token the whole suite authenticates with.

    Autouse so every test — not just the ones that import this fixture by
    name — runs with TRAILHEAD_SERVICE_TOKENS set. Without it the default
    `client` fixture's Authorization header would match nothing, and every
    write-surface test would 401 instead of testing what it's named for.
    """
    monkeypatch.setenv("TRAILHEAD_SERVICE_TOKENS", TEST_SERVICE_TOKEN)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = factory()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    """A client authenticated with the one configured test token.

    This is the fixture nearly every test in the suite uses, and nearly all of
    them predate N1 and have nothing to do with authentication — so it carries
    a valid Authorization header by default. test_auth.py is where the 401
    behaviour itself is covered, with its own unauthenticated client or an
    explicit bad header.
    """
    app.dependency_overrides[get_session] = lambda: session
    # Constructed without the context manager on purpose: entering it would run
    # the lifespan, which creates the on-disk schema. Tests supply their own.
    yield TestClient(
        app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
    )
    app.dependency_overrides.clear()


@pytest.fixture
def bare_client(session: Session) -> Iterator[TestClient]:
    """A client with no Authorization header at all, unlike `client` above.

    Shared across test modules (originally test_auth.py's own fixture) so any
    test proving a 401, or proving a guard runs *after* the auth guard, can use
    the same unauthenticated client rather than each module growing its own.
    """
    app.dependency_overrides[get_session] = lambda: session
    yield TestClient(app)
    app.dependency_overrides.clear()


def make_trail(
    session: Session,
    trail_id: str,
    name: str,
    surface: Surface = Surface.dirt,
    elevation_m: int = 340,
) -> Trail:
    trail = Trail(
        id=trail_id,
        name=name,
        latitude=51.5,
        longitude=-1.2,
        surface=surface,
        elevation_m=elevation_m,
    )
    session.add(trail)
    session.commit()
    return trail


def make_condition(
    session: Session,
    trail_id: str,
    status: Status,
    reason: str = "because",
    derived_at: datetime | None = None,
) -> Condition:
    condition = Condition(
        trail_id=trail_id,
        status=status,
        reason=reason,
        derived_at=derived_at or recent(),
        based_on_observation_at=(derived_at or recent()) - timedelta(minutes=5),
    )
    session.add(condition)
    session.commit()
    return condition
