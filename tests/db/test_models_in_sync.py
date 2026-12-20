import dataframely as dy

from data_upload_template.db import (
    BaseMixin,
    BaseSchema,
    BaseTable,
    File,
    Organization,
    OrganizationUser,
    Project,
    TimestampMixin,
    TimestampSchema,
    User,
    UuidMixin,
)


def test_all_in_sync():
    try:
        _check_all_in_sync()
        assert True
    except TypeError as err:
        assert False, str(err)


type TableOrMixin = type[BaseTable] | type[BaseMixin]


def _all_subclasses[T](base: type[T]) -> set[type[T]]:
    """Return every direct and indirect subclass of a class."""
    subclasses: set[type[T]] = set()
    for subclass in base.__subclasses__():
        subclasses |= {subclass} | _all_subclasses(subclass)
    return subclasses


def _all_mixins() -> set[type[BaseMixin]]:
    """Return every mixin, leaving out the tables that inherit from one."""
    return {m for m in _all_subclasses(BaseMixin) if not issubclass(m, BaseTable)}


def _user_defined_columns(table: TableOrMixin) -> set[str]:
    """Return a mixin's own columns, or a table's columns without its mixins'."""
    if not issubclass(table, BaseTable):
        return set(table.__annotations__)

    generated = {
        name
        for mixin in _all_mixins()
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

    problems: list[str] = []
    if only_in_schema := sorted(schema_columns - table_columns):
        problems.append(
            f"{only_in_schema} only in {schema.__name__}: either add them to "
            f"{table.__name__} or remove them from {schema.__name__}"
        )
    if only_in_table := sorted(table_columns - schema_columns):
        problem = (
            f"{only_in_table} only in {table.__name__}: either add them to "
            f"{schema.__name__} or remove them from {table.__name__}"
        )
        if issubclass(table, BaseTable):
            problem += ", or if a mixin adds them, make it inherit from BaseMixin"
        problems.append(problem)
    if problems:
        raise TypeError(
            f"{schema.__name__} and {table.__name__} are out of sync:\n"
            + "\n".join(f"- {problem}" for problem in problems)
        )


_MODELS: list[tuple[type[dy.Schema], TableOrMixin]] = [
    (TimestampSchema, TimestampMixin),
]

# Tables, mixins and schemas that have no counterpart on purpose.
_WITHOUT_COUNTERPART: set[TableOrMixin | type[dy.Schema]] = {
    # Written by the app itself, never uploaded as rows.
    File,
    Organization,
    OrganizationUser,
    Project,
    User,
    UuidMixin,  # The id is generated, so uploads never contain it.
}


def _check_all_schemas_present() -> None:
    missing_schemas = _all_subclasses(BaseSchema) - {schema for schema, _ in _MODELS}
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


def _check_all_mixins_present() -> None:
    missing_mixins = _all_mixins() - {mixin for _, mixin in _MODELS}
    missing_mixins -= _WITHOUT_COUNTERPART
    if missing_mixins:
        names = sorted(mixin.__name__ for mixin in missing_mixins)
        raise TypeError(f"Mixins in neither _MODELS nor _WITHOUT_COUNTERPART: {names}")


def _check_all_in_sync() -> None:
    """Raise if a pair is out of sync, or a table, mixin or schema is missing.

    Every table, mixin and schema must be in _MODELS or _WITHOUT_COUNTERPART, so that a
    new one cannot be forgotten.
    """
    _check_all_tables_present()
    _check_all_mixins_present()
    _check_all_schemas_present()

    for schema, table in _MODELS:
        _check_in_sync(schema, table)
