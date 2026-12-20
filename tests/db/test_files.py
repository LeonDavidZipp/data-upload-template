import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from data_upload_template.db import File, FilesDB, Organization, OrganizationsDB
from tests._db import database_time
from tests.db._helpers import CONTENT_HASH, PAGES, SIZE_BYTES, create_project

_KEY = "data.csv"


@pytest.fixture
def project_id(organization: Organization, fresh_database: sa.Engine) -> uuid.UUID:
    """Returns the id of an empty project in ``organization``."""
    return create_project(fresh_database, organization)


@pytest.fixture
def second_project_id(
    organization: Organization, fresh_database: sa.Engine
) -> uuid.UUID:
    """Returns the id of another empty project in ``organization``."""
    return create_project(fresh_database, organization)


def _create_files(files_db: FilesDB, project_id: uuid.UUID, n: int) -> list[File]:
    """Creates ``n`` files one after the other, so the last is the newest."""
    return [
        files_db.create(
            project_id,
            key=f"{uuid.uuid4()}.csv",
            size_bytes=SIZE_BYTES,
            content_hash=CONTENT_HASH,
        )
        for _ in range(n)
    ]


def _ids(files: list[File]) -> list[uuid.UUID]:
    return [file.id for file in files]


# --- create ---------------------------------------------------------------------------


def test_create_stores_file(
    files_db: FilesDB, project_id: uuid.UUID, fresh_database: sa.Engine
):
    key = "folder/data.csv"
    filename = "data.csv"
    content_type = "text/csv"

    before = database_time(fresh_database)
    created = files_db.create(
        project_id,
        key=key,
        size_bytes=SIZE_BYTES,
        content_hash=CONTENT_HASH,
        filename=filename,
        content_type=content_type,
    )
    after = database_time(fresh_database)

    stored = files_db.get(created.id)
    assert stored is not None
    assert stored.project_id == project_id
    assert stored.key == key
    assert stored.size_bytes == SIZE_BYTES
    assert stored.content_hash == CONTENT_HASH
    assert stored.filename == filename
    assert stored.content_type == content_type
    assert before <= stored.created_at <= after
    assert stored.updated_at == stored.created_at


def test_create_without_optional_fields(files_db: FilesDB, project_id: uuid.UUID):
    created = files_db.create(
        project_id, key=_KEY, size_bytes=SIZE_BYTES, content_hash=CONTENT_HASH
    )

    stored = files_db.get(created.id)
    assert stored is not None
    assert stored.filename is None
    assert stored.content_type is None


@pytest.mark.parametrize(
    ("field", "max_length"),
    [("key", 1024), ("filename", 255), ("content_type", 255), ("content_hash", 64)],
)
def test_create_limits_text_length(
    files_db: FilesDB, project_id: uuid.UUID, field: str, max_length: int
):
    values = {"key": _KEY, "content_hash": CONTENT_HASH}

    files_db.create(
        project_id, **values | {field: "x" * max_length}, size_bytes=SIZE_BYTES
    )
    with pytest.raises(DataError):
        files_db.create(
            project_id,
            **values | {field: "x" * (max_length + 1)},
            size_bytes=SIZE_BYTES,
        )


def test_create_in_nonexistent_project_raises(files_db: FilesDB):
    with pytest.raises(IntegrityError):
        files_db.create(
            uuid.uuid4(), key=_KEY, size_bytes=SIZE_BYTES, content_hash=CONTENT_HASH
        )


def test_create_with_taken_key_raises(
    files_db: FilesDB, project_id: uuid.UUID, second_project_id: uuid.UUID
):
    files_db.create(
        project_id, key=_KEY, size_bytes=SIZE_BYTES, content_hash=CONTENT_HASH
    )

    with pytest.raises(IntegrityError):
        files_db.create(
            project_id, key=_KEY, size_bytes=SIZE_BYTES, content_hash=CONTENT_HASH
        )
    with pytest.raises(IntegrityError):
        files_db.create(
            second_project_id,
            key=_KEY,
            size_bytes=SIZE_BYTES,
            content_hash=CONTENT_HASH,
        )


# --- create_many ----------------------------------------------------------------------


def test_create_many_returns_files_in_order(files_db: FilesDB, project_id: uuid.UUID):
    keys = ["b.csv", "a.csv", "c.csv"]
    files = [
        File(key=key, size_bytes=SIZE_BYTES, content_hash=CONTENT_HASH) for key in keys
    ]

    created = files_db.create_many(project_id, files)

    assert [file.key for file in created] == keys
    stored = files_db.list_project(project_id).items
    assert sorted(_ids(stored)) == sorted(_ids(created))


def test_create_many_without_files(files_db: FilesDB, project_id: uuid.UUID):
    assert files_db.create_many(project_id, []) == []


def test_create_many_creates_nothing_if_one_file_is_taken(
    files_db: FilesDB, project_id: uuid.UUID
):
    existing = files_db.create(
        project_id, key=_KEY, size_bytes=SIZE_BYTES, content_hash=CONTENT_HASH
    )
    new = File(key="new.csv", size_bytes=SIZE_BYTES, content_hash=CONTENT_HASH)
    taken = File(key=_KEY, size_bytes=SIZE_BYTES, content_hash=CONTENT_HASH)

    with pytest.raises(IntegrityError):
        files_db.create_many(project_id, [new, taken])

    assert _ids(files_db.list_project(project_id).items) == [existing.id]


