"""Tests who each access dependency lets through, over HTTP and the database."""

import uuid

import pytest
from fastapi import FastAPI, status
from fastapi.testclient import TestClient

from data_upload_template.app.dependencies import (
    FileAccessDep,
    FileWriteDep,
    OrganizationAccessDep,
    OrganizationAdminDep,
    OrganizationWriteDep,
    ProjectAccessDep,
    ProjectWriteDep,
    db,
)
from data_upload_template.app.dependencies.auth import can_write, get_current_user
from data_upload_template.app.exceptions import add_exception_handlers
from data_upload_template.db import (
    File,
    OrganizationMembersDB,
    OrganizationRole,
    UsersDB,
)
from tests._db import CURRENT_USER

READ = OrganizationRole.READ
WRITE = OrganizationRole.WRITE
ADMIN = OrganizationRole.ADMIN

ALLOWED_ROLES = {
    "/organizations/{organization_id}/access": {READ, WRITE, ADMIN},
    "/organizations/{organization_id}/write": {WRITE, ADMIN},
    "/organizations/{organization_id}/admin": {ADMIN},
    "/projects/{project_id}/access": {READ, WRITE, ADMIN},
    "/projects/{project_id}/write": {WRITE, ADMIN},
    "/files/{file_id}/access": {READ, WRITE, ADMIN},
    "/files/{file_id}/write": {WRITE, ADMIN},
}
"""The endpoints of the test app, and the roles each should let through."""

every_endpoint = pytest.mark.parametrize("endpoint", ALLOWED_ROLES)


@pytest.fixture
def access_app(
    users_db: UsersDB, organization_members_db: OrganizationMembersDB
) -> FastAPI:
    """Returns an app with one endpoint for each access dependency."""
    app = FastAPI()
    add_exception_handlers(app)
    app.dependency_overrides = {
        db.get_users_db: lambda: users_db,
        db.get_organization_members_db: lambda: organization_members_db,
    }

    @app.get("/organizations/{organization_id}/access")
    def organization_access(_: OrganizationAccessDep) -> None: ...

    @app.get("/organizations/{organization_id}/write")
    def organization_write(role: OrganizationWriteDep) -> OrganizationRole:
        return role

    @app.get("/organizations/{organization_id}/admin")
    def organization_admin(role: OrganizationAdminDep) -> OrganizationRole:
        return role

    @app.get("/projects/{project_id}/access")
    def project_access(_: ProjectAccessDep) -> None: ...

    @app.get("/projects/{project_id}/write")
    def project_write(_: ProjectWriteDep) -> None: ...

    @app.get("/files/{file_id}/access")
    def file_access(_: FileAccessDep) -> None: ...

    @app.get("/files/{file_id}/write")
    def file_write(_: FileWriteDep) -> None: ...

    return app


@pytest.fixture
def access_api(access_app: FastAPI) -> TestClient:
    """Returns a client that is signed in as ``user``."""
    access_app.dependency_overrides[get_current_user] = lambda: CURRENT_USER
    return TestClient(access_app)


@pytest.fixture
def other_ids(
    other_organization_id: uuid.UUID, other_project_id: uuid.UUID, other_file: File
) -> dict[str, uuid.UUID]:
    """Returns the ids of ``other_organization``, its project and a file in it."""
    return {
        "organization_id": other_organization_id,
        "project_id": other_project_id,
        "file_id": other_file.id,
    }


@pytest.mark.parametrize(
    ("endpoint", "role"),
    [
        (endpoint, role)
        for endpoint, allowed in ALLOWED_ROLES.items()
        for role in OrganizationRole
        if role in allowed
    ],
)
def test_member_with_sufficient_role_is_let_through(
    access_api: TestClient,
    organization_members_db: OrganizationMembersDB,
    other_organization_id: uuid.UUID,
    user_id: uuid.UUID,
    other_ids: dict[str, uuid.UUID],
    endpoint: str,
    role: OrganizationRole,
):
    organization_members_db.add_member(
        user_id=user_id, organization_id=other_organization_id, role=role
    )

    response = access_api.get(endpoint.format(**other_ids))

    assert response.status_code == status.HTTP_200_OK


@pytest.mark.parametrize(
    ("endpoint", "role"),
    [
        (endpoint, role)
        for endpoint, allowed in ALLOWED_ROLES.items()
        for role in OrganizationRole
        if role not in allowed
    ],
)
def test_member_with_insufficient_role_is_denied(
    access_api: TestClient,
    organization_members_db: OrganizationMembersDB,
    other_organization_id: uuid.UUID,
    user_id: uuid.UUID,
    other_ids: dict[str, uuid.UUID],
    endpoint: str,
    role: OrganizationRole,
):
    organization_members_db.add_member(
        user_id=user_id, organization_id=other_organization_id, role=role
    )

    response = access_api.get(endpoint.format(**other_ids))

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.usefixtures("organization")  # Has ``user`` as its admin.
@every_endpoint
def test_admin_of_another_organization_is_denied(
    access_api: TestClient, other_ids: dict[str, uuid.UUID], endpoint: str
):
    response = access_api.get(endpoint.format(**other_ids))

    assert response.status_code == status.HTTP_403_FORBIDDEN


@every_endpoint
def test_nonexistent_resource_is_denied(access_api: TestClient, endpoint: str):
    # Not 404, which would reveal which ids exist.
    unknown_id = uuid.uuid4()
    path = endpoint.format(
        organization_id=unknown_id, project_id=unknown_id, file_id=unknown_id
    )

    assert access_api.get(path).status_code == status.HTTP_403_FORBIDDEN


@every_endpoint
def test_removed_member_is_denied_at_once(
    access_api: TestClient,
    organization_members_db: OrganizationMembersDB,
    other_organization_id: uuid.UUID,
    user_id: uuid.UUID,
    other_ids: dict[str, uuid.UUID],
    endpoint: str,
):
    organization_members_db.add_member(
        user_id=user_id, organization_id=other_organization_id, role=WRITE
    )
    access_api.get(endpoint.format(**other_ids))
    organization_members_db.delete_member(
        user_id=user_id, organization_id=other_organization_id
    )

    response = access_api.get(endpoint.format(**other_ids))

    assert response.status_code == status.HTTP_403_FORBIDDEN


@every_endpoint
def test_request_without_token_is_unauthorized(
    access_app: FastAPI, other_ids: dict[str, uuid.UUID], endpoint: str
):
    response = TestClient(access_app).get(endpoint.format(**other_ids))

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.parametrize("role", [WRITE, ADMIN])
def test_organization_write_gives_the_role(
    access_api: TestClient,
    organization_members_db: OrganizationMembersDB,
    other_organization_id: uuid.UUID,
    user_id: uuid.UUID,
    role: OrganizationRole,
):
    organization_members_db.add_member(
        user_id=user_id, organization_id=other_organization_id, role=role
    )

    response = access_api.get(f"/organizations/{other_organization_id}/write")

    assert response.json() == role


@pytest.mark.parametrize(
    ("role", "expected"), [(None, False), (READ, False), (WRITE, True), (ADMIN, True)]
)
def test_can_write(role: OrganizationRole | None, expected: bool):
    assert can_write(role) == expected
