"""The choices a voter has on each kind of card, and what each is called.

The deck and the review page both read this, so a card offers the same choices under the
same names wherever it appears. A talk offers four, a question offers three, and a question
has no Skip because an answer is required.
"""

from pydantic import BaseModel

from cfp_voting.voting.models import CardKind, VoteValue


class Choice(BaseModel):
    """One choice on a card.

    Attributes:
        value: The value the voting API takes.
        label: The words the voter sees.
    """

    value: VoteValue
    label: str


CHOICES: dict[CardKind, list[Choice]] = {
    CardKind.TALK: [
        Choice(value=VoteValue.YES, label="I'd go"),
        Choice(value=VoteValue.NO, label="Not for me"),
        Choice(value=VoteValue.SUPER, label="Can't miss it"),
        Choice(value=VoteValue.SKIP, label="Skip"),
    ],
    CardKind.QUESTION: [
        Choice(value=VoteValue.YES, label="Yes"),
        Choice(value=VoteValue.NO, label="No"),
        Choice(value=VoteValue.SUPER, label="Super yes"),
    ],
}
