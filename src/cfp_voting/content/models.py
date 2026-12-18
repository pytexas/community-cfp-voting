"""Models for talks, questions, and voting settings."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    """Base for every content model: unknown fields are errors, and error text omits input values."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Talk(StrictModel):
    """One talk proposal, with no speaker detail.

    Attributes:
        code: The organizers' identifier. It never reaches a voter's browser.
        title: The title shown on the card.
        description: Markdown shown when the voter expands the card.
        withdrawn: True when the talk is out of the voting.
    """

    code: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    withdrawn: bool = False


class Question(StrictModel):
    """A community question shown as a card in the deck.

    Attributes:
        id: The question's unique identifier. It becomes part of a web address, so it holds only letters,
            digits, hyphens, and underscores.
        text: The question the voter answers.
        after: The number of talks a voter must pass before the question is due.
        detail: Optional Markdown shown when the card is expanded.
    """

    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    text: str = Field(min_length=1)
    after: int = Field(ge=0)
    detail: str | None = None


class Limits(StrictModel):
    """Tunable counts and rate limits, each with the spec's default.

    Attributes:
        super_votes: "Can't miss it" votes per voter for talks.
        stop_every: Talks between stopping points.
        voters_per_ip: Voters per IP hash that count normally.
        delete_ip_hashes_after_days: Days after closing before IP hashes are deleted.
        votes_per_minute: Votes one voter may send each minute.
        requests_per_minute: Requests one IP address may make each minute.
        starts_per_hour: New voters one IP address may start each hour.
        dashboard_failures_per_minute: Failed dashboard logins one IP address gets each minute.
    """

    super_votes: int = Field(default=5, ge=1)
    stop_every: int = Field(default=20, ge=1)
    voters_per_ip: int = Field(default=10, ge=1)
    delete_ip_hashes_after_days: int = Field(default=7, ge=0)
    votes_per_minute: int = Field(default=60, ge=1)
    requests_per_minute: int = Field(default=600, ge=1)
    starts_per_hour: int = Field(default=60, ge=1)
    dashboard_failures_per_minute: int = Field(default=10, ge=1)


class VotingConfig(Limits):
    """The contents of config.toml: the voting window, the limits, and the questions.

    Attributes:
        opens_at: When voting opens, in UTC. None means voting is not open.
        closes_at: When voting closes, in UTC. None means voting never closes.
        questions: The community questions, in file order.
    """

    opens_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None
    questions: list[Question] = []

    @field_validator("opens_at", "closes_at", mode="before")
    @classmethod
    def read_time_as_text_or_date_time(cls, value: object) -> object:
        """Accept only a date-time or text, and turn blank text into None, because TOML has no null.

        Pydantic would read a number, or text made of digits, as a Unix timestamp, so
        opens_at = 20270301 would open voting in 1970. Those are refused here.

        Args:
            value: The raw value from the file.

        Returns:
            None for blank text, else the date-time or the text unchanged.

        Raises:
            ValueError: When the value is a number, a boolean, a date with no time, or numeric text.
        """
        if isinstance(value, str):
            if not value.strip():
                return None
            try:
                float(value)
            except ValueError:
                return value
        elif value is None or isinstance(value, datetime):
            return value
        raise ValueError("needs a date-time with a UTC offset, such as 2027-03-01T09:00:00-06:00")

    @field_validator("opens_at", "closes_at")
    @classmethod
    def store_in_utc(cls, value: datetime | None) -> datetime | None:
        """Convert a time with an offset to UTC.

        Args:
            value: The parsed time, already known to carry an offset.

        Returns:
            The same moment in UTC, or None.
        """
        return None if value is None else value.astimezone(UTC)

    @model_validator(mode="after")
    def check_window_and_question_ids(self) -> VotingConfig:
        """Check that the window is ordered and no question ID repeats.

        Returns:
            The validated config.

        Raises:
            ValueError: When closes_at is not after opens_at, or two questions share an ID.
        """
        if self.opens_at is not None and self.closes_at is not None and self.closes_at <= self.opens_at:
            raise ValueError("closes_at must be after opens_at")

        first_entry_by_id: dict[str, int] = {}
        for entry, question in enumerate(self.questions, start=1):
            if question.id in first_entry_by_id:
                raise ValueError(
                    f"questions, entry {entry}: id '{question.id}' is already used by entry "
                    f"{first_entry_by_id[question.id]}; give each question its own id"
                )
            first_entry_by_id[question.id] = entry
        return self


class Content(StrictModel):
    """Everything loaded from talks.json and config.toml.

    Attributes:
        talks: Every talk in file order, withdrawn ones included.
        config: The voting settings and questions.
    """

    talks: list[Talk]
    config: VotingConfig


class VotingStatus(StrEnum):
    """Where the voting window stands at a given moment."""

    NOT_OPEN = "not_open"
    OPEN = "open"
    CLOSED = "closed"
