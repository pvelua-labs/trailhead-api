"""GET /api/v1/status — Brief N3, Contract §12.

`/health` stays a liveness check (contract §7); this is the new, separate read
Brief N3 asks for: catalogue size, the age of the newest derivation, and how
many trails are currently stale. Every figure must be a legitimate answer for
an empty catalogue, not an error — that is the done-when in the ASSIGN.
"""

from datetime import timedelta

from trailhead_api.freshness import utc_now

from .conftest import make_condition, make_trail


def test_empty_catalogue_is_not_an_error(client, session):
    """The done-when, verbatim: every figure is legitimate, nothing 500s."""
    response = client.get("/api/v1/status")

    assert response.status_code == 200
    assert response.json() == {
        "catalogue_size": 0,
        "newest_derivation_age_seconds": None,
        "stale_count": 0,
    }


def test_catalogue_size_counts_every_trail_including_never_derived(client, session):
    make_trail(session, "t_one", "One")
    make_trail(session, "t_two", "Two")

    body = client.get("/api/v1/status").json()

    assert body["catalogue_size"] == 2
    # Neither trail has ever been derived, so both count toward "stale" too —
    # never-derived is stale by the §1 rule, same as the read surface.
    assert body["stale_count"] == 2
    assert body["newest_derivation_age_seconds"] is None


def test_a_fresh_derivation_is_not_stale_and_sets_the_age(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", __import__("trailhead_api.models", fromlist=["Status"]).Status.good, derived_at=utc_now() - timedelta(minutes=10))

    body = client.get("/api/v1/status").json()

    assert body["catalogue_size"] == 1
    assert body["stale_count"] == 0
    assert body["newest_derivation_age_seconds"] == pytest_approx(600, 5)


def pytest_approx(expected, tolerance):
    """Tiny local helper so this file needs no extra import for one check."""

    class _Approx:
        def __eq__(self, other):
            return abs(other - expected) <= tolerance

    return _Approx()


def test_a_stale_derivation_counts_toward_stale_count(client, session):
    from trailhead_api.models import Status

    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.good, derived_at=utc_now() - timedelta(hours=7))

    body = client.get("/api/v1/status").json()

    assert body["stale_count"] == 1
    assert body["newest_derivation_age_seconds"] > 6 * 3600


def test_newest_derivation_age_tracks_the_most_recent_across_the_catalogue(client, session):
    from trailhead_api.models import Status

    make_trail(session, "t_old", "Old")
    make_trail(session, "t_new", "New")
    make_condition(session, "t_old", Status.good, derived_at=utc_now() - timedelta(hours=2))
    make_condition(session, "t_new", Status.good, derived_at=utc_now() - timedelta(minutes=1))

    body = client.get("/api/v1/status").json()

    assert body["newest_derivation_age_seconds"] < 120
    assert body["stale_count"] == 0


def test_status_mixes_stale_and_fresh_trails_correctly(client, session):
    from trailhead_api.models import Status

    make_trail(session, "t_fresh", "Fresh")
    make_trail(session, "t_stale", "Stale")
    make_trail(session, "t_never", "Never Observed")
    make_condition(session, "t_fresh", Status.good, derived_at=utc_now() - timedelta(minutes=5))
    make_condition(session, "t_stale", Status.good, derived_at=utc_now() - timedelta(hours=10))

    body = client.get("/api/v1/status").json()

    assert body["catalogue_size"] == 3
    assert body["stale_count"] == 2  # t_stale and t_never


def test_status_needs_no_credential(session):
    """Consistent with every other read route; N1 named only the two writes."""
    from fastapi.testclient import TestClient

    from trailhead_api.db import get_session
    from trailhead_api.main import app

    app.dependency_overrides[get_session] = lambda: session
    bare = TestClient(app)
    try:
        response = bare.get("/api/v1/status")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200


def test_health_is_unchanged_by_n3(client, session):
    """/health stays exactly the liveness check it always was — Brief N3."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
