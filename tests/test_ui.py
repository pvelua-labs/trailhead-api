"""The web UI — Brief §4.2, and the fence as a test suite.

The fence is a requirement, so several of these tests exist to make widening it
fail here rather than in review: no script tag, no external URL, no creation
form, and a bad filter value answering 422 exactly as the JSON surface does.
"""

from datetime import timedelta

from trailhead_api.models import Status, Surface
from trailhead_api.routers.ui import age_phrase

from .conftest import NOW, make_condition, make_trail, recent


def page(client, **params):
    return client.get("/", params=params)


def _catalogue(session):
    make_trail(session, "t_good", "Alpha Ridge", Surface.paved)
    make_condition(session, "t_good", Status.good, "dry")
    make_trail(session, "t_muddy", "Bravo Bottom", Surface.dirt)
    make_condition(session, "t_muddy", Status.muddy, "22 mm of rain in the last 72 h")
    make_trail(session, "t_snow", "Charlie Col", Surface.rock)
    make_condition(session, "t_snow", Status.snow, "4 cm of snow on the trail")
    make_trail(session, "t_impassable", "Delta Deep", Surface.dirt)
    make_condition(session, "t_impassable", Status.impassable, "buried")
    make_trail(session, "t_unknown", "Echo Edge", Surface.gravel)


# --- The page ---------------------------------------------------------------


def test_the_page_is_served_as_html(client, session):
    response = page(client)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>Trailhead</title>" in response.text


