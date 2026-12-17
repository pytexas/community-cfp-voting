"""The voter pages, Start, and the voting API."""

from datetime import datetime  # noqa: TC003  (FastAPI reads the route annotations at runtime)
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response  # noqa: TC002  (FastAPI reads route annotations)
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session  # noqa: TC002  (FastAPI reads the route annotations at runtime)

from cfp_voting.content.models import VotingStatus
from cfp_voting.content.service import format_central, voting_status
from cfp_voting.dependencies import (
    VOTER_COOKIE,
    ApiVoter,
    AppContext,
    ContextDep,
    IpHashDep,
    NowDep,
    SessionDep,
    find_cookie_voter,
    require_same_origin,
)
from cfp_voting.errors import ApiError, ErrorOut
from cfp_voting.voting.exceptions import (
    CardNotCurrentError,
    SuperVotesSpentError,
    UnknownCardError,
    ValueNotAllowedError,
)
from cfp_voting.voting.models import Voter  # noqa: TC001  (FastAPI reads the route annotations at runtime)
from cfp_voting.voting.schemas import CardNotCurrentOut, DeckOut, PickOut, SuperVotesSpentOut, VoteIn
from cfp_voting.voting.service import cookie_expiry, deck_state, record_vote, start_voter, undo_last_vote

router = APIRouter()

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


def voter_page(request: Request, context: AppContext, session: Session, now: datetime, template: str) -> Response:
    """Build a page that needs a voter.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        now: The current time.
        template: The template to render for a voter.

    Returns:
        The window page outside the window, a redirect to the start page without a voter,
        else the rendered template.
    """
    if (page := window_page(request, context, now)) is not None:
        return page
    if find_cookie_voter(request, session, context.content, now) is None:
        return RedirectResponse("/", status_code=303)
    return context.templates.TemplateResponse(request, template)


@router.get("/")
def start_page(request: Request, context: ContextDep, session: SessionDep, now: NowDep) -> Response:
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
    if find_cookie_voter(request, session, context.content, now) is not None:
        return RedirectResponse("/vote", status_code=303)
    return context.templates.TemplateResponse(request, "start.html")


@router.post("/start")
def start(
    request: Request,
    _origin: Annotated[None, Depends(require_same_origin)],
    context: ContextDep,
    session: SessionDep,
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
        A redirect to /vote, or the window page outside the window.
        Status codes: 303, 403 (another site, or outside the voting window).
    """
    if (page := window_page(request, context, now, status_code=403)) is not None:
        return page
    if find_cookie_voter(request, session, context.content, now) is not None:
        return RedirectResponse("/vote", status_code=303)

    _voter, token = start_voter(session, context.content, now, context.rng, ip_hash)
    response = RedirectResponse("/vote", status_code=303)
    set_voter_cookie(response, token, context, now)
    return response


@router.get("/vote")
def vote_page(request: Request, context: ContextDep, session: SessionDep, now: NowDep) -> Response:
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
    return voter_page(request, context, session, now, "vote.html")


@router.get("/review")
def review_page(request: Request, context: ContextDep, session: SessionDep, now: NowDep) -> Response:
    """Show the review page.

    Args:
        request: The request.
        context: The app's startup objects.
        session: The request's session.
        now: The current time.

    Returns:
        The review page, the window page outside the window, or a redirect to / without a voter.
        Status codes: 200, 303.
    """
    return voter_page(request, context, session, now, "review.html")


def vote_error(error: VoteError, session: Session, context: AppContext, voter: Voter) -> ApiError:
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
            state = deck_state(session, context.content, context.lookup, voter)
            body = CardNotCurrentOut(error="card_not_current", state=DeckOut.from_state(state, context.content))
            return ApiError(409, body)
        case SuperVotesSpentError():
            picks = [PickOut(id=card.public_id, title=card.title) for card in error.picks]
            return ApiError(409, SuperVotesSpentOut(error="super_votes_spent", picks=picks))


@router.get("/api/deck")
def get_deck(voter: ApiVoter, session: SessionDep, context: ContextDep) -> DeckOut:
    """Return the voter's current card and counts.

    Args:
        voter: The voter, after the origin, window, and cookie checks.
        session: The request's session.
        context: The app's startup objects.

    Returns:
        The deck state. Status codes: 200, 401 (no valid cookie), 403 (another site, or outside the voting window).
    """
    return DeckOut.from_state(deck_state(session, context.content, context.lookup, voter), context.content)


@router.put("/api/votes/{card_id}")
def put_vote(  # noqa: PLR0913
    card_id: str,
    body: VoteIn,
    request: Request,
    response: Response,
    voter: ApiVoter,
    session: SessionDep,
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
        voter: The voter, after the origin, window, and cookie checks.
        session: The request's session.
        context: The app's startup objects.
        now: The current time.

    Returns:
        The deck state after the vote.
        Status codes: 200, 401 (no valid cookie), 403 (another site, or outside the voting window),
        404 (unknown card), 409 (card_not_current, or super_votes_spent with the picks),
        422 (an invalid value, or a skip on a question).
    """
    try:
        state = record_vote(session, context.content, context.lookup, voter, card_id, body.value, now)
    except (UnknownCardError, ValueNotAllowedError, CardNotCurrentError, SuperVotesSpentError) as error:
        raise vote_error(error, session, context, voter) from error

    set_voter_cookie(response, request.cookies[VOTER_COOKIE], context, now)
    return DeckOut.from_state(state, context.content)


@router.post("/api/undo")
def post_undo(voter: ApiVoter, session: SessionDep, context: ContextDep) -> DeckOut:
    """Remove the voter's newest vote and return the card that comes back.

    Args:
        voter: The voter, after the origin, window, and cookie checks.
        session: The request's session.
        context: The app's startup objects.

    Returns:
        The deck state after the undo.
        Status codes: 200, 401 (no valid cookie), 403 (another site, or outside the voting window).
    """
    return DeckOut.from_state(undo_last_vote(session, context.content, context.lookup, voter), context.content)
