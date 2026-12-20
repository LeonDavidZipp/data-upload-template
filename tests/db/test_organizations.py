import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from data_upload_template.db import (
    CurrentUser,
    File,
    FilesDB,
    Organization,
    OrganizationRole,
    OrganizationsDB,
    OrganizationUser,
    OrganizationUsersDB,
    Project,
    User,
    UsersDB,
)

# --- create ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("Acme", None),
        ("Acme", "Makes everything"),
        ("Acme", ""),
        ("x" * 255, None),
        ("ß" * 255, None),
        ("  padded  ", "two\nlines"),
    ],
)
def test_create_stores_organization(
    organizations_db: OrganizationsDB, name: str, description: str | None
):
    before = datetime.now(UTC)
    created = organizations_db.create(name, description)
    after = datetime.now(UTC)

    stored = organizations_db.get(created.id)

    assert stored is not None
    for organization in (created, stored):
        assert organization.id == created.id
        assert organization.name == name
        assert organization.description == description
        assert before <= organization.created_at <= after
        assert organization.created_at <= organization.updated_at <= after


def test_create_allows_duplicate_names(organizations_db: OrganizationsDB):
    first = organizations_db.create("Acme")
    second = organizations_db.create("Acme")

    assert first.id != second.id
    all_organizations = organizations_db.list()
    assert all_organizations.total == 2
    assert all_organizations.items[0].name == all_organizations.items[1].name
    assert all_organizations.items[0].name == "Acme"


def test_create_with_too_long_name_raises(organizations_db: OrganizationsDB):
    with pytest.raises(DataError):
        organizations_db.create("x" * 256)

    assert organizations_db.list().total == 0


def test_create_with_admin_adds_only_that_member(
    organizations_db: OrganizationsDB,
    organization_users_db: OrganizationUsersDB,
    users_db: UsersDB,
):
    admin, other = _create_user(users_db, 0), _create_user(users_db, 1)

    organization = organizations_db.create("Acme", admin_id=admin.id)

    def role(user: User) -> OrganizationRole | None:
        return organization_users_db.get_organization_role(
            user_id=user.id, organization_id=organization.id
        )

    assert role(admin) == OrganizationRole.ADMIN
    assert role(other) is None


def test_create_without_admin_adds_no_members(
    organizations_db: OrganizationsDB, users_db: UsersDB, fresh_database: sa.Engine
):
    _create_user(users_db, 0)

    organizations_db.create("Acme")

    assert _count(fresh_database, OrganizationUser) == 0


def test_create_with_nonexistent_admin_creates_nothing(
    organizations_db: OrganizationsDB,
):
    with pytest.raises(IntegrityError):
        organizations_db.create("Acme", admin_id=uuid.uuid4())

    assert organizations_db.list().total == 0


# --- update ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "description"),
    [
        (None, None),
        ("New", None),
        (None, "New"),
        ("New", "New"),
        (None, ""),
    ],
)
def test_update_changes_only_given_fields(
    organizations_db: OrganizationsDB,
    fresh_database: sa.Engine,
    name: str | None,
    description: str | None,
):
    initial = organizations_db.create("Acme", "Makes everything")
    # An update takes the time from the database's clock, creation from Python's.
    # Backdating keeps a small difference between the two from mattering.
    created_at = datetime(2026, 1, 1, tzinfo=UTC)
    _backdate(fresh_database, initial, created_at)

    updated = organizations_db.update(initial.id, name=name, description=description)
    stored = organizations_db.get(initial.id)

    assert updated is not None
    assert stored is not None
    for organization in (updated, stored):
        assert organization.id == initial.id
        assert organization.name == ("Acme" if name is None else name)
        assert organization.description == (
            "Makes everything" if description is None else description
        )
        assert organization.created_at == created_at
        if name is None and description is None:
            assert organization.updated_at == created_at
        else:
            assert organization.updated_at > created_at


def test_update_leaves_other_organizations_alone(organizations_db: OrganizationsDB):
    target, other = _create(organizations_db, 2)

    organizations_db.update(target.id, name="New", description="New")

    unchanged = organizations_db.get(other.id)
    assert unchanged is not None
    assert unchanged.name == other.name
    assert unchanged.description == other.description
    assert unchanged.updated_at == other.updated_at


@pytest.mark.parametrize(
    "values", [{}, {"name": "New"}, {"description": "New"}], ids=str
)
def test_update_nonexistent_returns_none(
    organizations_db: OrganizationsDB, values: dict[str, str]
):
    _create(organizations_db, 1)

    assert organizations_db.update(uuid.uuid4(), **values) is None


def test_update_to_too_long_name_raises(organizations_db: OrganizationsDB):
    organization = _create(organizations_db, 1)[0]

    with pytest.raises(DataError):
        organizations_db.update(organization.id, name="x" * 256)

    unchanged = organizations_db.get(organization.id)
    assert unchanged is not None
    assert unchanged.name == organization.name


# --- get ------------------------------------------------------------------------------


@pytest.mark.parametrize("index", [0, 1, 2])
def test_get_retrieves_organization(organizations_db: OrganizationsDB, index: int):
    expected = _create(organizations_db, 3)[index]

    actual = organizations_db.get(expected.id)

    assert actual is not None
    assert actual.id == expected.id
    assert actual.name == expected.name


