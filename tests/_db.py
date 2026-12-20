from collections.abc import Generator
from contextlib import contextmanager

import sqlalchemy as sa
from sqlalchemy.orm import Session
from testcontainers.community.postgres import PostgresContainer

from data_upload_template.db.models import BaseTable


@contextmanager
def engine(postgres_container: PostgresContainer) -> Generator[sa.Engine]:
    url = postgres_container.get_connection_url(driver="psycopg")
    engine = sa.create_engine(url)
    try:
        yield engine
    finally:
        engine.dispose()


def truncate_all(engine: sa.Engine) -> None:
    """Deletes every row from every table."""
    tables = ", ".join(
        f'"{table.name}"' for table in reversed(BaseTable.metadata.sorted_tables)
    )
    with Session(engine) as session, session.begin():
        session.execute(sa.text(f"TRUNCATE TABLE {tables} CASCADE"))
