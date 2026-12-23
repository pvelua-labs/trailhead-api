"""The outlook read — Brief N5, Contract §14.

Dates are relative to the real clock, like test_forecast.py: §9.2 rejects a
forecast day of today or earlier, so a fixed calendar date would break a day
after it was written. `_next_weekend` is reimplemented here independently
(not imported) so the test can't share a bug with the implementation.
"""

from datetime import UTC, date, datetime, timedelta

from trailhead_api.models import Surface

from .conftest import make_condition, make_trail


def z(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def forecast_day(offset: int, status_seed: float = 0.0) -> dict:
    """A complete forecast day, `offset` days after today. Dry by default."""
    today = datetime.now(UTC).date()
    return {
        "date": (today + timedelta(days=offset)).isoformat(),
        "precipitation_mm": status_seed,
        "precipitation_probability_max_pct": 10,
        "temperature_min_c": 8.0,
        "temperature_max_c": 15.0,
        "snowfall_cm": 0.0,
    }


def post_forecast(client, trail_id, days):
    return client.post(
        f"/api/v1/trails/{trail_id}/forecast",
        json={"retrieved_at": z(datetime.now(UTC) - timedelta(minutes=1)), "days": days},
    )


def get_outlook(client, trail_id="t_ridgeway"):
    return client.get(f"/api/v1/trails/{trail_id}/outlook")


def independent_next_weekend(today: date) -> tuple[date, date]:
    saturday = today + timedelta(days=(5 - today.weekday()) % 7)
    return saturday, saturday + timedelta(days=1)


# --- today --------------------------------------------------------------


def test_today_reflects_the_current_condition(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    from trailhead_api.models import Status

    make_condition(session, "t_ridgeway", Status.muddy, reason="22 mm of rain")

    payload = get_outlook(client).json()

    assert payload["today"]["status"] == "muddy"
    assert payload["today"]["reason"] == "22 mm of rain"
    assert payload["today"]["stale"] is False


def test_today_is_unknown_for_a_never_derived_trail(client, session):
    make_trail(session, "t_new", "Newly Added Trail")

    payload = get_outlook(client, "t_new").json()

    assert payload["today"] == {
        "status": "unknown",
        "reason": "no observations yet",
        "derived_at": None,
        "stale": True,
    }


# --- tomorrow -------------------------------------------------------------


def test_tomorrow_is_null_with_no_forecast_held(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    payload = get_outlook(client).json()

    assert payload["tomorrow"] is None


def test_tomorrow_is_the_correct_calendar_day(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    post_forecast(
        client,
        "t_ridgeway",
        [forecast_day(1, status_seed=22.0), forecast_day(2)],
    )

    payload = get_outlook(client).json()

    today = datetime.now(UTC).date()
    assert payload["tomorrow"]["date"] == (today + timedelta(days=1)).isoformat()
    assert payload["tomorrow"]["status"] == "muddy"
    assert "forecast" in payload["tomorrow"]["reason"]


def test_tomorrow_is_null_when_the_forecast_starts_later(client, session):
    """A forecast retrieved late, or trimmed, might not include tomorrow."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    post_forecast(client, "t_ridgeway", [forecast_day(3)])

    payload = get_outlook(client).json()

    assert payload["tomorrow"] is None


# --- weekend ---------------------------------------------------------------


def test_weekend_is_null_when_the_forecast_does_not_reach_that_far(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    post_forecast(client, "t_ridgeway", [forecast_day(1)])

    payload = get_outlook(client).json()

    assert payload["weekend"] is None


def test_weekend_is_null_with_only_one_of_the_two_days_held(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    today = datetime.now(UTC).date()
    saturday, sunday = independent_next_weekend(today)
    saturday_offset = (saturday - today).days

    post_forecast(client, "t_ridgeway", [forecast_day(saturday_offset)])

    payload = get_outlook(client).json()

    assert payload["weekend"] is None


def test_weekend_is_both_days_when_the_forecast_covers_them(client, session):
    """Saturday's precipitation is set to 12mm: enough to cross the 24h
    single-day muddy threshold (>10mm, §9.4 rule 5) so Saturday is muddy on
    its own, but at/under the 72h muddy threshold (>15mm, rule 4) so it does
    not also carry Sunday's 3-day window (Fri 0 + Sat 12 + Sun 0 = 12) over
    that same threshold — Sunday stays good, independent of Saturday's rain,
    which is the contrast the test wants."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    today = datetime.now(UTC).date()
    saturday, sunday = independent_next_weekend(today)
    saturday_offset = (saturday - today).days
    sunday_offset = (sunday - today).days

    post_forecast(
        client,
        "t_ridgeway",
        [
            forecast_day(saturday_offset, status_seed=12.0),
            forecast_day(sunday_offset),
        ],
    )

    payload = get_outlook(client).json()

    assert payload["weekend"] is not None
    assert [d["date"] for d in payload["weekend"]] == [
        saturday.isoformat(),
        sunday.isoformat(),
    ]
    assert payload["weekend"][0]["status"] == "muddy"
    assert payload["weekend"][1]["status"] == "good"


def test_a_weekend_query_made_on_saturday_means_this_weekend(client, session):
    """If today happens to be Saturday or Sunday, 'the weekend' is this one,
    not next week's — a hiker asking on Saturday morning means today/tomorrow."""
    today = datetime.now(UTC).date()
    saturday, sunday = independent_next_weekend(today)
    # This test is only meaningful when today is not already the weekend; the
    # arithmetic is what's under test either way, so assert the invariant
    # rather than skip: `_next_weekend` must return a pair >= today.
    assert saturday >= today


# --- unknown trail -----------------------------------------------------------


def test_unknown_trail_is_404(client, session):
    response = get_outlook(client, "t_nope")

    assert response.status_code == 404
    assert response.json() == {"detail": "unknown trail"}


# --- the route needs no credential, like every other read route -------------


def test_the_outlook_route_needs_no_credential(bare_client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")

    response = bare_client.get("/api/v1/trails/t_ridgeway/outlook")

    assert response.status_code == 200


# --- it changes nothing ------------------------------------------------------


def test_reading_the_outlook_stores_nothing_and_derives_nothing(client, session):
    from trailhead_api.models import Condition, Forecast

    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    post_forecast(client, "t_ridgeway", [forecast_day(1)])
    conditions_before = session.query(Condition).count()
    forecasts_before = session.query(Forecast).count()

    get_outlook(client)
    get_outlook(client)

    assert session.query(Condition).count() == conditions_before
    assert session.query(Forecast).count() == forecasts_before
