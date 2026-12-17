"""HTTP Basic authentication for the dashboard, with a limit on wrong passwords."""

import base64
import secrets
from typing import TYPE_CHECKING

from fastapi import Request  # noqa: TC002  (FastAPI reads the dependency annotations at runtime)
from fastapi.routing import APIRoute
from starlette.responses import Response  # noqa: TC002  (the return type of the wrapped handler)

from cfp_voting.dependencies import ContextDep, IpHashDep, NowDep  # noqa: TC001  (FastAPI reads them at runtime)
from cfp_voting.errors import ApiError, ErrorOut, rate_limit_error

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

CHALLENGE = 'Basic realm="PyTexas Dashboard", charset="UTF-8"'
NO_STORE = {"Cache-Control": "no-store"}


class NoStoreRoute(APIRoute):
    """A route whose every response says not to be stored by a cache.

    The dashboard router uses it, so a page, a CSV, or a PDF added later is covered. Refusals are
    raised as errors and carry the same header themselves (see organizer_only).
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        """Wrap the normal handler to add Cache-Control: no-store.

        Returns:
            The handler FastAPI calls for this route.
        """
        handler = super().get_route_handler()

        async def add_header(request: Request) -> Response:
            """Run the route and mark its response.

            Args:
                request: The request.

            Returns:
                The route's response, with Cache-Control set.
            """
            response = await handler(request)
            response.headers.update(NO_STORE)
            return response

        return add_header


def read_password(authorization: str | None) -> str | None:
    """Pull the password out of an Authorization header.

    Anything that is not a well-formed Basic header gives None, so a bad header is a refusal and
    never an error. The user name is ignored, and the password is everything after the first colon.

    Args:
        authorization: The header's value, or None when the request has none.

    Returns:
        The password, or None when the header is missing, is not Basic, is not valid base64 or
        UTF-8 (header text that is not ASCII is not valid base64), or has no colon.
    """
    if authorization is None:
        return None
    scheme, _space, encoded = authorization.partition(" ")
    if scheme.lower() != "basic":
        return None

    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except ValueError:
        return None
    _username, colon, password = decoded.partition(":")
    return password if colon else None


def organizer_only(request: Request, context: ContextDep, now: NowDep, ip_hash: IpHashDep) -> None:
    """Let a request through only with the dashboard password. Every dashboard route depends on this.

    The router carries this dependency, so a route added to it cannot skip the check. The refusals
    say not to be stored by a cache, as NoStoreRoute makes every other answer say.

    The limiter counts only wrong passwords, per address hash, and the limit is checked before the
    password is. Once an address is over the limit it gets 429 with Retry-After even when its next
    password is right, because answering a right one differently would let anyone use the limit to
    find out which guess was correct. A correct password below the limit does not count as a
    failure, and neither does a request with no password or a malformed header, which is not a guess.

    The password and the header are never logged.

    Args:
        request: The request, whose Authorization header carries the password.
        context: The app's startup objects, for the password and the limiter.
        now: The current time.
        ip_hash: The hash of the client address.

    Raises:
        ApiError: 429 with Retry-After when the address is over its limit, or 401 with a Basic
            challenge when the password is missing, malformed, or wrong.
    """
    wait = context.dashboard_limiter.peek(ip_hash, now)
    if wait is not None:
        raise rate_limit_error(wait, NO_STORE)

    # compare_digest takes bytes, because it refuses text that is not ASCII.
    password = read_password(request.headers.get("authorization"))
    expected = context.settings.dashboard_password.get_secret_value().encode()
    if password is not None and secrets.compare_digest(password.encode(), expected):
        return

    if password is not None:
        context.dashboard_limiter.check(ip_hash, now)
    raise ApiError(401, ErrorOut(error="unauthorized"), {"WWW-Authenticate": CHALLENGE, **NO_STORE})
