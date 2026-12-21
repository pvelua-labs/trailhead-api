"""POST /api/v1/trails — the write surface, contract §2.

Also the list guarantees the §5 settlement rests on (contract §10, 2026-09-15):
(a) every trail is listed, (b) a create and an accepted observation are both
visible in the very next list.
"""

import pytest

from trailhead_api.models import Condition, Surface, Trail
from trailhead_api.schemas import NEVER_DERIVED_REASON

from .conftest import recent

BODY = {
    "id": "t_ridgeway",
    "name": "Ridgeway Loop",
    "latitude": 51.5741,
    "longitude": -1.7823,
    "surface": "dirt",
    "elevation_m": 340,
}

UNKNOWN = {"status": "unknown", "reason": NEVER_DERIVED_REASON, "derived_at": None, "stale": True}


def create(client, **overrides):
    return client.post("/api/v1/trails", json={**BODY, **overrides})


def z(moment) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def test_creating_returns_201_with_the_full_trail_and_an_unknown_condition(client, session):
    response = create(client)

    assert response.status_code == 201
    # N4: a freshly created trail is never archived.
    assert response.json() == {**BODY, "condition": UNKNOWN, "archived": False}


def test_the_created_trail_is_stored_as_sent(client, session):
    create(client, latitude=-45.8762, longitude=170.5028, surface="gravel", elevation_m=-12)

    stored = session.get(Trail, "t_ridgeway")
    assert stored.latitude == -45.8762
    assert stored.longitude == 170.5028
    assert stored.surface is Surface.gravel
    assert stored.elevation_m == -12


def test_the_created_trail_is_readable_by_id(client, session):
    create(client)

    response = client.get("/api/v1/trails/t_ridgeway")

    assert response.status_code == 200
    assert response.json() == {**BODY, "condition": UNKNOWN, "archived": False}


# --- The §5 guarantees: the worker discovers trails by re-listing -----------


def test_a_created_trail_is_in_the_next_list_as_unknown(client, session):
    """§10 (a) and (b): no cache, no default filter, nothing hidden."""
    create(client)

    trails = client.get("/api/v1/trails").json()["trails"]

    assert [t["id"] for t in trails] == ["t_ridgeway"]
    assert trails[0]["condition"] == UNKNOWN


def test_after_an_accepted_observation_the_list_shows_a_derived_at(client, session):
    """§10 (b'): the worker's unobserved-trail alarm keys on exactly this."""
    create(client)
    posted = client.post(
        "/api/v1/trails/t_ridgeway/observations",
        json={
            "observed_at": z(recent(hours=1)),
            "precipitation_mm_24h": 0.0,
            "precipitation_mm_72h": 0.0,
            "temperature_c": 12.0,
            "snow_depth_cm": 0.0,
        },
    )
    assert posted.status_code == 201

    trail = client.get("/api/v1/trails").json()["trails"][0]

    assert trail["condition"]["derived_at"] is not None
    assert trail["condition"]["status"] == "good"


def test_every_created_trail_is_listed(client, session):
    for index in range(5):
        assert create(client, id=f"t_trail_{index}", name=f"Trail {index}").status_code == 201

    assert len(client.get("/api/v1/trails").json()["trails"]) == 5


# --- 409 ---------------------------------------------------------------------


def test_a_duplicate_id_is_409_and_changes_nothing(client, session):
    create(client)

    response = create(client, name="Something Else", latitude=10.0)

    assert response.status_code == 409
    assert response.json() == {"detail": "trail exists"}
    stored = session.get(Trail, "t_ridgeway")
    assert stored.name == "Ridgeway Loop"
    assert stored.latitude == 51.5741


def test_recreating_does_not_disturb_an_existing_condition(client, session):
    create(client)
    client.post(
        "/api/v1/trails/t_ridgeway/observations",
        json={
            "observed_at": z(recent(hours=1)),
            "precipitation_mm_24h": 0.0,
            "precipitation_mm_72h": 22.0,
            "temperature_c": 12.0,
            "snow_depth_cm": 0.0,
        },
    )

    assert create(client).status_code == 409
    assert session.query(Condition).count() == 1
    assert client.get("/api/v1/trails/t_ridgeway").json()["condition"]["status"] == "muddy"


# --- 422 ---------------------------------------------------------------------


@pytest.mark.parametrize("field", sorted(BODY))
def test_every_field_is_required(client, session, field):
    body = {k: v for k, v in BODY.items() if k != field}

    response = client.post("/api/v1/trails", json=body)

    assert response.status_code == 422
    assert field in response.json()["detail"]
    assert session.query(Trail).count() == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("latitude", 90.0001),
        ("latitude", -90.0001),
        ("longitude", 180.0001),
        ("longitude", -180.0001),
        ("latitude", None),
        ("latitude", "51.5"),
        ("latitude", True),
        ("surface", "mud"),
        ("surface", "Dirt"),
        ("elevation_m", 340.5),
        ("elevation_m", 340.0),
        ("elevation_m", "340"),
        ("elevation_m", None),
        ("name", ""),
        ("name", "x" * 121),
        ("id", "ridgeway"),
        ("id", "t_"),
        ("id", "t_Ridgeway"),
        ("id", "t_ridge-way"),
        ("id", "t_" + "a" * 49),
        ("id", "t_ridgeway\n"),
        ("id", 7),
    ],
)
def test_invalid_values_are_422(client, session, field, value):
    response = create(client, **{field: value})

    assert response.status_code == 422, response.json()
    assert session.query(Trail).count() == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("latitude", 90),
        ("latitude", -90),
        ("longitude", 180),
        ("longitude", -180),
        ("latitude", 0),
        ("name", "x" * 120),
        ("name", "x"),
        ("id", "t_" + "a" * 48),
        ("id", "t_a"),
        ("id", "t_0_ridge_9"),
        ("elevation_m", 0),
        ("elevation_m", -430),
    ],
)
def test_boundary_values_are_accepted(client, session, field, value):
    assert create(client, **{field: value}).status_code == 201


@pytest.mark.parametrize("surface", ["dirt", "gravel", "paved", "rock"])
def test_every_surface_in_the_enum_is_accepted(client, session, surface):
    assert create(client, surface=surface).status_code == 201


def test_an_extra_field_is_422(client, session):
    """A client sending a condition must not believe it was honoured."""
    response = create(client, condition={"status": "good"})

    assert response.status_code == 422
    assert "condition" in response.json()["detail"]


def test_the_422_detail_is_one_string_naming_what_was_wrong(client, session):
    """§2 fixes the body as {"detail": "<what was wrong>"} — not FastAPI's list."""
    response = create(client, latitude=91)

    body = response.json()
    assert set(body) == {"detail"}
    assert isinstance(body["detail"], str)
    assert "latitude" in body["detail"]


def test_a_body_that_is_not_json_is_422_with_a_string_detail(client, session):
    response = client.post(
        "/api/v1/trails", content="{not json", headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)


def test_the_string_detail_does_not_leak_onto_the_ingest_surface(client, session):
    """The override is scoped to §2; ingest's 422 shape is unchanged."""
    create(client)

    response = client.post("/api/v1/trails/t_ridgeway/observations", json={"observed_at": "nope"})

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
