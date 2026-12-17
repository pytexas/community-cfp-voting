"""Check the talks and config files before they are copied to the server."""

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from cfp_voting.content.exceptions import ContentError
from cfp_voting.content.service import load_content

if TYPE_CHECKING:
    from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Load both files and report the first problem.

    Args:
        argv: The command line arguments, or None to read them from sys.argv.

    Returns:
        0 when both files load, 1 after printing what to fix.
    """
    parser = argparse.ArgumentParser(description="Check talks.json and config.toml.")
    parser.add_argument("--talks", type=Path, required=True, help="The talks.json file.")
    parser.add_argument("--config", type=Path, required=True, help="The config.toml file.")
    arguments = parser.parse_args(argv)
    try:
        content = load_content(arguments.talks, arguments.config)
    except ContentError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"OK: {len(content.talks)} talks, {len(content.config.questions)} questions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
