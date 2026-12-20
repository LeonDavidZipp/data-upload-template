"""Applies the database migrations from Python, for example at application startup.

``pixi run migrate`` runs this module too, so the command line and the
application always migrate the same way.
"""

from __future__ import annotations

from pathlib import Path

import structlog
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, pool, text

logger = structlog.stdlib.get_logger(__name__)

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_LOCK_KEY = 7_316_042_811


def migrate(engine: Engine, revision: str = "head") -> None:
    """Upgrades the database to ``revision``, by default the latest.

    Runs every pending migration in one transaction, so a failure leaves the
    schema unchanged. Holds a Postgres advisory lock meanwhile: when several
    application instances start together, one migrates and the others wait,
    then find nothing left to do.

    Args:
        engine: An engine connected to the application database.
        revision: The Alembic revision to upgrade to.

    Raises:
        alembic.util.exc.CommandError: If ``revision`` is unknown.
        sqlalchemy.exc.SQLAlchemyError: If a migration fails.
    """
    config = Config()
    config.set_main_option("script_location", str(_MIGRATIONS_DIR))
    with engine.begin() as connection:
        connection.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _MIGRATION_LOCK_KEY}
        )
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
    logger.info("database migrated", revision=revision)


if __name__ == "__main__":
    from data_upload_template.config import get_database_settings

    url = get_database_settings().database_url
    migrate(create_engine(url, poolclass=pool.NullPool))
