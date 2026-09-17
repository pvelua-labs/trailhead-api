"""Deriving a condition from a weather observation.

Trailhead — System Design §5. Deterministic, no model, no scoring soup: the
rules are evaluated in order and the first match wins.

**The ordering is load-bearing.** Snow outranks rain because 20 cm of snow on a
dry trail is still impassable, and a rule set evaluated in a different order
produces different answers for the same weather. Both inputs can be present at
once, which is why this is the case most likely to break silently.
"""

from dataclasses import dataclass

from .models import Status, Surface

SNOW_IMPASSABLE_CM = 15.0
RAIN_72H_IMPASSABLE_MM = 30.0
RAIN_72H_MUDDY_MM = 15.0
RAIN_24H_MUDDY_MM = 10.0

# Paved and rock shed water: they are never muddy, only snow or impassable.
MUDDY_SURFACES = (Surface.dirt, Surface.gravel)


@dataclass(frozen=True)
class Weather:
    """The subset of an observation the rules actually read."""

    precipitation_mm_24h: float
    precipitation_mm_72h: float
    snow_depth_cm: float


def _measure(value: float) -> str:
    """Render a measurement without a pointless trailing zero: 38 not 38.0."""
    return f"{value:g}"


def derive(surface: Surface, weather: Weather) -> tuple[Status, str]:
    """Return the status and the human-readable reason behind it.

    `reason` is a sentence, not a code — the status is for filtering, the
    reason is for deciding whether to walk.
    """
    # 1. Deep snow, whatever else is true.
    if weather.snow_depth_cm > SNOW_IMPASSABLE_CM:
        return Status.impassable, f"{_measure(weather.snow_depth_cm)} cm of snow on the trail"

    # 2. Any snow at all outranks any amount of rain.
    if weather.snow_depth_cm > 0:
        return Status.snow, f"{_measure(weather.snow_depth_cm)} cm of snow on the trail"

    # 3. Sustained rain on dirt.
    if weather.precipitation_mm_72h > RAIN_72H_IMPASSABLE_MM and surface is Surface.dirt:
        return (
            Status.impassable,
            f"{_measure(weather.precipitation_mm_72h)} mm of rain in the last 72 h "
            f"on a {surface.value} surface",
        )

    # 4. Moderate rain on a surface that holds water.
    if weather.precipitation_mm_72h > RAIN_72H_MUDDY_MM and surface in MUDDY_SURFACES:
        return (
            Status.muddy,
            f"{_measure(weather.precipitation_mm_72h)} mm of rain in the last 72 h "
            f"on a {surface.value} surface",
        )

    # 5. Recent rain on dirt.
    if weather.precipitation_mm_24h > RAIN_24H_MUDDY_MM and surface is Surface.dirt:
        return (
            Status.muddy,
            f"{_measure(weather.precipitation_mm_24h)} mm of rain in the last 24 h "
            f"on a {surface.value} surface",
        )

    # 6. Nothing that would spoil it.
    return Status.good, "no significant rain or snow"


@dataclass(frozen=True)
class ForecastWeather:
    """What the forecast rules read for one day — contract §9.4.

    Deliberately a different type from `Weather`, because the quantities are
    different and two statuses that read identically are computed differently:

    - `snowfall_cm` is **accumulation during the day**, standing in for
      `snow_depth_cm`, what lies on the ground. The provider exposes no daily
      snow depth, and a worker-side reduction of the hourly series would be a
      rule wearing a measurement's name (§6).
    - `precipitation_mm` is a **UTC calendar day's** total, standing in for
      `precipitation_mm_24h`, a rolling 24 hours.
    - `precipitation_mm_72h` is the API's own sum of this day and its two
      predecessors, observed or forecast (§9.4).
    """

    precipitation_mm: float
    precipitation_mm_72h: float
    snowfall_cm: float


def derive_forecast_day(surface: Surface, weather: ForecastWeather) -> tuple[Status, str]:
    """The status and reason for one forecast day.

    Same ordering as `derive`, and the ordering is load-bearing for the same
    reason: snow outranks rain, and both can be present at once. The thresholds
    are deliberately the observation thresholds — a judgement about a future day
    is not made more accurate by inventing a second set of numbers — but they
    are applied to accumulation rather than depth, which is why the reason
    strings say "snowfall" where §4's say "snow on the trail".
    """
    # 1. Heavy snowfall in one day, whatever else is true.
    if weather.snowfall_cm > SNOW_IMPASSABLE_CM:
        return Status.impassable, f"{_measure(weather.snowfall_cm)} cm of snowfall forecast"

    # 2. Any snowfall at all outranks any amount of rain.
    if weather.snowfall_cm > 0:
        return Status.snow, f"{_measure(weather.snowfall_cm)} cm of snowfall forecast"

    # 3. Sustained rain on dirt, over the three-day window.
    if weather.precipitation_mm_72h > RAIN_72H_IMPASSABLE_MM and surface is Surface.dirt:
        return (
            Status.impassable,
            f"{_measure(weather.precipitation_mm_72h)} mm of rain forecast over 72 h "
            f"on a {surface.value} surface",
        )

    # 4. Moderate rain over the window on a surface that holds water.
    if weather.precipitation_mm_72h > RAIN_72H_MUDDY_MM and surface in MUDDY_SURFACES:
        return (
            Status.muddy,
            f"{_measure(weather.precipitation_mm_72h)} mm of rain forecast over 72 h "
            f"on a {surface.value} surface",
        )

    # 5. A wet day on dirt, on its own.
    if weather.precipitation_mm > RAIN_24H_MUDDY_MM and surface is Surface.dirt:
        return (
            Status.muddy,
            f"{_measure(weather.precipitation_mm)} mm of rain forecast on a "
            f"{surface.value} surface",
        )

    # 6. Nothing that would spoil it.
    return Status.good, "no significant rain or snow forecast"
