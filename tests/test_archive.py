"""POST /api/v1/trails/{id}/archive — Brief N4, Contract §10 (2026-12-21).

Archival: authenticated like N1's two write routes, idempotent (no un-archive
exists so there is no second state to conflict with), and not a deletion —
observations, conditions and forecasts stay stored. Its visible effect is on
the *default* read (trails.py, status.py, the UI) and on what the ingest
surface accepts.
"""

from datetime import UTC, datetime, timedelta

from trailhead_api.models import Condition, Observation, Status, Trail

from .conftest import make_condition, make_trail


def archive(client, trail_id="t_ridgeway"):
    return client.post(f"/api/v1/trails/{trail_id}/archive")


def observe(client, trail_id="t_ridgeway", **overrides):
    body = {
        "observed_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(timespec="seconds"),
        "precipitation_mm_24h": 4.0,
        "precipitation_mm_72h": 22.0,
        "temperature_c": 14.5,
        "snow_depth_cm": 0.0,
        **overrides,
    }
    return client.post(f"/api/v1/trails/{trail_id}/observations", json=body)


# --- The archive route itself ------------------------------------------------


def test_archiving_sets_archived_and_returns_the_trail(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = archive(client)

    assert response.status_code == 200
    assert response.json()["archived"] is True
    assert response.json()["id"] == "t_ridgeway"
    session.expire_all()
    assert session.get(Trail, "t_ridgeway").archived is True


def test_archiving_an_unknown_trail_is_404(client, session):
    response = archive(client, "t_nope")

    assert response.status_code == 404
    assert response.json() == {"detail": "unknown trail"}


def test_archiving_an_already_archived_trail_is_200_not_409(client, session):
    """No un-archive exists in v3: there is no second state to conflict with,
    and a re-run of an archival script must not be an error."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    first = archive(client)
    assert first.status_code == 200

    second = archive(client)

    assert second.status_code == 200
    assert second.json()["archived"] is True


def test_archiving_requires_the_service_credential(client, session, bare_client):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.post("/api/v1/trails/t_ridgeway/archive")

    assert response.status_code == 401
    assert response.json() == {"detail": "missing or invalid credential"}
    session.expire_all()
    assert session.get(Trail, "t_ridgeway").archived is False


def test_archiving_does_not_touch_stored_observations_or_conditions(client, session):
    """Archival is not deletion — the data stays."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.good)

    archive(client)

    # Still readable by id, condition intact.
    read = client.get("/api/v1/trails/t_ridgeway").json()
    assert read["archived"] is True
    assert read["condition"]["status"] == "good"


# --- The default read excludes an archived trail -----------------------------


def test_an_archived_trail_is_excluded_from_the_default_list(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_trail(session, "t_other", "Other Trail")
    archive(client, "t_ridgeway")

    trails = client.get("/api/v1/trails").json()["trails"]

    assert [t["id"] for t in trails] == ["t_other"]


def test_include_archived_true_shows_it_with_the_flag_set(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    trails = client.get("/api/v1/trails?include_archived=true").json()["trails"]

    assert len(trails) == 1
    assert trails[0]["id"] == "t_ridgeway"
    assert trails[0]["archived"] is True


def test_a_non_archived_trail_carries_archived_false_in_the_list(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    trails = client.get("/api/v1/trails").json()["trails"]

    assert trails[0]["archived"] is False


def test_get_by_id_always_returns_an_archived_trail(client, session):
    """A direct lookup is not 'the default read' — the Brief does not ask to
    hide a trail from someone who already addressed it by id, and the data was
    never deleted."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    response = client.get("/api/v1/trails/t_ridgeway")

    assert response.status_code == 200
    assert response.json()["archived"] is True


def test_status_quo_filter_and_include_archived_compose(client, session):
    """?status= and ?include_archived= apply independently."""
    make_trail(session, "t_a", "A")
    make_trail(session, "t_b", "B")
    archive(client, "t_a")

    everything = client.get("/api/v1/trails?include_archived=true").json()["trails"]
    unknown_only = client.get("/api/v1/trails?status=unknown").json()["trails"]
    both = client.get("/api/v1/trails?status=unknown&include_archived=true").json()["trails"]

    assert {t["id"] for t in everything} == {"t_a", "t_b"}
    assert {t["id"] for t in unknown_only} == {"t_b"}  # t_a excluded: archived
    assert {t["id"] for t in both} == {"t_a", "t_b"}  # both unknown


# --- GET /api/v1/status: an archived trail drops out of the catalogue -------


def test_status_excludes_an_archived_trail_from_catalogue_size(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_trail(session, "t_other", "Other Trail")
    archive(client, "t_ridgeway")

    status = client.get("/api/v1/status").json()

    assert status["catalogue_size"] == 1


def test_status_excludes_an_archived_never_derived_trail_from_stale_count(client, session):
    """A never-derived trail counts toward stale_count (test_status.py); once
    archived, it should count toward neither catalogue_size nor stale_count."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    status = client.get("/api/v1/status").json()

    assert status == {
        "catalogue_size": 0,
        "newest_derivation_age_seconds": None,
        "stale_count": 0,
    }


# --- Posting an observation for an archived trail: 409 -----------------------


def test_posting_an_observation_for_an_archived_trail_is_409(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    response = observe(client)

    assert response.status_code == 409
    assert response.json() == {"detail": "trail is archived"}


def test_a_409_archived_observation_stores_and_derives_nothing(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    observe(client)

    assert session.query(Observation).count() == 0
    assert session.query(Condition).count() == 0


def test_the_409_is_distinct_from_the_404_unknown_trail_body(client, session):
    """The trail exists and the route is correctly addressed; this is not a
    routing miss, and the worker must be able to tell the two apart."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    archived_response = observe(client)
    unknown_response = observe(client, "t_nope")

    assert archived_response.status_code == 409
    assert unknown_response.status_code == 404
    assert archived_response.json() != unknown_response.json()


def test_archived_check_runs_after_the_auth_guard(client, bare_client, session):
    """An unauthenticated request still gets 401, not 409 — the auth guard is
    the N1 dependency and runs before the route body at all."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    response = bare_client.post(
        "/api/v1/trails/t_ridgeway/observations",
        json={
            "observed_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(timespec="seconds"),
            "precipitation_mm_24h": 4.0,
            "precipitation_mm_72h": 22.0,
            "temperature_c": 14.5,
            "snow_depth_cm": 0.0,
        },
    )

    assert response.status_code == 401


def test_archived_check_runs_after_timestamp_bounds(client, session):
    """observations.py checks timestamp bounds before it even looks the trail
    up (the bounds check needs no trail row), so an out-of-bounds observed_at
    for an archived trail is still 422 -- the same answer as for any other
    trail. The archived 409 only ever fires once bounds and the trail lookup
    have already passed, which is what the next test pins."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    far_future = (datetime.now(UTC) + timedelta(days=1)).isoformat(timespec="seconds")
    response = observe(client, observed_at=far_future)

    assert response.status_code == 422
    assert response.json() == {"detail": "observed_at out of bounds"}


def test_archived_check_runs_before_storage_once_bounds_and_lookup_pass(client, session):
    """A well-formed, in-bounds observation for an archived trail is 409 --
    the archived guard runs after the trail is found but before anything is
    stored or derived."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    archive(client)

    response = observe(client)

    assert response.status_code == 409
    assert response.json() == {"detail": "trail is archived"}
    assert session.query(Observation).count() == 0
    assert session.query(Condition).count() == 0
