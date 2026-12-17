"""Alembic environment: runs migrations against the database named in Settings."""

from typing import TYPE_CHECKING

from alembic import context

from cfp_voting.dashboard import models as dashboard_models  # noqa: F401  (registers the tables)
from cfp_voting.database import Base, create_database_engine
from cfp_voting.settings import Settings
from cfp_voting.voting import models  # noqa: F401  (importing registers the tables on Base.metadata)

if TYPE_CHECKING:
    from sqlalchemy import Engine

target_metadata = Base.metadata


def build_engine() -> Engine:
    """Build the engine the migrations run on.

    Returns:
        An engine on the URL set in alembic.ini or on the Config, else on Settings.database_path.
    """
    url = context.config.get_main_option("sqlalchemy.url")
    if url is not None:
        return create_database_engine(url.removeprefix("sqlite:///"))
    # mypy cannot see that pydantic-settings fills the required fields from the environment.
    return create_database_engine(Settings().database_path)  # type: ignore[call-arg]


def run_migrations() -> None:
    """Apply the pending migrations in one transaction."""
    engine = build_engine()
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
            with context.begin_transaction():
                context.run_migrations()
            connection.commit()
    finally:
        engine.dispose()


run_migrations()
