"""The contract's string-detail `422`, as a route class.

Contract §2 and §9.2 both fix their validation body as
`{"detail": "<what was wrong>"}` — a string — while FastAPI's default puts a
list of error objects there. Two routers need that now, so it lives here rather
than in whichever one happened to need it first.

Scoped deliberately: the §3 ingest surface keeps FastAPI's list-shaped `422`,
which the worker already reads by status code alone.
"""

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response, status as http_status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute


def describe_errors(errors: list[dict[str, Any]]) -> str:
    """Render validation errors as the one string the contract's 422 carries."""
    parts = []
    for error in errors:
        where = ".".join(str(part) for part in error.get("loc", ()) if part != "body")
        parts.append(f"{where}: {error['msg']}" if where else error["msg"])
    return "; ".join(parts)


class ContractValidationRoute(APIRoute):
    """Turns FastAPI's request-validation 422 into the contract's string body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                return JSONResponse(
                    status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT,
                    content={"detail": describe_errors(list(exc.errors()))},
                )

        return route_handler
