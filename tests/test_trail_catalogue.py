"""GET /api/v1/trails and /api/v1/trails/{id} — the public read surface."""

from datetime import timedelta

from trailhead_api.models import Status, Surface
from trailhead_api.schemas import NEVER_DERIVED_REASON

from .conftest import make_condition, make_trail, recent

TRAIL_KEYS = {"id", "name", "latitude", "longitude", "surface", "elevation_m", "condition", "archived"}
CONDITION_KEYS = {"status", "reason", "derived_at", "stale"}


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_coordinates_are_served(client, session):
    """The worker cannot poll weather without these, and must never default them.

    A trail served without coordinates would leave the worker with nothing to
    fetch; a worker that substituted (0, 0) would post real-looking
    observations for a point in the Gulf of Guinea.
    """
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    for trail in (
        client.get("/api/v1/trails").json()["trails"][0],
        client.get("/api/v1/trails/t_ridgeway").json(),
    ):
        assert trail["latitude"] == 51.5
        assert trail["longitude"] == -1.2


def test_coordinates_are_served_even_when_never_derived(client, session):
    """A trail with no condition is exactly the one the worker most needs to poll."""
    make_trail(session, "t_new", "Newly Added Trail")

    trail = client.get("/api/v1/trails", params={"status": "unknown"}).json()["trails"][0]

    assert trail["latitude"] == 51.5
    assert trail["longitude"] == -1.2
    assert trail["condition"]["status"] == "unknown"


def test_negative_and_fractional_coordinates_survive_the_round_trip(client, session):
    """Sign and precision are load-bearing: a dropped minus sign is another hemisphere."""
    trail = make_trail(session, "t_south", "Southern Track")
    trail.latitude = -45.8762
    trail.longitude = 170.5028
    session.commit()

    body = client.get("/api/v1/trails/t_south").json()

    assert body["latitude"] == -45.8762
    assert body["longitude"] == 170.5028


def test_list_returns_trails_with_their_condition(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt, 340)
    make_condition(
        session,
        "t_ridgeway",
        Status.muddy,
        "22 mm of rain in the last 72 h on a dirt surface",
    )

    body = client.get("/api/v1/trails").json()

    assert len(body["trails"]) == 1
    trail = body["trails"][0]
    assert trail["id"] == "t_ridgeway"
    assert trail["name"] == "Ridgeway Loop"
    assert trail["surface"] == "dirt"
    assert trail["elevation_m"] == 340
    assert trail["condition"]["status"] == "muddy"
    assert trail["condition"]["reason"] == "22 mm of rain in the last 72 h on a dirt surface"
    assert trail["condition"]["stale"] is False
    assert trail["condition"]["derived_at"].endswith("Z")


def test_response_shape_is_exactly_the_contract(client, session):
    """Pin the key set. An accidental extra field is a contract change."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.good, "dry")

    trail = client.get("/api/v1/trails").json()["trails"][0]

    assert set(trail) == TRAIL_KEYS
    assert set(trail["condition"]) == CONDITION_KEYS
    # Still stored-only: nothing consumes it yet.
    assert "based_on_observation_at" not in trail["condition"]


def test_trail_without_observations_is_unknown_not_absent(client, session):
    """Absence of evidence is not good news, and must not drop the trail."""
    make_trail(session, "t_new", "Newly Added Trail")

    body = client.get("/api/v1/trails").json()

    assert len(body["trails"]) == 1
    assert body["trails"][0]["condition"] == {
        "status": "unknown",
        "reason": NEVER_DERIVED_REASON,
        "derived_at": None,
        "stale": True,
    }


def test_condition_older_than_six_hours_is_marked_stale(client, session):
    make_trail(session, "t_old", "Long Forgotten")
    make_condition(session, "t_old", Status.good, "dry", derived_at=recent(hours=7))

    trail = client.get("/api/v1/trails").json()["trails"][0]

    # Served anyway: a stale answer with a visible age beats a 503.
    assert trail["condition"]["status"] == "good"
    assert trail["condition"]["stale"] is True


def test_current_condition_is_the_latest_derivation(client, session):
    """Conditions are superseded, not edited — the newest one wins."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.impassable, "old news", derived_at=recent(hours=5))
    make_condition(session, "t_ridgeway", Status.good, "dried out", derived_at=recent(hours=1))

    trail = client.get("/api/v1/trails").json()["trails"][0]

    assert trail["condition"]["status"] == "good"
    assert trail["condition"]["reason"] == "dried out"


