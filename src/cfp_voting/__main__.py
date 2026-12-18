"""Run the app with uvicorn: `python -m cfp_voting`."""

import argparse
import logging
from typing import TYPE_CHECKING

import uvicorn

from cfp_voting.app import create_app
from cfp_voting.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> None:
    """Start the server.

    One worker only, because the rate limits live in memory. The access log is off, because
    it would hold client addresses. uvicorn's own proxy handling is off, because it would trust
    any address: create_app wraps the app in a proxy middleware that trusts only TRUSTED_PROXIES.

    Args:
        argv: The command line arguments, or None to read them from sys.argv.
    """
    parser = argparse.ArgumentParser(description="Run the PyTexas community CFP voting app.")
    parser.add_argument("--host", default="127.0.0.1", help="The address to listen on.")
    parser.add_argument("--port", type=int, default=8000, help="The port to listen on.")
    arguments = parser.parse_args(argv)

    # mypy cannot see that pydantic-settings fills the required fields from the environment.
    settings = Settings()  # type: ignore[call-arg]
    logging.basicConfig(level=settings.log_level)
    uvicorn.run(
        create_app(settings),
        host=arguments.host,
        port=arguments.port,
        workers=1,
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
