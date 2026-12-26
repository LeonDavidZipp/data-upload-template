import re
from typing import Annotated, Any, cast, get_args, get_origin

import dataframely as dy
import pytest
from pydantic import BaseModel

from data_upload_template import db
from data_upload_template.db import (
    BaseMixin,
    BaseRead,
    BaseSchema,
    BaseTable,
    File,
    Organization,
    OrganizationMember,
    Project,
    TimestampMixin,
    TimestampSchema,
    User,
    UuidMixin,
)


def test_models_in_sync():
    """Assert that every pair is in sync and no table, mixin or schema is missing.

    Every table, mixin and schema must be in _MODELS or _WITHOUT_COUNTERPART, so that a
    new one cannot be forgotten.
    """
    _check_all_tables_present()
    _check_all_mixins_present()
    _check_all_schemas_present()

    for schema, table in _MODELS:
        _check_model_in_sync_with_table_or_mixin(schema, table)


_TABLES = sorted(
    (mapper.class_ for mapper in BaseTable.registry.mappers),
    key=lambda table: table.__name__,
)


def test_every_table_has_a_read_model():
    read_models = {
        model.__name__
        for model in _all_subclasses(BaseRead)
        if "[" not in model.__name__ and model.__module__ == BaseRead.__module__
    }

    assert read_models == {f"{table.__name__}Read" for table in _TABLES}


@pytest.mark.parametrize("table", _TABLES, ids=lambda table: table.__name__)
def test_read_model_builds_from_its_table(table: type[BaseTable]):
    read_model: type[BaseRead[BaseTable]] = getattr(db, f"{table.__name__}Read")
    snake_name = re.sub(r"(?<!^)(?=[A-Z])", "_", table.__name__).lower()

    [base] = read_model.__bases__
    assert cast(type[BaseModel], base).__pydantic_generic_metadata__["args"] == (table,)
    assert callable(getattr(read_model, f"from_{snake_name}", None))


@pytest.mark.parametrize("table", _TABLES, ids=lambda table: table.__name__)
def test_read_model_has_the_columns_of_its_table(table: type[BaseTable]):
    read_model: type[BaseRead[BaseTable]] = getattr(db, f"{table.__name__}Read")

    fields = {
        name: _type_and_nullable(field.annotation)
        for name, field in read_model.model_fields.items()
    }
    assert fields == {
        column.name: (column.type.python_type, column.nullable)
        for column in table.__table__.columns
    }


def _type_and_nullable(annotation: Any) -> tuple[Any, bool]:
    """Splits ``str | None`` into ``(str, True)``, and ``str`` into ``(str, False)``."""
    types = get_args(annotation) or (annotation,)
    first = types[0]
    if get_origin(first) is Annotated:
        first = get_args(first)[0]
    return first, type(None) in types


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


def _check_model_in_sync_with_table_or_mixin(
    schema: type[dy.Schema], table: TableOrMixin
) -> None:
    """Assert that a schema and a table or mixin define the same columns.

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
    assert not problems, (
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
    OrganizationMember,
    Project,
    User,
    UuidMixin,  # The id is generated, so uploads never contain it.
}


def _check_all_schemas_present() -> None:
    missing_schemas = _all_subclasses(BaseSchema) - {schema for schema, _ in _MODELS}
    missing_schemas -= _WITHOUT_COUNTERPART
    names = sorted(schema.__name__ for schema in missing_schemas)
    assert not names, f"Schemas in neither _MODELS nor _WITHOUT_COUNTERPART: {names}"


def _check_all_tables_present() -> None:
    all_tables = {mapper.class_ for mapper in BaseTable.registry.mappers}
    missing_tables = all_tables - {table for _, table in _MODELS}
    missing_tables -= _WITHOUT_COUNTERPART
    names = sorted(table.__name__ for table in missing_tables)
    assert not names, f"Tables in neither _MODELS nor _WITHOUT_COUNTERPART: {names}"


def _check_all_mixins_present() -> None:
    missing_mixins = _all_mixins() - {mixin for _, mixin in _MODELS}
    missing_mixins -= _WITHOUT_COUNTERPART
    names = sorted(mixin.__name__ for mixin in missing_mixins)
    assert not names, f"Mixins in neither _MODELS nor _WITHOUT_COUNTERPART: {names}"