def test_every_trail_appears_with_its_name_surface_condition_and_age(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop", Surface.dirt)
    make_condition(
        session,
        "t_ridgeway",
        Status.muddy,
        "22 mm of rain in the last 72 h on a dirt surface",
        derived_at=recent(hours=2),
    )

    body = page(client).text

    assert "Ridgeway Loop" in body
    assert "dirt" in body
    assert "MUDDY" in body
    assert "22 mm of rain in the last 72 h on a dirt surface" in body
    # The column header says "Judged", so the cell does not repeat the word.
    assert "2 h ago" in body
    assert "judged 2 h ago" not in body


def test_all_five_trails_are_listed_unfiltered(client, session):
    _catalogue(session)

    body = page(client).text

    for name in ("Alpha Ridge", "Bravo Bottom", "Charlie Col", "Delta Deep", "Echo Edge"):
        assert name in body


def test_an_unknown_trail_is_a_normal_row(client, session):
    """Every freshly created trail is unknown until the worker reaches it."""
    make_trail(session, "t_new", "Newly Added Trail")

    body = page(client).text

    assert "Newly Added Trail" in body
    assert "UNKNOWN" in body
    assert "no observations yet" in body
    assert ">never<" in body


def test_a_never_judged_trail_carries_no_stale_marker(client, session):
    """"Stale" would read as "this went off" rather than "nothing yet"."""
    make_trail(session, "t_new", "Newly Added Trail")

    body = page(client).text

    assert ">never<" in body
    assert "STALE" not in body


def test_a_condition_older_than_six_hours_is_marked_stale(client, session):
    make_trail(session, "t_old", "Long Forgotten")
    make_condition(session, "t_old", Status.good, "dry", derived_at=recent(hours=7))

    body = page(client).text

    assert "STALE" in body
    assert "GOOD" in body, "a stale answer with a visible age beats hiding it"


def test_a_fresh_condition_is_not_marked_stale(client, session):
    make_trail(session, "t_fresh", "Fresh Track")
    make_condition(session, "t_fresh", Status.good, "dry", derived_at=recent(hours=1))

    assert "STALE" not in page(client).text


def test_the_exact_timestamp_is_available_without_javascript(client, session):
    """Relative age is friendly; the precise instant is in the title attribute."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.good, "dry", derived_at=recent(hours=1))

    body = page(client).text

    assert 'title="' in body
    assert "Z" in body


def test_an_empty_catalogue_says_so(client, session):
    body = page(client).text

    assert "No trails yet." in body
    assert "<table" not in body


# --- The one control --------------------------------------------------------


def test_each_status_filters_the_list(client, session):
    _catalogue(session)

    for status, expected, excluded in [
        ("good", "Alpha Ridge", "Bravo Bottom"),
        ("muddy", "Bravo Bottom", "Alpha Ridge"),
        ("snow", "Charlie Col", "Alpha Ridge"),
        ("impassable", "Delta Deep", "Alpha Ridge"),
        ("unknown", "Echo Edge", "Alpha Ridge"),
    ]:
        body = page(client, status=status).text
        assert expected in body, status
        assert excluded not in body, status


def test_the_chosen_filter_is_preselected_on_the_way_back(client, session):
    _catalogue(session)

    body = page(client, status="muddy").text

    assert '<option value="muddy" selected>' in body


def test_no_filter_means_all_and_all_is_preselected(client, session):
    _catalogue(session)

    for body in (page(client).text, page(client, status="all").text):
        assert '<option value="all" selected>' in body
        assert "Alpha Ridge" in body and "Echo Edge" in body


def test_a_filter_that_matches_nothing_says_so(client, session):
    make_trail(session, "t_good", "Alpha Ridge")
    make_condition(session, "t_good", Status.good, "dry")

    body = page(client, status="impassable").text

    assert "No trails match this filter." in body
    assert "No trails yet." not in body


def test_an_unrecognised_status_is_422_like_the_json_surface(client, session):
    """§1 returns 422 for the same mistake; the two surfaces must not disagree."""
    _catalogue(session)

    response = page(client, status="swampy")

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("text/html")
    assert "swampy" in response.text
    assert "is not a trail status" in response.text
    assert "Alpha Ridge" not in response.text, "a rejected filter must not render the list"


def test_the_json_surface_still_rejects_the_same_value(client, session):
    assert client.get("/api/v1/trails", params={"status": "swampy"}).status_code == 422


# --- The fence, as tests ----------------------------------------------------


def test_the_page_contains_no_javascript_and_no_external_url(client, session):
    """Brief §4.2: no JS framework, no build step, and nothing remote."""
    _catalogue(session)

    for body in (page(client).text, page(client, status="swampy").text):
        lowered = body.lower()
        assert "<script" not in lowered
        assert "http://" not in lowered
        assert "https://" not in lowered
        assert "//cdn" not in lowered
        assert "onclick" not in lowered


def test_the_page_offers_no_way_to_create_or_edit_a_trail(client, session):
    """Creating is editing under the fence; §2 belongs to curl."""
    _catalogue(session)

    body = page(client).text.lower()

    assert 'method="post"' not in body
    assert "<input" not in body
    assert "<textarea" not in body


def test_the_page_does_not_auto_refresh(client, session):
    assert "http-equiv" not in page(client).text.lower()


def test_the_page_shows_nothing_the_read_surface_hides(client, session):
    """The UI is a consumer of the §1 shape, not of the database."""
    trail = make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.good, "dry")

    body = page(client).text

    # Coordinates and elevation are in the trail object but not in the fence,
    # and showing coordinates invites the map the fence excludes.
    assert str(trail.latitude) not in body
    assert str(trail.longitude) not in body
    # based_on_observation_at is stored and deliberately unserialised (§1).
    assert "based_on_observation_at" not in body


def test_the_ui_does_not_disturb_the_json_surface(client, session):
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.good, "dry")

    before = client.get("/api/v1/trails").json()
    page(client)

    assert client.get("/api/v1/trails").json() == before


# --- The age phrasing, at the boundaries ------------------------------------


def test_age_phrase_at_each_boundary():
    assert age_phrase(None, NOW) == "never"
    assert age_phrase(NOW - timedelta(seconds=20), NOW) == "just now"
    assert age_phrase(NOW - timedelta(minutes=1), NOW) == "1 min ago"
    assert age_phrase(NOW - timedelta(minutes=59), NOW) == "59 min ago"
    assert age_phrase(NOW - timedelta(hours=1), NOW) == "1 h ago"
    assert age_phrase(NOW - timedelta(hours=23), NOW) == "23 h ago"
    assert age_phrase(NOW - timedelta(days=1), NOW) == "1 day ago"
    assert age_phrase(NOW - timedelta(days=3), NOW) == "3 days ago"


def test_age_phrase_treats_a_naive_timestamp_as_utc():
    """SQLite hands back naive datetimes; comparing naive to aware would raise."""
    naive = (NOW - timedelta(hours=2)).replace(tzinfo=None)

    assert age_phrase(naive, NOW) == "2 h ago"


# --- N4 rework (2026-12-23): archived trails now reach the UI --------------
#
# trails_page() calls trail_rows(session, selected) with no include_archived
# override, so it inherits the module's default -- which the rework flipped
# from False to True. An archived trail is therefore no longer silently
# excluded from the page; it renders exactly like any other trail, with no
# visual distinction, because the template was never given an `archived`
# field to show. This is a real behavior change the rework introduces as a
# side effect, not something this unit decided to add -- confirmed with the
# Worker builder (option (a): leave as-is, since the Brief settled "the UI
# shows what the default read shows" before this rework and nothing here
# reopens it; a template/badge change would itself be a UI fence change this
# unit is not scoped to make).


def test_an_archived_trail_now_appears_on_the_page_unmarked(client, session):
    """Documents the side effect of the N4 rework: the UI's call to
    trail_rows() has no include_archived override, so it rides the new
    default and an archived trail now shows up here too -- with nothing in
    the row distinguishing it from an active trail, because this unit does
    not touch the UI template (fence)."""
    make_trail(session, "t_ridgeway", "Ridgeway Loop")
    make_condition(session, "t_ridgeway", Status.good, "dry")
    client.post("/api/v1/trails/t_ridgeway/archive")

    body = page(client).text

    assert "Ridgeway Loop" in body
    assert "GOOD" in body
