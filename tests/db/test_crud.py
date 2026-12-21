"""Behaviour that every interactor with id-based rows shares, tested once for all.

Each interactor gets a :class:`Crud` adapter that knows how to create its rows
and call its methods. Tests of behaviour specific to one interactor stay in its
own test file.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import ClassVar

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from data_upload_template.db import (
    BaseTable,
    CurrentUser,
    File,
    FilesDB,
    Organization,
    OrganizationsDB,
    Page,
    Project,
    ProjectsDB,
    User,
    UsersDB,
    UuidMixin,
)
from tests._db import create_organization, create_project, create_user
from tests.db._helpers import CONTENT_HASH, PAGES, SIZE_BYTES


class Crud[R: UuidMixin]:
    """Creates rows of one interactor in a shared scope, and calls its methods.

    Rows from one adapter are listed together: files of one project, projects
    of one organization.
    """

    model: ClassVar[type[BaseTable]]
    can_delete: ClassVar[bool] = True
    newest_first: ClassVar[bool] = True

    def __init__(self, engine: sa.Engine) -> None:
        self.engine = engine

    def create(self, i: int) -> R:
        raise NotImplementedError

    def get(self, id: uuid.UUID) -> R | None:
        raise NotImplementedError

    def list(self, *, limit: int | None = None, offset: int = 0) -> Page[R]:
        raise NotImplementedError

    def delete(self, id: uuid.UUID) -> bool:
        raise NotImplementedError

    def ordered(self, rows: Sequence[R]) -> Sequence[R]:
        """Returns rows in the order ``list`` returns them, given oldest first."""
        return rows[::-1]


class UsersCrud(Crud[User]):
    model = User
    can_delete = False
    newest_first = False

    def __init__(self, engine: sa.Engine) -> None:
        super().__init__(engine)
        self.db = UsersDB(engine)

    def create(self, i: int) -> User:
        user = CurrentUser(id=uuid.uuid4().hex, email=f"user{i}@example.com")
        return self.db.upsert(user)

    def get(self, id: uuid.UUID) -> User | None:
        return self.db.get(id)

    def list(self, *, limit: int | None = None, offset: int = 0) -> Page[User]:
        return self.db.list(limit=limit, offset=offset)

    def ordered(self, rows: Sequence[User]) -> Sequence[User]:
        return sorted(rows, key=lambda user: user.email)


class OrganizationsCrud(Crud[Organization]):
    model = Organization

    def __init__(self, engine: sa.Engine) -> None:
        super().__init__(engine)
        self.db = OrganizationsDB(engine)
        self.admin_id = create_user(UsersDB(engine)).id

    def create(self, i: int) -> Organization:
        return self.db.create(f"Organization {i}", admin_id=self.admin_id)

    def get(self, id: uuid.UUID) -> Organization | None:
        return self.db.get(id)

    def list(self, *, limit: int | None = None, offset: int = 0) -> Page[Organization]:
        return self.db.list(limit=limit, offset=offset)

    def delete(self, id: uuid.UUID) -> bool:
        return self.db.delete(id)


class ProjectsCrud(Crud[Project]):
    model = Project

    def __init__(self, engine: sa.Engine) -> None:
        super().__init__(engine)
        self.db = ProjectsDB(engine)
        admin = create_user(UsersDB(engine))
        self.organization_id = create_organization(OrganizationsDB(engine), admin).id

    def create(self, i: int) -> Project:
        return self.db.create(self.organization_id, f"Project {i}")

    def get(self, id: uuid.UUID) -> Project | None:
        return self.db.get(id)

    def list(self, *, limit: int | None = None, offset: int = 0) -> Page[Project]:
        items = self.db.list(self.organization_id, limit=limit, offset=offset)
        return Page(items, self.db.count(self.organization_id))

    def delete(self, id: uuid.UUID) -> bool:
        return self.db.delete(id)


class FilesCrud(Crud[File]):
    model = File

    def __init__(self, engine: sa.Engine) -> None:
        super().__init__(engine)
        self.db = FilesDB(engine)
        admin = create_user(UsersDB(engine))
        organization = create_organization(OrganizationsDB(engine), admin)
        self.project_id = create_project(ProjectsDB(engine), organization).id

    def create(self, i: int) -> File:
        return self.db.create(
            self.project_id,
            key=f"files/{i}.csv",
            size_bytes=SIZE_BYTES,
            content_hash=CONTENT_HASH,
        )

    def get(self, id: uuid.UUID) -> File | None:
        return self.db.get(id)

    def list(self, *, limit: int | None = None, offset: int = 0) -> Page[File]:
        return self.db.list_project(self.project_id, limit=limit, offset=offset)

    def delete(self, id: uuid.UUID) -> bool:
        return self.db.delete(id)


_ALL = [UsersCrud, OrganizationsCrud, ProjectsCrud, FilesCrud]


_DELETABLE = [adapter for adapter in _ALL if adapter.can_delete]
_NEWEST_FIRST = [adapter for adapter in _ALL if adapter.newest_first]


def _name(adapter: type[Crud[UuidMixin]]) -> str:
    return adapter.model.__name__


@pytest.fixture(params=_ALL, ids=_name)
def crud(request: pytest.FixtureRequest, fresh_database: sa.Engine) -> Crud[UuidMixin]:
    return request.param(fresh_database)


@pytest.fixture(params=_DELETABLE, ids=_name)
def deletable(
    request: pytest.FixtureRequest, fresh_database: sa.Engine
) -> Crud[UuidMixin]:
    return request.param(fresh_database)


@pytest.fixture(params=_NEWEST_FIRST, ids=_name)
def newest_first(
    request: pytest.FixtureRequest, fresh_database: sa.Engine
) -> Crud[UuidMixin]:
    return request.param(fresh_database)


def _create(crud: Crud[UuidMixin], n: int) -> list[UuidMixin]:
    """Creates ``n`` rows one after the other, so the last is the newest."""
    return [crud.create(i) for i in range(n)]


def _ids(rows: Sequence[UuidMixin]) -> list[uuid.UUID]:
    return [row.id for row in rows]


# --- get ------------------------------------------------------------------------------


def test_get_retrieves_row(crud: Crud[UuidMixin]):
    _, expected, _ = _create(crud, 3)

    actual = crud.get(expected.id)

    assert actual is not None
    assert actual.id == expected.id


def test_get_nonexistent_returns_none(crud: Crud[UuidMixin]):
    _create(crud, 1)

    assert crud.get(uuid.uuid4()) is None


# --- list -----------------------------------------------------------------------------


@PAGES
def test_list_pages_in_order(
    crud: Crud[UuidMixin], limit: int | None, offset: int, expected: slice
):
    rows = crud.ordered(_create(crud, 5))

    page = crud.list(limit=limit, offset=offset)

    assert page.total == 5
    assert _ids(page.items) == _ids(rows[expected])


def test_list_orders_same_creation_time_by_id(newest_first: Crud[UuidMixin]):
    rows = _create(newest_first, 5)
    same_time = datetime(2026, 1, 1, tzinfo=UTC)
    with Session(newest_first.engine) as session, session.begin():
        session.execute(sa.update(newest_first.model).values(created_at=same_time))

    page = newest_first.list()

    assert _ids(page.items) == sorted(_ids(rows))


def test_list_empty(crud: Crud[UuidMixin]):
    page = crud.list()

    assert page.total == 0
    assert page.items == []


# --- delete ---------------------------------------------------------------------------


def test_delete_removes_only_that_row(deletable: Crud[UuidMixin]):
    first, target, last = _create(deletable, 3)

    assert deletable.delete(target.id) is True

    assert deletable.get(target.id) is None
    assert set(_ids(deletable.list().items)) == {first.id, last.id}


def test_delete_twice_returns_false(deletable: Crud[UuidMixin]):
    [row] = _create(deletable, 1)

    assert deletable.delete(row.id) is True
    assert deletable.delete(row.id) is False


def test_delete_nonexistent_returns_false(deletable: Crud[UuidMixin]):
    _create(deletable, 1)

    assert deletable.delete(uuid.uuid4()) is False
    assert deletable.list().total == 1