def test_get_nonexistent_returns_none(organizations_db: OrganizationsDB):
    _create(organizations_db, 1)

    assert organizations_db.get(uuid.uuid4()) is None


# --- list -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("limit", "offset", "expected"),
    [
        (None, 0, [4, 3, 2, 1, 0]),
        (50, 0, [4, 3, 2, 1, 0]),
        (5, 0, [4, 3, 2, 1, 0]),
        (2, 0, [4, 3]),
        (2, 1, [3, 2]),
        (2, 4, [0]),
        (None, 3, [1, 0]),
        (2, 5, []),
        (2, 10, []),
        (0, 0, []),
    ],
)
def test_list_pages_newest_first(
    organizations_db: OrganizationsDB,
    fresh_database: sa.Engine,
    limit: int | None,
    offset: int,
    expected: list[int],
):
    created = _create(organizations_db, 5)
    for day, organization in enumerate(created, start=1):
        _backdate(fresh_database, organization, datetime(2026, 1, day, tzinfo=UTC))

    page = organizations_db.list(limit=limit, offset=offset)

    assert page.total == 5
    assert [o.id for o in page.items] == [created[i].id for i in expected]


def test_list_orders_same_creation_time_by_id(
    organizations_db: OrganizationsDB, fresh_database: sa.Engine
):
    created = _create(organizations_db, 5)
    for organization in created:
        _backdate(fresh_database, organization, datetime(2026, 1, 1, tzinfo=UTC))

    page = organizations_db.list()

    assert [o.id for o in page.items] == sorted(o.id for o in created)


def test_list_returns_at_most_50_by_default(organizations_db: OrganizationsDB):
    _create(organizations_db, 51)

    page = organizations_db.list()

    assert page.total == 51
    assert len(page.items) == 50


def test_list_empty(organizations_db: OrganizationsDB):
    page = organizations_db.list()

    assert page.total == 0
    assert page.items == []


# --- delete ---------------------------------------------------------------------------


@pytest.mark.parametrize("index", [0, 1, 2])
def test_delete_removes_only_that_organization(
    organizations_db: OrganizationsDB, index: int
):
    created = _create(organizations_db, 3)
    target = created[index]

    assert organizations_db.delete(target.id) is True

    assert organizations_db.get(target.id) is None
    remaining = {o.id for o in organizations_db.list().items}
    assert remaining == {o.id for o in created} - {target.id}


def test_delete_twice_returns_false(organizations_db: OrganizationsDB):
    organization = _create(organizations_db, 1)[0]

    assert organizations_db.delete(organization.id) is True
    assert organizations_db.delete(organization.id) is False


def test_delete_nonexistent_returns_false(organizations_db: OrganizationsDB):
    _create(organizations_db, 1)

    assert organizations_db.delete(uuid.uuid4()) is False
    assert organizations_db.list().total == 1


def test_delete_removes_everything_in_the_organization(
    organizations_db: OrganizationsDB,
    users_db: UsersDB,
    files_db: FilesDB,
    fresh_database: sa.Engine,
):
    user = _create_user(users_db, 0)
    target = organizations_db.create("Target", admin_id=user.id)
    other = organizations_db.create("Other", admin_id=user.id)
    for organization in (target, other):
        project_id = _create_project(fresh_database, organization)
        files_db.create(
            project_id, bucket="bucket", key=str(organization.id), size_bytes=1
        )

    organizations_db.delete(target.id)

    # What belongs to the other organization stays, and so does the user.
    for model in (OrganizationUser, Project, File):
        assert _count(fresh_database, model) == 1, model.__name__
    with Session(fresh_database) as session:
        assert session.scalar(sa.select(OrganizationUser.organization_id)) == other.id
        assert session.scalar(sa.select(Project.organization_id)) == other.id
        assert session.scalar(sa.select(File.key)) == str(other.id)
    assert users_db.get(user.id) is not None


# --- helpers --------------------------------------------------------------------------


def _create(organizations_db: OrganizationsDB, n: int) -> tuple[Organization, ...]:
    """Creates ``n`` organizations, in order of their number."""
    return tuple(
        organizations_db.create(f"Organization {i}", f"Description {i}")
        for i in range(n)
    )


def _create_user(users_db: UsersDB, i: int) -> User:
    return users_db.upsert(
        CurrentUser(id=uuid.uuid4().hex, email=f"user{i}@example.com")
    )


def _create_project(engine: sa.Engine, organization: Organization) -> uuid.UUID:
    project = Project(id=uuid.uuid4(), name="Project", organization_id=organization.id)
    project_id = project.id
    with Session(engine) as session, session.begin():
        session.add(project)
    return project_id


def _backdate(engine: sa.Engine, organization: Organization, to: datetime) -> None:
    """Sets when an organization was created and last updated."""
    with Session(engine) as session, session.begin():
        session.execute(
            sa.update(Organization)
            .where(Organization.id == organization.id)
            .values(created_at=to, updated_at=to)
        )


def _count(
    engine: sa.Engine, model: type[OrganizationUser] | type[Project] | type[File]
) -> int:
    with Session(engine) as session:
        return session.scalar(sa.select(sa.func.count()).select_from(model)) or 0
