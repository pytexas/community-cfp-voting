"""The organizer dashboard."""

import asyncio
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Depends, Form, Path, Query, Request  # noqa: TC002  (FastAPI reads the route annotations at runtime)
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from cfp_voting.dashboard.auth import organizer_only
from cfp_voting.dashboard.export import build_csv, csv_filename
from cfp_voting.dashboard.groups import GroupDraft, GroupError, GroupForm, list_groups, save_group
from cfp_voting.dashboard.models import TalkGroup
from cfp_voting.dashboard.service import (
    FLAG_LABELS,
    GROUP_ROWS,
    DashboardView,
    column_headers,
    dashboard_url,
    sort_talks,
    view_query,
)
from cfp_voting.dependencies import (  # noqa: TC001  (read at runtime)
    ContextDep,
    NowDep,
    ReadSession,
    WriteSession,
    require_same_origin,
)
from cfp_voting.errors import ApiError, ErrorOut
from cfp_voting.reports.service import render_report, report_filename
from cfp_voting.results.service import RANKING_EXPLANATION, calculate_results

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.dependencies import AppContext

# The password check is on the router, so a route added here cannot miss it.
router = APIRouter(prefix="/dashboard", dependencies=[Depends(organizer_only)])

ViewQuery = Annotated[DashboardView, Query()]
# A row ID outside SQLite's integer range would be an error in the query, so it is a 422 here.
GroupId = Annotated[int, Path(ge=1, le=2**63 - 1)]
# A change also needs the request to come from this site, because a browser sends the Basic password by itself.
same_origin = [Depends(require_same_origin)]


async def render_dashboard(
    request: Request, context: AppContext, session: AsyncSession, view: DashboardView, draft: GroupDraft | None = None
) -> HTMLResponse:
    """Build the dashboard page, with a refused group form's message and typed values when there is one.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        view: The sort, direction, and flagged switch.
        draft: The refused form to show again, or None.

    Returns:
        The page. Status code: 200, or 422 when a draft is given.
    """
    results = await calculate_results(session, context.content, view.include_flagged)
    groups = await list_groups(session, results)
    page = {
        "results": results,
        "talks": sort_talks(results.talks, view.sort, view.direction),
        "headers": column_headers(view.sort, view.direction, view.include_flagged),
        "flag_url": dashboard_url(view.sort, view.direction, not view.include_flagged),
        "report_url": f"/dashboard/report.pdf?include_flagged={'true' if view.include_flagged else 'false'}",
        "flag_labels": FLAG_LABELS,
        "explanation": RANKING_EXPLANATION,
        "groups": groups,
        "group_rows": GROUP_ROWS,
        "owners": {talk.code: group for group in groups for talk in group.talks},
        "choices": sorted(results.talks, key=lambda talk: talk.code),
        "view_query": view_query(view.sort, view.direction, view.include_flagged),
        "draft": draft,
    }
    status_code = 200 if draft is None else 422
    return context.templates.TemplateResponse(request, "dashboard.html", page, status_code=status_code)


@router.get("", response_class=HTMLResponse)
async def dashboard(request: Request, context: ContextDep, session: ReadSession, view: ViewQuery) -> HTMLResponse:
    """Show the totals, the talk results, the groups, and the question results.

    It works before voting opens and after it closes, and it never sets the voter cookie.
    It only reads, so it takes a read session and never waits for a writer.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's read session.
        view: The sort column, its direction, and whether flagged voters are counted. Equal values stay in rank order.

    Returns:
        The dashboard page. Status code: 200. An unknown sort or direction is a 422.
    """
    return await render_dashboard(request, context, session, view)


@router.get("/results.csv")
async def results_csv(
    context: ContextDep, session: ReadSession, now: NowDep, include_flagged: bool = False
) -> Response:
    """Download the results table as a CSV, in rank order whatever sort the page has.

    Args:
        context: The app's startup objects.
        session: The request's read session.
        now: The current time, for the file name.
        include_flagged: Whether flagged voters are counted.

    Returns:
        A UTF-8 CSV attachment.
    """
    results = await calculate_results(session, context.content, include_flagged)
    headers = {"Content-Disposition": f'attachment; filename="{csv_filename(now)}"'}
    return Response(build_csv(results), media_type="text/csv", headers=headers)