def test_superseded_condition_does_not_duplicate_the_trail(client, session):
    """The join must yield one row per trail, not one per derivation."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.muddy, "wet", derived_at=recent(hours=4))
    make_condition(session, "t_ridgeway", Status.good, "dry", derived_at=recent(hours=2))

    body = client.get("/api/v1/trails").json()

    assert len(body["trails"]) == 1


def _catalogue(session):
    make_trail(session, "t_good", "Alpha Ridge", Surface.paved)
    make_condition(session, "t_good", Status.good, "dry")
    make_trail(session, "t_muddy", "Bravo Bottom", Surface.dirt)
    make_condition(session, "t_muddy", Status.muddy, "wet")
    make_trail(session, "t_snow", "Charlie Col", Surface.rock)
    make_condition(session, "t_snow", Status.snow, "snowy")
    make_trail(session, "t_impassable", "Delta Deep", Surface.dirt)
    make_condition(session, "t_impassable", Status.impassable, "buried")
    make_trail(session, "t_unknown", "Echo Edge", Surface.gravel)


def test_unfiltered_list_includes_every_trail(client, session):
    _catalogue(session)

    body = client.get("/api/v1/trails").json()

    assert len(body["trails"]) == 5


def test_filter_by_each_derived_status(client, session):
    _catalogue(session)

    for status, expected_id in [
        ("good", "t_good"),
        ("muddy", "t_muddy"),
        ("snow", "t_snow"),
        ("impassable", "t_impassable"),
    ]:
        body = client.get("/api/v1/trails", params={"status": status}).json()
        assert [t["id"] for t in body["trails"]] == [expected_id], status


def test_filter_by_unknown_selects_trails_with_no_condition(client, session):
    """The case a naive `WHERE status = ?` silently drops."""
    _catalogue(session)

    body = client.get("/api/v1/trails", params={"status": "unknown"}).json()

    assert [t["id"] for t in body["trails"]] == ["t_unknown"]
    assert body["trails"][0]["condition"]["status"] == "unknown"


def test_filter_by_unknown_ignores_a_superseded_trail(client, session):
    """A trail that has ever been derived is not unknown."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.good, "dry", derived_at=recent(hours=9))

    body = client.get("/api/v1/trails", params={"status": "unknown"}).json()

    assert body["trails"] == []


def test_unrecognised_status_filter_is_rejected(client, session):
    assert client.get("/api/v1/trails", params={"status": "swampy"}).status_code == 422


def test_list_ordering_is_stable(client, session):
    _catalogue(session)

    first = [t["id"] for t in client.get("/api/v1/trails").json()["trails"]]
    second = [t["id"] for t in client.get("/api/v1/trails").json()["trails"]]

    assert first == second


def test_get_one_trail(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt, 340)
    make_condition(session, "t_ridgeway", Status.muddy, "wet")

    response = client.get("/api/v1/trails/t_ridgeway")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == TRAIL_KEYS
    assert body["id"] == "t_ridgeway"
    assert body["condition"]["status"] == "muddy"


def test_get_one_trail_never_derived(client, session):
    make_trail(session, "t_new", "Newly Added Trail")

    body = client.get("/api/v1/trails/t_new").json()

    assert body["condition"]["status"] == "unknown"
    assert body["condition"]["derived_at"] is None
    assert body["condition"]["stale"] is True


def test_get_unknown_trail_is_404(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    assert client.get("/api/v1/trails/t_nope").status_code == 404


def test_observation_pair_is_unique(session):
    """The ingest work inherits this constraint rather than migrating for it."""
    from sqlalchemy.exc import IntegrityError

    from trailhead_api.models import Observation

    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    observed_at = recent(hours=1) - timedelta(minutes=30)
    for _ in range(2):
        session.add(
            Observation(
                trail_id="t_ridgeway",
                observed_at=observed_at,
                precipitation_mm_24h=4.0,
                precipitation_mm_72h=22.0,
                temperature_c=14.5,
                snow_depth_cm=0.0,
            )
        )
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
    else:
        raise AssertionError("duplicate (trail_id, observed_at) should have been rejected")
