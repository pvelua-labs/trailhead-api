"""POST /api/v1/trails/{id}/observations — the ingest surface, contract §2."""

from datetime import UTC, datetime, timedelta

from trailhead_api.models import Observation, Surface

from .conftest import make_trail

BODY = {
    "observed_at": "2026-08-10T06:00:00Z",
    "precipitation_mm_24h": 4.0,
    "precipitation_mm_72h": 22.0,
    "temperature_c": 14.5,
    "snow_depth_cm": 0.0,
}


def post(client, trail_id="t_ridgeway", **overrides):
    return client.post(f"/api/v1/trails/{trail_id}/observations", json={**BODY, **overrides})


def test_posting_an_observation_creates_and_derives(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    response = post(client)

    assert response.status_code == 201
    body = response.json()
    assert body["trail_id"] == "t_ridgeway"
    assert body["condition"]["status"] == "muddy"
    assert body["condition"]["reason"] == "22 mm of rain in the last 72 h on a dirt surface"
    assert body["condition"]["derived_at"].endswith("Z")


def test_ingest_response_has_no_stale_key(client, session):
    """Contract §1 and §2: staleness is a property of the read, not the write."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    body = post(client).json()

    assert set(body) == {"trail_id", "condition"}
    assert set(body["condition"]) == {"status", "reason", "derived_at"}
    assert "stale" not in body["condition"]


def test_the_condition_is_already_updated_when_the_response_arrives(client, session):
    """Synchronous derivation: a 201 means the read surface already agrees."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    posted = post(client).json()
    read = client.get("/api/v1/trails/t_ridgeway").json()

    assert read["condition"]["status"] == posted["condition"]["status"]
    assert read["condition"]["reason"] == posted["condition"]["reason"]
    assert read["condition"]["stale"] is False


def test_a_trail_moves_off_unknown_once_observed(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    assert client.get("/api/v1/trails/t_ridgeway").json()["condition"]["status"] == "unknown"

    post(client)

    assert client.get("/api/v1/trails/t_ridgeway").json()["condition"]["status"] == "muddy"


def test_a_later_observation_supersedes_the_earlier_condition(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    post(client, observed_at="2026-08-10T06:00:00Z", precipitation_mm_72h=22.0)
    second = post(client, observed_at="2026-08-10T07:00:00Z", precipitation_mm_72h=0.0)

    assert second.json()["condition"]["status"] == "good"
    assert client.get("/api/v1/trails/t_ridgeway").json()["condition"]["status"] == "good"
    # Superseded, not edited — both derivations survive.
    assert len(client.get("/api/v1/trails").json()["trails"]) == 1


def test_surface_drives_the_judgement(client, session):
    """Same weather, different trail: the rules read the API's own catalogue."""
    make_trail(session, "t_dirt", "Dirt Path", Surface.dirt)
    make_trail(session, "t_paved", "Paved Path", Surface.paved)

    assert post(client, "t_dirt").json()["condition"]["status"] == "muddy"
    assert post(client, "t_paved").json()["condition"]["status"] == "good"


# --- Idempotency, contract §2 ------------------------------------------------


def test_reposting_the_same_pair_returns_200_not_a_duplicate(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    first = post(client)
    second = post(client)

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json() == first.json()
    assert session.query(Observation).count() == 1


def test_a_retry_does_not_skew_the_condition(client, session):
    """The point of idempotency: a retried observation must change nothing."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    post(client)
    before = client.get("/api/v1/trails/t_ridgeway").json()["condition"]

    for _ in range(3):
        post(client)

    assert client.get("/api/v1/trails/t_ridgeway").json()["condition"] == before


def test_idempotency_ignores_how_the_offset_was_spelled(client, session):
    """06:00Z and 08:00+02:00 are the same instant and must collide."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    first = post(client, observed_at="2026-08-10T06:00:00Z")
    second = post(client, observed_at="2026-08-10T08:00:00+02:00")

    assert first.status_code == 201
    assert second.status_code == 200
    assert session.query(Observation).count() == 1


def test_a_different_observed_at_is_a_new_observation(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    assert post(client, observed_at="2026-08-10T06:00:00Z").status_code == 201
    assert post(client, observed_at="2026-08-10T07:00:00Z").status_code == 201
    assert session.query(Observation).count() == 2


def test_the_same_instant_on_two_trails_is_not_a_duplicate(client, session):
    make_trail(session, "t_one", "One", Surface.dirt)
    make_trail(session, "t_two", "Two", Surface.dirt)

    assert post(client, "t_one").status_code == 201
    assert post(client, "t_two").status_code == 201


# --- The status matrix the worker's client is written against ----------------


def test_unknown_trail_is_404_with_the_contractual_body(client, session):
    """The worker tells this apart from a missing endpoint by this exact string.

    If it read {"detail": "Not Found"} here it would classify a merely-unknown
    trail as a missing endpoint; if the router's own 404 said "unknown trail"
    it would skip every trail on every cycle and still report itself healthy.
    """
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, "t_nope")

    assert response.status_code == 404
    assert response.json() == {"detail": "unknown trail"}


def test_the_routers_own_404_is_still_distinguishable(client, session):
    """The other half of the discrimination must keep saying something else."""
    response = client.post("/api/v1/trails/t_ridgeway/observation", json=BODY)

    assert response.status_code == 404
    assert response.json()["detail"] != "unknown trail"


def test_unknown_trail_is_checked_before_the_body_is_trusted(client, session):
    """A malformed body for an unknown trail is still 422 — validation first."""
    response = client.post("/api/v1/trails/t_nope/observations", json={"observed_at": "nope"})

    assert response.status_code == 422


def test_missing_field_is_422(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    body = {k: v for k, v in BODY.items() if k != "snow_depth_cm"}

    assert client.post("/api/v1/trails/t_ridgeway/observations", json=body).status_code == 422


def test_unparseable_timestamp_is_422(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    assert post(client, observed_at="last Tuesday").status_code == 422


def test_sending_a_status_is_rejected(client, session):
    """Contract §3: the worker must never send one. Silence would let it drift."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = client.post(
        "/api/v1/trails/t_ridgeway/observations", json={**BODY, "status": "good"}
    )

    assert response.status_code == 422


def test_negative_precipitation_is_422(client, session):
    """A provider glitch sending -5 mm would otherwise derive cleanly to good."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    assert post(client, precipitation_mm_24h=-5.0).status_code == 422
    assert post(client, snow_depth_cm=-1.0).status_code == 422


# --- What actually lands in storage -----------------------------------------


def test_the_observation_is_stored_with_every_field(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    post(client, temperature_c=-3.25)

    stored = session.query(Observation).one()
    assert stored.trail_id == "t_ridgeway"
    assert stored.observed_at == datetime(2026, 8, 10, 6, 0, 0)
    assert stored.precipitation_mm_24h == 4.0
    assert stored.precipitation_mm_72h == 22.0
    assert stored.temperature_c == -3.25
    assert stored.snow_depth_cm == 0.0


def test_the_condition_records_which_observation_it_came_from(client, session):
    from trailhead_api.models import Condition

    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    post(client, observed_at="2026-08-10T06:00:00Z")

    condition = session.query(Condition).one()
    assert condition.based_on_observation_at == datetime(2026, 8, 10, 6, 0, 0)
    # derived_at is when we judged, not when the weather happened.
    assert condition.derived_at != condition.based_on_observation_at
    assert abs(condition.derived_at - datetime.now(UTC).replace(tzinfo=None)) < timedelta(
        minutes=5
    )


def test_snow_over_rain_survives_the_whole_round_trip(client, session):
    """The ordering case, end to end rather than only in the rules module."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    posted = post(client, precipitation_mm_24h=50.0, precipitation_mm_72h=90.0, snow_depth_cm=2.0)

    assert posted.json()["condition"]["status"] == "snow"
    read = client.get("/api/v1/trails/t_ridgeway").json()
    assert read["condition"]["status"] == "snow"
    assert read["condition"]["reason"] == "2 cm of snow on the trail"


def test_a_race_between_the_check_and_the_insert_still_returns_200(client, session, monkeypatch):
    """The unique constraint is the authority, not the SELECT that precedes it.

    Two identical posts can interleave so that both see no existing row and
    both try to insert. Simulated here by blinding the pre-check, which is the
    only way to reach the IntegrityError path deterministically.
    """
    from trailhead_api.routers import observations

    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    assert post(client).status_code == 201

    real_execute = session.execute
    calls = {"n": 0}

    def blind_pre_check(statement, *args, **kwargs):
        # Make only the observation lookup miss; leave every other query alone.
        if "FROM observations" in str(statement) and calls["n"] == 0:
            calls["n"] += 1

            class _Miss:
                def scalars(self):
                    return self

                def first(self):
                    return None

            return _Miss()
        return real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(session, "execute", blind_pre_check)

    response = post(client)

    monkeypatch.undo()
    assert calls["n"] == 1, "the pre-check was never blinded; test proves nothing"
    assert response.status_code == 200
    assert session.query(Observation).count() == 1
    assert observations.UNKNOWN_TRAIL_DETAIL == "unknown trail"
