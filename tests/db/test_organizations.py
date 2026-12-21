import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from data_upload_template.db import (
    File,
    Organization,
    OrganizationMember,
    OrganizationMembersDB,
    OrganizationRole,
    OrganizationsDB,
    Project,
    User,
    UsersDB,
)
from tests._db import database_time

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
    organizations_db: OrganizationsDB,
    fresh_database: sa.Engine,
    user_id: uuid.UUID,
    name: str,
    description: str | None,
):
    before = database_time(fresh_database)
    created = organizations_db.create(name, description, admin_id=user_id)
    after = database_time(fresh_database)

    stored = organizations_db.get(created.id)

    assert stored is not None
    for organization in (created, stored):
        assert organization.id == created.id
        assert organization.name == name
        assert organization.description == description
        assert before <= organization.created_at <= after
        assert organization.updated_at == organization.created_at


def test_create_allows_duplicate_names(
    organizations_db: OrganizationsDB, user_id: uuid.UUID
):
    first = organizations_db.create("Acme", admin_id=user_id)
    second = organizations_db.create("Acme", admin_id=user_id)

    assert first.id != second.id
    all_organizations = organizations_db.list()
    assert all_organizations.total == 2
    assert all_organizations.items[0].name == all_organizations.items[1].name
    assert all_organizations.items[0].name == "Acme"


def test_create_with_too_long_name_raises(
    organizations_db: OrganizationsDB, user_id: uuid.UUID
):
    with pytest.raises(DataError):
        organizations_db.create("x" * 256, admin_id=user_id)

    assert organizations_db.list().total == 0


def test_create_adds_only_the_admin_as_member(
    organizations_db: OrganizationsDB,
    organization_members_db: OrganizationMembersDB,
    user: User,
    other_user: User,
):
    organization = organizations_db.create("Acme", admin_id=user.id)

    def role(member: User) -> OrganizationRole | None:
        return organization_members_db.get_organization_role(
            user_id=member.id, organization_id=organization.id
        )

    assert role(user) == OrganizationRole.ADMIN
    assert role(other_user) is None


def test_create_with_nonexistent_admin_creates_nothing(
    organizations_db: OrganizationsDB,
):
    with pytest.raises(IntegrityError):
        organizations_db.create("Acme", admin_id=uuid.uuid4())

    assert organizations_db.list().total == 0


# --- update ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"name": "New"},
        {"description": "New"},
        {"name": "New", "description": "New"},
        {"description": ""},
    ],
    ids=str,
)
def test_update_changes_only_given_fields(
    organizations_db: OrganizationsDB,
    organization: Organization,
    values: dict[str, str],
):
    initial = {"name": organization.name, "description": organization.description}

    updated = organizations_db.update(organization.id, **values)
    stored = organizations_db.get(organization.id)

    for changed in (updated, stored):
        assert changed is not None
        assert changed.id == organization.id
        assert {
            "name": changed.name,
            "description": changed.description,
        } == initial | values
        assert changed.created_at == organization.created_at
        assert changed.updated_at > organization.updated_at


@pytest.mark.parametrize("values", [{}, {"name": None, "description": None}], ids=str)
def test_update_without_values_changes_nothing(
    organizations_db: OrganizationsDB,
    organization: Organization,
    values: dict[str, None],
):
    updated = organizations_db.update(organization.id, **values)
    stored = organizations_db.get(organization.id)

    for unchanged in (updated, stored):
        assert unchanged is not None
        assert unchanged.id == organization.id
        assert unchanged.name == organization.name
        assert unchanged.description == organization.description
        assert unchanged.created_at == organization.created_at
        assert unchanged.updated_at == organization.updated_at


def test_update_leaves_other_organizations_alone(
    organizations_db: OrganizationsDB,
    organization_id: uuid.UUID,
    other_organization: Organization,
):
    organizations_db.update(organization_id, name="New", description="New")

    unchanged = organizations_db.get(other_organization.id)
    assert unchanged is not None
    assert unchanged.name == other_organization.name
    assert unchanged.description == other_organization.description
    assert unchanged.updated_at == other_organization.updated_at


@pytest.mark.usefixtures("organization")
@pytest.mark.parametrize(
    "values", [{}, {"name": "New"}, {"description": "New"}], ids=str
)
def test_update_nonexistent_returns_none(
    organizations_db: OrganizationsDB, values: dict[str, str]
):
    assert organizations_db.update(uuid.uuid4(), **values) is None


def test_update_to_too_long_name_raises(
    organizations_db: OrganizationsDB, organization: Organization
):
    with pytest.raises(DataError):
        organizations_db.update(organization.id, name="x" * 256)

    unchanged = organizations_db.get(organization.id)
    assert unchanged is not None
    assert unchanged.name == organization.name


# --- list -----------------------------------------------------------------------------


def test_list_returns_at_most_50_by_default(
    organizations_db: OrganizationsDB, user_id: uuid.UUID
):
    total = 51
    for i in range(total):
        organizations_db.create(f"Organization {i}", admin_id=user_id)

    page = organizations_db.list()

    assert page.total == total
    assert len(page.items) == 50


# --- delete ---------------------------------------------------------------------------


def test_delete_removes_everything_in_the_organization(
    organizations_db: OrganizationsDB,
    users_db: UsersDB,
    fresh_database: sa.Engine,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    other_organization_id: uuid.UUID,
    file: File,
    other_file: File,
):
    for model in (OrganizationMember, Project, File):
        assert _count(fresh_database, model) == 2, model.__name__

    organizations_db.delete(organization_id)

    # What belongs to the other organization stays, and so does the admin.
    for model in (OrganizationMember, Project, File):
        assert _count(fresh_database, model) == 1, model.__name__
    with Session(fresh_database) as session:
        assert (
            session.scalar(sa.select(OrganizationMember.organization_id))
            == other_organization_id
        )
        assert (
            session.scalar(sa.select(Project.organization_id)) == other_organization_id
        )
        assert session.scalar(sa.select(File.id)) == other_file.id
    assert users_db.get(user_id) is not None


# --- helpers --------------------------------------------------------------------------


def _count(
    engine: sa.Engine, model: type[OrganizationMember] | type[Project] | type[File]
) -> int:
    with Session(engine) as session:
        return session.scalar(sa.select(sa.func.count()).select_from(model)) or 0
