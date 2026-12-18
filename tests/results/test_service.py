"""Tests for the ranking and the totals."""

from typing import TYPE_CHECKING

import pytest

from cfp_voting.content.models import Content, Question, Talk, VotingConfig
from cfp_voting.results.service import calculate_results, wilson_lower_bound
from cfp_voting.voting.models import CardKind, FlagReason, VoteValue

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.voting.models import Vote, Voter
    from tests.conftest import LoopThread

YES = VoteValue.YES
NO = VoteValue.NO
SUPER = VoteValue.SUPER
SKIP = VoteValue.SKIP


async def codes_in_rank_order(session: AsyncSession, content: Content) -> list[str]:
    """Rank the talks and list their codes.

    Args:
        session: The session on the test database.
        content: The loaded talks and config.

    Returns:
        The codes, best first.
    """
    return [talk.code for talk in (await calculate_results(session, content, include_flagged=False)).talks]


class TestWilsonLowerBound:
    """The lower bound of the 95 percent Wilson interval, checked against hand-worked values."""

    @pytest.mark.parametrize(
        ("yes", "total", "expected"),
        [
            # Worked by hand: (p + z^2/2n - z*sqrt(p(1-p)/n + z^2/4n^2)) / (1 + z^2/n) with z = 1.96.
            (0, 0, 0.0),
            (3, 3, 0.4385),
            (40, 45, 0.7650),
            (0, 10, 0.0),
        ],
    )
    def test_it_matches_the_hand_checked_value(self, yes: int, total: int, expected: float) -> None:
        assert wilson_lower_bound(yes, total) == pytest.approx(expected, abs=5e-4)

    def test_more_evidence_at_the_same_share_scores_higher(self) -> None:
        assert wilson_lower_bound(40, 45) > wilson_lower_bound(8, 9)


class TestRanking:
    """Talks are ranked by the Wilson bound on the share who would go."""

    async def test_forty_of_forty_five_ranks_above_three_of_three(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=2)
        await cast_many(session, "T-001", {YES: 3})
        await cast_many(session, "T-002", {YES: 40, NO: 5})

        assert await codes_in_rank_order(session, content) == ["T-002", "T-001"]

    async def test_super_counts_as_a_yes_and_skips_are_left_out_of_the_share(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=1)
        await cast_many(session, "T-001", {YES: 1, SUPER: 1, NO: 2, SKIP: 6})

        talk = (await calculate_results(session, content, include_flagged=False)).talks[0]

        assert (talk.cant_miss_it, talk.would_go, talk.not_for_me, talk.skipped) == (1, 1, 2, 6)
        assert talk.votes == 4
        assert talk.share == pytest.approx(0.5)
        assert talk.score == pytest.approx(wilson_lower_bound(2, 4))

    async def test_a_tie_goes_to_more_cant_miss_it(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=2)
        await cast_many(session, "T-001", {YES: 5})
        await cast_many(session, "T-002", {YES: 3, SUPER: 2})

        assert await codes_in_rank_order(session, content) == ["T-002", "T-001"]

    async def test_a_tie_with_no_yes_goes_to_more_votes(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=2)
        await cast_many(session, "T-001", {NO: 3})
        await cast_many(session, "T-002", {NO: 10})

        assert await codes_in_rank_order(session, content) == ["T-002", "T-001"]

    async def test_a_full_tie_goes_to_the_talk_code_not_the_file_order(self, session: AsyncSession) -> None:
        talks = [Talk(code=code, title=f"Talk {code}", description="About it.") for code in ("B-2", "A-1")]
        content = Content(talks=talks, config=VotingConfig())

        assert await codes_in_rank_order(session, content) == ["A-1", "B-2"]

    async def test_talks_with_no_votes_come_last_even_when_others_scored_zero(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=3)
        await cast_many(session, "T-001", {SKIP: 4})
        await cast_many(session, "T-003", {NO: 1})

        assert await codes_in_rank_order(session, content) == ["T-003", "T-001", "T-002"]

    async def test_ranks_count_up_from_one_in_that_order(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=3)
        await cast_many(session, "T-002", {YES: 4})

        talks = (await calculate_results(session, content, include_flagged=False)).talks

        assert [(talk.rank, talk.code) for talk in talks] == [(1, "T-002"), (2, "T-001"), (3, "T-003")]

    async def test_withdrawn_talks_are_missing_and_their_votes_count_nowhere(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=3, withdrawn_positions=[1])
        await cast_many(session, "T-001", {YES: 1})
        await cast_many(session, "T-002", {YES: 7, SKIP: 2})

        results = await calculate_results(session, content, include_flagged=False)

        assert {talk.code for talk in results.talks} == {"T-001", "T-003"}
        assert (results.totals.voters, results.totals.votes) == (1, 1)


