import base64
import json
import uuid
from collections.abc import Generator
from hashlib import sha256
from typing import Any

import pytest
import requests
import sqlalchemy as sa
from fastapi import status
from fastapi.testclient import TestClient
from mypy_boto3_s3 import S3Client

from data_upload_template.app import app
from data_upload_template.app.dependencies import auth, db
from data_upload_template.app.dependencies import s3 as s3_dependencies
from data_upload_template.config import get_settings
from data_upload_template.db import (
    CurrentUser,
    File,
    FileRead,
    FilesDB,
    OrganizationMembersDB,
    OrganizationRole,
    OrganizationsDB,
    User,
    UsersDB,
)
from data_upload_template.s3 import (
    S3,
    S3ObjectChangedError,
    S3ObjectNotFoundError,
    S3Signer,
)
from tests.db._helpers import create_project

CSV = b"name,size\nAda,1\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
MAX_BYTES = 1000

CURRENT_USER = CurrentUser(id="keycloak-id", email="user@example.com")


@pytest.fixture
def user(users_db: UsersDB) -> User:
    """Returns the signed-in user."""
    return users_db.upsert(CURRENT_USER)


@pytest.fixture
def project_id(
    fresh_database: sa.Engine, organizations_db: OrganizationsDB, user: User
) -> uuid.UUID:
    """Returns a project that the signed-in user may write to."""
    organization = organizations_db.create("Acme", admin_id=user.id)
    return create_project(fresh_database, organization)


@pytest.fixture
def api(
    users_db: UsersDB,
    files_db: FilesDB,
    organization_members_db: OrganizationMembersDB,
    s3: S3,
    s3_signer: S3Signer,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient]:
    """Runs the app for the signed-in user, with the mocked S3."""
    monkeypatch.setenv("MAX_UPLOAD_BYTES", str(MAX_BYTES))
    monkeypatch.setenv("KEYCLOAK_JWKS_URL", "http://keycloak.invalid/certs")
    monkeypatch.setenv("EXPECTED_ISSUER", "http://keycloak.invalid")
    get_settings.cache_clear()

    app.dependency_overrides = {
        auth.get_current_user: lambda: CURRENT_USER,
        db.get_users_db: lambda: users_db,
        db.get_organization_members_db: lambda: organization_members_db,
        db.get_files_db: lambda: files_db,
        s3_dependencies.get_s3: lambda: s3,
        s3_dependencies.get_s3_signer: lambda: s3_signer,
    }
    yield TestClient(app)
    app.dependency_overrides = {}
    get_settings.cache_clear()


def _claim(data: bytes, filename: str = "data.csv") -> dict[str, Any]:
    """Describes a file truthfully, as an honest client does."""
    return {
        "filename": filename,
        "size_bytes": len(data),
        "content_hash": sha256(data).hexdigest(),
    }


def _request_form(
    api: TestClient, project_id: uuid.UUID, claim: dict[str, Any]
) -> requests.Response:
    return api.post(f"/projects/{project_id}/url/upload", json=claim)  # pyright: ignore[reportReturnType]


def _complete(
    api: TestClient, project_id: uuid.UUID, claim: dict[str, Any], key: str
) -> requests.Response:
    return api.post(  # pyright: ignore[reportReturnType]
        f"/projects/{project_id}/upload/complete", json=claim | {"key": key}
    )


def _upload(
    api: TestClient, project_id: uuid.UUID, claim: dict[str, Any], data: bytes
) -> str:
    """Uploads data with a form requested for ``claim``; returns the upload's key."""
    form = _request_form(api, project_id, claim).json()
    response = requests.post(form["url"], data=form["fields"], files={"file": data})
    assert response.status_code == status.HTTP_204_NO_CONTENT
    return form["fields"]["key"]


def _store_file(files_db: FilesDB, s3: S3, project_id: uuid.UUID) -> File:
    """Stores and records a file without going through the endpoints."""
    key = f"files/{project_id}/data.csv"
    s3.upload(key, CSV)
    return files_db.create(
        project_id,
        key=key,
        size_bytes=len(CSV),
        content_hash=sha256(CSV).hexdigest(),
    )


# --- get_upload_url -------------------------------------------------------------------


def test_upload_url_returns_form_for_the_claim(api: TestClient, project_id: uuid.UUID):
    response = _request_form(api, project_id, _claim(CSV))

    assert response.status_code == status.HTTP_200_OK
    fields = response.json()["fields"]
    assert fields["key"].startswith(f"uploads/{project_id}/")
    assert fields["Content-Type"] == "text/csv"
    # moto does not enforce the policy, so only check that it is signed.
    policy = json.loads(base64.b64decode(fields["policy"]))
    assert ["content-length-range", len(CSV), len(CSV)] in policy["conditions"]
    checksum = base64.b64encode(sha256(CSV).digest()).decode()
    assert {"x-amz-checksum-sha256": checksum} in policy["conditions"]


def test_upload_url_rejects_invalid_claim(api: TestClient, project_id: uuid.UUID):
    claim = _claim(CSV) | {"size_bytes": MAX_BYTES + 1}

    response = _request_form(api, project_id, claim)

    assert response.status_code == status.HTTP_413_CONTENT_TOO_LARGE


