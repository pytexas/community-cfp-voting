"""Tests for the voting window."""

from datetime import UTC, datetime, timedelta

from cfp_voting.content.models import VotingConfig, VotingStatus
from cfp_voting.content.service import voting_status

OPENS_AT = datetime(2027, 3, 1, 15, 0, tzinfo=UTC)
CLOSES_AT = datetime(2027, 3, 15, 15, 0, tzinfo=UTC)


class TestVotingStatus:
    """The voting window at a given moment."""

    def test_blank_opens_at_is_not_open(self) -> None:
        """With opens_at blank, voting is not open, whatever the time."""
        config = VotingConfig(opens_at=None, closes_at=CLOSES_AT)

        assert voting_status(config, OPENS_AT) is VotingStatus.NOT_OPEN

    def test_before_opens_at_is_not_open(self) -> None:
        """One second before opens_at, voting is not open."""
        config = VotingConfig(opens_at=OPENS_AT)

        assert voting_status(config, OPENS_AT - timedelta(seconds=1)) is VotingStatus.NOT_OPEN

    def test_exactly_at_opens_at_is_open(self) -> None:
        """At the opening moment, voting is open."""
        config = VotingConfig(opens_at=OPENS_AT, closes_at=CLOSES_AT)

        assert voting_status(config, OPENS_AT) is VotingStatus.OPEN

    def test_exactly_at_closes_at_is_closed(self) -> None:
        """At the closing moment, voting is closed, and one second before it is open."""
        config = VotingConfig(opens_at=OPENS_AT, closes_at=CLOSES_AT)

        assert voting_status(config, CLOSES_AT - timedelta(seconds=1)) is VotingStatus.OPEN
        assert voting_status(config, CLOSES_AT) is VotingStatus.CLOSED

    def test_blank_closes_at_stays_open(self) -> None:
        """With closes_at blank, voting stays open a year later."""
        config = VotingConfig(opens_at=OPENS_AT, closes_at=None)

        assert voting_status(config, OPENS_AT + timedelta(days=365)) is VotingStatus.OPEN
