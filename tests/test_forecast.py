"""The forecast surface — contract §9, and the §10 entry of 2026-09-17.

Dates are relative to the real clock throughout: §9.2 rejects a forecast day of
today or earlier, so a fixed calendar date would make the whole file 422 a day
after it was written.
"""

from datetime import UTC, datetime, timedelta

import pytest

from trailhead_api.models import Condition, Forecast, ForecastDay, Surface

from .conftest import make_trail

TODAY = datetime.now(UTC).date()
OUT_OF_BOUNDS = {"detail": "retrieved_at out of bounds"}


def z(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def day(offset: int = 1, **overrides) -> dict:
    """A complete forecast day, `offset` days after today."""
    return {
        "date": (TODAY + timedelta(days=offset)).isoformat(),
        "precipitation_mm": 0.0,
        "precipitation_probability_max_pct": 10,
        "temperature_min_c": 8.0,
        "temperature_max_c": 15.0,
        "snowfall_cm": 0.0,
        **overrides,
    }


def body(days=None, retrieved_at: str | None = None) -> dict:
    return {
        "retrieved_at": retrieved_at or z(datetime.now(UTC) - timedelta(minutes=1)),
        "days": days if days is not None else [day(1), day(2)],
    }


def post(client, trail_id="t_ridgeway", **kwargs):
    return client.post(f"/api/v1/trails/{trail_id}/forecast", json=body(**kwargs))


def get(client, trail_id="t_ridgeway"):
    return client.get(f"/api/v1/trails/{trail_id}/forecast")


# --- The happy path ----------------------------------------------------------


def test_a_forecast_is_stored_and_read_back(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    response = post(client)

    assert response.status_code == 201
    posted = response.json()
    assert posted["trail_id"] == "t_ridgeway"
    assert posted["retrieved_at"].endswith("Z")
    assert [d["date"] for d in posted["days"]] == [
        (TODAY + timedelta(days=1)).isoformat(),
        (TODAY + timedelta(days=2)).isoformat(),
    ]
    assert get(client).json() == posted


def test_fourteen_days_is_the_realistic_shape(client, session):
    """§9.2: 15 is a maximum, and a conforming worker sends 14 today."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, days=[day(n) for n in range(1, 15)])

    assert response.status_code == 201
    assert len(response.json()["days"]) == 14


def test_fifteen_days_is_accepted_as_the_cap(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    assert post(client, days=[day(n) for n in range(1, 16)]).status_code == 201


def test_every_day_carries_a_status_and_a_reason(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    days = post(client).json()["days"]

    for served in days:
        assert served["status"] in {"good", "muddy", "snow", "impassable"}
        assert served["reason"]


def test_the_read_surface_has_no_stale_key_anywhere(client, session):
    """§9.3: a forecast row has two ages and one boolean cannot carry both."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    post(client)

    payload = get(client).json()

    assert set(payload) == {"trail_id", "retrieved_at", "days"}
    assert "stale" not in payload
    for served in payload["days"]:
        assert set(served) == {
            "date",
            "status",
            "reason",
            "precipitation_mm",
            "precipitation_probability_max_pct",
            "temperature_min_c",
            "temperature_max_c",
            "snowfall_cm",
        }
        assert "stale" not in served


def test_days_are_sorted_by_date_whatever_order_they_arrive_in(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    served = post(client, days=[day(3), day(1), day(2)]).json()["days"]

    assert [d["date"] for d in served] == sorted(d["date"] for d in served)


def test_no_forecast_held_is_an_empty_series_not_a_404(client, session):
    """§9.3 guarantee f4."""
    make_trail(session, "t_new", "Newly Added Trail")

    response = get(client, "t_new")

    assert response.status_code == 200
    assert response.json() == {"trail_id": "t_new", "retrieved_at": None, "days": []}


# --- Replacement, §9.2 -------------------------------------------------------


def test_a_newer_retrieved_at_replaces_the_whole_forecast(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    post(client, days=[day(1), day(2), day(3)])

    newer = post(
        client,
        days=[day(1, precipitation_mm=1.5)],
        retrieved_at=z(datetime.now(UTC)),
    )

    assert newer.status_code == 201
    assert len(newer.json()["days"]) == 1, "the previous days went with the forecast"
    assert newer.json()["days"][0]["precipitation_mm"] == 1.5
    assert session.query(ForecastDay).count() == 1


def test_an_older_retrieved_at_is_200_and_changes_nothing(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    first = post(client, retrieved_at=z(datetime.now(UTC) - timedelta(minutes=1)))

    older = post(
        client,
        days=[day(1, precipitation_mm=99.0)],
        retrieved_at=z(datetime.now(UTC) - timedelta(hours=2)),
    )

    assert older.status_code == 200
    assert older.json() == first.json()
    assert get(client).json() == first.json()


def test_the_same_retrieved_at_again_is_200_and_changes_nothing(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    stamp = z(datetime.now(UTC) - timedelta(minutes=1))
    first = post(client, retrieved_at=stamp)

    repeat = post(client, days=[day(1, precipitation_mm=99.0)], retrieved_at=stamp)

    assert repeat.status_code == 200
    assert repeat.json() == first.json()


# --- retrieved_at bounds, §9.2 guarantee f2 ----------------------------------


def test_retrieved_at_six_minutes_ahead_is_422_and_stores_nothing(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, retrieved_at=z(datetime.now(UTC) + timedelta(minutes=6)))

    assert response.status_code == 422
    assert response.json() == OUT_OF_BOUNDS
    assert session.query(Forecast).count() == 0


def test_retrieved_at_within_five_minutes_ahead_is_accepted_as_skew(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    stamp = z(datetime.now(UTC) + timedelta(minutes=4))

    assert post(client, retrieved_at=stamp).status_code == 201


def test_retrieved_at_three_days_old_is_422(client, session):
    """A forecast issued days ago is not a forecast."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, retrieved_at=z(datetime.now(UTC) - timedelta(days=3)))

    assert response.status_code == 422
    assert response.json() == OUT_OF_BOUNDS
    assert session.query(Forecast).count() == 0


def test_retrieved_at_just_inside_two_days_is_accepted(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    stamp = z(datetime.now(UTC) - timedelta(days=1, hours=23))

    assert post(client, retrieved_at=stamp).status_code == 201


# --- The days rules, §9.2 guarantee f1 ---------------------------------------


def test_sixteen_days_is_422_and_stores_nothing(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, days=[day(n) for n in range(1, 17)])

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)
    assert session.query(Forecast).count() == 0


def test_an_empty_days_list_is_422(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    assert post(client, days=[]).status_code == 422


@pytest.mark.parametrize(
    "field",
    [
        "date",
        "precipitation_mm",
        "precipitation_probability_max_pct",
        "temperature_min_c",
        "temperature_max_c",
        "snowfall_cm",
    ],
)
def test_a_day_missing_any_field_is_422(client, session, field):
    """§9.2: a null day is unrepresentable, not merely discouraged."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    incomplete = {k: v for k, v in day(1).items() if k != field}

    response = post(client, days=[incomplete])

    assert response.status_code == 422
    assert field in response.json()["detail"]
    assert session.query(Forecast).count() == 0


def test_a_day_with_an_extra_field_is_422(client, session):
    """A client must not send a status and believe it was honoured (§4)."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, days=[day(1, status="good")])

    assert response.status_code == 422
    assert "status" in response.json()["detail"]


def test_duplicate_dates_are_422_and_store_nothing(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, days=[day(1), day(1, precipitation_mm=5.0)])

    assert response.status_code == 422
    assert "unique" in response.json()["detail"]
    assert session.query(Forecast).count() == 0


def test_a_forecast_day_for_today_is_422(client, session):
    """One day, one source: today's judgement comes from observations (§4.1)."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, days=[day(0), day(1)])

    assert response.status_code == 422
    assert TODAY.isoformat() in response.json()["detail"]
    assert session.query(Forecast).count() == 0


def test_a_forecast_day_in_the_past_is_422(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, days=[day(-2)])

    assert response.status_code == 422
    assert session.query(Forecast).count() == 0


def test_a_negative_measurement_is_422(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    assert post(client, days=[day(1, precipitation_mm=-1.0)]).status_code == 422
    assert post(client, days=[day(1, snowfall_cm=-1.0)]).status_code == 422
    assert post(client, days=[day(1, precipitation_probability_max_pct=101)]).status_code == 422


def test_the_422_detail_is_a_string(client, session):
    """§9.2 fixes the body as {"detail": "<what was wrong>"}, like §2."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    payload = post(client, days=[day(1, precipitation_mm="wet")]).json()

    assert set(payload) == {"detail"}
    assert isinstance(payload["detail"], str)


# --- Unknown trails ----------------------------------------------------------


def test_posting_to_an_unknown_trail_is_404_with_the_contractual_body(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = post(client, "t_nope")

    assert response.status_code == 404
    assert response.json() == {"detail": "unknown trail"}


def test_reading_an_unknown_trails_forecast_is_404(client, session):
    response = get(client, "t_nope")

    assert response.status_code == 404
    assert response.json() == {"detail": "unknown trail"}


def test_a_bad_body_for_an_unknown_trail_is_422_not_404(client, session):
    """Bounds and body come first, as on the §3 surface."""
    response = post(client, "t_nope", retrieved_at=z(datetime.now(UTC) + timedelta(days=1)))

    assert response.status_code == 422


# --- The forecast rules, §9.4 ------------------------------------------------


def test_snowfall_makes_a_day_snow_and_heavy_snowfall_impassable(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    served = post(
        client,
        days=[day(1, snowfall_cm=2.0), day(2, snowfall_cm=40.0)],
    ).json()["days"]

    assert served[0]["status"] == "snow"
    assert served[0]["reason"] == "2 cm of snowfall forecast"
    assert served[1]["status"] == "impassable"


def test_snowfall_outranks_rain_on_the_same_day(client, session):
    """The ordering case, as on the observation surface."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    served = post(
        client, days=[day(1, precipitation_mm=90.0, snowfall_cm=2.0)]
    ).json()["days"]

    assert served[0]["status"] == "snow"


def test_a_wet_day_on_dirt_is_muddy(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    served = post(client, days=[day(1, precipitation_mm=22.0)]).json()["days"]

    assert served[0]["status"] == "muddy"
    assert "forecast" in served[0]["reason"]


def test_surface_drives_the_forecast_judgement(client, session):
    """Same forecast, different trail: the rules read the API's own catalogue."""
    make_trail(session, "t_dirt", "Dirt Path", Surface.dirt)
    make_trail(session, "t_paved", "Paved Path", Surface.paved)

    wet = [day(1, precipitation_mm=22.0)]

    assert post(client, "t_dirt", days=wet).json()["days"][0]["status"] == "muddy"
    assert post(client, "t_paved", days=wet).json()["days"][0]["status"] == "good"


def test_the_72_hour_window_accumulates_across_forecast_days(client, session):
    """Three quiet days in a row still add up on a surface that holds water."""
    make_trail(session, "t_gravel", "Gravel Way", Surface.gravel)

    served = post(
        client,
        "t_gravel",
        days=[day(n, precipitation_mm=6.0) for n in (1, 2, 3)],
    ).json()["days"]

    # 6 mm alone is under every threshold; 18 mm over three days is not.
    assert served[0]["status"] == "good"
    assert served[2]["status"] == "muddy"
    assert "72 h" in served[2]["reason"]


def test_the_window_spans_the_observed_to_forecast_boundary(client, session):
    """§9.4: the API holds both sides, so it computes the window over both."""
    make_trail(session, "t_gravel", "Gravel Way", Surface.gravel)
    observed = client.post(
        "/api/v1/trails/t_gravel/observations",
        json={
            "observed_at": z(datetime.now(UTC) - timedelta(minutes=30)),
            "precipitation_mm_24h": 20.0,
            "precipitation_mm_72h": 20.0,
            "temperature_c": 9.0,
            "snow_depth_cm": 0.0,
        },
    )
    assert observed.status_code == 201

    # Tomorrow is dry on its own, but today's 20 mm is inside its window.
    served = post(client, "t_gravel", days=[day(1, precipitation_mm=0.0)]).json()["days"]

    assert served[0]["status"] == "muddy"
    assert "72 h" in served[0]["reason"]


def test_a_dry_forecast_on_a_dry_trail_is_good(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)

    served = post(client).json()["days"]

    assert {d["status"] for d in served} == {"good"}
    assert served[0]["reason"] == "no significant rain or snow forecast"


# --- Guarantee f5: the forecast never touches the current condition ----------


def test_posting_a_forecast_leaves_the_trail_read_surface_identical(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    client.post(
        "/api/v1/trails/t_ridgeway/observations",
        json={
            "observed_at": z(datetime.now(UTC) - timedelta(hours=1)),
            "precipitation_mm_24h": 0.0,
            "precipitation_mm_72h": 0.0,
            "temperature_c": 12.0,
            "snow_depth_cm": 0.0,
        },
    )
    before = client.get("/api/v1/trails/t_ridgeway").json()
    conditions_before = session.query(Condition).count()

    post(client, days=[day(1, precipitation_mm=99.0, snowfall_cm=50.0)])

    assert client.get("/api/v1/trails/t_ridgeway").json() == before
    assert session.query(Condition).count() == conditions_before


def test_a_forecast_does_not_move_a_trail_off_unknown(client, session):
    """A forecast is not evidence about today."""
    make_trail(session, "t_new", "Newly Added Trail")

    post(client, "t_new")

    assert client.get("/api/v1/trails/t_new").json()["condition"]["status"] == "unknown"


def test_the_trail_object_carries_no_forecast_key(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    post(client)

    trail = client.get("/api/v1/trails/t_ridgeway").json()

    assert "forecast" not in trail
    assert set(trail) == {
        "id",
        "name",
        "latitude",
        "longitude",
        "surface",
        "elevation_m",
        "condition",
        "archived",
    }
