"""The one results query, and the ranking."""

import math
from collections import Counter, defaultdict
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from cfp_voting.results.models import QuestionResult, Results, TalkResult, Totals
from cfp_voting.voting.models import CardKind, FlagReason, Vote, Voter, VoteValue
from cfp_voting.voting.service import in_deck

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from cfp_voting.content.models import Content

WILSON_Z = 1.959963984540054
LEAST_VOTED_COUNT = 5

RANKING_EXPLANATION = (
    "Talks are ranked by the lower end of the 95 percent Wilson score interval on the share of votes that said "
    "they would go. A talk with only a few votes gets a wide range of likely shares, and its lower end is low, "
    "so a few enthusiastic votes do not beat many mostly positive ones. "
    "Can't miss it counts as I'd go, and skips are left out. "
    "Ties go to more Can't miss it votes, then more votes, then the talk code, and talks with no votes come last."
)


def wilson_lower_bound(yes: int, total: int) -> float:
    """Score a share by how sure we can be of it, at 95 percent confidence.

    Three yes votes out of three is a 100 percent share, but three people is not much to go on.
    The Wilson score interval is the range the true share probably sits in, and its lower end is
    the lowest the share could plausibly be. Few votes make the range wide and the lower end low,
    so 40 of 45 (89 percent) scores 0.765 and 3 of 3 (100 percent) scores 0.439.

    Args:
        yes: How many of the votes were yes.
        total: How many votes there were.

    Returns:
        The lower end of the interval, from 0 to 1. 0 when there are no votes or no yes votes.
    """
    if yes == 0:
        return 0.0

    share = yes / total
    squared = WILSON_Z**2
    centre = share + squared / (2 * total)
    spread = WILSON_Z * math.sqrt(share * (1 - share) / total + squared / (4 * total**2))
    return (centre - spread) / (1 + squared / total)


async def calculate_results(session: AsyncSession, content: Content, include_flagged: bool) -> Results:
    """Count the votes and rank the talks.

    Talks are ranked by the lower bound of the 95 percent Wilson score interval on the share of
    voters who would go, which keeps a talk with a few enthusiastic votes below a talk with many
    mostly positive ones. "Can't miss it" counts as "I'd go" in that share, and skips are left out
    of it. Ties go to more "Can't miss it" votes, then more votes, then the talk code. Talks with
    no votes come last, in code order, because every other talk has a vote to break the tie.

    Only active talks and configured questions are counted. Votes for a withdrawn talk or a
    removed question stay in the database and are left out of every number. Flagged voters are
    left out too unless include_flagged is set, and their number is always reported by reason.

    The counts come from one grouped query over votes. A second grouped query counts voters by flag.

    Args:
        session: The database session.
        content: The loaded talks and config.
        include_flagged: Whether flagged voters' votes count.

    Returns:
        The ranked talks, the question results, and the totals.
    """
    # Count the answers to every current card in one query.
    answer_query = (
        select(Vote.card_kind, Vote.card_id, Vote.value, func.count())
        .join(Voter, Voter.id == Vote.voter_id)
        .where(in_deck(content))
        .group_by(Vote.card_kind, Vote.card_id, Vote.value)
    )
    if not include_flagged:
        answer_query = answer_query.where(Voter.flag_reason.is_(None))
    answers: defaultdict[tuple[CardKind, str], Counter[VoteValue]] = defaultdict(Counter)
    for kind, card_id, value, number in await session.execute(answer_query):
        answers[kind, card_id][value] = number

    # Count the voters who answered anything, by flag.
    voter_rows = await session.execute(
        select(Voter.flag_reason, func.count(func.distinct(Voter.id)))
        .join(Vote, Vote.voter_id == Voter.id)
        .where(in_deck(content))
        .group_by(Voter.flag_reason)
    )
    voters_by_flag = dict(voter_rows.all())
    flagged_voters = {reason: voters_by_flag.get(reason, 0) for reason in FlagReason}

    # Score the active talks, then order them and number the places.
    talks: list[TalkResult] = []
    for talk in content.talks:
        if talk.withdrawn:
            continue
        counts = answers[CardKind.TALK, talk.code]
        yes = counts[VoteValue.YES] + counts[VoteValue.SUPER]
        votes = yes + counts[VoteValue.NO]
        talks.append(
            TalkResult(
                rank=0,
                code=talk.code,
                title=talk.title,
                cant_miss_it=counts[VoteValue.SUPER],
                would_go=counts[VoteValue.YES],
                not_for_me=counts[VoteValue.NO],
                skipped=counts[VoteValue.SKIP],
                votes=votes,
                share=yes / votes if votes else 0.0,
                score=wilson_lower_bound(yes, votes),
            )
        )
    talks.sort(key=lambda talk: (-talk.score, -talk.cant_miss_it, -talk.votes, talk.code))
    for place, ranked in enumerate(talks, start=1):
        ranked.rank = place

    questions = [
        QuestionResult(
            id=question.id,
            text=question.text,
            yes=answers[CardKind.QUESTION, question.id][VoteValue.YES],
            no=answers[CardKind.QUESTION, question.id][VoteValue.NO],
            super_yes=answers[CardKind.QUESTION, question.id][VoteValue.SUPER],
        )
        for question in content.config.questions
    ]

    # Add the totals.
    voters = voters_by_flag.get(None, 0) + (sum(flagged_voters.values()) if include_flagged else 0)
    votes = sum(talk.votes for talk in talks)
    least_voted = sorted(talks, key=lambda talk: (talk.votes, talk.code))[:LEAST_VOTED_COUNT]
    totals = Totals(
        voters=voters,
        votes=votes,
        votes_per_talk=votes / len(talks) if talks else 0.0,
        flagged_voters=flagged_voters,
        least_voted=least_voted,
    )
    return Results(include_flagged=include_flagged, talks=talks, questions=questions, totals=totals)
