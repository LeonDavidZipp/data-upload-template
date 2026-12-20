from pathlib import Path

import sqlalchemy as sa
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

import data_upload_template.db as db_package
from data_upload_template.db.migrate import migrate
from data_upload_template.db.models import BaseTable

MIGRATIONS_DIR = Path(db_package.__file__).parent / "migrations"


def test_migrate(fresh_database: sa.Engine):
    migrate(fresh_database)

    heads = set(ScriptDirectory(str(MIGRATIONS_DIR)).get_heads())
    assert heads, f"no migrations found in {MIGRATIONS_DIR / 'versions'}"
    with fresh_database.connect() as connection:
        current = set(MigrationContext.configure(connection).get_current_heads())
    assert current == heads

    existing = set(sa.inspect(fresh_database).get_table_names())
    expected = {table.name for table in BaseTable.metadata.sorted_tables}
    missing = expected - existing
    assert not missing, f"tables the migrations did not create: {sorted(missing)}"
