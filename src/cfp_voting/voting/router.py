"""The voter pages, Start, and the voting API."""

from collections.abc import Awaitable, Callable  # noqa: TC003  (read by voter_page's annotations)
from datetime import datetime  # noqa: TC003  (FastAPI reads the route annotations at runtime)
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response  # noqa: TC002  (FastAPI reads route annotations)
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002  (FastAPI reads the route annotations at runtime)

from cfp_voting.content.models import VotingStatus
from cfp_voting.content.service import format_central, voting_status
from cfp_voting.dependencies import (
    VOTER_COOKIE,
    ApiVoter,
    AppContext,
    ContextDep,
    IpHashDep,
    NowDep,
    VoteVoter,
    WriteSession,
    find_cookie_voter,
    require_same_origin,
)
from cfp_voting.errors import ApiError, ErrorOut, rate_limited_page
from cfp_voting.voting.exceptions import (
    CardNotCurrentError,
    SuperVotesSpentError,
    UnknownCardError,
    ValueNotAllowedError,
)
from cfp_voting.voting.labels import CHOICES
from cfp_voting.voting.models import Voter, VoteValue  # noqa: TC001  (FastAPI reads the route annotations at runtime)
from cfp_voting.voting.schemas import CardNotCurrentOut, DeckOut, PickOut, SuperVotesSpentOut, VoteIn
from cfp_voting.voting.service import (
    COOKIE_DAYS_AFTER_CLOSING,
    COOKIE_DAYS_WHEN_OPEN_ENDED,
    cookie_expiry,
    deck_state,
    list_votes,
    record_vote,
    start_voter,
    undo_last_vote,
)

router = APIRouter()

REPOSITORY_URL = "https://github.com/pytexas/community-cfp-voting"

VoteError = CardNotCurrentError | SuperVotesSpentError | UnknownCardError | ValueNotAllowedError


def set_voter_cookie(response: Response, token: str, context: AppContext, now: datetime) -> None:
    """Set the one cookie the site uses.

    It is HttpOnly so scripts cannot read it, Secure so it only travels over HTTPS, and
    SameSite=Lax so another site cannot make the browser send it with a form post.

    Args:
        response: The response to set it on.
        token: The raw voter token.
        context: The app's startup objects, for the closing time.
        now: The current time.
    """
    expires = cookie_expiry(context.content.config, now)
    response.set_cookie(
        VOTER_COOKIE,
        token,
        expires=expires,
        max_age=int((expires - now).total_seconds()),
        httponly=True,
        secure=True,
        samesite="lax",
    )


def window_page(request: Request, context: AppContext, now: datetime, status_code: int = 200) -> HTMLResponse | None:
    """Build the page for a closed voting window.

    Args:
        request: The request.
        context: The app's startup objects.
        now: The current time.
        status_code: The status to answer with, 200 for a page view and 403 for Start.

    Returns:
        The "not open yet" or "voting has closed" page, or None when voting is open.
    """
    config = context.content.config
    status = voting_status(config, now)
    if status is VotingStatus.OPEN:
        return None
    if status is VotingStatus.NOT_OPEN:
        opens_at = None if config.opens_at is None else format_central(config.opens_at)
        return context.templates.TemplateResponse(
            request, "not_open.html", {"opens_at": opens_at}, status_code=status_code
        )
    return context.templates.TemplateResponse(request, "closed.html", status_code=status_code)


async def voter_page(
    request: Request,
    context: AppContext,
    session: AsyncSession,
    now: datetime,
    template: str,
    page_data: Callable[[Voter], Awaitable[dict[str, object]]] | None = None,
) -> Response:
    """Build a page that needs a voter.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        now: The current time.
        template: The template to render for a voter.
        page_data: Reads what the template shows from the voter, or None for a template that shows nothing of theirs.

    Returns:
        The window page outside the window, a redirect to the start page without a voter,
        else the rendered template.
    """
    if (page := window_page(request, context, now)) is not None:
        return page
    voter = await find_cookie_voter(request, session, context.content, now)
    if voter is None:
        return RedirectResponse("/", status_code=303)
    template_data = {} if page_data is None else await page_data(voter)
    return context.templates.TemplateResponse(request, template, template_data)


