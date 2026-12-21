"""The write surface is authenticated — N1, Contract §10 (2026-12-21).

Scheme agreed with the Worker builder: a static shared-secret bearer token,
checked by `require_service_token` on `trail_create.router` and
`observations.router` only. See `trailhead_api/auth.py`.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from trailhead_api.main import app
from trailhead_api.models import Observation, Trail

from .conftest import TEST_SERVICE_TOKEN, make_trail

MISSING_OR_INVALID = {"detail": "missing or invalid credential"}

TRAIL_BODY = {
    "id": "t_ridgeway",
    "name": "Ridgeway Loop",
    "latitude": 51.5741,
    "longitude": -1.7823,
    "surface": "dirt",
    "elevation_m": 340,
}


def observation_body() -> dict:
    moment = datetime.now(UTC) - timedelta(hours=1)
    return {
        "observed_at": moment.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "precipitation_mm_24h": 4.0,
        "precipitation_mm_72h": 22.0,
        "temperature_c": 14.5,
        "snow_depth_cm": 0.0,
    }


@pytest.fixture
def bare_client(session):
    """A TestClient with no Authorization header at all, unlike the shared
    `client` fixture which carries a valid one by default."""
    from trailhead_api.db import get_session

    app.dependency_overrides[get_session] = lambda: session
    yield TestClient(app)
    app.dependency_overrides.clear()


# --- POST /api/v1/trails -----------------------------------------------------


def test_creating_a_trail_with_no_credential_is_401(bare_client, session):
    response = bare_client.post("/api/v1/trails", json=TRAIL_BODY)

    assert response.status_code == 401
    assert response.json() == MISSING_OR_INVALID
    assert session.query(Trail).count() == 0


def test_creating_a_trail_with_the_wrong_credential_is_401(bare_client, session):
    response = bare_client.post(
        "/api/v1/trails",
        json=TRAIL_BODY,
        headers={"Authorization": "Bearer not-the-right-token"},
    )

    assert response.status_code == 401
    assert response.json() == MISSING_OR_INVALID
    assert session.query(Trail).count() == 0


def test_creating_a_trail_with_a_malformed_header_is_401(bare_client, session):
    """Not 'Bearer <token>' at all — e.g. the raw token, or a Basic header."""
    response = bare_client.post(
        "/api/v1/trails",
        json=TRAIL_BODY,
        headers={"Authorization": TEST_SERVICE_TOKEN},
    )

    assert response.status_code == 401
    assert response.json() == MISSING_OR_INVALID


def test_creating_a_trail_with_the_right_credential_succeeds(bare_client, session):
    """The N1 acceptance case: authenticated write still works end to end."""
    response = bare_client.post(
        "/api/v1/trails",
        json=TRAIL_BODY,
        headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"},
    )

    assert response.status_code == 201
    assert session.query(Trail).count() == 1


# --- POST /api/v1/trails/{id}/observations -----------------------------------


def test_posting_an_observation_with_no_credential_is_401(bare_client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.post(
        "/api/v1/trails/t_ridgeway/observations", json=observation_body()
    )

    assert response.status_code == 401
    assert response.json() == MISSING_OR_INVALID
    assert session.query(Observation).count() == 0


def test_posting_an_observation_with_the_wrong_credential_is_401(bare_client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.post(
        "/api/v1/trails/t_ridgeway/observations",
        json=observation_body(),
        headers={"Authorization": "Bearer not-the-right-token"},
    )

    assert response.status_code == 401
    assert session.query(Observation).count() == 0


def test_an_unauthenticated_post_is_rejected_before_the_trail_lookup(bare_client, session):
    """401 beats 404: a missing credential is checked before anything else,
    so an attacker cannot use the response to enumerate trail ids."""
    response = bare_client.post(
        "/api/v1/trails/t_does_not_exist/observations", json=observation_body()
    )

    assert response.status_code == 401


def test_posting_an_observation_with_the_right_credential_succeeds(bare_client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.post(
        "/api/v1/trails/t_ridgeway/observations",
        json=observation_body(),
        headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"},
    )

    assert response.status_code == 201
    assert session.query(Observation).count() == 1


# --- Reads stay open ----------------------------------------------------------


def test_listing_trails_needs_no_credential(bare_client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.get("/api/v1/trails")

    assert response.status_code == 200
    assert len(response.json()["trails"]) == 1


def test_getting_one_trail_needs_no_credential(bare_client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.get("/api/v1/trails/t_ridgeway")

    assert response.status_code == 200


def test_health_needs_no_credential(bare_client, session):
    assert bare_client.get("/health").status_code == 200


def test_reading_a_forecast_needs_no_credential(bare_client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.get("/api/v1/trails/t_ridgeway/forecast")

    assert response.status_code == 200


def test_posting_a_forecast_needs_no_credential(bare_client, session):
    """N1's ASSIGN names only the two write routes above; forecast ingest is
    unchanged unless the lead extends the scope."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.post(
        "/api/v1/trails/t_ridgeway/forecast",
        json={
            "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds").replace(
                "+00:00", "Z"
            ),
            "days": [],
        },
    )

    # Whatever the forecast router's own validation says about an empty `days`
    # list, it must not be a 401 — this surface was not named in N1's scope.
    assert response.status_code != 401


def test_the_ui_page_needs_no_credential(bare_client, session):
    assert bare_client.get("/").status_code == 200


# --- Rotation: either of two configured tokens is accepted -------------------


def test_either_of_two_configured_tokens_is_accepted(bare_client, session, monkeypatch):
    monkeypatch.setenv(
        "TRAILHEAD_SERVICE_TOKENS", f"{TEST_SERVICE_TOKEN},a-second-rotated-token"
    )

    first = bare_client.post(
        "/api/v1/trails",
        json=TRAIL_BODY,
        headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"},
    )
    second = bare_client.post(
        "/api/v1/trails",
        json={**TRAIL_BODY, "id": "t_second"},
        headers={"Authorization": "Bearer a-second-rotated-token"},
    )

    assert first.status_code == 201
    assert second.status_code == 201


def test_a_token_not_in_the_configured_list_is_still_401_during_rotation(
    bare_client, session, monkeypatch
):
    monkeypatch.setenv(
        "TRAILHEAD_SERVICE_TOKENS", f"{TEST_SERVICE_TOKEN},a-second-rotated-token"
    )

    response = bare_client.post(
        "/api/v1/trails",
        json=TRAIL_BODY,
        headers={"Authorization": "Bearer neither-of-the-two"},
    )

    assert response.status_code == 401


def test_no_tokens_configured_rejects_every_credential(bare_client, session, monkeypatch):
    """An operational misconfiguration must fail closed, not open."""
    monkeypatch.delenv("TRAILHEAD_SERVICE_TOKENS", raising=False)

    response = bare_client.post(
        "/api/v1/trails",
        json=TRAIL_BODY,
        headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"},
    )

    assert response.status_code == 401