# --- get ------------------------------------------------------------------------------


def test_get_retrieves_file(files_db: FilesDB, project_id: uuid.UUID):
    _, expected, _ = _create_files(files_db, project_id, 3)

    actual = files_db.get(expected.id)

    assert actual is not None
    assert actual.id == expected.id
    assert actual.key == expected.key


def test_get_nonexistent_returns_none(files_db: FilesDB, project_id: uuid.UUID):
    _create_files(files_db, project_id, 1)

    assert files_db.get(uuid.uuid4()) is None


# --- list_project ---------------------------------------------------------------------


@PAGES
def test_list_project_pages_newest_first(
    files_db: FilesDB,
    project_id: uuid.UUID,
    limit: int | None,
    offset: int,
    expected: slice,
):
    newest_first = _create_files(files_db, project_id, 5)[::-1]

    page = files_db.list_project(project_id, limit=limit, offset=offset)

    assert page.total == 5
    assert _ids(page.items) == _ids(newest_first[expected])


def test_list_project_excludes_other_projects(
    files_db: FilesDB, project_id: uuid.UUID, second_project_id: uuid.UUID
):
    files = _create_files(files_db, project_id, 1)
    _create_files(files_db, second_project_id, 1)

    page = files_db.list_project(project_id)

    assert page.total == 1
    assert _ids(page.items) == _ids(files)


def test_list_project_orders_same_creation_time_by_id(
    files_db: FilesDB, project_id: uuid.UUID, fresh_database: sa.Engine
):
    files = _create_files(files_db, project_id, 5)
    same_time = datetime(2026, 1, 1, tzinfo=UTC)
    with Session(fresh_database) as session, session.begin():
        session.execute(sa.update(File).values(created_at=same_time))

    page = files_db.list_project(project_id)

    assert _ids(page.items) == sorted(_ids(files))


def test_list_project_nonexistent_is_empty(files_db: FilesDB):
    page = files_db.list_project(uuid.uuid4())

    assert page.total == 0
    assert page.items == []


# --- list_organization ----------------------------------------------------------------


@PAGES
def test_list_organization_pages_newest_first(
    files_db: FilesDB,
    organization: Organization,
    project_id: uuid.UUID,
    limit: int | None,
    offset: int,
    expected: slice,
):
    newest_first = _create_files(files_db, project_id, 5)[::-1]

    page = files_db.list_organization(organization.id, limit=limit, offset=offset)

    assert page.total == 5
    assert _ids(page.items) == _ids(newest_first[expected])


def test_list_organization_mixes_projects_newest_first(
    files_db: FilesDB,
    organization: Organization,
    project_id: uuid.UUID,
    second_project_id: uuid.UUID,
):
    [oldest] = _create_files(files_db, project_id, 1)
    [middle] = _create_files(files_db, second_project_id, 1)
    [newest] = _create_files(files_db, project_id, 1)

    page = files_db.list_organization(organization.id)

    assert _ids(page.items) == [newest.id, middle.id, oldest.id]


def test_list_organization_excludes_other_organizations(
    files_db: FilesDB,
    organizations_db: OrganizationsDB,
    organization: Organization,
    project_id: uuid.UUID,
    fresh_database: sa.Engine,
):
    files = _create_files(files_db, project_id, 1)
    other_organization = organizations_db.create("Other")
    other_project_id = create_project(fresh_database, other_organization)
    _create_files(files_db, other_project_id, 1)

    page = files_db.list_organization(organization.id)

    assert page.total == 1
    assert _ids(page.items) == _ids(files)


def test_list_organization_nonexistent_is_empty(files_db: FilesDB):
    page = files_db.list_organization(uuid.uuid4())

    assert page.total == 0
    assert page.items == []


# --- delete ---------------------------------------------------------------------------


def test_delete_removes_only_that_file(files_db: FilesDB, project_id: uuid.UUID):
    first, target, last = _create_files(files_db, project_id, 3)

    assert files_db.delete(target.id) is True

    assert files_db.get(target.id) is None
    assert _ids(files_db.list_project(project_id).items) == [last.id, first.id]


def test_delete_nonexistent_returns_false(files_db: FilesDB, project_id: uuid.UUID):
    _create_files(files_db, project_id, 1)

    assert files_db.delete(uuid.uuid4()) is False
    assert files_db.list_project(project_id).total == 1


# --- delete_many ----------------------------------------------------------------------


def test_delete_many_removes_only_those_files(files_db: FilesDB, project_id: uuid.UUID):
    first, second, third = _create_files(files_db, project_id, 3)

    deleted = files_db.delete_many([first.id, third.id])

    assert set(deleted) == {first.id, third.id}
    assert _ids(files_db.list_project(project_id).items) == [second.id]


def test_delete_many_ignores_nonexistent_ids(files_db: FilesDB, project_id: uuid.UUID):
    [file] = _create_files(files_db, project_id, 1)

    assert files_db.delete_many([uuid.uuid4(), file.id]) == [file.id]


def test_delete_many_without_ids_deletes_nothing(
    files_db: FilesDB, project_id: uuid.UUID
):
    _create_files(files_db, project_id, 1)

    assert files_db.delete_many([]) == []
    assert files_db.list_project(project_id).total == 1
