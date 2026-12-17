"""Voters: creating them, finding them again, and working out which card they see next."""

import hashlib
import secrets
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import func, select

from cfp_voting.voting.cards import Card  # noqa: TC001  (pydantic reads DeckState's annotations at runtime)
from cfp_voting.voting.models import CardKind, Vote, Voter, VoteValue

if TYPE_CHECKING:
    from datetime import datetime
    from random import Random

    from sqlalchemy.orm import Session

    from cfp_voting.content.models import Content
    from cfp_voting.voting.cards import CardLookup

TOKEN_BYTES = 32


def hash_token(token: str) -> str:
    """Hash a cookie token, because the database stores only the hash.

    Args:
        token: The raw token from the cookie.

    Returns:
        The SHA-256 of the token, as 64 hex characters.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def start_voter(session: Session, content: Content, now: datetime, rng: Random) -> tuple[Voter, str]:
    """Create a voter with their one list of talks.

    The order is made once, here, and saved with the voter. The position is an index into it,
    so nothing may reorder it afterward or every saved position would point at a different talk.
    Talks with the fewest votes come first, and talks with equal votes are shuffled, so the
    votes spread evenly across talks. Skips are not votes. The caller commits.

    Args:
        session: The database session.
        content: The loaded talks and config.
        now: The current time, with a UTC offset.
        rng: The random source for shuffling ties. Tests pass a seeded one.

    Returns:
        The saved voter, and the raw token for their cookie. The token is not stored.
    """
    votes_per_talk = dict(
        session.execute(
            select(Vote.card_id, func.count())
            .where(Vote.card_kind == CardKind.TALK, Vote.value != VoteValue.SKIP)
            .group_by(Vote.card_id)
        ).all()
    )

    # Shuffle first, then sort by votes: the sort is stable, so ties keep their shuffled order.
    card_order = [talk.code for talk in content.talks if not talk.withdrawn]
    rng.shuffle(card_order)
    card_order.sort(key=lambda code: votes_per_talk.get(code, 0))

    token = secrets.token_urlsafe(TOKEN_BYTES)
    voter = Voter(token_hash=hash_token(token), card_order=card_order, position=0, created_at=now, last_seen_at=now)
    session.add(voter)
    session.flush()
    return voter, token


def find_voter(session: Session, content: Content, token: str, now: datetime) -> Voter | None:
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
    voter = session.scalar(select(Voter).where(Voter.token_hash == hash_token(token)))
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


def deck_state(
    session: Session, content: Content, lookup: CardLookup, voter: Voter, just_voted: CardKind | None = None
) -> DeckState:
    """Work out the voter's next card and the numbers that go with it.

    A voter has "passed" the active talks they have voted on or skipped. Votes on withdrawn
    talks, on talks no longer in talks.json, and on questions do not count.

    The next card is chosen by three checks, in this order:

    1. A due question: the first unanswered question, in file order, whose `after` is at most
       the number passed.
    2. The next talk: the first active talk in the voter's order at or after their position.
       Withdrawn talks and codes missing from talks.json are stepped over, and the saved
       position never changes.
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
    votes = session.scalars(select(Vote).where(Vote.voter_id == voter.id)).all()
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
    next_code = next((code for code in voter.card_order[voter.position :] if code in active_codes), None)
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
