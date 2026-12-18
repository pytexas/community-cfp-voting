"""Tables for the groups of similar talks that organizers make."""

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from cfp_voting.database import Base

GROUP_NAME_LENGTH = 80


class TalkGroup(Base):
    """A named group of similar talks, shown side by side on the dashboard.

    Attributes:
        id: The row ID.
        name: The group's name, trimmed and at most GROUP_NAME_LENGTH characters.
        members: The talks in the group. Deleting the group deletes them.
    """

    __tablename__ = "talk_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(GROUP_NAME_LENGTH))
    members: Mapped[list[TalkGroupMember]] = relationship(
        back_populates="group", cascade="all, delete-orphan", order_by="TalkGroupMember.talk_code", lazy="selectin"
    )


class TalkGroupMember(Base):
    """One talk in one group.

    The talk code is unique, so the database holds the rule that a talk is in at most one group.
    A withdrawn talk keeps its row, so it is back in its group if it is added to the talks file again.

    Attributes:
        id: The row ID.
        group_id: The group the talk is in.
        talk_code: The talk's code. It is not a foreign key, because talks live in talks.json.
        group: The group the talk is in.
    """

    __tablename__ = "talk_group_members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("talk_groups.id", ondelete="CASCADE"))
    talk_code: Mapped[str] = mapped_column(String(255), unique=True)
    group: Mapped[TalkGroup] = relationship(back_populates="members")