@router.get("/report.pdf")
async def report_pdf(context: ContextDep, now: NowDep, include_flagged: bool = False) -> Response:
    """Download the results as a PDF report.

    Reports render one at a time, because WeasyPrint holds the interpreter while it works and
    several at once would starve every other request. A report that waits its turn waits in the
    event loop. It reads the results in a short read session of its own and closes it before it
    renders, and the render runs in a worker thread, so the event loop keeps serving voters and
    no database connection is held while the PDF is made.

    Args:
        context: The app's startup objects.
        now: The current time, for the report and the file name.
        include_flagged: Whether flagged voters are counted.

    Returns:
        A PDF attachment.
    """
    async with context.report_lock:
        async with context.database.read_session() as session:
            results = await calculate_results(session, context.content, include_flagged)
        pdf = await asyncio.to_thread(render_report, results, context.content.config, now)
    headers = {"Content-Disposition": f'attachment; filename="{report_filename(now)}"'}
    return Response(pdf, media_type="application/pdf", headers=headers)


async def save_and_return(
    request: Request,
    context: AppContext,
    session: AsyncSession,
    view: DashboardView,
    form: GroupForm,
    group: TalkGroup | None,
) -> Response:
    """Save a group form and go back to the dashboard, or show the page again with the refusal.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        view: The sort, direction, and flagged switch to keep.
        form: What the form posted.
        group: The group the form edits, or None for a new group.

    Returns:
        A 303 redirect to the dashboard, or the page with status 422 and nothing saved.
    """
    try:
        await save_group(session, context.content, form.name, form.codes, group)
    except GroupError as error:
        draft = GroupDraft(
            group_id=None if group is None else group.id, name=form.name, codes=form.codes, message=str(error)
        )
        return await render_dashboard(request, context, session, view, draft)
    return back_to_groups(view)


def back_to_groups(view: DashboardView) -> RedirectResponse:
    """Send the browser back to the groups, with the sort and the flagged switch kept.

    Args:
        view: The sort, direction, and flagged switch to keep.

    Returns:
        A 303 redirect, so the browser asks for the page again with GET.
    """
    return RedirectResponse(f"{dashboard_url(view.sort, view.direction, view.include_flagged)}#groups", status_code=303)


async def find_group(session: AsyncSession, group_id: int) -> TalkGroup:
    """Look up the group a form names.

    Args:
        session: The request's session.
        group_id: The group's row ID.

    Returns:
        The group.

    Raises:
        ApiError: 404 "not_found" when there is no such group.
    """
    group = await session.get(TalkGroup, group_id)
    if group is None:
        raise ApiError(404, ErrorOut(error="not_found"))
    return group


@router.post("/groups", dependencies=same_origin)
async def create_group(
    request: Request,
    context: ContextDep,
    session: WriteSession,
    view: ViewQuery,
    form: Annotated[GroupForm, Form()],
) -> Response:
    """Make a group from the form.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        view: The sort, direction, and flagged switch to return to.
        form: The name and the checked talk codes.

    Returns:
        A redirect to the dashboard, or the page with a message and status 422.
    """
    return await save_and_return(request, context, session, view, form, None)


@router.post("/groups/{group_id}", dependencies=same_origin)
async def update_group(
    request: Request,
    context: ContextDep,
    session: WriteSession,
    group_id: GroupId,
    view: ViewQuery,
    form: Annotated[GroupForm, Form()],
) -> Response:
    """Rename a group and change its talks.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        group_id: The group to change.
        view: The sort, direction, and flagged switch to return to.
        form: The name and the checked talk codes.

    Returns:
        A redirect to the dashboard, or the page with a message and status 422. A missing group is a 404.
    """
    return await save_and_return(request, context, session, view, form, await find_group(session, group_id))


@router.post("/groups/{group_id}/delete", dependencies=same_origin)
async def delete_group(session: WriteSession, group_id: GroupId, view: ViewQuery) -> Response:
    """Delete a group. Its talks, votes, and ranks are not touched.

    Args:
        session: The request's session.
        group_id: The group to delete.
        view: The sort, direction, and flagged switch to return to.

    Returns:
        A redirect to the dashboard. A missing group is a 404.
    """
    await session.delete(await find_group(session, group_id))
    return back_to_groups(view)
