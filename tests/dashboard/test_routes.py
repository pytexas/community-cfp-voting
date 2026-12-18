"""Tests for what the dashboard can change."""

from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.routing import APIRoute

from cfp_voting.dashboard.router import router

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.testclient import TestClient

CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def test_the_only_dashboard_routes_that_change_data_are_the_group_routes(
    make_client: Callable[..., TestClient],
) -> None:
    """Talk list changes take effect on restart, so no dashboard route edits talks or questions."""
    app = make_client().app
    assert isinstance(app, FastAPI)
    assert any(getattr(route, "original_router", None) is router for route in app.routes)

    changing = sorted(
        route.path
        for route in router.routes
        if isinstance(route, APIRoute) and CHANGING_METHODS & (route.methods or set())
    )

    assert changing
    assert all(path.startswith("/dashboard/groups") for path in changing)
