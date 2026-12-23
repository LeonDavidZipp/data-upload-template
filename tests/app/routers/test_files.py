import base64
import json
import uuid
from hashlib import sha256
from typing import Any

import pytest
import requests
from fastapi import status
from fastapi.testclient import TestClient
from mypy_boto3_s3 import S3Client

from data_upload_template.db import (
    File,
    FileRead,
    FilesDB,
    OrganizationMembersDB,
    OrganizationRole,
)
from data_upload_template.s3 import S3, S3ObjectChangedError, S3ObjectNotFoundError

CSV = b"name,size\nAda,1\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
MAX_BYTES = 1000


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


def _store_file(
    files_db: FilesDB, s3: S3, project_id: uuid.UUID, name: str = "data.csv"
) -> File:
    """Stores and records a file without going through the endpoints."""
    key = f"files/{project_id}/{name}"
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
    user_id: uuid.UUID,
    other_organization_id: uuid.UUID,
    other_project_id: uuid.UUID,
    endpoint: str,
):
    organization_members_db.add_member(
        user_id=user_id,
        organization_id=other_organization_id,
        role=OrganizationRole.READ,
    )

    response = api.post(
        f"/projects/{other_project_id}/{endpoint}", json=_claim(CSV) | {"key": "any"}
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
    s3: S3,
    user_id: uuid.UUID,
    other_organization_id: uuid.UUID,
    other_project_id: uuid.UUID,
):
    organization_members_db.add_member(
        user_id=user_id,
        organization_id=other_organization_id,
        role=OrganizationRole.READ,
    )
    file = _store_file(files_db, s3, other_project_id)

    response = api.get(f"/files/{file.id}/url/download")

    assert response.status_code == status.HTTP_200_OK
    assert requests.get(response.json()["url"]).content == CSV


def test_download_url_denied_outside_organization(
    api: TestClient,
    files_db: FilesDB,
    s3: S3,
    other_project_id: uuid.UUID,
):
    file = _store_file(files_db, s3, other_project_id)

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


# --- list_files -----------------------------------------------------------------------


@pytest.mark.usefixtures("read_role", "file")
def test_list_returns_only_files_of_the_project(api: TestClient, other_file: File):
    response = api.get(f"/projects/{other_file.project_id}/files")

    assert response.status_code == status.HTTP_200_OK
    assert [FileRead(**listed) for listed in response.json()] == [
        FileRead.model_validate(other_file)
    ]


def test_list_pages_newest_first(
    api: TestClient, files_db: FilesDB, project_id: uuid.UUID
):
    for name in "ABC":
        files_db.create(
            project_id,
            key=name,
            size_bytes=len(CSV),
            content_hash=sha256(CSV).hexdigest(),
            filename=name,
        )

    response = api.get(
        f"/projects/{project_id}/files", params={"limit": 2, "offset": 1}
    )

    assert [listed["filename"] for listed in response.json()] == ["B", "A"]


def test_list_is_denied_outside_organization(
    api: TestClient, other_project_id: uuid.UUID
):
    response = api.get(f"/projects/{other_project_id}/files")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- get_file -------------------------------------------------------------------------


@pytest.mark.usefixtures("read_role")
def test_get_returns_file(api: TestClient, other_file: File):
    response = api.get(f"/files/{other_file.id}")

    assert response.status_code == status.HTTP_200_OK
    assert FileRead(**response.json()) == FileRead.model_validate(other_file)


def test_get_is_denied_outside_organization(api: TestClient, other_file: File):
    response = api.get(f"/files/{other_file.id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- delete_file ----------------------------------------------------------------------


@pytest.mark.usefixtures("write_role")
def test_delete_removes_record_and_content(
    api: TestClient, files_db: FilesDB, s3: S3, other_project_id: uuid.UUID
):
    file = _store_file(files_db, s3, other_project_id)

    response = api.delete(f"/files/{file.id}")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert files_db.get(file.id) is None
    with pytest.raises(S3ObjectNotFoundError):
        s3.download(file.key)


@pytest.mark.usefixtures("read_role")
def test_delete_is_denied_without_write_role(
    api: TestClient, files_db: FilesDB, s3: S3, other_project_id: uuid.UUID
):
    file = _store_file(files_db, s3, other_project_id)

    response = api.delete(f"/files/{file.id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert files_db.get(file.id) is not None
    assert s3.download(file.key) == CSV


# --- delete_files ---------------------------------------------------------------------


@pytest.mark.usefixtures("write_role")
def test_delete_many_removes_records_and_content(
    api: TestClient, files_db: FilesDB, s3: S3, other_project_id: uuid.UUID
):
    files = [
        _store_file(files_db, s3, other_project_id, name)
        for name in ("a.csv", "b.csv", "kept.csv")
    ]
    ids = [str(file.id) for file in files]

    response = api.post(
        f"/projects/{other_project_id}/files/delete", json={"file_ids": ids[:2]}
    )

    assert response.status_code == status.HTTP_200_OK
    assert set(response.json()) == set(ids[:2])
    [kept] = files_db.list_project(other_project_id).items
    assert str(kept.id) == ids[2]
    assert s3.download(kept.key) == CSV
    for file in files[:2]:
        with pytest.raises(S3ObjectNotFoundError):
            s3.download(file.key)


def test_delete_many_ignores_files_of_other_projects(
    api: TestClient,
    files_db: FilesDB,
    s3: S3,
    project_id: uuid.UUID,
    other_project_id: uuid.UUID,
):
    file = _store_file(files_db, s3, other_project_id)

    response = api.post(
        f"/projects/{project_id}/files/delete", json={"file_ids": [str(file.id)]}
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == []
    assert files_db.get(file.id) is not None
    assert s3.download(file.key) == CSV


@pytest.mark.usefixtures("read_role")
def test_delete_many_is_denied_without_write_role(
    api: TestClient, files_db: FilesDB, other_file: File
):
    response = api.post(
        f"/projects/{other_file.project_id}/files/delete",
        json={"file_ids": [str(other_file.id)]},
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert files_db.get(other_file.id) is not None


@pytest.mark.parametrize("count", [0, 1001])
def test_delete_many_limits_number_of_files(
    api: TestClient, project_id: uuid.UUID, count: int
):
    ids = [str(uuid.uuid4()) for _ in range(count)]

    response = api.post(f"/projects/{project_id}/files/delete", json={"file_ids": ids})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
