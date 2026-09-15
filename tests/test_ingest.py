"""POST /api/v1/trails/{id}/observations — the ingest surface.

Contract §3 (ingest), §3.2 (timestamp bounds), §4.1 (newest observed_at held).

Every `observed_at` here is anchored to the real clock, because §3.2 rejects
readings more than seven days old: a fixed calendar date would turn the whole
suite into 422s a week after it was written.
"""

from datetime import UTC, datetime, timedelta, timezone

from trailhead_api.models import Condition, Observation, Surface

from .conftest import make_trail

# A whole hour comfortably inside the bounds, so readings an hour either side
# of it are still valid.
T0 = (datetime.now(UTC) - timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)


def at(hours: float = 0.0, moment: datetime | None = None) -> str:
    """ISO-8601 with a `Z` suffix, `hours` after T0 (or after `moment`)."""
    value = (moment or T0) + timedelta(hours=hours)
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


BODY = {
    "observed_at": at(),
    "precipitation_mm_24h": 4.0,
    "precipitation_mm_72h": 22.0,
    "temperature_c": 14.5,
    "snow_depth_cm": 0.0,
}

OUT_OF_BOUNDS = {"detail": "observed_at out of bounds"}


def post(client, trail_id="t_ridgeway", **overrides):
    return client.post(f"/api/v1/trails/{trail_id}/observations", json={**BODY, **overrides})


def read_condition(client, trail_id="t_ridgeway"):
    return client.get(f"/api/v1/trails/{trail_id}").json()["condition"]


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
    """Contract §1 and §3: staleness is a property of the read, not the write."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    body = post(client).json()

    assert set(body) == {"trail_id", "condition"}
    assert set(body["condition"]) == {"status", "reason", "derived_at"}
    assert "stale" not in body["condition"]


def test_the_condition_is_already_updated_when_the_response_arrives(client, session):
    """Synchronous derivation: a 201 means the read surface already agrees."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    posted = post(client).json()
    read = read_condition(client)

    assert read["status"] == posted["condition"]["status"]
    assert read["reason"] == posted["condition"]["reason"]
    assert read["stale"] is False


