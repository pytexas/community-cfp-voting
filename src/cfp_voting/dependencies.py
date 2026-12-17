"""What every route needs: the session, the content, the time, the voter, and the request checks.

A request gets one session and one transaction. The session commits when the route finishes
without an error, and rolls back when anything is raised. Services flush and never commit.
"""

from dataclasses import dataclass
from datetime import datetime  # noqa: TC003  (FastAPI reads the dependency annotations at runtime)
from random import Random  # noqa: TC003  (read by the AppContext annotations)
from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, Request  # noqa: TC002  (FastAPI reads the dependency annotations at runtime)
from sqlalchemy.orm import Session, sessionmaker  # noqa: TC002  (read by the dependency annotations)
from starlette.templating import Jinja2Templates  # noqa: TC002  (read by the AppContext annotations)

from cfp_voting.abuse.limiter import SlidingWindowLimiter  # noqa: TC001  (read by the AppContext annotations)
from cfp_voting.content.models import Content, VotingStatus  # noqa: TC001  (read at runtime)
from cfp_voting.content.service import voting_status
from cfp_voting.errors import ApiError, ErrorOut, rate_limit_error
from cfp_voting.settings import Settings  # noqa: TC001  (read by the AppContext annotations)
from cfp_voting.voting.cards import CardLookup  # noqa: TC001  (read by the AppContext annotations)
from cfp_voting.voting.models import Voter  # noqa: TC001  (read by the dependency annotations)
from cfp_voting.voting.service import find_voter

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

VOTER_COOKIE = "cfp_voter"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass
class AppContext:
    """Everything the app builds once at startup, kept on app.state.

    Attributes:
        settings: The environment settings.
        content: The loaded talks and config.
        lookup: The cards, by public ID.
        session_factory: Makes one session per request.
        clock: Reads the current time, with a UTC offset. Tests pass a settable one.
        rng: The random source for shuffling a new voter's cards.
        templates: The page templates.
        vote_limiter: Counts each voter's votes, keyed by voter ID.
        address_limiter: Counts each address's requests, keyed by address hash.
        start_limiter: Counts each address's new voters, keyed by address hash.
        dashboard_limiter: Counts each address's wrong dashboard passwords, keyed by address hash.
    """

    settings: Settings
    content: Content
    lookup: CardLookup
    session_factory: sessionmaker[Session]
    clock: Callable[[], datetime]
    rng: Random
    templates: Jinja2Templates
    vote_limiter: SlidingWindowLimiter
    address_limiter: SlidingWindowLimiter
    start_limiter: SlidingWindowLimiter
    dashboard_limiter: SlidingWindowLimiter


def get_context(request: Request) -> AppContext:
    """Read the app's startup objects.

    Args:
        request: The request.

    Returns:
        The context that create_app stored.
    """
    context: AppContext = request.app.state.context
    return context


ContextDep = Annotated[AppContext, Depends(get_context)]


def get_session(context: ContextDep) -> Iterator[Session]:
    """Open the request's session, and commit it only when the route finishes cleanly.

    A raised error skips the commit, and closing the session rolls back what it held. The
    session starts its transaction on its first query, so a page that never reads the database
    never takes the write lock.

    Args:
        context: The app's startup objects.

    Yields:
        The session.
    """
    with context.session_factory() as session:
        yield session
        session.commit()


def get_now(context: ContextDep) -> datetime:
    """Read the clock once per request.

    Args:
        context: The app's startup objects.

    Returns:
        The current time, with a UTC offset.
    """
    return context.clock()


# "function" ends the dependency when the route returns, before the response is sent, so a failed commit is a 500.
SessionDep = Annotated[Session, Depends(get_session, scope="function")]
NowDep = Annotated[datetime, Depends(get_now)]


