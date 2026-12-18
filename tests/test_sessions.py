"""Tests that every route is async and takes the kind of database session its work needs."""

import inspect
from typing import TYPE_CHECKING

from fastapi.routing import APIRoute

from cfp_voting.abuse.router import router as abuse_router
from cfp_voting.dashboard.router import router as dashboard_router
from cfp_voting.dependencies import get_read_session, get_write_session
from cfp_voting.voting.router import router as voting_router

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi.dependencies.models import Dependant

# Every route and the session it takes. A new route fails the test until it is listed here, so
# whoever adds it decides whether it reads or writes. A voter's page records when the voter was
# last seen, so it writes even though it only shows a page.
SESSION_KINDS = {
    ("GET", "/"): "write",
    ("POST", "/start"): "write",
    ("GET", "/vote"): "write",
    ("GET", "/review"): "write",
    ("GET", "/privacy"): "none",
    ("GET", "/api/deck"): "write",
    ("PUT", "/api/votes/{card_id}"): "write",
    ("POST", "/api/undo"): "write",
    ("GET", "/health"): "none",
    ("GET", "/dashboard"): "read",
    ("GET", "/dashboard/results.csv"): "read",
    ("GET", "/dashboard/report.pdf"): "none",
    ("POST", "/dashboard/groups"): "write",
    ("POST", "/dashboard/groups/{group_id}"): "write",
    ("POST", "/dashboard/groups/{group_id}/delete"): "write",
}


def calls_in(dependant: Dependant) -> list[Callable[..., object]]:
    """List every function a route runs for a request: its dependencies, at any depth, and its own.

    Args:
        dependant: FastAPI's description of the route's inputs.

    Returns:
        The functions, the route's own last.
    """
    found: list[Callable[..., object]] = []
    for sub_dependant in dependant.dependencies:
        found.extend(calls_in(sub_dependant))
    if dependant.call is not None:
        found.append(dependant.call)
    return found


ROUTERS = [voting_router, abuse_router, dashboard_router]


def all_routes() -> list[APIRoute]:
    """List every route the app serves, from the three routers it includes.

    Returns:
        The routes. Each path already carries its router's prefix.
    """
    return [route for router in ROUTERS for route in router.routes if isinstance(route, APIRoute)]


def calls_for(route: APIRoute) -> list[Callable[..., object]]:
    """List every function a request to a route runs, the router's own dependencies included.

    Args:
        route: The route.

    Returns:
        The functions.
    """
    calls = calls_in(route.dependant)
    for router in ROUTERS:
        if route in router.routes:
            for dependency in router.dependencies:
                calls.append(dependency.dependency)  # type: ignore[arg-type]
    return calls


def test_every_route_takes_the_session_listed_for_it() -> None:
    """The routes, their methods, and the kind of session each takes match the table, and nothing is missing."""
    found = {}
    for route in all_routes():
        calls = calls_for(route)
        kind = "write" if get_write_session in calls else "read" if get_read_session in calls else "none"
        assert not (get_write_session in calls and get_read_session in calls), f"{route.path} takes two sessions"
        for method in (route.methods or set()) - {"HEAD", "OPTIONS"}:
            found[method, route.path] = kind

    assert found == SESSION_KINDS


def test_every_route_and_dependency_is_async() -> None:
    """No route or dependency is a plain function, because FastAPI would run it in the shared threadpool."""
    sync_calls = [
        f"{route.path}: {call.__qualname__}"
        for route in all_routes()
        for call in calls_for(route)
        if not (inspect.iscoroutinefunction(call) or inspect.isasyncgenfunction(call))
    ]

    assert sync_calls == []
