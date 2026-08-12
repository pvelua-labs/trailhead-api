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
