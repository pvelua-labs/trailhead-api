"""The three entities. No more.

Trail, Observation, Condition — as defined in Trailhead — System Design §4.
"""

import enum
from datetime import date as date_type, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class Surface(str, enum.Enum):
    dirt = "dirt"
    gravel = "gravel"
    paved = "paved"
    rock = "rock"


class Status(str, enum.Enum):
    """The four derived statuses, ordered best to worst.

    `unknown` is deliberately NOT a member. It is not a status a trail can be
    derived into — it is the absence of any condition at all, synthesised at
    read time. Storing it would make "never observed" indistinguishable from
    "observed and judged unknown", and the design is explicit that absence of
    evidence is not a judgement.
    """

    good = "good"
    muddy = "muddy"
    snow = "snow"
    impassable = "impassable"


class Trail(Base):
    __tablename__ = "trails"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    surface: Mapped[Surface] = mapped_column(Enum(Surface, native_enum=False), nullable=False)
    elevation_m: Mapped[int] = mapped_column(Integer, nullable=False)
    # N4 (Contract §10, 2026-12-21): a trail is never deleted when archived --
    # its observations, conditions and forecast stay stored. Archival only
    # changes what the default read and the worker's polling see.
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    conditions: Mapped[list["Condition"]] = relationship(
        back_populates="trail", cascade="all, delete-orphan"
    )


class Observation(Base):
    """One weather reading for one trail at one time. Append-only."""

    __tablename__ = "observations"
    __table_args__ = (
        # The contract makes (trail_id, observed_at) unique so that a worker
        # retry returns 200 with the existing condition instead of duplicating.
        # Declared here at creation so the ingest work inherits it rather than
        # needing a migration.
        UniqueConstraint("trail_id", "observed_at", name="uq_observation_trail_observed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trail_id: Mapped[str] = mapped_column(ForeignKey("trails.id"), nullable=False, index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    precipitation_mm_24h: Mapped[float] = mapped_column(Float, nullable=False)
    precipitation_mm_72h: Mapped[float] = mapped_column(Float, nullable=False)
    temperature_c: Mapped[float] = mapped_column(Float, nullable=False)
    snow_depth_cm: Mapped[float] = mapped_column(Float, nullable=False)


class Condition(Base):
    """The derived answer for a trail.

    Append-only: a new derivation supersedes its predecessor rather than
    editing it, so the current condition for a trail is the row with the
    greatest `derived_at`.
    """

    __tablename__ = "conditions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trail_id: Mapped[str] = mapped_column(ForeignKey("trails.id"), nullable=False, index=True)
    status: Mapped[Status] = mapped_column(Enum(Status, native_enum=False), nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    derived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    based_on_observation_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    trail: Mapped[Trail] = relationship(back_populates="conditions")


class Forecast(Base):
    """The one forecast held for a trail — contract §9.

    **Not append-only, unlike Observation and Condition.** §9.2 settles the
    forecast as a whole-body replacement: a newer `retrieved_at` replaces every
    day. So there is one row per trail, keyed by the trail, and its days are
    replaced with it rather than accumulating versions nobody reads.
    """

    __tablename__ = "forecasts"

    trail_id: Mapped[str] = mapped_column(ForeignKey("trails.id"), primary_key=True)
    # The ordering key, client-supplied and rule-bearing (§9.2). Deliberately
    # NOT §3.1's fetched_at, from which no rule may derive.
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    days: Mapped[list["ForecastDay"]] = relationship(
        back_populates="forecast",
        cascade="all, delete-orphan",
        order_by="ForecastDay.date",
    )


class ForecastDay(Base):
    """One forecast day: the provider's facts, plus the API's judgement.

    `status` and `reason` are derived here as they are for an observation
    (§4), but from different quantities — snowfall accumulation rather than
    snow depth, and a calendar day's precipitation rather than a rolling 24
    hours (§9.4).
    """

    __tablename__ = "forecast_days"
    __table_args__ = (
        UniqueConstraint("trail_id", "date", name="uq_forecast_day_trail_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trail_id: Mapped[str] = mapped_column(
        ForeignKey("forecasts.trail_id"), nullable=False, index=True
    )
    date: Mapped[date_type] = mapped_column(Date, nullable=False)

    precipitation_mm: Mapped[float] = mapped_column(Float, nullable=False)
    precipitation_probability_max_pct: Mapped[int] = mapped_column(Integer, nullable=False)
    temperature_min_c: Mapped[float] = mapped_column(Float, nullable=False)
    temperature_max_c: Mapped[float] = mapped_column(Float, nullable=False)
    snowfall_cm: Mapped[float] = mapped_column(Float, nullable=False)

    status: Mapped[Status] = mapped_column(Enum(Status, native_enum=False), nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)

    forecast: Mapped[Forecast] = relationship(back_populates="days")