@router.get("/")
async def start_page(request: Request, context: ContextDep, session: WriteSession, now: NowDep) -> Response:
    """Show the start page, or send a returning voter to the deck.

    A page view never sets a cookie, so a link preview does not create a voter.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        now: The current time.

    Returns:
        The start page, the window page outside the window, or a redirect to /vote.
        Status codes: 200, 303.
    """
    if (page := window_page(request, context, now)) is not None:
        return page
    if await find_cookie_voter(request, session, context.content, now) is not None:
        return RedirectResponse("/vote", status_code=303)
    return context.templates.TemplateResponse(request, "start.html")


@router.post("/start")
async def start(
    request: Request,
    _origin: Annotated[None, Depends(require_same_origin)],
    context: ContextDep,
    session: WriteSession,
    now: NowDep,
    ip_hash: IpHashDep,
) -> Response:
    """Create a voter, set their cookie, and send them to the deck.

    A request that already has a valid cookie creates no second voter.

    Args:
        request: The request.
        _origin: The same-origin check.
        context: The app's startup objects.
        session: The request's session.
        now: The current time.
        ip_hash: The hash of the client address.

    Returns:
        A redirect to /vote, the window page outside the window, or the slow-down page.
        Status codes: 303, 403 (another site, or outside the voting window), 429 (too many new voters
        from this address). Only a Start that would make a voter counts toward the limit, and it is
        checked last, so a refused Start has saved nothing.
    """
    if (page := window_page(request, context, now, status_code=403)) is not None:
        return page
    if await find_cookie_voter(request, session, context.content, now) is not None:
        return RedirectResponse("/vote", status_code=303)
    if (wait := context.start_limiter.check(ip_hash, now)) is not None:
        return rate_limited_page(request, context.templates, wait)

    _voter, token = await start_voter(session, context.content, now, context.rng, ip_hash)
    response = RedirectResponse("/vote", status_code=303)
    set_voter_cookie(response, token, context, now)
    return response


@router.get("/vote")
async def vote_page(request: Request, context: ContextDep, session: WriteSession, now: NowDep) -> Response:
    """Show the deck page.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        now: The current time.

    Returns:
        The deck page, the window page outside the window, or a redirect to / without a voter.
        Status codes: 200, 303.
    """
    return await voter_page(request, context, session, now, "vote.html")


@router.get("/review")
async def review_page(
    request: Request, context: ContextDep, session: WriteSession, now: NowDep, value: VoteValue | None = None
) -> Response:
    """Show the voter's votes, each with controls to change it.

    The controls send the same PUT /api/votes/{card_id} request the deck does.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        now: The current time.
        value: Show only votes with this value (yes, no, super, or skip), or None for all of them.

    Returns:
        The review page, the window page outside the window, or a redirect to / without a voter.
        Status codes: 200, 303, 422 (an unknown filter).
    """

    async def review_data(voter: Voter) -> dict[str, object]:
        """List what the page shows for one voter.

        Args:
            voter: The voter the cookie names.

        Returns:
            The votes to list, the choices for each kind of card, the filter in use, and how many
            "Can't miss it" votes are left.
        """
        items = await list_votes(session, context.content, context.lookup, voter, value)
        picks_left = (await deck_state(session, context.content, context.lookup, voter)).super_votes_left
        return {"items": items, "choices": CHOICES, "selected": value, "super_votes_left": picks_left}

    return await voter_page(request, context, session, now, "review.html", review_data)


@router.get("/privacy")
async def privacy_page(request: Request, context: ContextDep) -> Response:
    """Show the privacy note, which needs no cookie and works in every voting window.

    Args:
        request: The request.
        context: The app's startup objects.

    Returns:
        The privacy note. Status code: 200.
    """
    config = context.content.config
    return context.templates.TemplateResponse(
        request,
        "privacy.html",
        {
            "delete_days": config.delete_ip_hashes_after_days,
            "has_closing_time": config.closes_at is not None,
            "cookie_days_after_closing": COOKIE_DAYS_AFTER_CLOSING,
            "cookie_days_open_ended": COOKIE_DAYS_WHEN_OPEN_ENDED,
            "repository_url": REPOSITORY_URL,
        },
    )


