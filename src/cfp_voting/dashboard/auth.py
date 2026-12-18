"""HTTP Basic authentication for the dashboard, with a limit on wrong passwords."""

import base64
import secrets
from typing import TYPE_CHECKING

from fastapi import Request  # noqa: TC002  (FastAPI reads the dependency annotations at runtime)
from starlette.datastructures import MutableHeaders

from cfp_voting.dependencies import ContextDep, IpHashDep, NowDep  # noqa: TC001  (FastAPI reads them at runtime)
from cfp_voting.errors import ApiError, ErrorOut, rate_limit_error

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

CHALLENGE = 'Basic realm="PyTexas Dashboard", charset="UTF-8"'
DASHBOARD_PREFIX = "/dashboard"


class NoStoreMiddleware:
    """Mark every answer under /dashboard with Cache-Control: no-store, except the plain 500.

    It is one place for every answer: a page, a CSV, a PDF, and also a refusal, a missing page,
    and a bad query. It sits outside the other middleware, so a rate-limit refusal is marked too.
    The one answer it cannot mark is the plain 500 for an unexpected error: Starlette makes that
    one outside all added middleware, and its body holds no results.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Keep the app to wrap.

        Args:
            app: The app to wrap.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, and add the header to the response start when the path is the dashboard's.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        path = scope.get("path", "")
        if scope["type"] != "http" or not (path == DASHBOARD_PREFIX or path.startswith(f"{DASHBOARD_PREFIX}/")):
            await self.app(scope, receive, send)
            return

        async def send_marked(message: Message) -> None:
            """Add the header to the first message of the response.

            Args:
                message: The ASGI message to send.
            """
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_marked)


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


async def organizer_only(request: Request, context: ContextDep, now: NowDep, ip_hash: IpHashDep) -> None:
    """Let a request through only with the dashboard password. Every dashboard route depends on this.

    The router carries this dependency, so a route added to it cannot skip the check.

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
        raise rate_limit_error(wait)

    # compare_digest takes bytes, because it refuses text that is not ASCII.
    password = read_password(request.headers.get("authorization"))
    expected = context.settings.dashboard_password.get_secret_value().encode()
    if password is not None and secrets.compare_digest(password.encode(), expected):
        return

    if password is not None:
        context.dashboard_limiter.check(ip_hash, now)
    raise ApiError(401, ErrorOut(error="unauthorized"), {"WWW-Authenticate": CHALLENGE})
