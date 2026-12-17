"""Copy the votes database to a new file: `python -m cfp_voting.backup`."""

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def back_up(database: Path, output: Path) -> None:
    """Write a complete copy of a database, including rows still in the WAL file.

    The copy goes through SQLite's backup API, so it is consistent while the app is writing.
    The source opens read-only, so a wrong path never creates an empty database.

    Args:
        database: The SQLite file to copy.
        output: The new file. It must not exist.

    Raises:
        FileNotFoundError: When the database does not exist.
        FileExistsError: When the output file already exists.
    """
    if not database.is_file():
        raise FileNotFoundError(f"{database}: no database at this path; check --database")
    if output.exists():
        raise FileExistsError(f"{output}: already exists; choose a new file name")
    source = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
    target = sqlite3.connect(output)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the backup from the command line.

    Args:
        argv: The command line arguments, or None to read them from sys.argv.

    Returns:
        0 on success, 1 when the database is missing or the output exists.
    """
    parser = argparse.ArgumentParser(description="Back up the votes database.")
    parser.add_argument("--database", type=Path, required=True, help="The SQLite file to copy.")
    parser.add_argument("--output", type=Path, required=True, help="The new file to write.")
    arguments = parser.parse_args(argv)
    try:
        back_up(arguments.database, arguments.output)
    except (FileNotFoundError, FileExistsError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Backed up {arguments.database} to {arguments.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
