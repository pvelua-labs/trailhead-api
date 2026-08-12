"""Freshness is computed at read time, and the six-hour edge is the whole rule."""

from datetime import timedelta

from trailhead_api.freshness import is_stale, iso_z

from .conftest import NOW


def test_never_derived_is_stale():
    assert is_stale(None, NOW) is True


def test_just_inside_six_hours_is_fresh():
    assert is_stale(NOW - timedelta(hours=5, minutes=59), NOW) is False


def test_just_outside_six_hours_is_stale():
    assert is_stale(NOW - timedelta(hours=6, minutes=1), NOW) is True


def test_exactly_six_hours_is_fresh():
    # "older than 6 hours" — exactly six is not older than six.
    assert is_stale(NOW - timedelta(hours=6), NOW) is False


def test_naive_derived_at_is_treated_as_utc():
    # SQLite hands back naive datetimes; comparing naive to aware would raise,
    # which would surface as a 500 on an ordinary read.
    naive = (NOW - timedelta(hours=1)).replace(tzinfo=None)
    assert is_stale(naive, NOW) is False


def test_timestamps_serialise_with_a_z_suffix():
    assert iso_z(NOW) == "2026-08-10T12:00:00Z"
    assert iso_z(None) is None