def get_ip_hash(request: Request) -> str:
    """Read the client address hash that the address limit middleware made for this request.

    The address is hashed once, there, after the proxy middleware has put the visitor's real
    address in place. It is never stored or logged in the clear.

    Args:
        request: The request.

    Returns:
        The address hash, or an empty string when the request has no client address.
    """
    ip_hash: str = request.state.ip_hash
    return ip_hash


IpHashDep = Annotated[str, Depends(get_ip_hash)]


def require_same_origin(request: Request) -> None:
    """Refuse a request that did not come from this site.

    The Origin header is compared with the request's own scheme and host, which are the ones
    the app sees (the proxy middleware makes them the public ones). A change needs an Origin
    header. A read may leave it off, because browsers do not send it on a same-site read, but
    a read that carries a different one is refused.

    Args:
        request: The request.

    Raises:
        ApiError: 403 "forbidden_origin" when the Origin is missing on a change or names another site.
    """
    origin = request.headers.get("origin")
    expected = f"{request.url.scheme}://{request.url.netloc}"
    allowed = request.method in SAFE_METHODS if origin is None else origin.lower() == expected.lower()
    if not allowed:
        raise ApiError(403, ErrorOut(error="forbidden_origin"))


def require_open(context: ContextDep, now: NowDep) -> None:
    """Refuse a request made outside the voting window.

    Args:
        context: The app's startup objects.
        now: The current time.

    Raises:
        ApiError: 403 "voting_not_open" before opening, or 403 "voting_closed" after closing.
    """
    status = voting_status(context.content.config, now)
    if status is VotingStatus.NOT_OPEN:
        raise ApiError(403, ErrorOut(error="voting_not_open"))
    if status is VotingStatus.CLOSED:
        raise ApiError(403, ErrorOut(error="voting_closed"))


def find_cookie_voter(request: Request, session: Session, content: Content, now: datetime) -> Voter | None:
    """Find the voter named by the request's cookie.

    A missing, malformed, or stale cookie is not an error: it finds no one.

    Args:
        request: The request.
        session: The request's session.
        content: The loaded talks and config.
        now: The current time.

    Returns:
        The voter, or None.
    """
    token = request.cookies.get(VOTER_COOKIE)
    if not token:
        return None
    return find_voter(session, content, token, now)


def api_voter(
    _origin: Annotated[None, Depends(require_same_origin)],
    _window: Annotated[None, Depends(require_open)],
    request: Request,
    session: SessionDep,
    context: ContextDep,
    now: NowDep,
) -> Voter:
    """Run the three API checks in their fixed order and return the voter.

    Every API route depends on this, so the order is the same everywhere: same origin, then an
    open voting window, then the voter.

    Args:
        _origin: The same-origin check, which runs first.
        _window: The voting window check, which runs second.
        request: The request.
        session: The request's session.
        context: The app's startup objects.
        now: The current time.

    Returns:
        The voter the cookie names.

    Raises:
        ApiError: 401 "no_voter" when the cookie is missing, malformed, or names no voter.
    """
    voter = find_cookie_voter(request, session, context.content, now)
    if voter is None:
        raise ApiError(401, ErrorOut(error="no_voter"))
    return voter


ApiVoter = Annotated[Voter, Depends(api_voter)]


def vote_voter(voter: ApiVoter, context: ContextDep, now: NowDep) -> Voter:
    """Count one vote against the voter's limit, after the three API checks.

    Only routes that save a vote use this, so the deck and undo never count. The limit is the
    last check: same origin, then the voting window, then the voter, then the limit.

    Args:
        voter: The voter, after the origin, window, and cookie checks.
        context: The app's startup objects.
        now: The current time.

    Returns:
        The same voter.

    Raises:
        ApiError: 429 "rate_limited" with Retry-After when the voter is over votes_per_minute.
    """
    wait = context.vote_limiter.check(str(voter.id), now)
    if wait is not None:
        raise rate_limit_error(wait)
    return voter


VoteVoter = Annotated[Voter, Depends(vote_voter)]