class TestFlaggedVoters:
    """Flagged voters are left out of every number unless asked for, and always counted."""

    @pytest.fixture
    def content(self, make_content: Callable[..., Content]) -> Content:
        """Provide two talks and one question.

        Args:
            make_content: The content factory.

        Returns:
            The content.
        """
        return make_content(talk_count=2, questions=[Question(id="first-timer", text="First time?", after=1)])

    @pytest.fixture(autouse=True)
    def votes(self, session: AsyncSession, cast_many: Callable[..., Awaitable[None]], loop_thread: LoopThread) -> None:
        """Cast a clean and a flagged vote on each card, and one more flagged vote of the other reason.

        Args:
            session: The session on the test database.
            cast_many: The function that casts many votes at once.
            loop_thread: The loop the async tests run on.
        """
        loop_thread.run(self.cast_votes(session, cast_many))

    @staticmethod
    async def cast_votes(session: AsyncSession, cast_many: Callable[..., Awaitable[None]]) -> None:
        """Save the votes.

        Args:
            session: The session on the test database.
            cast_many: The function that casts many votes at once.
        """
        await cast_many(session, "T-001", {YES: 2})
        await cast_many(session, "T-001", {NO: 1}, flag=FlagReason.SPEED)
        await cast_many(session, "T-002", {YES: 1}, flag=FlagReason.SHARED_IP)
        await cast_many(session, "first-timer", {YES: 1}, kind=CardKind.QUESTION)
        await cast_many(session, "first-timer", {NO: 3}, kind=CardKind.QUESTION, flag=FlagReason.SPEED)

    async def test_they_are_left_out_of_talks_questions_and_totals_by_default(
        self, session: AsyncSession, content: Content
    ) -> None:
        results = await calculate_results(session, content, include_flagged=False)
        first = next(talk for talk in results.talks if talk.code == "T-001")

        assert (first.would_go, first.not_for_me) == (2, 0)
        assert (results.questions[0].yes, results.questions[0].no) == (1, 0)
        assert (results.totals.voters, results.totals.votes) == (3, 2)

    async def test_they_are_counted_when_asked_for(self, session: AsyncSession, content: Content) -> None:
        results = await calculate_results(session, content, include_flagged=True)
        first = next(talk for talk in results.talks if talk.code == "T-001")

        assert (first.would_go, first.not_for_me) == (2, 1)
        assert (results.questions[0].yes, results.questions[0].no) == (1, 3)
        assert (results.totals.voters, results.totals.votes) == (8, 4)

    @pytest.mark.parametrize("include_flagged", [False, True])
    async def test_their_number_is_reported_by_reason_either_way(
        self, session: AsyncSession, content: Content, include_flagged: bool
    ) -> None:
        results = await calculate_results(session, content, include_flagged=include_flagged)

        assert results.totals.flagged_voters == {FlagReason.SHARED_IP: 1, FlagReason.SPEED: 4}

    async def test_the_view_says_whether_they_are_included(self, session: AsyncSession, content: Content) -> None:
        assert (await calculate_results(session, content, include_flagged=True)).include_flagged is True
        assert (await calculate_results(session, content, include_flagged=False)).include_flagged is False


