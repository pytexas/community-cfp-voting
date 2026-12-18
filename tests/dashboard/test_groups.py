"""Tests for the groups of similar talks."""

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from cfp_voting.dashboard.models import TalkGroup, TalkGroupMember
from cfp_voting.voting.models import Vote
from tests.dashboard.test_pages import COUNTS, TALKS
from tests.dashboard.web import basic_auth, read_form, table_rows
from tests.voting.web import DASHBOARD_PASSWORD, OTHER_ORIGIN, SAME_ORIGIN, parse_page

if TYPE_CHECKING:
    from collections.abc import Callable

    from httpx2 import Response
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session, sessionmaker
    from starlette.testclient import TestClient

LOGIN = basic_auth(DASHBOARD_PASSWORD)
POST_HEADERS = {**LOGIN, **SAME_ORIGIN}
CHANGES: tuple[tuple[str, dict[str, object]], ...] = (
    ("/dashboard/groups", {"name": "Pair", "codes": ["ZQ-001", "ZQ-002"]}),
    ("/dashboard/groups/{pair}", {"name": "Twins", "codes": ["ZQ-001", "ZQ-002"]}),
    ("/dashboard/groups/{pair}/delete", {}),
)
WITHDRAWN_TALKS = [*TALKS[:3], {**TALKS[3], "withdrawn": True}]


@pytest.fixture
def client(
    make_client: Callable[..., TestClient], session_factory: sessionmaker[Session], seed_many: Callable[..., None]
) -> TestClient:
    """Provide a client on an app with four talks and known votes.

    Args:
        make_client: The app factory.
        session_factory: The factory for the test database.
        seed_many: The function that casts many votes at once.

    Returns:
        A client for the app.
    """
    app_client = make_client(talks=TALKS)
    with session_factory() as session:
        for code, answers in COUNTS.items():
            seed_many(session, code, answers)
        session.commit()
    return app_client


def make_group(client: TestClient, name: str, codes: list[str], query: str = "") -> Response:
    """Post a new group the way the page's form does.

    Args:
        client: The client to post with.
        name: The group name.
        codes: The talk codes to put in it.
        query: A query string for the dashboard view to return to, with its question mark.

    Returns:
        The response.
    """
    return client.post(f"/dashboard/groups{query}", data={"name": name, "codes": codes}, headers=POST_HEADERS)


def edit_group(client: TestClient, group_id: int, name: str, codes: list[str]) -> Response:
    """Post an edit to a group the way the page's form does.

    Args:
        client: The client to post with.
        group_id: The group to change.
        name: The new name.
        codes: The talk codes the visible checkboxes leave checked.

    Returns:
        The response.
    """
    return client.post(f"/dashboard/groups/{group_id}", data={"name": name, "codes": codes}, headers=POST_HEADERS)


def saved_groups(session_factory: sessionmaker[Session]) -> dict[str, list[str]]:
    """Read every group from the database.

    Args:
        session_factory: The factory for the test database.

    Returns:
        The talk codes of each group, sorted, by group name.
    """
    with session_factory() as session:
        return {
            group.name: sorted(member.talk_code for member in group.members)
            for group in session.scalars(select(TalkGroup))
        }


def group_id(session_factory: sessionmaker[Session], name: str) -> int:
    """Find a group's ID by its name.

    Args:
        session_factory: The factory for the test database.
        name: The group name.

    Returns:
        The group's row ID.
    """
    with session_factory() as session:
        return session.scalars(select(TalkGroup.id).where(TalkGroup.name == name)).one()


def page_text(client: TestClient) -> str:
    """Read the dashboard's visible text.

    Args:
        client: The client to read with.

    Returns:
        All the page's text joined with spaces.
    """
    return " ".join(parse_page(client.get("/dashboard", headers=LOGIN).text).text)