async def vote_error(error: VoteError, session: AsyncSession, context: AppContext, voter: Voter) -> ApiError:
    """Map a refused vote to its response.

    This is the one place that decides which status each refusal gets. A question has no skip,
    so a skip on one is 422.

    Args:
        error: The error the vote service raised.
        session: The request's session, for the current state.
        context: The app's startup objects.
        voter: The voter.

    Returns:
        The error to raise, with its status and body.
    """
    match error:
        case UnknownCardError():
            return ApiError(404, ErrorOut(error="unknown_card"))
        case ValueNotAllowedError():
            return ApiError(422, ErrorOut(error="value_not_allowed"))
        case CardNotCurrentError():
            state = await deck_state(session, context.content, context.lookup, voter)
            body = CardNotCurrentOut(error="card_not_current", state=DeckOut.from_state(state, context.content))
            return ApiError(409, body)
        case SuperVotesSpentError():
            picks = [PickOut(id=card.public_id, title=card.title) for card in error.picks]
            state = await deck_state(session, context.content, context.lookup, voter)
            spent = SuperVotesSpentOut(
                error="super_votes_spent", picks=picks, state=DeckOut.from_state(state, context.content)
            )
            return ApiError(409, spent)


@router.get("/api/deck")
async def get_deck(voter: ApiVoter, session: WriteSession, context: ContextDep) -> DeckOut:
    """Return the voter's current card and counts.

    Args:
        voter: The voter, after the origin, window, and cookie checks.
        session: The request's session.
        context: The app's startup objects.

    Returns:
        The deck state. Status codes: 200, 401 (no valid cookie), 403 (another site, or outside the voting window).
    """
    return DeckOut.from_state(await deck_state(session, context.content, context.lookup, voter), context.content)


@router.put("/api/votes/{card_id}")
async def put_vote(  # noqa: PLR0913
    card_id: str,
    body: VoteIn,
    request: Request,
    response: Response,
    voter: VoteVoter,
    session: WriteSession,
    context: ContextDep,
    now: NowDep,
) -> DeckOut:
    """Save a vote, or change an earlier one, and return the next state.

    Sending the same vote again returns the same state. A saved vote refreshes the cookie's expiry.

    Args:
        card_id: The card's public ID.
        body: The vote.
        request: The request, for the cookie token.
        response: The response, for the refreshed cookie.
        voter: The voter, after the origin, window, cookie, and vote limit checks.
        session: The request's session.
        context: The app's startup objects.
        now: The current time.

    Returns:
        The deck state after the vote.
        Status codes: 200, 401 (no valid cookie), 403 (another site, or outside the voting window),
        404 (unknown card), 409 (card_not_current, or super_votes_spent with the picks and the current state),
        422 (an invalid value, or a skip on a question), 429 (over votes_per_minute, with Retry-After).
    """
    try:
        state = await record_vote(session, context.content, context.lookup, voter, card_id, body.value, now)
    except (UnknownCardError, ValueNotAllowedError, CardNotCurrentError, SuperVotesSpentError) as error:
        raise await vote_error(error, session, context, voter) from error

    set_voter_cookie(response, request.cookies[VOTER_COOKIE], context, now)
    return DeckOut.from_state(state, context.content)


@router.post("/api/undo")
async def post_undo(voter: ApiVoter, session: WriteSession, context: ContextDep) -> DeckOut:
    """Remove the voter's newest vote and return the card that comes back.

    Args:
        voter: The voter, after the origin, window, and cookie checks.
        session: The request's session.
        context: The app's startup objects.

    Returns:
        The deck state after the undo.
        Status codes: 200, 401 (no valid cookie), 403 (another site, or outside the voting window).
    """
    return DeckOut.from_state(await undo_last_vote(session, context.content, context.lookup, voter), context.content)
