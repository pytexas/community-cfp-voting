"""The organizer dashboard."""

from fastapi import APIRouter, Depends, Request  # noqa: TC002  (FastAPI reads the route annotations at runtime)
from fastapi.responses import HTMLResponse

from cfp_voting.dashboard.auth import NoStoreRoute, organizer_only
from cfp_voting.dashboard.service import (
    FLAG_LABELS,
    Direction,
    SortColumn,
    column_headers,
    dashboard_url,
    sort_talks,
)
from cfp_voting.dependencies import ContextDep, SessionDep  # noqa: TC001  (FastAPI reads them at runtime)
from cfp_voting.results.service import RANKING_EXPLANATION, calculate_results

# The password check and the no-store header are on the router, so a route added here cannot miss them.
router = APIRouter(prefix="/dashboard", dependencies=[Depends(organizer_only)], route_class=NoStoreRoute)


@router.get("", response_class=HTMLResponse)
def dashboard(
    request: Request,
    context: ContextDep,
    session: SessionDep,
    sort: SortColumn = SortColumn.RANK,
    direction: Direction = Direction.ASC,
    include_flagged: bool = False,
) -> HTMLResponse:
    """Show the totals, the talk results, and the question results.

    It works before voting opens and after it closes, and it never sets the voter cookie.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        sort: The column to sort the talks by.
        direction: Which way to sort them. Equal values stay in rank order.
        include_flagged: Whether flagged voters are counted.

    Returns:
        The dashboard page. Status code: 200. An unknown sort or direction is a 422.
    """
    results = calculate_results(session, context.content, include_flagged)

    # Results hold no database rows, so end the transaction (and its write lock) before the page renders.
    session.commit()
    page = {
        "results": results,
        "talks": sort_talks(results.talks, sort, direction),
        "headers": column_headers(sort, direction, include_flagged),
        "flag_url": dashboard_url(sort, direction, not include_flagged),
        "flag_labels": FLAG_LABELS,
        "explanation": RANKING_EXPLANATION,
    }
    return context.templates.TemplateResponse(request, "dashboard.html", page)
