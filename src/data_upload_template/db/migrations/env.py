"""Alembic environment: how migrations connect to the database.

Two ways in:

- From the application, :func:`src.db.migrate.migrate` passes an open
  connection in ``config.attributes["connection"]``; migrations run on it, in
  the caller's transaction.
- From the ``alembic`` command line, migrations connect to the database in the
  ``DATABASE_DSN`` setting, without needing the rest of the application settings.

Logging is left to the application, so this file does not configure it.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import Connection, create_engine, pool

from data_upload_template.db.models import BaseTable

target_metadata = BaseTable.metadata


def run_migrations_offline() -> None:
    """
    Writes the migration SQL to stdout instead of running it
    (``alembic upgrade --sql``).
    """
    from data_upload_template.config import get_database_settings

    context.configure(
        url=get_database_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Runs the migrations against a live database connection."""
    connection: Connection | None = context.config.attributes.get("connection")
    if connection is not None:
        _run_migrations(connection)
        return

    from data_upload_template.config import get_database_settings

    url = get_database_settings().database_url
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        _run_migrations(connection)


def _run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, compare_type=True
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
