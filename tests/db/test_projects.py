"""Tests specific to ProjectsDB; get, list and delete are in test_crud.py."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DataError, IntegrityError

from data_upload_template.db import (
    FilesDB,
    Organization,
    OrganizationsDB,
    Project,
    ProjectsDB,
)
from tests._db import database_time
from tests.db._helpers import CONTENT_HASH, SIZE_BYTES

NAME = "Hall A"
DESCRIPTION = "Sensors in the first hall"


def _create(
    projects_db: ProjectsDB, organization: Organization, n: int
) -> list[Project]:
    """Creates ``n`` projects one after the other, so the last is the newest."""
    return [projects_db.create(organization.id, f"Project {i}") for i in range(n)]


def _ids(projects: list[Project]) -> list[uuid.UUID]:
    return [project.id for project in projects]


# --- create ---------------------------------------------------------------------------


def test_create_stores_project(
    projects_db: ProjectsDB, organization: Organization, fresh_database: sa.Engine
):
    before = database_time(fresh_database)
    created = projects_db.create(organization.id, NAME, DESCRIPTION)
    after = database_time(fresh_database)

    stored = projects_db.get(created.id)

    assert stored is not None
    assert stored.organization_id == organization.id
    assert stored.name == NAME
    assert stored.description == DESCRIPTION
    assert before <= stored.created_at <= after
    assert stored.updated_at == stored.created_at


def test_create_without_description(
    projects_db: ProjectsDB, organization: Organization
):
    created = projects_db.create(organization.id, NAME)

    stored = projects_db.get(created.id)
    assert stored is not None
    assert stored.description is None


def test_create_limits_name_length(projects_db: ProjectsDB, organization: Organization):
    max_length = 255

    projects_db.create(organization.id, "x" * max_length)
    with pytest.raises(DataError):
        projects_db.create(organization.id, "x" * (max_length + 1))


def test_create_in_nonexistent_organization_raises(projects_db: ProjectsDB):
    with pytest.raises(IntegrityError):
        projects_db.create(uuid.uuid4(), NAME)


# --- update ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "expected_name", "expected_description"),
    [
        ({"name": "New"}, "New", DESCRIPTION),
        ({"description": "New"}, NAME, "New"),
        ({"name": "New", "description": "Newer"}, "New", "Newer"),
        ({}, NAME, DESCRIPTION),
    ],
    ids=str,
)
def test_update_changes_only_given_fields(
    projects_db: ProjectsDB,
    organization: Organization,
    changes: dict[str, str],
    expected_name: str,
    expected_description: str,
):
    project = projects_db.create(organization.id, NAME, DESCRIPTION)

    updated = projects_db.update(project.id, **changes)

    stored = projects_db.get(project.id)
    for actual in (updated, stored):
        assert actual is not None
        assert actual.name == expected_name
        assert actual.description == expected_description


def test_update_leaves_other_projects_alone(
    projects_db: ProjectsDB, organization: Organization
):
    target, other = _create(projects_db, organization, 2)

    projects_db.update(target.id, name="New")

    unchanged = projects_db.get(other.id)
    assert unchanged is not None
    assert unchanged.name == other.name


def test_update_nonexistent_returns_none(projects_db: ProjectsDB):
    assert projects_db.update(uuid.uuid4(), name="New") is None


def test_update_to_too_long_name_raises(
    projects_db: ProjectsDB, organization: Organization
):
    project = projects_db.create(organization.id, NAME)

    with pytest.raises(DataError):
        projects_db.update(project.id, name="x" * 256)


# --- list and count -------------------------------------------------------------------


def test_list_without_organization_lists_all(
    projects_db: ProjectsDB,
    organizations_db: OrganizationsDB,
    organization: Organization,
):
    other_organization = organizations_db.create("Other")
    [older] = _create(projects_db, organization, 1)
    [newer] = _create(projects_db, other_organization, 1)

    assert _ids(projects_db.list()) == [newer.id, older.id]
    assert projects_db.count() == 2


def test_list_excludes_other_organizations(
    projects_db: ProjectsDB,
    organizations_db: OrganizationsDB,
    organization: Organization,
):
    projects = _create(projects_db, organization, 1)
    _create(projects_db, organizations_db.create("Other"), 1)

    assert _ids(projects_db.list(organization.id)) == _ids(projects)
    assert projects_db.count(organization.id) == 1


def test_list_returns_at_most_50_by_default(
    projects_db: ProjectsDB, organization: Organization
):
    _create(projects_db, organization, 51)

    assert len(projects_db.list(organization.id)) == 50
    assert projects_db.count(organization.id) == 51


def test_list_nonexistent_organization_is_empty(projects_db: ProjectsDB):
    assert projects_db.list(uuid.uuid4()) == []
    assert projects_db.count(uuid.uuid4()) == 0


# --- delete ---------------------------------------------------------------------------


def test_delete_removes_the_projects_files(
    projects_db: ProjectsDB, files_db: FilesDB, organization: Organization
):
    target, other = _create(projects_db, organization, 2)
    for project in (target, other):
        files_db.create(
            project.id,
            key=f"{project.id}.csv",
            size_bytes=SIZE_BYTES,
            content_hash=CONTENT_HASH,
        )

    projects_db.delete(target.id)

    assert files_db.list_project(target.id).total == 0
    assert files_db.list_project(other.id).total == 1
