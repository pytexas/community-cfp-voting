"""Tests for listing a voter's votes for review."""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from cfp_voting.content.models import Question
from cfp_voting.voting.models import CardKind, Vote, Voter, VoteValue
from cfp_voting.voting.service import list_votes

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.content.models import Content
    from cfp_voting.voting.cards import CardLookup
    from cfp_voting.voting.service import DeckState
    from tests.conftest import Clock


class TestListVotes:
    """What the review page shows."""

    async def test_every_voted_card_is_listed_in_the_order_first_voted_on(
        self,
        session: AsyncSession,
        clock: Clock,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """A vote changed later keeps its place in the list, because the order is by first vote, not update time."""
        content = make_content(questions=[Question(id="q1", text="Stay for the keynote?", after=1)])
        voter = await ordered_voter(session, content)
        await send_vote(session, content, voter, "T-001", VoteValue.YES)
        clock.advance(timedelta(minutes=1))
        await send_vote(session, content, voter, "q1", VoteValue.SUPER)
        clock.advance(timedelta(minutes=1))
        await send_vote(session, content, voter, "T-002", VoteValue.SKIP)
        clock.advance(timedelta(minutes=1))
        await send_vote(session, content, voter, "T-001", VoteValue.NO)

        items = await list_votes(session, content, make_lookup(content), voter)

        assert [(item.card.card_id, item.value) for item in items] == [
            ("T-001", VoteValue.NO),
            ("q1", VoteValue.SUPER),
            ("T-002", VoteValue.SKIP),
        ]
        assert items[0].card.title == "Invented Talk 1"

    @pytest.mark.parametrize("value", list(VoteValue))
    async def test_filtering_by_a_value_returns_only_that_value(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
        value: VoteValue,
    ) -> None:
        """Each of yes, no, super, and skip finds exactly its one talk."""
        content = make_content()
        voter = await ordered_voter(session, content)
        for code, vote_value in zip(["T-001", "T-002", "T-003", "T-004"], VoteValue, strict=True):
            await send_vote(session, content, voter, code, vote_value)

        items = await list_votes(session, content, make_lookup(content), voter, value)

        assert [item.value for item in items] == [value]

    async def test_withdrawn_talks_and_removed_questions_are_left_out(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
    ) -> None:
        """Their votes stay in the database but are not shown."""
        content = make_content(talk_count=3, withdrawn_positions=(0,))
        voter = await ordered_voter(session, content)
        await cast_vote(session, voter, CardKind.TALK, "T-001")
        await cast_vote(session, voter, CardKind.TALK, "T-002")
        await cast_vote(session, voter, CardKind.QUESTION, "removed-question")

        items = await list_votes(session, content, make_lookup(content), voter)

        assert [item.card.card_id for item in items] == ["T-002"]

    async def test_editing_a_talks_title_and_description_keeps_its_vote(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        ordered_voter: Callable[..., Awaitable[Voter]],
        send_vote: Callable[..., Awaitable[DeckState]],
    ) -> None:
        """Votes belong to the talk code, so new wording in talks.json changes what is shown and nothing else."""
        content = make_content()
        voter = await ordered_voter(session, content)
        await send_vote(session, content, voter, "T-001", VoteValue.SUPER)
        edited = content.model_copy(deep=True)
        edited.talks[0].title = "A Better Title"
        edited.talks[0].description = "New words."

        items = await list_votes(session, edited, make_lookup(edited), voter)

        assert [(item.card.title, item.value) for item in items] == [("A Better Title", VoteValue.SUPER)]

    async def test_another_voters_votes_are_not_listed(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_lookup: Callable[..., CardLookup],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
    ) -> None:
        """Each voter sees only their own."""
        content = make_content()
        voter = await make_voter(session, card_order=["T-001"])
        other = await make_voter(session, card_order=["T-001"])
        await cast_vote(session, other, CardKind.TALK, "T-001")

        assert await list_votes(session, content, make_lookup(content), voter) == []
