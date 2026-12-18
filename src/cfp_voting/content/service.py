"""Load talks and config, check the voting window, and render descriptions."""

import json
import tomllib
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from markdown_it import MarkdownIt
from pydantic import ValidationError

from cfp_voting.content.exceptions import ContentError
from cfp_voting.content.models import Content, Talk, VotingConfig, VotingStatus

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from pathlib import Path

    from markdown_it.renderer import RendererHTML
    from markdown_it.token import Token
    from markdown_it.utils import OptionsDict


def describe_errors(error: ValidationError, prefix: str) -> str:
    """Summarize a pydantic error without any input value.

    Only the error type, the location, and pydantic's fixed message are read, because the
    error's input may be a speaker detail.

    Args:
        error: The validation error.
        prefix: What the message starts with, such as "talks.json, talk 2".

    Returns:
        One line per problem, each saying where it is and what to fix.
    """
    lines: list[str] = []
    for problem in error.errors(include_input=False, include_url=False):
        # List positions count from 1, as a person reads them: ("questions", 0, "after") is "questions, entry 1, after".
        location = ", ".join(f"entry {part + 1}" if isinstance(part, int) else part for part in problem["loc"])
        field_label = f"{prefix}, {location}" if location else prefix
        match problem["type"]:
            case "extra_forbidden":
                detail = "unknown field; remove it"
            case "missing":
                detail = "required field is missing; add it"
            case "timezone_aware":
                detail = "needs a UTC offset such as -05:00 or Z"
            case "string_pattern_mismatch":
                detail = "may hold only letters, digits, hyphens, and underscores"
            case _:
                detail = problem["msg"].removeprefix("Value error, ")
        lines.append(f"{field_label}: {detail}")
    return "; ".join(lines)


def read_text(path: Path) -> str:
    """Read a content file as UTF-8.

    Args:
        path: The file to read.

    Returns:
        The file's text.

    Raises:
        ContentError: When the file cannot be read or is not UTF-8.
    """
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise ContentError(f"{path}: cannot read the file; check the path") from error
    except UnicodeDecodeError as error:
        raise ContentError(f"{path}: not UTF-8 text; save the file as UTF-8") from error


def load_talks(talks_path: Path) -> list[Talk]:
    """Read and check talks.json.

    Args:
        talks_path: The path of talks.json.

    Returns:
        The talks in file order.

    Raises:
        ContentError: When the file is unreadable, is not UTF-8, is not a list of talk objects, holds a field a
            talk does not have, or repeats a talk code.
    """
    try:
        entries = json.loads(read_text(talks_path))
    except json.JSONDecodeError as error:
        raise ContentError(
            f"{talks_path}: not valid JSON ({error.msg}, line {error.lineno}); fix the syntax"
        ) from error

    if not isinstance(entries, list):
        raise ContentError(f"{talks_path.name}: must hold a list of talk objects; wrap the talks in [ ]")

    talks: list[Talk] = []
    first_position_by_code: dict[str, int] = {}
    for position, entry in enumerate(entries, start=1):
        try:
            talk = Talk.model_validate(entry)
        except ValidationError as error:
            raise ContentError(describe_errors(error, f"{talks_path.name}, talk {position}")) from error

        if talk.code in first_position_by_code:
            raise ContentError(
                f"{talks_path.name}, talk {position}: code '{talk.code}' is already used by talk "
                f"{first_position_by_code[talk.code]}; give each talk its own code"
            )
        first_position_by_code[talk.code] = position
        talks.append(talk)
    return talks


def load_config(config_path: Path) -> VotingConfig:
    """Read and check config.toml.

    Args:
        config_path: The path of config.toml.

    Returns:
        The voting config, with defaults for settings left out.

    Raises:
        ContentError: When the file is unreadable, is not UTF-8, is not valid TOML, has an unknown key, has a time
            without a UTC offset, has a closes_at that is not after opens_at, or repeats a question ID.
    """
    try:
        raw_config = tomllib.loads(read_text(config_path))
    except tomllib.TOMLDecodeError as error:
        raise ContentError(f"{config_path.name}: not valid TOML ({error}); fix the syntax") from error

    try:
        return VotingConfig.model_validate(raw_config)
    except ValidationError as error:
        raise ContentError(describe_errors(error, config_path.name)) from error


def load_content(talks_path: Path, config_path: Path) -> Content:
    """Load talks.json and config.toml.

    Args:
        talks_path: The path of talks.json.
        config_path: The path of config.toml.

    Returns:
        The checked talks and config.

    Raises:
        ContentError: When either file cannot be used; see load_talks and load_config.
    """
    return Content(talks=load_talks(talks_path), config=load_config(config_path))


def voting_status(config: VotingConfig, now: datetime) -> VotingStatus:
    """Say whether voting is open at a moment.

    Args:
        config: The voting config.
        now: The current time, with a UTC offset.

    Returns:
        NOT_OPEN before opens_at or when opens_at is blank, CLOSED from closes_at on, else OPEN.
    """
    if config.opens_at is None or now < config.opens_at:
        return VotingStatus.NOT_OPEN
    if config.closes_at is not None and now >= config.closes_at:
        return VotingStatus.CLOSED
    return VotingStatus.OPEN


CENTRAL = ZoneInfo("America/Chicago")


def format_central(moment: datetime) -> str:
    """Write a moment in US Central time, the one zone the site shows.

    Times are stored in UTC, and voters read them in Central time, with the zone named so
    that daylight time is not mistaken for standard time.

    Args:
        moment: A time with a UTC offset.

    Returns:
        Text such as "Monday, March 1, 2027 at 9:00 AM CST".
    """
    local = moment.astimezone(CENTRAL)
    hour = local.hour % 12 or 12
    return f"{local:%A, %B} {local.day}, {local.year} at {hour}:{local:%M %p %Z}"


def open_link_safely(
    renderer: RendererHTML, tokens: Sequence[Token], index: int, options: OptionsDict, env: dict[str, Any]
) -> str:
    """Render a link's opening tag so it opens in a new tab without passing on the referrer.

    Args:
        renderer: The renderer markdown-it calls this rule on.
        tokens: The tokens of the block being rendered.
        index: The position of the link_open token.
        options: The markdown-it options.
        env: The markdown-it environment.

    Returns:
        The opening anchor tag.
    """
    token = tokens[index]
    token.attrSet("rel", "noopener noreferrer nofollow")
    token.attrSet("target", "_blank")
    opening_tag: str = renderer.renderToken(tokens, index, options, env)
    return opening_tag


# Raw HTML is escaped, and images are off because an image would load from another site.
# markdown-it already leaves a javascript: address as plain text.
markdown = MarkdownIt("commonmark", {"html": False}).disable("image")
markdown.add_render_rule("link_open", open_link_safely)


def render_description(text: str) -> str:
    """Render a talk description from Markdown to safe HTML.

    Args:
        text: The Markdown from talks.json.

    Returns:
        HTML with raw HTML escaped, no images, and every link set to open safely in a new tab.
    """
    html: str = markdown.render(text)
    return html
