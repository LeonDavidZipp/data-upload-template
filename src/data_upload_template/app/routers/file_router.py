import uuid

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from ...config import get_settings
from ...db import File, FileRead
from ...s3 import PresignedUpload, S3ObjectChangedError, S3ObjectNotFoundError
from ..dependencies import FilesDBDep, S3Dep, S3SignerDep
from ..dependencies.auth import FileAccessDep, ProjectWriteDep
from ..exceptions import (
    FileAlreadyRegisteredError,
    FileContentMismatchError,
    FileNotFoundError,
    UploadNotFoundError,
)
from ..uploads import FileClaim, check_claim, check_content, new_upload_key, stored_key

file_router = APIRouter()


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
    return signer.presign_upload_url(
        new_upload_key(project_id, body),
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
    return file


class UploadFileRequest(BaseModel): ...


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
    if file is None:  # Deleted since the access check.
        raise FileNotFoundError(file_id)
    url = signer.presign_download_url(file.key)
    return GetDownloadUrlResponse(url=url)