def test_a_trail_moves_off_unknown_once_observed(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    assert read_condition(client)["status"] == "unknown"

    post(client)

    assert read_condition(client)["status"] == "muddy"


def test_a_later_observation_supersedes_the_earlier_condition(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    post(client, observed_at=at(0), precipitation_mm_72h=22.0)
    second = post(client, observed_at=at(1), precipitation_mm_72h=0.0)

    assert second.json()["condition"]["status"] == "good"
    assert read_condition(client)["status"] == "good"
    # Superseded, not edited — both derivations survive.
    assert len(client.get("/api/v1/trails").json()["trails"]) == 1
    assert session.query(Condition).count() == 2


def test_surface_drives_the_judgement(client, session):
    """Same weather, different trail: the rules read the API's own catalogue."""
    make_trail(session, "t_dirt", "Dirt Path", Surface.dirt)
    make_trail(session, "t_paved", "Paved Path", Surface.paved)

    assert post(client, "t_dirt").json()["condition"]["status"] == "muddy"
    assert post(client, "t_paved").json()["condition"]["status"] == "good"


# --- Idempotency, contract §3 ------------------------------------------------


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
    before = read_condition(client)

    for _ in range(3):
        post(client)

    assert read_condition(client) == before


def test_idempotency_ignores_how_the_offset_was_spelled(client, session):
    """The same instant written as Z and as +02:00 must collide."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    plus_two = T0.astimezone(timezone(timedelta(hours=2))).isoformat(timespec="seconds")

    first = post(client, observed_at=at())
    second = post(client, observed_at=plus_two)

    assert first.status_code == 201
    assert second.status_code == 200
    assert session.query(Observation).count() == 1


def test_a_different_observed_at_is_a_new_observation(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    assert post(client, observed_at=at(0)).status_code == 201
    assert post(client, observed_at=at(1)).status_code == 201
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
    """Contract §4: the worker must never send one. Silence would let it drift."""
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


# --- Timestamp bounds, contract §3.2 -----------------------------------------


def test_a_reading_six_minutes_ahead_is_422_and_moves_nothing(client, session):
    """§10 (§4.1): the bound at the door is what makes newest-held safe."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    post(client)
    before = read_condition(client)

    response = post(client, observed_at=at(0.1, moment=datetime.now(UTC)), snow_depth_cm=40.0)

    assert response.status_code == 422
    assert response.json() == OUT_OF_BOUNDS
    assert read_condition(client) == before
    assert session.query(Observation).count() == 1
    assert session.query(Condition).count() == 1


def test_a_reading_days_ahead_is_422(client, session):
    """What the worker's Open-Meteo adapter produced before its fix."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, observed_at=at(24 * 6, moment=datetime.now(UTC)))

    assert response.status_code == 422
    assert response.json() == OUT_OF_BOUNDS
    assert session.query(Observation).count() == 0


def test_a_reading_within_five_minutes_ahead_is_accepted_as_skew(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    moment = datetime.now(UTC) + timedelta(minutes=4)

    assert post(client, observed_at=moment.isoformat()).status_code == 201


def test_a_reading_more_than_seven_days_old_is_422(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    moment = datetime.now(UTC) - timedelta(days=7, minutes=1)

    response = post(client, observed_at=moment.isoformat())

    assert response.status_code == 422
    assert response.json() == OUT_OF_BOUNDS
    assert session.query(Observation).count() == 0


def test_a_reading_just_inside_seven_days_is_accepted(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    moment = datetime.now(UTC) - timedelta(days=6, hours=23)

    assert post(client, observed_at=moment.isoformat()).status_code == 201


def test_bounds_hold_whatever_offset_the_timestamp_is_written_in(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    ahead = (datetime.now(UTC) + timedelta(minutes=30)).astimezone(timezone(timedelta(hours=-8)))

    assert post(client, observed_at=ahead.isoformat()).status_code == 422


# --- Which observation a condition derives from, contract §4.1 ---------------


def test_the_v1_failure_an_older_reading_no_longer_rolls_the_trail_back(client, session):
    """§10 (§4.1) required test: good at T, an older impassable reading, then T+1h.

    In v1 the older reading flipped a good trail to impassable with a fresh
    derived_at and stale false. Under newest-held it is stored and ignored.
    """
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    good = post(client, observed_at=at(0), precipitation_mm_24h=0.0, precipitation_mm_72h=0.0)
    assert good.status_code == 201
    assert good.json()["condition"]["status"] == "good"
    read_before = read_condition(client)

    older = post(client, observed_at=at(-1), snow_depth_cm=40.0)

    assert older.status_code == 201
    assert older.json() == good.json()
    assert read_condition(client) == read_before
    assert session.query(Observation).count() == 2, "the older reading is still stored"
    assert session.query(Condition).count() == 1, "and derives nothing"

    newer = post(client, observed_at=at(1), precipitation_mm_24h=0.0, precipitation_mm_72h=22.0)

    assert newer.status_code == 201
    assert newer.json()["condition"]["status"] == "muddy"
    assert read_condition(client)["status"] == "muddy"
    assert session.query(Condition).count() == 2


def test_the_standing_condition_records_the_newest_observation(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    post(client, observed_at=at(0))
    post(client, observed_at=at(-2))

    condition = session.query(Condition).one()
    assert condition.based_on_observation_at == T0.replace(tzinfo=None)


def test_newest_held_is_per_trail(client, session):
    """An older reading on one trail is still the first, and newest, on another."""
    make_trail(session, "t_one", "One", Surface.dirt)
    make_trail(session, "t_two", "Two", Surface.dirt)

    post(client, "t_one", observed_at=at(0), precipitation_mm_72h=0.0)
    response = post(client, "t_two", observed_at=at(-2), precipitation_mm_72h=22.0)

    assert response.json()["condition"]["status"] == "muddy"
    assert read_condition(client, "t_one")["status"] == "good"
    assert read_condition(client, "t_two")["status"] == "muddy"


def test_retrying_an_older_reading_is_still_200_with_the_standing_condition(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    post(client, observed_at=at(0), precipitation_mm_72h=0.0)
    post(client, observed_at=at(-1), snow_depth_cm=40.0)

    retry = post(client, observed_at=at(-1), snow_depth_cm=40.0)

    assert retry.status_code == 200
    assert retry.json()["condition"]["status"] == "good"


def test_the_first_stored_reading_wins_a_tie(client, session):
    """(trail_id, observed_at) is unique: a second body for the same hour changes nothing."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    post(client, observed_at=at(0), precipitation_mm_72h=0.0)

    revised = post(client, observed_at=at(0), precipitation_mm_72h=22.0)

    assert revised.status_code == 200
    assert revised.json()["condition"]["status"] == "good"
    stored = session.query(Observation).one()
    assert stored.precipitation_mm_72h == 0.0


# --- What actually lands in storage -----------------------------------------


def test_the_observation_is_stored_with_every_field(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    post(client, temperature_c=-3.25)

    stored = session.query(Observation).one()
    assert stored.trail_id == "t_ridgeway"
    assert stored.observed_at == T0.replace(tzinfo=None)
    assert stored.precipitation_mm_24h == 4.0
    assert stored.precipitation_mm_72h == 22.0
    assert stored.temperature_c == -3.25
    assert stored.snow_depth_cm == 0.0


def test_the_condition_records_which_observation_it_came_from(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    post(client, observed_at=at())

    condition = session.query(Condition).one()
    assert condition.based_on_observation_at == T0.replace(tzinfo=None)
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
    read = read_condition(client)
    assert read["status"] == "snow"
    assert read["reason"] == "2 cm of snow on the trail"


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
        # Make only the duplicate lookup miss; leave every other query alone,
        # including the newest-held max(observed_at).
        text = str(statement)
        if "FROM observations" in text and "max(" not in text and calls["n"] == 0:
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
