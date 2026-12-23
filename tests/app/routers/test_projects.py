import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from data_upload_template.db import File, Project, ProjectsDB
from data_upload_template.s3 import S3, S3ObjectNotFoundError

CONTENT = b"name,size\nAda,1\n"
NEW_NAME = "New"

# --- create_project -------------------------------------------------------------------


@pytest.mark.usefixtures("write_role")
def test_create_stores_project(
    api: TestClient, projects_db: ProjectsDB, other_organization_id: uuid.UUID
):
    body = {"name": "Hall A", "description": "The first hall"}

    response = api.post(f"/organizations/{other_organization_id}/projects", json=body)

    assert response.status_code == status.HTTP_201_CREATED
    assert body.items() <= response.json().items()
    [stored] = projects_db.list(other_organization_id)
    assert str(stored.id) == response.json()["id"]


@pytest.mark.usefixtures("read_role")
def test_create_is_denied_without_write_role(
    api: TestClient, projects_db: ProjectsDB, other_organization_id: uuid.UUID
):
    response = api.post(
        f"/organizations/{other_organization_id}/projects", json={"name": NEW_NAME}
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert projects_db.count() == 0


@pytest.mark.parametrize("name", ["", "x" * 256])
def test_create_rejects_invalid_name(
    api: TestClient, projects_db: ProjectsDB, organization_id: uuid.UUID, name: str
):
    response = api.post(
        f"/organizations/{organization_id}/projects", json={"name": name}
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert projects_db.count() == 0


# --- list_projects --------------------------------------------------------------------


@pytest.mark.usefixtures("read_role", "project")
def test_list_returns_only_projects_of_the_organization(
    api: TestClient, other_organization_id: uuid.UUID, other_project_id: uuid.UUID
):
    response = api.get(f"/organizations/{other_organization_id}/projects")

    assert response.status_code == status.HTTP_200_OK
    assert [listed["id"] for listed in response.json()] == [str(other_project_id)]


def test_list_pages_newest_first(
    api: TestClient, projects_db: ProjectsDB, organization_id: uuid.UUID
):
    for name in "ABC":
        projects_db.create(organization_id, name)

    response = api.get(
        f"/organizations/{organization_id}/projects", params={"limit": 2, "offset": 1}
    )

    assert [listed["name"] for listed in response.json()] == ["B", "A"]


def test_list_is_denied_to_non_member(
    api: TestClient, other_organization_id: uuid.UUID
):
    response = api.get(f"/organizations/{other_organization_id}/projects")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- get_project ----------------------------------------------------------------------


@pytest.mark.usefixtures("read_role")
def test_get_returns_project(api: TestClient, other_project: Project):
    response = api.get(f"/projects/{other_project.id}")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["id"] == str(other_project.id)
    assert response.json()["name"] == other_project.name


def test_get_is_denied_to_non_member(api: TestClient, other_project_id: uuid.UUID):
    response = api.get(f"/projects/{other_project_id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- update_project -------------------------------------------------------------------


@pytest.mark.usefixtures("write_role")
def test_update_changes_only_given_fields(
    api: TestClient, projects_db: ProjectsDB, other_project: Project
):
    response = api.patch(f"/projects/{other_project.id}", json={"name": NEW_NAME})

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["name"] == NEW_NAME
    stored = projects_db.get(other_project.id)
    assert stored is not None
    assert stored.name == NEW_NAME
    assert stored.description == other_project.description


@pytest.mark.usefixtures("read_role")
def test_update_is_denied_without_write_role(
    api: TestClient, projects_db: ProjectsDB, other_project: Project
):
    response = api.patch(f"/projects/{other_project.id}", json={"name": NEW_NAME})

    assert response.status_code == status.HTTP_403_FORBIDDEN
    stored = projects_db.get(other_project.id)
    assert stored is not None
    assert stored.name == other_project.name


# --- delete_project -------------------------------------------------------------------


@pytest.mark.usefixtures("write_role")
def test_delete_removes_project_and_only_its_stored_files(
    api: TestClient, projects_db: ProjectsDB, s3: S3, file: File, other_file: File
):
    s3.upload(file.key, CONTENT)
    s3.upload(other_file.key, CONTENT)

    response = api.delete(f"/projects/{other_file.project_id}")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert projects_db.get(other_file.project_id) is None
    with pytest.raises(S3ObjectNotFoundError):
        s3.download(other_file.key)
    assert s3.download(file.key) == CONTENT


@pytest.mark.usefixtures("read_role")
def test_delete_is_denied_without_write_role(
    api: TestClient, projects_db: ProjectsDB, other_project_id: uuid.UUID
):
    response = api.delete(f"/projects/{other_project_id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert projects_db.get(other_project_id) is not None


# --- deleted while the request runs ---------------------------------------------------


@pytest.mark.parametrize(
    ("method", "db_method"),
    [("GET", "get"), ("PATCH", "update"), ("DELETE", "delete")],
)
def test_project_deleted_after_access_check_is_not_found(
    api: TestClient,
    projects_db: ProjectsDB,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    db_method: str,
):
    def find_nothing(*args: object, **kwargs: object) -> None: ...

    monkeypatch.setattr(projects_db, db_method, find_nothing)

    response = api.request(method, f"/projects/{project_id}", json={})

    assert response.status_code == status.HTTP_404_NOT_FOUND
