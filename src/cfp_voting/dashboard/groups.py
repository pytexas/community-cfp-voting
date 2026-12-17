"""Groups of similar talks: what the dashboard shows, and the checks before a group is saved."""

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from cfp_voting.dashboard.models import GROUP_NAME_LENGTH, TalkGroup, TalkGroupMember
from cfp_voting.results.models import TalkResult  # noqa: TC001  (pydantic reads the annotations at runtime)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from cfp_voting.content.models import Content
    from cfp_voting.results.models import Results

MINIMUM_TALKS = 2  # the message says "two"


class GroupError(Exception):
    """A refusal to save a group, whose text is the message the organizer reads."""


class GroupForm(BaseModel):
    """What the group form posts.

    Attributes:
        name: The typed name. A missing field is blank, so it is refused with a message and not a bare 422.
        codes: The talk codes of the checked boxes.
    """

    name: str = ""
    codes: list[str] = Field(default_factory=list)


class GroupDraft(BaseModel):
    """What the organizer typed in a form that was refused, so the page can show it again.

    Attributes:
        group_id: The group the form edits, or None for the form that makes a new group.
        name: The typed name.
        codes: The codes that were checked.
        message: Why the form was refused.
    """

    group_id: int | None
    name: str
    codes: list[str]
    message: str


class GroupView(BaseModel):
    """A group as the dashboard shows it.

    Attributes:
        id: The group's row ID.
        name: The group's name.
        talks: The group's active talks with their results, in rank order. Withdrawn talks are left out.
    """

    id: int
    name: str
    talks: list[TalkResult]


def list_groups(session: Session, results: Results) -> list[GroupView]:
    """Read every group with the results of its active talks.

    The results come from calculate_results, so a group shows the same numbers and ranks as the
    table, and the flagged switch applies to both. A withdrawn talk has no result, so it is hidden
    here, and a group whose talks are all withdrawn is still listed.

    Args:
        session: The database session.
        results: The results the page shows.

    Returns:
        The groups in the order they were made.
    """
    by_code = {talk.code: talk for talk in results.talks}
    groups = session.scalars(select(TalkGroup).options(selectinload(TalkGroup.members)).order_by(TalkGroup.id))
    return [
        GroupView(
            id=group.id,
            name=group.name,
            talks=sorted(
                (by_code[member.talk_code] for member in group.members if member.talk_code in by_code),
                key=lambda talk: talk.rank,
            ),
        )
        for group in groups
    ]


def save_group(session: Session, content: Content, name: str, codes: list[str], group: TalkGroup | None = None) -> None:
    """Make a group, or change one, after checking everything. Nothing is written when a check fails.

    The name is trimmed. A talk in the group already stays as it is, and only the talks that were
    taken out or added are written, so a talk that is kept never trips the unique constraint. A
    withdrawn talk is not on the form, so one that is already in the group is kept, and it counts
    toward the two talks a group needs. The caller commits.

    Args:
        session: The database session.
        content: The loaded talks, to tell active talks from withdrawn and unknown ones.
        name: The typed name.
        codes: The codes of the checked boxes.
        group: The group to change, or None to make a new one.

    Raises:
        GroupError: When the name is blank or too long, a code is not an active talk, a talk is in
            another group, or the group would have fewer than two talks.
    """
    name = name.strip()
    if not name:
        raise GroupError("Give the group a name.")
    if len(name) > GROUP_NAME_LENGTH:
        raise GroupError(f"A group name can be at most {GROUP_NAME_LENGTH} characters.")

    active = {talk.code for talk in content.talks if not talk.withdrawn}
    chosen = list(dict.fromkeys(codes))
    for code in chosen:
        if code not in active:
            raise GroupError(f"{code} is not an active talk.")

    own_id = None if group is None else group.id
    owners = {
        code: (group_id, group_name)
        for code, group_id, group_name in session.execute(
            select(TalkGroupMember.talk_code, TalkGroup.id, TalkGroup.name).join(TalkGroup)
        )
    }
    for code in chosen:
        if code in owners and owners[code][0] != own_id:
            raise GroupError(f"{code} is already in the group {owners[code][1]}.")

    target = TalkGroup(name=name) if group is None else group
    hidden = [member.talk_code for member in target.members if member.talk_code not in active]
    if len(chosen) + len(hidden) < MINIMUM_TALKS:
        raise GroupError("Pick at least two talks.")

    if group is None:
        session.add(target)
    target.name = name
    for member in list(target.members):
        if member.talk_code in active and member.talk_code not in chosen:
            target.members.remove(member)
    saved = {member.talk_code for member in target.members}
    target.members.extend(TalkGroupMember(talk_code=code) for code in chosen if code not in saved)
    session.flush()
