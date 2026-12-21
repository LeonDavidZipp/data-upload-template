import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from data_upload_template.db import (
    File,
    Organization,
    OrganizationMembersDB,
    OrganizationRole,
    OrganizationsDB,
)
from data_upload_template.s3 import S3, S3ObjectNotFoundError

CONTENT = b"name,size\nAda,1\n"
NEW_NAME = "New"

# --- create_organization --------------------------------------------------------------


def test_create_makes_user_admin(
    api: TestClient, organization_members_db: OrganizationMembersDB, user_id: uuid.UUID
):
    body = {"name": "Acme", "description": "Makes everything"}

    response = api.post("/organizations", json=body)

    assert response.status_code == status.HTTP_201_CREATED
    created = response.json()
    assert body.items() <= created.items()
    assert created["role"] == OrganizationRole.ADMIN
    role = organization_members_db.get_organization_role(
        user_id=user_id, organization_id=uuid.UUID(created["id"])
    )
    assert role == OrganizationRole.ADMIN


@pytest.mark.parametrize("name", ["", "x" * 256])
def test_create_rejects_invalid_name(
    api: TestClient, organizations_db: OrganizationsDB, name: str
):
    response = api.post("/organizations", json={"name": name})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert organizations_db.list().total == 0


# --- list_organizations ---------------------------------------------------------------


@pytest.mark.usefixtures("other_organization")
def test_list_returns_only_own(api: TestClient, organization_id: uuid.UUID):
    response = api.get("/organizations")

    assert response.status_code == status.HTTP_200_OK
    [listed] = response.json()
    assert listed["id"] == str(organization_id)
    assert listed["role"] == OrganizationRole.ADMIN


@pytest.mark.parametrize("path", ["/organizations", "/organizations/all"])
def test_list_pages_by_name(
    api: TestClient, organizations_db: OrganizationsDB, user_id: uuid.UUID, path: str
):
    for name in "CAB":
        organizations_db.create(name, admin_id=user_id)

    response = api.get(path, params={"limit": 1, "offset": 1})

    assert [listed["name"] for listed in response.json()] == ["B"]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_list_rejects_invalid_page(api: TestClient, params: dict[str, int]):
    response = api.get("/organizations", params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


# --- list_visible_organizations -------------------------------------------------------


def test_list_all_includes_those_without_membership(
    api: TestClient, organization_id: uuid.UUID, other_organization_id: uuid.UUID
):
    response = api.get("/organizations/all")

    assert response.status_code == status.HTTP_200_OK
    assert {listed["id"]: listed["role"] for listed in response.json()} == {
        str(organization_id): OrganizationRole.ADMIN,
        str(other_organization_id): None,
    }


# --- get_organization -----------------------------------------------------------------


@pytest.mark.usefixtures("read_role")
def test_get_returns_organization_with_role(
    api: TestClient, other_organization: Organization
):
    response = api.get(f"/organizations/{other_organization.id}")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["name"] == other_organization.name
    assert response.json()["role"] == OrganizationRole.READ


def test_get_is_denied_to_non_member(api: TestClient, other_organization_id: uuid.UUID):
    response = api.get(f"/organizations/{other_organization_id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- update_organization --------------------------------------------------------------


def test_update_changes_only_given_fields(
    api: TestClient, organizations_db: OrganizationsDB, organization: Organization
):
    response = api.patch(f"/organizations/{organization.id}", json={"name": NEW_NAME})

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["name"] == NEW_NAME
    assert response.json()["role"] == OrganizationRole.ADMIN
    stored = organizations_db.get(organization.id)
    assert stored is not None
    assert stored.name == NEW_NAME
    assert stored.description == organization.description


@pytest.mark.usefixtures("write_role")
def test_update_is_denied_without_admin_role(
    api: TestClient, organizations_db: OrganizationsDB, other_organization: Organization
):
    response = api.patch(
        f"/organizations/{other_organization.id}", json={"name": NEW_NAME}
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    stored = organizations_db.get(other_organization.id)
    assert stored is not None
    assert stored.name == other_organization.name


# --- delete_organization --------------------------------------------------------------


def test_delete_removes_organization_and_only_its_stored_files(
    api: TestClient,
    organizations_db: OrganizationsDB,
    s3: S3,
    organization_id: uuid.UUID,
    file: File,
    other_file: File,
):
    s3.upload(file.key, CONTENT)
    s3.upload(other_file.key, CONTENT)

    response = api.delete(f"/organizations/{organization_id}")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert organizations_db.get(organization_id) is None
    with pytest.raises(S3ObjectNotFoundError):
        s3.download(file.key)
    assert s3.download(other_file.key) == CONTENT


def test_delete_without_files(
    api: TestClient, organizations_db: OrganizationsDB, organization_id: uuid.UUID
):
    response = api.delete(f"/organizations/{organization_id}")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert organizations_db.get(organization_id) is None


@pytest.mark.usefixtures("file")
def test_delete_leaves_no_records_if_storage_fails(
    api: TestClient,
    organizations_db: OrganizationsDB,
    s3: S3,
    organization_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
):
    def fail(keys: list[str]) -> None:
        raise ConnectionError("storage is down")

    monkeypatch.setattr(s3, "delete_many", fail)

    with pytest.raises(ConnectionError):
        api.delete(f"/organizations/{organization_id}")

    assert organizations_db.get(organization_id) is None


@pytest.mark.usefixtures("write_role")
def test_delete_is_denied_without_admin_role(
    api: TestClient, organizations_db: OrganizationsDB, other_organization_id: uuid.UUID
):
    response = api.delete(f"/organizations/{other_organization_id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert organizations_db.get(other_organization_id) is not None
