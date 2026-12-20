from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import (
    ColumnElement,
    CursorResult,
    Engine,
    Select,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.orm import QueryableAttribute, Session, sessionmaker

from .migrate import migrate
from .models import BaseTable


@dataclass(frozen=True)
class Page[T]:
    """One page of a list, and how long the whole list is.

    Attributes:
        items: The items on the page.
        total: How many items match, on all pages together.
    """

    items: list[T]
    total: int


class BaseDB:
    """Shared plumbing of the database interactors.

    The engine is injected and owned by the caller: no interactor creates or
    configures it, and several can share one.

    Every method runs in its own transaction, committed before it returns.
    Returned objects are detached from the session but keep their loaded
    attributes only: relationships that a method does not load, such as a
    project's ``files`` or a user's ``organizations``, must not be accessed.

    Lookups by id return ``None`` when nothing matches; deletes return whether
    a row was deleted.
    """

    def __init__(self, engine: Engine) -> None:
        """Initializes the interactor.

        Args:
            engine: A SQLAlchemy engine connected to the application database.
        """
        self._engine = engine
        self._sessions = sessionmaker(engine, expire_on_commit=False)

    def migrate(self) -> None:
        """Upgrades the database schema to the latest migration.

        Safe to call from several application instances at once; see
        :func:`src.db.migrate.migrate`.
        """
        migrate(self._engine)

    def _update[M: BaseTable](
        self,
        model: type[M],
        where: Sequence[ColumnElement[bool]],
        values: Mapping[str, Any],
    ) -> M | None:
        """Updates the matching row in one ``UPDATE … RETURNING`` statement.

        Args:
            model: The mapped class to update.
            where: Conditions that match at most one row.
            values: The columns to set; if empty, the row is only read.

        Returns:
            The row as it is afterwards, or ``None`` if none matched.
        """
        with self._sessions.begin() as session:
            if not values:
                return session.scalar(select(model).where(*where))
            return session.scalar(
                update(model).where(*where).values(values).returning(model)
            )

    @staticmethod
    def _page[M: BaseTable](
        session: Session, query: Select[M], *, limit: int | None, offset: int
    ) -> Page[M]:
        """Runs a query for one page and counts all matches in the same statement.

        Only an empty page that is past the end, or has a limit of 0, needs a
        second statement for the count.

        Args:
            session: The session to run the query in.
            query: The ordered query for the whole list.
            limit: The most items to return; ``None`` returns all.
            offset: How many items to skip.

        Returns:
            The page and the number of matches.
        """
        total = func.count().over().label("total")
        rows = session.execute(query.add_columns(total).limit(limit).offset(offset))
        items: list[M] = []
        count = 0
        for item, count in rows:
            items.append(item)
        if items or (offset == 0 and limit != 0):
            return Page(items, count)
        matches = select(func.count()).select_from(query.order_by(None).subquery())
        return Page(items, session.scalar(matches) or 0)

    def _delete(
        self, model: type[BaseTable], where: Sequence[ColumnElement[bool]]
    ) -> bool:
        """Deletes the matching rows in one statement.

        Rows that reference them go as the foreign keys' ``ON DELETE`` says.

        Args:
            model: The mapped class to delete from.
            where: Conditions that select the rows.

        Returns:
            Whether any row was deleted.
        """
        with self._sessions.begin() as session:
            result = session.execute(delete(model).where(*where))
            return cast(CursorResult[Any], result).rowcount > 0

    def _delete_many[T](
        self,
        model: type[BaseTable],
        where: Sequence[ColumnElement[bool]],
        returning: QueryableAttribute[T],
    ) -> list[T]:
        """Deletes the matching rows in one ``DELETE … RETURNING`` statement.

        Rows that reference them go as the foreign keys' ``ON DELETE`` says.

        Example:
            ```python
            deleted = self._delete_many(File, [File.id.in_(ids)], File.id)
            ```

        Args:
            model: The mapped class to delete from.
            where: Conditions that select the rows.
            returning: The column to return for each deleted row, usually the
                primary key.

        Returns:
            The column's value for every deleted row, in no particular order;
            empty if none matched.
        """
        with self._sessions.begin() as session:
            return list(
                session.scalars(delete(model).where(*where).returning(returning))
            )


def given(**fields: Any) -> dict[str, Any]:
    """The fields that are not ``None``, for partial updates."""
    return {name: value for name, value in fields.items() if value is not None}
