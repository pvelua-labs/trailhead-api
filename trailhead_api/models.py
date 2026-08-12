"""The three entities. No more.

Trail, Observation, Condition — as defined in Trailhead — System Design §4.
"""

import enum
from datetime import datetime

from sqlalchemy import (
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
