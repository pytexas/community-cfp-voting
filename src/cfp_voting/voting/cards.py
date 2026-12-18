"""Cards as a voter sees them: public IDs, and the lookup that maps an ID back to its talk or question."""

import hashlib
import hmac
from typing import TYPE_CHECKING

from pydantic import BaseModel

from cfp_voting.voting.models import CardKind

if TYPE_CHECKING:
    from cfp_voting.content.models import Content

PUBLIC_TALK_ID_HEX_LENGTH = 16


class Card(BaseModel):
    """One card in the deck.

    card_id is the talk code, which only organizers may see. It is for the server's own use, and
    browsers get public_id instead.

    Attributes:
        kind: Whether the card is a talk or a question.
        card_id: The talk code or the question ID.
        public_id: The ID a voter's browser sees.
        title: A talk's title, or a question's text.
        detail: A talk's description or a question's detail, as Markdown, or None.
    """

    kind: CardKind
    card_id: str
    public_id: str
    title: str
    detail: str | None


def public_card_id(kind: CardKind, card_id: str, key: str) -> str:
    """Make the ID a voter's browser sees for a card.

    A talk code is short, so a plain hash of it could be guessed by trying every code. The ID is
    a keyed hash instead, so it cannot be turned back into a code, or built from one, without the key.

    Args:
        kind: Whether the card is a talk or a question.
        card_id: The talk code or the question ID.
        key: The app's secret key.

    Returns:
        "q-" plus the question ID for a question, or "t-" plus the first 16 hex characters of an
        HMAC-SHA-256 of the code for a talk.
    """
    if kind is CardKind.QUESTION:
        return f"q-{card_id}"

    # The "talk:" prefix keeps these hashes apart from other uses of the same key, such as IP hashes.
    digest = hmac.new(key.encode(), f"talk:{card_id}".encode(), hashlib.sha256).hexdigest()
    return f"t-{digest[:PUBLIC_TALK_ID_HEX_LENGTH]}"


class CardLookup:
    """Every card in the content, by internal ID and by public ID. Build it once at startup.

    Withdrawn talks are included, because a voter's old votes still point at them.

    Attributes:
        talks: Talk cards by talk code.
        questions: Question cards by question ID.
        by_public_id: Every card by the ID a browser sends.
    """

    def __init__(self, content: Content, key: str) -> None:
        """Build the cards and both indexes.

        Args:
            content: The loaded talks and config.
            key: The app's secret key, for public talk IDs.
        """
        self.talks = {
            talk.code: Card(
                kind=CardKind.TALK,
                card_id=talk.code,
                public_id=public_card_id(CardKind.TALK, talk.code, key),
                title=talk.title,
                detail=talk.description,
            )
            for talk in content.talks
        }
        self.questions = {
            question.id: Card(
                kind=CardKind.QUESTION,
                card_id=question.id,
                public_id=public_card_id(CardKind.QUESTION, question.id, key),
                title=question.text,
                detail=question.detail,
            )
            for question in content.config.questions
        }
        self.by_public_id = {card.public_id: card for card in [*self.talks.values(), *self.questions.values()]}
