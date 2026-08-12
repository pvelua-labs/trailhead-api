"""The derivation rules — System Design §5.

Every rule has a test, and so does the ordering. Ordering is the case most
likely to break silently, because snow and rain can both be present at once
and a reordered rule set still returns a plausible-looking answer.
"""

import pytest

from trailhead_api.models import Status, Surface
from trailhead_api.rules import Weather, derive


def w(rain_24h: float = 0.0, rain_72h: float = 0.0, snow: float = 0.0) -> Weather:
    return Weather(
        precipitation_mm_24h=rain_24h, precipitation_mm_72h=rain_72h, snow_depth_cm=snow
    )


# --- Rule 1: deep snow -------------------------------------------------------


@pytest.mark.parametrize("surface", list(Surface))
def test_deep_snow_is_impassable_on_every_surface(surface):
    assert derive(surface, w(snow=20))[0] is Status.impassable


def test_snow_threshold_is_above_fifteen_not_at_it():
    assert derive(Surface.dirt, w(snow=15.0))[0] is Status.snow
    assert derive(Surface.dirt, w(snow=15.1))[0] is Status.impassable


# --- Rule 2: any snow --------------------------------------------------------


@pytest.mark.parametrize("surface", list(Surface))
def test_any_snow_is_snow_on_every_surface(surface):
    assert derive(surface, w(snow=1.0))[0] is Status.snow


def test_a_trace_of_snow_still_counts():
    assert derive(Surface.paved, w(snow=0.1))[0] is Status.snow


# --- Ordering: snow outranks rain -------------------------------------------
# 20 cm of snow on a dry trail is still impassable. These are the cases the
# working agreement singles out, because both inputs are present at once.


def test_deep_snow_beats_impassable_rain():
    status, reason = derive(Surface.dirt, w(rain_24h=50, rain_72h=90, snow=20))
    assert status is Status.impassable
    assert "snow" in reason
    assert "rain" not in reason


def test_shallow_snow_beats_impassable_rain():
    """The subtle one: `snow` is a *better* status than `impassable`, and still wins.

    Rule 2 precedes rule 3, so 2 cm of snow over 90 mm of rain on dirt reports
    `snow` — not `impassable`. Ordering by severity instead of by rule order
    would silently flip this.
    """
    status, reason = derive(Surface.dirt, w(rain_24h=50, rain_72h=90, snow=2))
    assert status is Status.snow
    assert reason == "2 cm of snow on the trail"


def test_shallow_snow_beats_muddy_rain():
    assert derive(Surface.gravel, w(rain_72h=22, snow=3))[0] is Status.snow


def test_rain_applies_only_once_the_snow_is_gone():
    assert derive(Surface.dirt, w(rain_24h=50, rain_72h=90, snow=0))[0] is Status.impassable


def test_impassable_rain_outranks_muddy_rain_on_dirt():
    """Rule 3 precedes rules 4 and 5; 38 mm satisfies all three."""
    status, reason = derive(Surface.dirt, w(rain_24h=20, rain_72h=38))
    assert status is Status.impassable
    assert reason == "38 mm of rain in the last 72 h on a dirt surface"


# --- Rule 3: sustained rain on dirt -----------------------------------------


def test_sustained_rain_on_dirt_is_impassable():
    assert derive(Surface.dirt, w(rain_72h=31))[0] is Status.impassable


def test_rule_three_threshold_is_above_thirty_not_at_it():
    assert derive(Surface.dirt, w(rain_72h=30.0))[0] is Status.muddy
    assert derive(Surface.dirt, w(rain_72h=30.1))[0] is Status.impassable


def test_sustained_rain_on_gravel_is_only_muddy():
    """Rule 3 is dirt-only — gravel falls through to rule 4."""
    assert derive(Surface.gravel, w(rain_72h=90))[0] is Status.muddy


# --- Rule 4: moderate rain on dirt or gravel --------------------------------


@pytest.mark.parametrize("surface", [Surface.dirt, Surface.gravel])
def test_moderate_rain_is_muddy_on_water_holding_surfaces(surface):
    assert derive(surface, w(rain_72h=22))[0] is Status.muddy


def test_rule_four_threshold_is_above_fifteen_not_at_it():
    assert derive(Surface.gravel, w(rain_72h=15.0))[0] is Status.good
    assert derive(Surface.gravel, w(rain_72h=15.1))[0] is Status.muddy


# --- Rule 5: recent rain on dirt --------------------------------------------


def test_recent_rain_on_dirt_is_muddy():
    assert derive(Surface.dirt, w(rain_24h=11, rain_72h=12))[0] is Status.muddy


def test_rule_five_threshold_is_above_ten_not_at_it():
    assert derive(Surface.dirt, w(rain_24h=10.0))[0] is Status.good
    assert derive(Surface.dirt, w(rain_24h=10.1))[0] is Status.muddy


def test_recent_rain_on_gravel_is_not_muddy():
    """Rule 5 is dirt-only; gravel needs the 72 h threshold to be muddy."""
    assert derive(Surface.gravel, w(rain_24h=50, rain_72h=12))[0] is Status.good


# --- Rule 6 and the hard surfaces -------------------------------------------


def test_dry_trail_is_good():
    status, reason = derive(Surface.dirt, w())
    assert status is Status.good
    assert reason == "no significant rain or snow"


@pytest.mark.parametrize("surface", [Surface.paved, Surface.rock])
@pytest.mark.parametrize("rain_24h,rain_72h", [(50, 90), (11, 16), (0, 31)])
def test_hard_surfaces_are_never_muddy(surface, rain_24h, rain_72h):
    """Paved and rock can only ever be good, snow, or impassable."""
    assert derive(surface, w(rain_24h=rain_24h, rain_72h=rain_72h))[0] is Status.good


@pytest.mark.parametrize("surface", list(Surface))
def test_muddy_never_appears_without_a_water_holding_surface(surface):
    """Property check across the rule set, not just the thresholds."""
    for rain_24h, rain_72h, snow in [(0, 0, 0), (11, 12, 0), (0, 22, 0), (50, 90, 0)]:
        status, _ = derive(surface, w(rain_24h=rain_24h, rain_72h=rain_72h, snow=snow))
        if status is Status.muddy:
            assert surface in (Surface.dirt, Surface.gravel)


# --- The reason is a sentence, not a code -----------------------------------


def test_reason_reads_as_a_sentence_without_trailing_zeros():
    _, reason = derive(Surface.dirt, w(rain_72h=38.0))
    assert reason == "38 mm of rain in the last 72 h on a dirt surface"


def test_reason_keeps_a_genuine_decimal():
    _, reason = derive(Surface.dirt, w(rain_72h=38.5))
    assert reason == "38.5 mm of rain in the last 72 h on a dirt surface"
