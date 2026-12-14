import sqlalchemy as sa

from data_upload_template.db import DB
from data_upload_template.db.models import BaseTable


def truncate_all(db: DB) -> None:
    """Deletes every row from every table."""
    tables = ", ".join(
        f'"{table.name}"' for table in reversed(BaseTable.metadata.sorted_tables)
    )
    with db._sessions() as session, session.begin():  # type: ignore
        session.execute(sa.text(f"TRUNCATE TABLE {tables} CASCADE"))