class TestModels:
    """The database holds the rule that a talk is in one group."""

    async def test_the_same_talk_cannot_be_in_two_groups(self, session: AsyncSession) -> None:
        first = TalkGroup(name="First", members=[TalkGroupMember(talk_code="ZQ-001")])
        second = TalkGroup(name="Second", members=[TalkGroupMember(talk_code="ZQ-001")])
        session.add_all([first, second])

        with pytest.raises(IntegrityError):
            await session.flush()

    async def test_deleting_a_group_deletes_its_members(self, session: AsyncSession) -> None:
        group = TalkGroup(
            name="Pair", members=[TalkGroupMember(talk_code="ZQ-001"), TalkGroupMember(talk_code="ZQ-002")]
        )
        session.add(group)
        await session.flush()

        await session.delete(group)
        await session.flush()

        assert await session.scalar(select(func.count()).select_from(TalkGroupMember)) == 0


class TestCreate:
    """A new group appears side by side with its results."""

    def test_a_group_with_a_name_and_two_talks_shows_them_side_by_side(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        response = make_group(client, "Pair", ["ZQ-003", "ZQ-001"])

        assert response.status_code == 303
        page = client.get("/dashboard", headers=LOGIN).text
        identifier = group_id(session_factory, "Pair")
        # One column per talk in rank order (ZQ-001 is second, ZQ-003 last), one row per number.
        assert table_rows(page, f"group-table-{identifier}") == [
            ["2", "4"],
            ["0", "1"],
            ["6", "1"],
            ["2", "6"],
            ["5", "3"],
            ["75%", "25%"],
        ]
        assert "Pair" in " ".join(parse_page(page).text)

    def test_the_redirect_keeps_the_sort_and_the_flagged_switch(self, client: TestClient) -> None:
        response = make_group(client, "Pair", ["ZQ-001", "ZQ-002"], "?sort=share&direction=desc&include_flagged=true")

        assert response.headers["location"] == "/dashboard?sort=share&direction=desc&include_flagged=true#groups"

    def test_the_redirect_without_a_query_goes_to_the_default_view(self, client: TestClient) -> None:
        response = make_group(client, "Pair", ["ZQ-001", "ZQ-002"])

        assert response.headers["location"] == "/dashboard?sort=rank&direction=asc#groups"

    def test_the_name_is_trimmed_and_escaped(self, client: TestClient, session_factory: sessionmaker[Session]) -> None:
        make_group(client, "  <b>Pair</b>  ", ["ZQ-001", "ZQ-002"])

        assert list(saved_groups(session_factory)) == ["<b>Pair</b>"]
        page = client.get("/dashboard", headers=LOGIN).text
        assert "<b>Pair</b>" not in page
        assert "&lt;b&gt;Pair&lt;/b&gt;" in page

    def test_a_name_of_eighty_characters_is_saved(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        make_group(client, "n" * 80, ["ZQ-001", "ZQ-002"])

        assert list(saved_groups(session_factory)) == ["n" * 80]


class TestEdit:
    """A group can be renamed, have its talks changed, and be deleted."""

    @pytest.fixture
    def pair(self, client: TestClient, session_factory: sessionmaker[Session]) -> int:
        """Make a group of ZQ-001 and ZQ-002.

        Args:
            client: The client to post with.
            session_factory: The factory for the test database.

        Returns:
            The group's ID.
        """
        make_group(client, "Pair", ["ZQ-001", "ZQ-002"])
        return group_id(session_factory, "Pair")

    def test_a_group_can_be_renamed(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int
    ) -> None:
        response = edit_group(client, pair, "Twins", ["ZQ-001", "ZQ-002"])

        assert response.status_code == 303
        assert saved_groups(session_factory) == {"Twins": ["ZQ-001", "ZQ-002"]}

    def test_the_talks_can_be_changed_while_one_stays(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int
    ) -> None:
        # ZQ-002 is saved again in the same edit that adds ZQ-003, which a delete-then-insert would trip over.
        response = edit_group(client, pair, "Pair", ["ZQ-002", "ZQ-003"])

        assert response.status_code == 303
        assert saved_groups(session_factory) == {"Pair": ["ZQ-002", "ZQ-003"]}

    def test_the_redirect_keeps_the_view(self, client: TestClient, pair: int) -> None:
        response = client.post(
            f"/dashboard/groups/{pair}?sort=code&direction=desc",
            data={"name": "Pair", "codes": ["ZQ-001", "ZQ-002"]},
            headers=POST_HEADERS,
        )

        assert response.headers["location"] == "/dashboard?sort=code&direction=desc#groups"

    def test_a_group_can_be_deleted(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int
    ) -> None:
        response = client.post(f"/dashboard/groups/{pair}/delete?sort=title&direction=asc", headers=POST_HEADERS)

        assert response.status_code == 303
        assert response.headers["location"] == "/dashboard?sort=title&direction=asc#groups"
        assert saved_groups(session_factory) == {}
        with session_factory() as session:
            assert session.scalar(select(func.count()).select_from(TalkGroupMember)) == 0

    def test_a_talk_of_a_deleted_group_can_join_another(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int
    ) -> None:
        client.post(f"/dashboard/groups/{pair}/delete", headers=POST_HEADERS)

        make_group(client, "Other", ["ZQ-001", "ZQ-003"])

        assert saved_groups(session_factory) == {"Other": ["ZQ-001", "ZQ-003"]}

    @pytest.mark.parametrize("action", ["", "/delete"])
    def test_an_unknown_group_is_a_404(self, client: TestClient, action: str) -> None:
        response = client.post(f"/dashboard/groups/999{action}", data={"name": "X", "codes": []}, headers=POST_HEADERS)

        assert response.status_code == 404

    @pytest.mark.parametrize("action", ["", "/delete"])
    @pytest.mark.parametrize("identifier", ["0", "-1", str(2**63), str(2**100)])
    def test_an_id_no_database_row_can_have_is_a_422_and_not_an_error(
        self, client: TestClient, action: str, identifier: str
    ) -> None:
        response = client.post(
            f"/dashboard/groups/{identifier}{action}", data={"name": "X", "codes": []}, headers=POST_HEADERS
        )

        assert response.status_code == 422


class TestRefusals:
    """A refused change shows its message on the page, keeps what was typed, and saves nothing."""

    @pytest.fixture
    def pair(self, client: TestClient, session_factory: sessionmaker[Session]) -> int:
        """Make a group called Pair of ZQ-001 and ZQ-002.

        Args:
            client: The client to post with.
            session_factory: The factory for the test database.

        Returns:
            The group's ID.
        """
        make_group(client, "Pair", ["ZQ-001", "ZQ-002"])
        return group_id(session_factory, "Pair")

    @pytest.mark.parametrize(
        ("name", "codes", "message"),
        [
            ("   ", ["ZQ-003", "ZQ-004"], "Give the group a name."),
            ("n" * 81, ["ZQ-003", "ZQ-004"], "A group name can be at most 80 characters."),
            ("Mixed", ["ZQ-003", "ZQ-999"], "ZQ-999 is not an active talk."),
            ("Mixed", ["ZQ-003"], "Pick at least two talks."),
            ("Mixed", [], "Pick at least two talks."),
            ("Mixed", ["ZQ-003", "ZQ-003"], "Pick at least two talks."),
            ("Mixed", ["ZQ-003", "ZQ-001"], "ZQ-001 is already in the group Pair."),
        ],
    )
    def test_a_new_group_is_refused_with_a_message_and_nothing_is_saved(
        self,
        client: TestClient,
        session_factory: sessionmaker[Session],
        pair: int,
        name: str,
        codes: list[str],
        message: str,
    ) -> None:
        response = make_group(client, name, codes)

        assert response.status_code == 422
        assert message in " ".join(parse_page(response.text).text)
        assert saved_groups(session_factory) == {"Pair": ["ZQ-001", "ZQ-002"]}

    def test_what_was_typed_is_still_in_the_form(self, client: TestClient, pair: int) -> None:
        response = make_group(client, "Mixed", ["ZQ-003", "ZQ-999"])

        form = read_form(response.text, "new-group-form")
        assert form.values["name"] == "Mixed"
        assert [box.value for box in form.checkboxes if box.checked] == ["ZQ-003"]

    def test_an_edit_is_refused_and_keeps_what_was_typed_in_that_groups_form(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int
    ) -> None:
        response = edit_group(client, pair, "Renamed", ["ZQ-001"])

        assert response.status_code == 422
        assert "Pick at least two talks." in " ".join(parse_page(response.text).text)
        form = read_form(response.text, f"group-form-{pair}")
        assert form.values["name"] == "Renamed"
        assert [box.value for box in form.checkboxes if box.checked] == ["ZQ-001"]
        assert saved_groups(session_factory) == {"Pair": ["ZQ-001", "ZQ-002"]}

    def test_an_edit_that_takes_a_talk_from_another_group_is_refused(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int
    ) -> None:
        make_group(client, "Other", ["ZQ-003", "ZQ-004"])

        response = edit_group(client, pair, "Pair", ["ZQ-001", "ZQ-003"])

        assert response.status_code == 422
        assert "ZQ-003 is already in the group Other." in " ".join(parse_page(response.text).text)
        assert saved_groups(session_factory) == {"Pair": ["ZQ-001", "ZQ-002"], "Other": ["ZQ-003", "ZQ-004"]}

    def test_a_refused_edit_does_not_rename_the_group(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int
    ) -> None:
        edit_group(client, pair, "Renamed", ["ZQ-001", "ZQ-999"])

        assert list(saved_groups(session_factory)) == ["Pair"]

    def test_a_refusal_keeps_the_view_in_the_forms_it_shows(self, client: TestClient, pair: int) -> None:
        response = client.post(
            "/dashboard/groups?sort=title&direction=desc&include_flagged=true",
            data={"name": "", "codes": []},
            headers=POST_HEADERS,
        )

        assert response.status_code == 422
        assert "Flagged voters are included." in " ".join(parse_page(response.text).text)
        action = next(
            attributes["action"]
            for tag, attributes in parse_page(response.text).tags
            if tag == "form" and attributes.get("id") == "new-group-form"
        )
        assert action == "/dashboard/groups?sort=title&direction=desc&include_flagged=true"


class TestChooser:
    """Choosing talks from a long list has to be usable."""

    def test_every_active_talk_is_a_checkbox_with_its_code_and_title(self, client: TestClient) -> None:
        form = read_form(client.get("/dashboard", headers=LOGIN).text, "new-group-form")

        assert [(box.value, box.label) for box in form.checkboxes] == [
            ("ZQ-001", "ZQ-001 Delta Talk"),
            ("ZQ-002", "ZQ-002 Alpha Talk"),
            ("ZQ-003", "ZQ-003 Charlie Talk"),
            ("ZQ-004", "ZQ-004 Bravo Talk"),
        ]

    def test_a_talk_in_another_group_shows_that_groups_name(self, client: TestClient) -> None:
        make_group(client, "Pair", ["ZQ-001", "ZQ-002"])
        page = client.get("/dashboard", headers=LOGIN).text

        labels = {box.value: box.label for box in read_form(page, "new-group-form").checkboxes}

        assert labels["ZQ-001"] == "ZQ-001 Delta Talk (in Pair)"
        assert labels["ZQ-003"] == "ZQ-003 Charlie Talk"

    def test_a_groups_own_form_checks_its_talks_and_does_not_name_it_as_another_group(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        make_group(client, "Pair", ["ZQ-001", "ZQ-002"])
        page = client.get("/dashboard", headers=LOGIN).text

        form = read_form(page, f"group-form-{group_id(session_factory, 'Pair')}")

        assert [(box.value, box.checked) for box in form.checkboxes] == [
            ("ZQ-001", True),
            ("ZQ-002", True),
            ("ZQ-003", False),
            ("ZQ-004", False),
        ]
        assert form.checkboxes[0].label == "ZQ-001 Delta Talk"
        assert form.values["name"] == "Pair"


class TestGroupingChangesNothing:
    """Grouping is a view: no vote and no rank changes."""

    def test_votes_and_the_ranked_table_are_the_same_with_and_without_groups(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        before = table_rows(client.get("/dashboard", headers=LOGIN).text, "talk-table")
        with session_factory() as session:
            votes_before = session.scalar(select(func.count()).select_from(Vote))

        make_group(client, "Pair", ["ZQ-001", "ZQ-003"])
        make_group(client, "Other", ["ZQ-002", "ZQ-004"])

        assert table_rows(client.get("/dashboard", headers=LOGIN).text, "talk-table") == before
        with session_factory() as session:
            assert session.scalar(select(func.count()).select_from(Vote)) == votes_before

    def test_the_groups_follow_the_flagged_switch_like_the_table(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        make_group(client, "Pair", ["ZQ-001", "ZQ-004"])
        identifier = group_id(session_factory, "Pair")

        flagged = client.get("/dashboard?include_flagged=true", headers=LOGIN).text

        assert table_rows(flagged, f"group-table-{identifier}")[0] == ["2", "3"]


class TestWithdrawnTalks:
    """A withdrawn talk stays in its group in the database and is hidden on the page."""

    @pytest.fixture
    def withdrawn_client(
        self, make_client: Callable[..., TestClient], session_factory: sessionmaker[Session]
    ) -> TestClient:
        """Provide an app where ZQ-004 is withdrawn and a group holds ZQ-003 and ZQ-004.

        Args:
            make_client: The app factory.
            session_factory: The factory for the test database.

        Returns:
            A client for the app.
        """
        app_client = make_client(talks=WITHDRAWN_TALKS)
        with session_factory() as session:
            session.add(
                TalkGroup(
                    name="Pair", members=[TalkGroupMember(talk_code="ZQ-003"), TalkGroupMember(talk_code="ZQ-004")]
                )
            )
            session.commit()
        return app_client

    def test_the_group_is_shown_with_its_one_visible_talk(
        self, withdrawn_client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        page = withdrawn_client.get("/dashboard", headers=LOGIN).text

        rows = table_rows(page, f"group-table-{group_id(session_factory, 'Pair')}")
        assert len(rows) == 6
        assert all(len(row) == 1 for row in rows)
        assert "ZQ-004" not in page

    def test_the_withdrawn_talk_is_not_a_choice_in_any_form(
        self, withdrawn_client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        page = withdrawn_client.get("/dashboard", headers=LOGIN).text

        for form_id in ("new-group-form", f"group-form-{group_id(session_factory, 'Pair')}"):
            assert "ZQ-004" not in [box.value for box in read_form(page, form_id).checkboxes]

    def test_saving_an_edit_while_it_is_hidden_does_not_drop_it(
        self, withdrawn_client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        identifier = group_id(session_factory, "Pair")

        response = edit_group(withdrawn_client, identifier, "Renamed", ["ZQ-003"])

        assert response.status_code == 303
        assert saved_groups(session_factory) == {"Renamed": ["ZQ-003", "ZQ-004"]}

    def test_a_withdrawn_talk_cannot_be_added_to_a_new_group(self, withdrawn_client: TestClient) -> None:
        response = make_group(withdrawn_client, "Fresh", ["ZQ-001", "ZQ-004"])

        assert response.status_code == 422
        assert "ZQ-004 is not an active talk." in " ".join(parse_page(response.text).text)


class TestAccess:
    """Every change needs the password and a request from the site itself."""

    @pytest.fixture
    def pair(self, client: TestClient, session_factory: sessionmaker[Session]) -> int:
        """Make a group called Pair of ZQ-003 and ZQ-004.

        Args:
            client: The client to post with.
            session_factory: The factory for the test database.

        Returns:
            The group's ID.
        """
        make_group(client, "Pair", ["ZQ-003", "ZQ-004"])
        return group_id(session_factory, "Pair")

    @pytest.mark.parametrize(("path", "data"), CHANGES)
    def test_no_password_is_a_401(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int, path: str, data: dict[str, object]
    ) -> None:
        response = client.post(path.format(pair=pair), data=data, headers=SAME_ORIGIN)

        assert response.status_code == 401
        assert saved_groups(session_factory) == {"Pair": ["ZQ-003", "ZQ-004"]}

    @pytest.mark.parametrize(("path", "data"), CHANGES)
    def test_another_site_is_a_403(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int, path: str, data: dict[str, object]
    ) -> None:
        response = client.post(path.format(pair=pair), data=data, headers={**LOGIN, **OTHER_ORIGIN})

        assert response.status_code == 403
        assert saved_groups(session_factory) == {"Pair": ["ZQ-003", "ZQ-004"]}

    @pytest.mark.parametrize(("path", "data"), CHANGES)
    def test_no_origin_header_is_a_403(
        self, client: TestClient, session_factory: sessionmaker[Session], pair: int, path: str, data: dict[str, object]
    ) -> None:
        response = client.post(path.format(pair=pair), data=data, headers=LOGIN)

        assert response.status_code == 403
        assert saved_groups(session_factory) == {"Pair": ["ZQ-003", "ZQ-004"]}
