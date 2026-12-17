"""The shapes the results query returns, shared by the dashboard, the CSV, and the PDF."""

from pydantic import BaseModel

from cfp_voting.voting.models import FlagReason  # noqa: TC001  (pydantic reads the annotations at runtime)


class TalkResult(BaseModel):
    """One active talk's counts and place in the ranking.

    Attributes:
        rank: The talk's place, from 1, with no two talks sharing one.
        code: The talk code. Only organizers see it.
        title: The talk's title.
        cant_miss_it: How many voters chose "Can't miss it".
        would_go: How many voters chose "I'd go".
        not_for_me: How many voters chose "Not for me".
        skipped: How many voters skipped the talk. Skips are not votes.
        votes: The votes on the talk: cant_miss_it, would_go, and not_for_me added up.
        share: The share of votes that would go, with "Can't miss it" counted as "I'd go". 0 with no votes.
        score: The lower bound of the 95 percent Wilson interval on that share, which sets the rank.
    """

    rank: int
    code: str
    title: str
    cant_miss_it: int
    would_go: int
    not_for_me: int
    skipped: int
    votes: int
    share: float
    score: float


class QuestionResult(BaseModel):
    """The answers to one community question.

    Attributes:
        id: The question's identifier.
        text: The question.
        yes: How many voters answered Yes.
        no: How many voters answered No.
        super_yes: How many voters answered Super yes.
    """

    id: str
    text: str
    yes: int
    no: int
    super_yes: int


class Totals(BaseModel):
    """The numbers that describe the whole vote.

    Attributes:
        voters: Voters who cast at least one vote or skip on a card still in the deck.
        votes: Votes on active talks. Skips and answers to questions are not votes here.
        votes_per_talk: The votes divided by the number of active talks, or 0 with no talks.
        flagged_voters: Flagged voters by reason, every reason present. Counted whether or not they are included.
        least_voted: The five talks with the fewest votes, fewest first, ties by code.
    """

    voters: int
    votes: int
    votes_per_talk: float
    flagged_voters: dict[FlagReason, int]
    least_voted: list[TalkResult]


class Results(BaseModel):
    """Everything the dashboard, the CSV, and the PDF show.

    Attributes:
        include_flagged: Whether flagged voters are inside every number except the flagged counts.
        talks: Every active talk in rank order.
        questions: Every configured question in file order.
        totals: The numbers for the whole vote.
    """

    include_flagged: bool
    talks: list[TalkResult]
    questions: list[QuestionResult]
    totals: Totals
