"""Voters and their deck: creating voters, choosing cards, and recording, undoing, and listing votes."""

import hashlib
import secrets
from datetime import timedelta
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, func, or_, select

from cfp_voting.abuse.service import shared_ip_flag, speed_flag
from cfp_voting.voting.cards import Card  # noqa: TC001  (pydantic reads DeckState's annotations at runtime)
from cfp_voting.voting.exceptions import (
    CardNotCurrentError,
    SuperVotesSpentError,
    UnknownCardError,
    ValueNotAllowedError,
)
from cfp_voting.voting.models import CardKind, Vote, Voter, VoteValue

if TYPE_CHECKING:
    from datetime import datetime
    from random import Random

    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.content.models import Content, VotingConfig
    from cfp_voting.voting.cards import CardLookup

TOKEN_BYTES = 32
COOKIE_DAYS_AFTER_CLOSING = 30
COOKIE_DAYS_WHEN_OPEN_ENDED = 180


def hash_token(token: str) -> str:
    """Hash a cookie token, because the database stores only the hash.

    Args:
        token: The raw token from the cookie.

    Returns:
        The SHA-256 of the token, as 64 hex characters.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def cookie_expiry(config: VotingConfig, now: datetime) -> datetime:
    """Say when the voter's cookie should expire.

    The cookie outlives voting by 30 days, so a voter can still come back to a closed site and
    be thanked. With no closing time it lasts 180 days from now, and each vote moves that out.

    Args:
        config: The voting config, for closes_at.
        now: The current time, with a UTC offset.

    Returns:
        The expiry, with a UTC offset.
    """
    if config.closes_at is None:
        return now + timedelta(days=COOKIE_DAYS_WHEN_OPEN_ENDED)
    return config.closes_at + timedelta(days=COOKIE_DAYS_AFTER_CLOSING)


async def start_voter(
    session: AsyncSession, content: Content, now: datetime, rng: Random, ip_hash: str
) -> tuple[Voter, str]:
    """Create a voter with their one list of talks.

    The order is made once, here, and saved with the voter. The position is an index into it,
    so nothing may reorder it afterward or every saved position would point at a different talk.
    Talks with the fewest votes come first, and talks with equal votes are shuffled, so the
    votes spread evenly across talks. Skips are not votes. A voter who is over the shared-address
    limit is flagged and can still vote. The caller commits.

    Args:
        session: The database session.
        content: The loaded talks and config.
        now: The current time, with a UTC offset.
        rng: The random source for shuffling ties. Tests pass a seeded one.
        ip_hash: The hash of the client address, or an empty string when there is none.

    Returns:
        The saved voter, and the raw token for their cookie. The token is not stored.
    """
    votes_per_talk = dict(
        (
            await session.execute(
                select(Vote.card_id, func.count())
                .where(Vote.card_kind == CardKind.TALK, Vote.value != VoteValue.SKIP)
                .group_by(Vote.card_id)
            )
        ).all()
    )

    # Shuffle first, then sort by votes: the sort is stable, so ties keep their shuffled order.
    card_order = [talk.code for talk in content.talks if not talk.withdrawn]
    rng.shuffle(card_order)
    card_order.sort(key=lambda code: votes_per_talk.get(code, 0))

    token = secrets.token_urlsafe(TOKEN_BYTES)
    voter = Voter(
        token_hash=hash_token(token),
        ip_hash=ip_hash or None,
        flag_reason=await shared_ip_flag(session, ip_hash, content.config.voters_per_ip),
        card_order=card_order,
        position=0,
        created_at=now,
        last_seen_at=now,
    )
    session.add(voter)
    await session.flush()
    return voter, token


async def find_voter(session: AsyncSession, content: Content, token: str, now: datetime) -> Voter | None:
    """Find a voter by their cookie token, and bring their order up to date.

    Active talks missing from the voter's order are added at the end, in file order. A talk
    already in the order keeps its place, even while it is withdrawn. The position never moves.
    The caller commits.

    Args:
        session: The database session.
        content: The loaded talks and config.
        token: The raw token from the cookie.
        now: The current time, with a UTC offset.

    Returns:
        The voter, or None when no voter has that token.
    """
    voter = await session.scalar(select(Voter).where(Voter.token_hash == hash_token(token)))
    if voter is None:
        return None

    known_codes = set(voter.card_order)
    new_codes = [talk.code for talk in content.talks if not talk.withdrawn and talk.code not in known_codes]
    if new_codes:
        # A JSON column does not notice an in-place append, so assign a new list.
        voter.card_order = [*voter.card_order, *new_codes]
    voter.last_seen_at = now
    return voter


class DeckState(BaseModel):
    """What the voter sees now, and what the interface needs to draw it.

    Attributes:
        card: The next card, or None when the deck is finished.
        seen_count: How many talks the voter has passed.
        super_votes_left: "Can't miss it" votes left for talks, never below zero.
        can_undo: True when a vote on a card still in the deck exists to undo.
        at_stop: True right after the stop_every-th talk, and False after a question or at the end.
        finished: True when there is no card.
    """

    card: Card | None
    seen_count: int
    super_votes_left: int
    can_undo: bool
    at_stop: bool
    finished: bool


async def deck_state(
    session: AsyncSession, content: Content, lookup: CardLookup, voter: Voter, just_voted: CardKind | None = None
) -> DeckState:
    """Work out the voter's next card and the numbers that go with it.

    A voter has "passed" the active talks they have voted on or skipped. Votes on withdrawn
    talks, on talks no longer in talks.json, and on questions do not count.

    The next card is chosen by three checks, in this order:

    1. A due question: the first unanswered question, in file order, whose `after` is at most
       the number passed.
    2. The next talk: the first active talk in the voter's order at or after their position
       that they have not voted on. Withdrawn talks, codes missing from talks.json, and talks
       already voted on are stepped over, and the saved position never changes. A voted talk
       is ahead of the position when it was withdrawn, undone past, and then returned.
    3. A leftover question: the first unanswered question, which is one whose `after` is
       larger than the number of talks.

    With none of the three, the deck is finished. The page and the API both read this one function.

    Args:
        session: The database session.
        content: The loaded talks and config.
        lookup: The cards, built once from the content.
        voter: The voter.
        just_voted: The kind of card the voter just cast a first vote on, or None on a plain
            page load. It decides at_stop, because the votes alone cannot say whether the voter
            has just reached a stopping point or is reloading the page after one.

    Returns:
        The deck state.
    """
    votes = (await session.scalars(select(Vote).where(Vote.voter_id == voter.id))).all()
    active_codes = {talk.code for talk in content.talks if not talk.withdrawn}
    question_ids = {question.id for question in content.config.questions}

    # Only cards still in the deck count: votes on withdrawn talks and removed questions are kept but ignored.
    talk_votes = [vote for vote in votes if vote.card_kind is CardKind.TALK and vote.card_id in active_codes]
    answered_ids = {
        vote.card_id for vote in votes if vote.card_kind is CardKind.QUESTION and vote.card_id in question_ids
    }
    passed = len(talk_votes)

    # Check in order: a due question, then the next talk, then a leftover question.
    unanswered = [question for question in content.config.questions if question.id not in answered_ids]
    due_question = next((question for question in unanswered if question.after <= passed), None)
    voted_codes = {vote.card_id for vote in talk_votes}
    next_code = next(
        (code for code in voter.card_order[voter.position :] if code in active_codes and code not in voted_codes), None
    )
    card: Card | None
    if due_question is not None:
        card = lookup.questions[due_question.id]
    elif next_code is not None:
        card = lookup.talks[next_code]
    elif unanswered:
        card = lookup.questions[unanswered[0].id]
    else:
        card = None

    # A stopping point is right after a talk, never after a question and never at the end.
    limits = content.config
    super_votes_used = sum(vote.value is VoteValue.SUPER for vote in talk_votes)
    at_stop = card is not None and just_voted is CardKind.TALK and passed > 0 and passed % limits.stop_every == 0

    return DeckState(
        card=card,
        seen_count=passed,
        super_votes_left=max(0, limits.super_votes - super_votes_used),
        can_undo=bool(talk_votes or answered_ids),
        at_stop=at_stop,
        finished=card is None,
    )


async def record_vote(
    session: AsyncSession,
    content: Content,
    lookup: CardLookup,
    voter: Voter,
    card_id: str,
    value: VoteValue,
    now: datetime,
) -> DeckState:
    """Save a vote, or change an earlier one, and return what the voter sees next.

    A first vote must be on the voter's current card. A talk vote moves the position to just
    past that talk, and a question vote leaves it alone. A vote on a card the voter already
    answered changes the answer in place: the position and the created time stay, and the updated
    time moves. Sending a vote that is already saved changes nothing, so a retry gets the same state.
    The vote and the position are saved together or not at all. A new vote can also flag the voter
    for speed, unless they already have a flag, which is never replaced. The caller commits.

    The "Can't miss it" limit counts the voter's super votes on active talks, leaving out the card
    being voted on. A voter can hold more than the limit after a withdrawn talk comes back. They
    get no new super vote until they are under it, but an existing one can be sent again.

    Args:
        session: The database session.
        content: The loaded talks and config.
        lookup: The cards, built once from the content.
        voter: The voter.
        card_id: The public ID of the card, as the browser sent it. Never a talk code.
        value: The vote.
        now: The current time, with a UTC offset.

    Returns:
        The deck state after the vote. at_stop holds only when this vote is the voter's newest and
        is a talk, whether it was just cast or is a repeat of the one just cast.

    Raises:
        UnknownCardError: When the ID matches no active card.
        ValueNotAllowedError: When the vote is a skip on a question.
        CardNotCurrentError: When the card is not current and has no earlier vote.
        SuperVotesSpentError: When a new super vote on a talk would go over the limit.
    """
    card = lookup.by_public_id.get(card_id)
    active_codes = {talk.code for talk in content.talks if not talk.withdrawn}
    if card is None or (card.kind is CardKind.TALK and card.card_id not in active_codes):
        raise UnknownCardError(card_id)
    if card.kind is CardKind.QUESTION and value is VoteValue.SKIP:
        raise ValueNotAllowedError("a question cannot be skipped")

    # A first vote must be on the current card. A card with a vote can be changed from anywhere.
    vote = await session.scalar(
        select(Vote).where(Vote.voter_id == voter.id, Vote.card_kind == card.kind, Vote.card_id == card.card_id)
    )
    if vote is None:
        current = (await deck_state(session, content, lookup, voter)).card
        if current is None or current.public_id != card.public_id:
            raise CardNotCurrentError(card_id)

    # An unchanged vote is a retry, so it never trips the limit.
    unchanged = vote is not None and vote.value is value
    if value is VoteValue.SUPER and card.kind is CardKind.TALK and not unchanged:
        picks = (
            await session.scalars(
                select(Vote)
                .where(
                    Vote.voter_id == voter.id,
                    Vote.card_kind == CardKind.TALK,
                    Vote.value == VoteValue.SUPER,
                    Vote.card_id.in_(active_codes),
                    Vote.card_id != card.card_id,
                )
                .order_by(Vote.id)
            )
        ).all()
        if len(picks) >= content.config.super_votes:
            raise SuperVotesSpentError([lookup.talks[pick.card_id] for pick in picks])

    # The savepoint puts the vote and the position in one unit, so a failed save leaves both as they were.
    first_cast = vote is None
    if not unchanged:
        async with session.begin_nested():
            if vote is None:
                vote = Vote(
                    voter_id=voter.id,
                    card_kind=card.kind,
                    card_id=card.card_id,
                    value=value,
                    created_at=now,
                    updated_at=now,
                )
                session.add(vote)
                if card.kind is CardKind.TALK:
                    voter.position = voter.card_order.index(card.card_id, voter.position) + 1
            else:
                vote.value = value
                vote.updated_at = now

    # Only a new vote adds a gap; changing an old one leaves the first-cast times alone.
    if first_cast and voter.flag_reason is None:
        cast_times = (
            await session.scalars(select(Vote.created_at).where(Vote.voter_id == voter.id).order_by(Vote.id))
        ).all()
        voter.flag_reason = speed_flag(cast_times)

    # Only the voter's newest vote can be a stopping point, and only when it was just cast or is a retry of that cast.
    newest_id = await session.scalar(select(func.max(Vote.id)).where(Vote.voter_id == voter.id))
    just_cast = vote is not None and vote.id == newest_id and (first_cast or unchanged)
    return await deck_state(session, content, lookup, voter, card.kind if just_cast else None)


def in_deck(content: Content) -> ColumnElement[bool]:
    """Build the condition for votes that still count: active talks and configured questions.

    Args:
        content: The loaded talks and config.

    Returns:
        A condition for a select on Vote.
    """
    active_codes = [talk.code for talk in content.talks if not talk.withdrawn]
    question_ids = [question.id for question in content.config.questions]
    return or_(
        and_(Vote.card_kind == CardKind.TALK, Vote.card_id.in_(active_codes)),
        and_(Vote.card_kind == CardKind.QUESTION, Vote.card_id.in_(question_ids)),
    )


async def undo_last_vote(session: AsyncSession, content: Content, lookup: CardLookup, voter: Voter) -> DeckState:
    """Remove the voter's newest vote and bring its card back.

    "Newest" means first cast, not last changed: it is the highest row ID, because times can tie.
    Votes on withdrawn talks and removed questions are passed over and kept. Undoing a talk puts
    the position at that talk, even with withdrawn talks between it and the old position, but never
    later than it already was, so a talk that came back from withdrawal is not left behind. Undoing
    a question leaves the position alone. With nothing to undo, nothing changes. The caller commits.

    Args:
        session: The database session.
        content: The loaded talks and config.
        lookup: The cards, built once from the content.
        voter: The voter.

    Returns:
        The deck state after the undo.
    """
    newest = await session.scalar(
        select(Vote).where(Vote.voter_id == voter.id, in_deck(content)).order_by(Vote.id.desc()).limit(1)
    )
    if newest is not None:
        if newest.card_kind is CardKind.TALK:
            voter.position = min(voter.position, voter.card_order.index(newest.card_id))
        await session.delete(newest)
        await session.flush()
    return await deck_state(session, content, lookup, voter)


class ReviewItem(BaseModel):
    """One line on the review page.

    Attributes:
        card: The card the voter answered.
        value: Their answer.
    """

    card: Card
    value: VoteValue


async def list_votes(
    session: AsyncSession, content: Content, lookup: CardLookup, voter: Voter, value: VoteValue | None = None
) -> list[ReviewItem]:
    """List the cards the voter has answered, in the order they first answered them.

    A vote changed on the review page keeps its place. Withdrawn talks and questions no longer
    in the config are left out.

    Args:
        session: The database session.
        content: The loaded talks and config.
        lookup: The cards, built once from the content.
        voter: The voter.
        value: Only list votes with this value, or None for all of them.

    Returns:
        The answered cards with their values, oldest first.
    """
    query = select(Vote).where(Vote.voter_id == voter.id, in_deck(content)).order_by(Vote.id)
    if value is not None:
        query = query.where(Vote.value == value)

    cards = {CardKind.TALK: lookup.talks, CardKind.QUESTION: lookup.questions}
    return [
        ReviewItem(card=cards[vote.card_kind][vote.card_id], value=vote.value) for vote in await session.scalars(query)
    ]
