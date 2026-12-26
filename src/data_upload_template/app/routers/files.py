import uuid

import structlog
from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from ...config import get_settings
from ...db import File, FileRead
from ...s3 import PresignedUpload, S3ObjectChangedError, S3ObjectNotFoundError
from ..dependencies import (
    FileAccessDep,
    FilesDBDep,
    FileWriteDep,
    ProjectAccessDep,
    ProjectWriteDep,
    S3Dep,
    S3SignerDep,
)
from ..exceptions import (
    FileAlreadyRegisteredError,
    FileContentMismatchError,
    FileNotFoundError,
    UploadNotFoundError,
)
from ..uploads import FileClaim, check_claim, check_content, new_upload_key, stored_key
from ._shared import Limit, Offset

file_router = APIRouter()
logger = structlog.stdlib.get_logger(__name__)


@file_router.post("/projects/{project_id}/url/upload")
def get_upload_url(
    project_id: uuid.UUID,
    body: FileClaim,
    signer: S3SignerDep,
    _: ProjectWriteDep,
) -> PresignedUpload:
    """Checks what the client says about a file and returns a form to upload it.

    S3 only accepts a file of exactly the stated size, and on AWS the stated hash.
    After uploading, register the file with :func:`complete_upload`, using the
    form's ``key`` field.
    """
    content_type = check_claim(body, max_bytes=get_settings().max_upload_bytes)
    key = new_upload_key(project_id, body)
    logger.info(
        "upload started",
        project_id=str(project_id),
        key=key,
        size_bytes=body.size_bytes,
        content_type=content_type,
    )
    return signer.presign_upload_url(
        key,
        content_type=content_type,
        size_bytes=body.size_bytes,
        content_hash=body.content_hash,
    )


class CompleteUploadRequest(FileClaim):
    key: str


@file_router.post(
    "/projects/{project_id}/upload/complete",
    status_code=201,
    response_model=FileRead,
)
def complete_upload(
    project_id: uuid.UUID,
    body: CompleteUploadRequest,
    files_db: FilesDBDep,
    s3: S3Dep,
    _: ProjectWriteDep,
) -> File:
    """Registers an uploaded file, if its content is what the client says.

    An upload that fails the check is deleted from S3.
    """
    content_type = check_claim(body, max_bytes=get_settings().max_upload_bytes)
    key = stored_key(project_id, body, body.key)
    try:
        info = s3.get_info(body.key)
        if info.size_bytes != body.size_bytes:
            raise FileContentMismatchError(
                f"file is {info.size_bytes} bytes, not {body.size_bytes}"
            )
        check_content(body, s3.download(body.key, etag=info.etag))
    except S3ObjectNotFoundError as exc:
        raise UploadNotFoundError(body.key) from exc
    except S3ObjectChangedError as exc:
        raise FileContentMismatchError("upload changed while being checked") from exc
    except FileContentMismatchError:
        s3.delete(body.key)
        raise

    try:
        file = files_db.create(
            project_id,
            key=key,
            size_bytes=body.size_bytes,
            content_hash=body.content_hash,
            filename=body.filename,
            content_type=content_type,
        )
    except IntegrityError as exc:
        raise FileAlreadyRegisteredError from exc
    try:
        s3.copy(body.key, key, etag=info.etag)
    except Exception as exc:
        files_db.delete(file.id)
        if isinstance(exc, S3ObjectChangedError):
            raise FileContentMismatchError(
                "upload changed while being checked"
            ) from exc
        raise
    s3.delete(body.key)
    logger.info(
        "file registered",
        project_id=str(project_id),
        file_id=str(file.id),
        size_bytes=file.size_bytes,
    )
    return file


class GetDownloadUrlResponse(BaseModel):
    url: str


@file_router.get("/files/{file_id}/url/download")
def get_download_url(
    file_id: uuid.UUID,
    files_db: FilesDBDep,
    signer: S3SignerDep,
    _: FileAccessDep,
) -> GetDownloadUrlResponse:
    """Returns a link to download a file, for members of its organization.

    Anyone holding the link can use it until it expires.
    """
    file = files_db.get(file_id)
    if file is None:
        raise FileNotFoundError(file_id)
    url = signer.presign_download_url(file.key)
    return GetDownloadUrlResponse(url=url)


@file_router.get("/projects/{project_id}/files")
def list_files(
    project_id: uuid.UUID,
    files_db: FilesDBDep,
    _: ProjectAccessDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[FileRead]:
    """Lists a project's files, newest first, for members of its organization."""
    files = files_db.list_project(project_id, limit=limit, offset=offset)
    return [FileRead.model_validate(file) for file in files.items]


@file_router.get("/files/{file_id}")
def get_file(file_id: uuid.UUID, files_db: FilesDBDep, _: FileAccessDep) -> FileRead:
    """Returns what is known about one file, for members of its organization."""
    file = files_db.get(file_id)
    if file is None:
        raise FileNotFoundError(file_id)
    return FileRead.model_validate(file)


@file_router.delete("/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_file(
    file_id: uuid.UUID, files_db: FilesDBDep, s3: S3Dep, _: FileWriteDep
) -> None:
    """Deletes a file; needs the write or admin role.

    The record goes first: if removing the content from S3 then fails, the request
    errors but leaves only an unreferenced object, never a record without content.
    """
    file = files_db.get(file_id)
    if file is None or not files_db.delete(file_id):
        raise FileNotFoundError(file_id)
    s3.delete(file.key)


class DeleteFilesRequest(BaseModel):
    """Body of a delete-files request."""

    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)


@file_router.post("/projects/{project_id}/files/delete")
def delete_files(
    project_id: uuid.UUID,
    body: DeleteFilesRequest,
    files_db: FilesDBDep,
    s3: S3Dep,
    _: ProjectWriteDep,
) -> list[uuid.UUID]:
    """Deletes several files of a project; needs the write or admin role.

    Returns the ids of the deleted files. Ids that do not exist or belong to another
    project are left out, so repeating a request does no harm. This is a POST because
    many clients and proxies drop the body of a DELETE.

    As in :func:`delete_file`, the records go first.
    """
    keys = files_db.delete_many(project_id, body.file_ids)
    if keys:
        s3.delete_many(keys.values())
    logger.info(
        "files deleted",
        project_id=str(project_id),
        requested=len(body.file_ids),
        deleted=len(keys),
    )
    return list(keys)
