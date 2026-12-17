"""Errors raised when a vote is refused."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cfp_voting.voting.cards import Card


class UnknownCardError(Exception):
    """The ID matches no active card: it never existed, or the talk is withdrawn."""


class CardNotCurrentError(Exception):
    """The card is real, but it is neither the voter's current card nor one they voted on before."""


class ValueNotAllowedError(Exception):
    """The value cannot be used on this kind of card. Questions have no skip."""


class SuperVotesSpentError(Exception):
    """The voter already holds every "Can't miss it" vote.

    Attributes:
        picks: The talks holding the voter's current "Can't miss it" votes, in the order first voted on.
    """

    def __init__(self, picks: list[Card]) -> None:
        """Keep the picks so the voter can be offered a replacement.

        Args:
            picks: The talks holding the voter's current "Can't miss it" votes.
        """
        super().__init__(f"all {len(picks)} super votes are in use")
        self.picks = picks
