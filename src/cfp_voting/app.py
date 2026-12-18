"""Build the FastAPI app."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import SystemRandom
from typing import TYPE_CHECKING

from fastapi import FastAPI
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from cfp_voting.abuse.limiter import SlidingWindowLimiter
from cfp_voting.abuse.middleware import AddressLimitMiddleware
from cfp_voting.abuse.router import router as abuse_router
from cfp_voting.content.service import load_content
from cfp_voting.dashboard.auth import NoStoreMiddleware
from cfp_voting.dashboard.router import router as dashboard_router
from cfp_voting.database import Database
from cfp_voting.dependencies import AppContext
from cfp_voting.errors import ApiError, handle_api_error
from cfp_voting.voting.cards import CardLookup
from cfp_voting.voting.router import router as voting_router

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from cfp_voting.settings import Settings

PACKAGE_DIRECTORY = Path(__file__).parent


def utc_now() -> datetime:
    """Read the real clock.

    Returns:
        The current time in UTC.
    """
    return datetime.now(UTC)


def create_app(settings: Settings, clock: Callable[[], datetime] = utc_now) -> FastAPI:
    """Load the content, open the database, and build the app.

    The app does not create tables: run the migrations first. It runs as one process, because
    the rate limits live in memory. Every route is async, on SQLAlchemy's async engine, so one
    process serves many connections at once and a slow client waits in the event loop, not in a thread.

    Three middlewares wrap the routes. The address limit is inside, and uvicorn's proxy headers
    middleware is outside it, so the limit, the same-origin check, and the address hash all see
    the visitor's address and scheme. The proxy middleware believes X-Forwarded-For and
    X-Forwarded-Proto only from the addresses in TRUSTED_PROXIES. uvicorn's own proxy handling
    must stay off (see __main__), because it would trust every address. The no-store marker for
    /dashboard answers is outermost, so it covers every answer, refusals included, except the
    plain 500 for an unexpected error, which Starlette makes outside all middleware and which holds no results.

    Args:
        settings: The environment settings.
        clock: Reads the current time. Tests pass a settable one.

    Returns:
        The app, with its docs and OpenAPI routes turned off.

    Raises:
        ContentError: When talks.json or config.toml cannot be used, so a bad file stops the app at startup.
    """
    content = load_content(settings.talks_path, settings.config_path)
    database = Database(settings.database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Close the database connections when the app stops.

        Args:
            app: The app. Not read.

        Yields:
            Control to the running app.
        """
        yield
        await database.dispose()

    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        exception_handlers={ApiError: handle_api_error},
    )
    config = content.config
    app.state.context = AppContext(
        settings=settings,
        content=content,
        lookup=CardLookup(content, settings.ip_hash_key.get_secret_value()),
        database=database,
        clock=clock,
        rng=SystemRandom(),
        templates=Jinja2Templates(directory=PACKAGE_DIRECTORY / "templates"),
        vote_limiter=SlidingWindowLimiter(config.votes_per_minute, timedelta(minutes=1)),
        address_limiter=SlidingWindowLimiter(config.requests_per_minute, timedelta(minutes=1)),
        start_limiter=SlidingWindowLimiter(config.starts_per_hour, timedelta(hours=1)),
        dashboard_limiter=SlidingWindowLimiter(config.dashboard_failures_per_minute, timedelta(minutes=1)),
        report_lock=asyncio.Lock(),
    )
    app.mount("/static", StaticFiles(directory=PACKAGE_DIRECTORY / "static"), name="static")
    app.include_router(voting_router)
    app.include_router(abuse_router)
    app.include_router(dashboard_router)
    app.add_middleware(AddressLimitMiddleware, context=app.state.context)
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxies)
    app.add_middleware(NoStoreMiddleware)
    return app
