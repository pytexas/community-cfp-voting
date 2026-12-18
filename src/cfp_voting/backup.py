"""Copy the votes database to a new file without address hashes: `python -m cfp_voting.backup`."""

import argparse
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import update
from sqlalchemy.orm import Session

from cfp_voting.database import create_database_engine
from cfp_voting.voting.models import Voter

if TYPE_CHECKING:
    from collections.abc import Sequence


def clear_address_hashes(copy: Path) -> None:
    """Delete every address hash in a copy of the database.

    The database engine runs with secure delete on, so the old hashes are zeroed in the file and
    not left in free space. Disposing of the engine closes the last connection, which moves the
    WAL file into the main file and removes it.

    Args:
        copy: The copy to clean.
    """
    engine = create_database_engine(copy)
    try:
        with Session(engine) as session:
            session.execute(update(Voter).values(ip_hash=None))
            session.commit()
    finally:
        engine.dispose()


def back_up(database: Path, output: Path) -> None:
    """Write a complete copy of a database, including rows still in the WAL file, with no address hashes.

    The copy goes through SQLite's backup API, so it is consistent while the app is writing.
    The source opens read-only, so a wrong path never creates an empty database. The privacy note
    promises that address hashes are deleted after voting, so the copy is cleaned before it gets
    its name. Voter flags are kept, so the results do not change. The work happens in a private
    folder beside the output, which is removed when it ends, so a failure leaves no file behind.

    Args:
        database: The SQLite file to copy.
        output: The new file. It must not exist.

    Raises:
        FileNotFoundError: When the database or the output's folder does not exist.
        FileExistsError: When the output file already exists.
    """
    if not database.is_file():
        raise FileNotFoundError(f"{database}: no database at this path; check --database")
    if not output.parent.is_dir():
        raise FileNotFoundError(f"{output.parent}: no such folder; create it or change --output")
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".backup-") as work:
        copy = Path(work) / "copy.sqlite3"
        source = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
        target = sqlite3.connect(copy)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        clear_address_hashes(copy)
        try:
            # A hard link fails when the output exists, even if it appeared while the copy was made.
            os.link(copy, output)
        except FileExistsError as error:
            raise FileExistsError(f"{output}: already exists; choose a new file name") from error


def main(argv: Sequence[str] | None = None) -> int:
    """Run the backup from the command line.

    Args:
        argv: The command line arguments, or None to read them from sys.argv.

    Returns:
        0 on success, 1 when the database or the output folder is missing or the output exists.
    """
    parser = argparse.ArgumentParser(description="Back up the votes database, without address hashes.")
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
