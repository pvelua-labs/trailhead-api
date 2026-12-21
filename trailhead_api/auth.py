"""Shared-secret authentication for the write surface. Contract §10, 2026-12-21.

Agreed with the Worker builder: a static bearer token, configured as one or two
comma-separated values in ``TRAILHEAD_SERVICE_TOKENS`` (the second value is the
rotation overlap window — see the module docstring in the contract revision).
Nothing here is read, logged, or stored; the token only ever flows through the
``Authorization`` header and an environment variable the lead sets.

Applies to ``POST /api/v1/trails`` and ``POST /api/v1/observations`` only, by
agreement. Reads, ``/health`` and the forecast surface are unchanged.
"""

from __future__ import annotations

import hmac
import os

from fastapi import Header, HTTPException, status as http_status

MISSING_OR_INVALID_DETAIL = "missing or invalid credential"

_BEARER_PREFIX = "Bearer "


def _configured_tokens() -> tuple[str, ...]:
    """The token(s) currently accepted, read fresh on every call.

    Read from the environment rather than cached at import time so that the
    rotation sequence in the contract revision — add the new token, restart,
    drop the old one, restart again — is exactly "the lead changes the
    environment and restarts the process". No in-process reload is needed or
    implemented; a restart is already how the sequence is specified.
    """
    raw = os.environ.get("TRAILHEAD_SERVICE_TOKENS", "")
    return tuple(token for token in (part.strip() for part in raw.split(",")) if token)


def _matches_any(candidate: str, configured: tuple[str, ...]) -> bool:
    """Constant-time against every configured token.

    ``hmac.compare_digest`` is constant-time for a single pair; checking every
    configured token (never short-circuiting early) keeps that property when a
    second token is configured for rotation, rather than leaking which slot —
    if either — matched through timing.
    """
    matched = False
    for token in configured:
        if hmac.compare_digest(candidate, token):
            matched = True
    return matched


def require_service_token(authorization: str | None = Header(default=None)) -> None:
    """FastAPI dependency: 401 unless `Authorization: Bearer <token>` matches.

    A missing header, a header in the wrong shape, and a header carrying a
    token that doesn't match all return the same 401 with the same body —
    the contract does not distinguish "no credential" from "wrong credential",
    so neither does this.
    """
    configured = _configured_tokens()
    candidate = None
    if authorization is not None and authorization.startswith(_BEARER_PREFIX):
        candidate = authorization[len(_BEARER_PREFIX):]

    if not configured or candidate is None or not _matches_any(candidate, configured):
        raise HTTPException(
            status_code=http_status.HTTP_401_UNAUTHORIZED,
            detail=MISSING_OR_INVALID_DETAIL,
        )