@pytest.mark.parametrize("endpoint", ["url/upload", "upload/complete"])
def test_uploading_needs_write_access(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    organizations_db: OrganizationsDB,
    fresh_database: sa.Engine,
    user: User,
    endpoint: str,
):
    organization = organizations_db.create("Read only")
    organization_members_db.add_member(
        user_id=user.id, organization_id=organization.id, role=OrganizationRole.READ
    )
    project_id = create_project(fresh_database, organization)

    response = api.post(
        f"/projects/{project_id}/{endpoint}", json=_claim(CSV) | {"key": "any"}
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- complete_upload ------------------------------------------------------------------


def test_complete_registers_file(
    api: TestClient,
    files_db: FilesDB,
    s3: S3,
    s3_client: S3Client,
    project_id: uuid.UUID,
):
    claim = _claim(CSV)
    upload_key = _upload(api, project_id, claim, CSV)

    response = _complete(api, project_id, claim, upload_key)

    assert response.status_code == status.HTTP_201_CREATED
    file = files_db.get(uuid.UUID(response.json()["id"]))
    assert file is not None
    assert FileRead(**response.json()) == FileRead.model_validate(file)
    assert file.project_id == project_id
    assert file.filename == claim["filename"]
    assert file.size_bytes == claim["size_bytes"]
    assert file.content_hash == claim["content_hash"]
    assert file.content_type == "text/csv"
    assert s3.download(file.key) == CSV
    stored = s3_client.get_object(Bucket=s3.bucket, Key=file.key)
    assert stored["ContentType"] == "text/csv"
    with pytest.raises(S3ObjectNotFoundError):
        s3.download(upload_key)


def test_complete_rejects_and_deletes_other_content(
    api: TestClient, files_db: FilesDB, s3: S3, project_id: uuid.UUID
):
    claim = _claim(PNG)
    key = _upload(api, project_id, claim, PNG)

    response = _complete(api, project_id, claim, key)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"] == "FileContentMismatchError"
    assert files_db.list_project(project_id).total == 0
    with pytest.raises(S3ObjectNotFoundError):
        s3.download(key)


def test_complete_rejects_another_size(api: TestClient, project_id: uuid.UUID):
    claim = _claim(CSV)
    key = _upload(api, project_id, claim, CSV + b"Bob,2\n")

    response = _complete(api, project_id, claim, key)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"] == "FileContentMismatchError"


def test_complete_before_upload(api: TestClient, project_id: uuid.UUID):
    claim = _claim(CSV)
    key = _request_form(api, project_id, claim).json()["fields"]["key"]

    response = _complete(api, project_id, claim, key)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"] == "UploadNotFoundError"


def test_complete_rejects_key_not_issued_for_the_file(
    api: TestClient, s3: S3, project_id: uuid.UUID
):
    key = f"files/{project_id}/data.csv"
    s3.upload(key, CSV)

    response = _complete(api, project_id, _claim(CSV), key)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"] == "InvalidUploadKeyError"
    assert s3.download(key) == CSV


def test_complete_rejects_second_registration(
    api: TestClient, files_db: FilesDB, project_id: uuid.UUID
):
    claim = _claim(CSV)
    form = _request_form(api, project_id, claim).json()
    key = form["fields"]["key"]
    requests.post(form["url"], data=form["fields"], files={"file": CSV})
    _complete(api, project_id, claim, key)

    requests.post(form["url"], data=form["fields"], files={"file": CSV})
    response = _complete(api, project_id, claim, key)

    assert response.status_code == status.HTTP_409_CONFLICT
    assert files_db.list_project(project_id).total == 1


def test_failed_copy_leaves_no_record(
    api: TestClient,
    files_db: FilesDB,
    s3: S3,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
):
    claim = _claim(CSV)
    key = _upload(api, project_id, claim, CSV)

    def fail(*args: object, **kwargs: object) -> None:
        raise ConnectionError("storage is down")

    monkeypatch.setattr(s3, "copy", fail)
    with pytest.raises(ConnectionError):
        _complete(api, project_id, claim, key)

    assert files_db.list_project(project_id).total == 0
    assert s3.download(key) == CSV


@pytest.mark.parametrize("step", ["download", "copy"])
def test_upload_changed_during_check_is_not_registered(
    api: TestClient,
    files_db: FilesDB,
    s3: S3,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
):
    claim = _claim(CSV)
    key = _upload(api, project_id, claim, CSV)

    def fail(*args: object, **kwargs: object) -> None:
        raise S3ObjectChangedError(key)

    monkeypatch.setattr(s3, step, fail)
    response = _complete(api, project_id, claim, key)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"] == "FileContentMismatchError"
    assert files_db.list_project(project_id).total == 0


# --- get_download_url -----------------------------------------------------------------


def test_download_url_for_member(
    api: TestClient,
    files_db: FilesDB,
    organization_members_db: OrganizationMembersDB,
    organizations_db: OrganizationsDB,
    fresh_database: sa.Engine,
    s3: S3,
    user: User,
):
    organization = organizations_db.create("Read only")
    organization_members_db.add_member(
        user_id=user.id, organization_id=organization.id, role=OrganizationRole.READ
    )
    file = _store_file(files_db, s3, create_project(fresh_database, organization))

    response = api.get(f"/files/{file.id}/url/download")

    assert response.status_code == status.HTTP_200_OK
    assert requests.get(response.json()["url"]).content == CSV


def test_download_url_denied_outside_organization(
    api: TestClient,
    files_db: FilesDB,
    organizations_db: OrganizationsDB,
    fresh_database: sa.Engine,
    s3: S3,
):
    organization = organizations_db.create("Other")
    file = _store_file(files_db, s3, create_project(fresh_database, organization))

    assert (
        api.get(f"/files/{file.id}/url/download").status_code
        == status.HTTP_403_FORBIDDEN
    )


def test_download_url_for_nonexistent_file(api: TestClient):
    # Not 404, which would reveal which files exist.
    assert (
        api.get(f"/files/{uuid.uuid4()}/url/download").status_code
        == status.HTTP_403_FORBIDDEN
    )
