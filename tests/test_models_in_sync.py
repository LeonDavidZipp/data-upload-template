import dataframely as dy

from data_upload_template.db.models import (
    BaseSchema,
    BaseTable,
    FileEntry,
    TimestampMixin,
    TimestampSchema,
    UuidMixin,
)


def test_all_in_sync():
    try:
        _check_all_in_sync()
        assert True
    except TypeError as err:
        assert False, str(err)


_MIXINS = (UuidMixin, TimestampMixin)

TableOrMixin = type[BaseTable] | type[UuidMixin] | type[TimestampMixin]


def _user_defined_columns(table: TableOrMixin) -> set[str]:
    """Return a mixin's own columns, or a table's columns without its mixins'."""
    if not issubclass(table, BaseTable):
        return set(table.__annotations__)

    generated = {
        name
        for mixin in _MIXINS
        if issubclass(table, mixin)
        for name in mixin.__annotations__
    }
    return set(table.__table__.columns.keys()) - generated


def _check_in_sync(schema: type[dy.Schema], table: TableOrMixin) -> None:
    """Raise if a schema and a table or mixin do not define the same columns.

    A mixin is compared on its own columns. For a table, columns it inherits from a
    mixin (id, created_at, updated_at) are filled in by the database, so the
    schema must not define them. Only column names are compared, not types or
    nullability.
    """
    table_columns = _user_defined_columns(table)
    schema_columns = set(schema.column_names())

    if table_columns != schema_columns:
        raise TypeError(
            f"{schema.__name__} and {table.__name__} are out of sync: "
            f"only in schema: {sorted(schema_columns - table_columns)}, "
            f"only in table: {sorted(table_columns - schema_columns)}"
        )


_MODELS: list[tuple[type[dy.Schema], TableOrMixin]] = [
    (TimestampSchema, TimestampMixin),
]

# Tables and schemas that have no counterpart on purpose.
_WITHOUT_COUNTERPART: set[type[BaseTable] | type[dy.Schema]] = {
    FileEntry,  # Written by the app itself, never uploaded as rows.
}


def _all_schemas(base: type[dy.Schema] = BaseSchema) -> set[type[dy.Schema]]:
    """Return every direct and indirect subclass of a schema."""
    schemas: set[type[dy.Schema]] = set()
    for schema in base.__subclasses__():
        schemas |= {schema} | _all_schemas(schema)
    return schemas


def _check_all_schemas_present() -> None:
    missing_schemas = _all_schemas() - {schema for schema, _ in _MODELS}
    missing_schemas -= _WITHOUT_COUNTERPART
    if missing_schemas:
        names = sorted(schema.__name__ for schema in missing_schemas)
        raise TypeError(f"Schemas in neither _MODELS nor _WITHOUT_COUNTERPART: {names}")


def _check_all_tables_present() -> None:
    all_tables = {mapper.class_ for mapper in BaseTable.registry.mappers}
    missing_tables = all_tables - {table for _, table in _MODELS}
    missing_tables -= _WITHOUT_COUNTERPART
    if missing_tables:
        names = sorted(table.__name__ for table in missing_tables)
        raise TypeError(f"Tables in neither _MODELS nor _WITHOUT_COUNTERPART: {names}")


def _check_all_in_sync() -> None:
    """Raise if a pair is out of sync, or a table or schema is unaccounted for.

    Every table and schema must be in _MODELS or _WITHOUT_COUNTERPART, so that a
    new one cannot be forgotten.
    """
    _check_all_tables_present()
    _check_all_schemas_present()

    for schema, table in _MODELS:
        _check_in_sync(schema, table)
