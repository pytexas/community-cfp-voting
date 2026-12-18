"""What the voting API accepts and returns.

These models are separate from the service's DeckState and Card, which carry talk codes.
Each field is named here one by one, so a code cannot reach a browser by being added to a
service model.
"""

from pydantic import BaseModel, ConfigDict

from cfp_voting.content.models import Content  # noqa: TC001  (used in a signature FastAPI reads)
from cfp_voting.content.service import render_description
from cfp_voting.errors import ErrorOut
from cfp_voting.voting.cards import Card  # noqa: TC001  (used in a signature pydantic reads)
from cfp_voting.voting.labels import CHOICES, Choice
from cfp_voting.voting.models import CardKind, VoteValue  # noqa: TC001  (pydantic reads the field types)
from cfp_voting.voting.service import DeckState  # noqa: TC001  (used in a signature pydantic reads)


class VoteIn(BaseModel):
    """The body of a vote.

    Attributes:
        value: The vote.
    """

    model_config = ConfigDict(extra="forbid")

    value: VoteValue


class CardOut(BaseModel):
    """A card as a voter's browser sees it.

    Attributes:
        id: The public ID, "t-" and a keyed hash for a talk, or "q-" and the ID for a question.
        kind: Whether the card is a talk or a question.
        title: A talk's title, or a question's text.
        description_html: A talk's description or a question's detail as safe HTML, or None.
        choices: The answers the card offers, in the order to show them. A question has no skip.
    """

    id: str
    kind: CardKind
    title: str
    description_html: str | None
    choices: list[Choice]

    @classmethod
    def from_card(cls, card: Card) -> CardOut:
        """Copy the fields a browser may see.

        Args:
            card: The service's card, which holds the talk code.

        Returns:
            The browser's view of the card.
        """
        detail = None if card.detail is None else render_description(card.detail)
        return cls(
            id=card.public_id, kind=card.kind, title=card.title, description_html=detail, choices=CHOICES[card.kind]
        )


class DeckOut(BaseModel):
    """The voter's place in the deck.

    Attributes:
        card: The current card, or None when the deck is finished.
        seen_count: How many talks the voter has passed.
        total_talks: How many active talks there are.
        super_votes_left: "Can't miss it" votes left for talks.
        can_undo: Whether there is a vote to undo.
        at_stop: Whether the voter has just reached a stopping point.
        finished: Whether there is no card left.
    """

    card: CardOut | None
    seen_count: int
    total_talks: int
    super_votes_left: int
    can_undo: bool
    at_stop: bool
    finished: bool

    @classmethod
    def from_state(cls, state: DeckState, content: Content) -> DeckOut:
        """Copy the fields a browser may see.

        Args:
            state: The service's deck state, whose card holds the talk code.
            content: The loaded talks, for the total.

        Returns:
            The browser's view of the deck.
        """
        return cls(
            card=None if state.card is None else CardOut.from_card(state.card),
            seen_count=state.seen_count,
            total_talks=sum(not talk.withdrawn for talk in content.talks),
            super_votes_left=state.super_votes_left,
            can_undo=state.can_undo,
            at_stop=state.at_stop,
            finished=state.finished,
        )


class PickOut(BaseModel):
    """One of the voter's "Can't miss it" talks.

    Attributes:
        id: The talk's public ID.
        title: The talk's title.
    """

    id: str
    title: str


class CardNotCurrentOut(ErrorOut):
    """The 409 body for a card that is not the voter's current one.

    Attributes:
        state: Where the voter really is, so the interface can move there.
    """

    state: DeckOut


class SuperVotesSpentOut(ErrorOut):
    """The 409 body for a "Can't miss it" over the limit.

    Attributes:
        picks: The talks holding the voter's current "Can't miss it" votes.
        state: Where the voter really is, read in the same transaction as the refusal, so the
            interface shows the count the server holds and not the one it had before.
    """

    picks: list[PickOut]
    state: DeckOut