class TestTotals:
    """Voters, votes, votes per talk, and the least-voted talks."""

    async def test_voters_are_those_who_cast_a_vote_or_a_skip(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
        cast_many: Callable[..., Awaitable[None]],
    ) -> None:
        content = make_content(talk_count=2)
        await make_voter(session)
        skipper = await make_voter(session)
        await cast_vote(session, skipper, CardKind.TALK, "T-001", SKIP)
        await cast_many(session, "T-002", {YES: 2})

        totals = (await calculate_results(session, content, include_flagged=False)).totals

        assert totals.voters == 3
        assert totals.votes == 2

    async def test_a_voter_who_voted_on_many_cards_counts_once(
        self,
        session: AsyncSession,
        make_content: Callable[..., Content],
        make_voter: Callable[..., Awaitable[Voter]],
        cast_vote: Callable[..., Awaitable[Vote]],
    ) -> None:
        content = make_content(talk_count=3)
        voter = await make_voter(session)
        for code in ("T-001", "T-002", "T-003"):
            await cast_vote(session, voter, CardKind.TALK, code, YES)

        totals = (await calculate_results(session, content, include_flagged=False)).totals

        assert (totals.voters, totals.votes) == (1, 3)

    async def test_votes_per_talk_divides_by_the_active_talks(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=5, withdrawn_positions=[4])
        await cast_many(session, "T-001", {YES: 3, SKIP: 9})
        await cast_many(session, "T-002", {NO: 1})

        totals = (await calculate_results(session, content, include_flagged=False)).totals

        assert totals.votes == 4
        assert totals.votes_per_talk == pytest.approx(1.0)

    async def test_with_no_votes_everything_is_zero(
        self, session: AsyncSession, make_content: Callable[..., Content]
    ) -> None:
        results = await calculate_results(session, make_content(talk_count=2), include_flagged=False)

        assert (results.totals.voters, results.totals.votes, results.totals.votes_per_talk) == (0, 0, 0.0)
        assert [talk.rank for talk in results.talks] == [1, 2]

    async def test_the_five_least_voted_talks_come_fewest_first_with_ties_by_code(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=7)
        for number, votes in enumerate([4, 0, 2, 2, 9, 1, 6], start=1):
            await cast_many(session, f"T-{number:03d}", {YES: votes})

        least = (await calculate_results(session, content, include_flagged=False)).totals.least_voted

        assert [talk.code for talk in least] == ["T-002", "T-006", "T-003", "T-004", "T-001"]

    async def test_the_least_voted_list_is_shorter_with_fewer_talks(
        self, session: AsyncSession, make_content: Callable[..., Content]
    ) -> None:
        results = await calculate_results(session, make_content(talk_count=2), include_flagged=False)

        assert len(results.totals.least_voted) == 2


class TestQuestionResults:
    """Each configured question counts its Yes, No, and Super yes answers."""

    async def test_answers_are_counted_in_file_order_and_an_unanswered_question_is_zeros(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        questions = [
            Question(id="first-timer", text="Is this your first PyTexas?", after=1),
            Question(id="workshops", text="Would you join a workshop day?", after=2),
        ]
        content = make_content(talk_count=2, questions=questions)
        await cast_many(session, "first-timer", {YES: 3, NO: 2, SUPER: 1}, kind=CardKind.QUESTION)

        first, second = (await calculate_results(session, content, include_flagged=False)).questions

        assert (first.id, first.text, first.yes, first.no, first.super_yes) == (
            "first-timer",
            "Is this your first PyTexas?",
            3,
            2,
            1,
        )
        assert (second.id, second.yes, second.no, second.super_yes) == ("workshops", 0, 0, 0)

    async def test_answers_to_a_question_no_longer_in_the_config_are_left_out(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=1)
        await cast_many(session, "removed", {YES: 4}, kind=CardKind.QUESTION)

        results = await calculate_results(session, content, include_flagged=False)

        assert results.questions == []
        assert results.totals.voters == 0

    async def test_a_question_does_not_count_as_a_talk_vote_even_with_a_matching_code(
        self, session: AsyncSession, make_content: Callable[..., Content], cast_many: Callable[..., Awaitable[None]]
    ) -> None:
        content = make_content(talk_count=1, questions=[Question(id="T-001", text="Same name?", after=0)])
        await cast_many(session, "T-001", {YES: 2}, kind=CardKind.QUESTION)

        results = await calculate_results(session, content, include_flagged=False)

        assert results.talks[0].votes == 0
        assert results.questions[0].yes == 2
        assert results.totals.votes == 0
