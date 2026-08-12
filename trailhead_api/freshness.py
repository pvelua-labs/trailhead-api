"""Freshness is a property of the read, not the write.

The contract is explicit: `stale` is computed by the API, and the worker never
sets it. Keeping that here — pure, with an injected clock — is deliberate. The
temptation later will be to persist `stale` onto the condition row, at which
point it becomes wrong the moment six hours pass without a write.
"""

from datetime import UTC, datetime, timedelta

STALE_AFTER = timedelta(hours=6)


def utc_now() -> datetime:
    return datetime.now(UTC)


def as_utc(moment: datetime) -> datetime:
    """Attach UTC to a naive datetime.

    SQLite has no timezone type, so a `DateTime(timezone=True)` column hands
    back naive datetimes. Everything stored is UTC by contract, so naive means
    UTC here — but comparing naive to aware raises, which would surface as a
    500 on a plain read.
    """
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def is_stale(derived_at: datetime | None, now: datetime | None = None) -> bool:
    """True when the condition is older than six hours, or was never derived."""
    if derived_at is None:
        return True
    now = now or utc_now()
    return as_utc(now) - as_utc(derived_at) > STALE_AFTER


def iso_z(moment: datetime | None) -> str | None:
    """ISO-8601 UTC with a `Z` suffix, as every timestamp in the contract is."""
    if moment is None:
        return None
    return as_utc(moment).isoformat(timespec="seconds").replace("+00:00", "Z")


def to_storage(moment: datetime) -> datetime:
    """Canonical form for persistence and lookup: naive UTC.

    SQLite has no timezone type, so an aware datetime and its naive UTC
    equivalent do not compare equal once round-tripped. That matters for the
    contract's idempotency key: `2026-08-10T06:00:00Z` and
    `2026-08-10T08:00:00+02:00` are the same instant, and a retry that spelled
    the offset differently must collide with the original rather than insert a
    second observation for the same reading.
    """
    return as_utc(moment).replace(tzinfo=None)
