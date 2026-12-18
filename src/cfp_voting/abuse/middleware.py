"""The per-address request limit, and the one place a client address is hashed."""

from typing import TYPE_CHECKING

from starlette.requests import Request

from cfp_voting.abuse.service import hash_address
from cfp_voting.errors import handle_api_error, rate_limit_error, rate_limited_page

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

    from cfp_voting.dependencies import AppContext

UNCOUNTED_PREFIXES = ("/static/", "/health")
API_PREFIX = "/api/"


class AddressLimitMiddleware:
    """Hash each request's client address once, and refuse an address that makes too many requests.

    It sits just inside the proxy headers middleware, so the address is the visitor's, not the
    proxy's. The hash goes in the request's state for the routes to reuse, and it is the only
    thing kept: the address itself is never stored or logged. Static files and the health check
    are not counted. A refused request never reaches a route, so it opens no database
    transaction and saves nothing. A refused API request gets JSON, and a refused page gets a
    page a person can read.
    """

    def __init__(self, app: ASGIApp, context: AppContext) -> None:
        """Keep the app and the startup objects.

        Args:
            app: The app to protect.
            context: The app's startup objects, for the key, the limiter, the clock, and the templates.
        """
        self.app = app
        self.context = context

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Count the request, then pass it on or refuse it.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # An empty hash stands for a request with no client address.
        client = scope.get("client")
        ip_hash = (
            "" if client is None else hash_address(client[0], self.context.settings.ip_hash_key.get_secret_value())
        )
        scope.setdefault("state", {})["ip_hash"] = ip_hash

        path = scope["path"]
        if not path.startswith(UNCOUNTED_PREFIXES):
            wait = self.context.address_limiter.check(ip_hash, self.context.clock())
            if wait is not None:
                request = Request(scope, receive)
                if path.startswith(API_PREFIX):
                    await (await handle_api_error(request, rate_limit_error(wait)))(scope, receive, send)
                else:
                    await rate_limited_page(request, self.context.templates, wait)(scope, receive, send)
                return

        await self.app(scope, receive, send)
