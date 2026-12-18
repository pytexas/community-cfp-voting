"""Helpers for the tests that read the dashboard."""

import base64
from html.parser import HTMLParser

from pydantic import BaseModel


def basic_auth(password: str, username: str = "organizer") -> dict[str, str]:
    """Build the header a browser sends after the password prompt.

    Args:
        password: The password to send. It may hold any characters.
        username: The user name to send. The dashboard ignores it.

    Returns:
        A header dictionary with a Basic Authorization value.
    """
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return {"Authorization": f"Basic {token}"}


class TableRows(HTMLParser):
    """Collect the cell text of every row in one table.

    Attributes:
        rows: One list of cell texts per row that has data cells, in page order.
    """

    def __init__(self, table_id: str) -> None:
        """Start looking for the table.

        Args:
            table_id: The id attribute of the table to read.
        """
        super().__init__()
        self.rows: list[list[str]] = []
        self._table_id = table_id
        self._inside = False
        self._cell: list[str] | None = None
        self._row: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Track the table, the rows, and the cells.

        Args:
            tag: The tag name.
            attrs: The tag's attributes.
        """
        if tag == "table" and dict(attrs).get("id") == self._table_id:
            self._inside = True
        elif self._inside and tag == "tr":
            self._row = []
        elif self._inside and tag == "td":
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        """Close a cell, a row, or the table.

        Args:
            tag: The tag name.
        """
        if tag == "td" and self._cell is not None:
            self._row.append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._inside and self._row:
            self.rows.append(self._row)
        elif tag == "table":
            self._inside = False

    def handle_data(self, data: str) -> None:
        """Add text to the open cell.

        Args:
            data: The text, already decoded.
        """
        if self._cell is not None:
            self._cell.append(data)


def table_rows(html: str, table_id: str) -> list[list[str]]:
    """Read one table's data rows.

    Args:
        html: The page source.
        table_id: The id attribute of the table.

    Returns:
        The cell texts of each row, in page order. A table that is missing gives no rows.
    """
    parser = TableRows(table_id)
    parser.feed(html)
    return parser.rows


class Checkbox(BaseModel):
    """One checkbox from a form, with the text of its label.

    Attributes:
        value: The checkbox's value attribute.
        checked: Whether the checkbox starts checked.
        label: The visible text inside the label that wraps the checkbox.
    """

    value: str
    checked: bool
    label: str


class FormParts(HTMLParser):
    """Collect the checkboxes and text inputs of one form.

    Attributes:
        checkboxes: Each checkbox in the form, in page order.
        values: The value attribute of each text input, by input name.
    """

    def __init__(self, form_id: str) -> None:
        """Start looking for the form.

        Args:
            form_id: The id attribute of the form to read.
        """
        super().__init__()
        self.checkboxes: list[Checkbox] = []
        self.values: dict[str, str] = {}
        self._form_id = form_id
        self._inside = False
        self._label: list[str] | None = None
        self._pending: tuple[str, bool] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Track the form, its labels, and its inputs.

        Args:
            tag: The tag name.
            attrs: The tag's attributes.
        """
        attributes = dict(attrs)
        if tag == "form":
            self._inside = attributes.get("id") == self._form_id
        elif self._inside and tag == "label":
            self._label = []
        elif self._inside and tag == "input" and attributes.get("type") == "checkbox":
            self._pending = (attributes.get("value") or "", "checked" in attributes)
        elif self._inside and tag == "input" and attributes.get("name"):
            self.values[attributes["name"] or ""] = attributes.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        """Close a label or the form.

        Args:
            tag: The tag name.
        """
        if tag == "label" and self._label is not None:
            if self._pending is not None:
                value, checked = self._pending
                text = " ".join(" ".join(self._label).split())
                self.checkboxes.append(Checkbox(value=value, checked=checked, label=text))
            self._label = None
            self._pending = None
        elif tag == "form":
            self._inside = False

    def handle_data(self, data: str) -> None:
        """Add text to the open label.

        Args:
            data: The text, already decoded.
        """
        if self._label is not None:
            self._label.append(data)


def read_form(html: str, form_id: str) -> FormParts:
    """Read one form's checkboxes and text inputs.

    Args:
        html: The page source.
        form_id: The id attribute of the form.

    Returns:
        The parts of the form. A form that is missing has none.
    """
    parser = FormParts(form_id)
    parser.feed(html)
    return parser
