"""Checks on files that browsers upload directly to S3.

An upload is checked twice. Before it starts, :func:`check_claim` looks at what
the client says about the file. Once it is in S3, :func:`check_content` looks at
the file itself, because until then nothing proves that the client told the truth.

Uploads land under ``uploads/`` and are copied to ``files/`` once checked. The
upload form keeps working until it expires, so whoever holds it can still replace
the object under ``uploads/``, but never the checked copy.
"""

import re
import uuid
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import PurePath
from typing import Annotated

import structlog
from fastapi import UploadFile
from polars.exceptions import PanicException
from pydantic import BaseModel, Field

from ..db import Filename, Sha256
from ..scanning import scan_file
from .exceptions import (
    FileContentMismatchError,
    FileTooLargeError,
    InvalidUploadKeyError,
    UnsupportedUploadError,
)

logger = structlog.stdlib.get_logger(__name__)

_CONTENT_TYPES = {
    ".csv": ("text/csv", "application/csv", "application/vnd.ms-excel", "text/plain"),
    ".tsv": ("text/tab-separated-values", "text/plain"),
    ".parquet": ("application/vnd.apache.parquet", "application/x-parquet"),
    ".arrow": ("application/vnd.apache.arrow.file",),
    ".feather": ("application/vnd.apache.arrow.file",),
    ".ipc": ("application/vnd.apache.arrow.file",),
    ".ndjson": ("application/x-ndjson", "application/json"),
    ".jsonl": ("application/x-ndjson", "application/jsonl", "application/json"),
    ".json": ("application/json",),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",),
    ".xls": ("application/vnd.ms-excel",),
}
_UNKNOWN_CONTENT_TYPES = (None, "", "application/octet-stream")


class FileClaim(BaseModel):
    """What the client says about a file. Nothing here is proven yet.

    Attributes:
        filename: The file's name, without a path.
        size_bytes: The file's size in bytes.
        content_hash: The SHA-256 of the file's content, as 64 lowercase hex
            characters.
        content_type: The file's media type, if the browser knows it.
    """

    filename: Annotated[Filename, Field(pattern=r"^[^\x00-\x1f\x7f/\\]+$")]
    size_bytes: int = Field(gt=0)
    content_hash: Sha256
    content_type: str | None = None

    @property
    def extension(self) -> str:
        """The filename's extension in lower case, such as ``".csv"``."""
        return PurePath(self.filename).suffix.lower()


def check_claim(claim: FileClaim, *, max_bytes: int) -> str:
    """Checks whether a file may be uploaded, going by what the client says.

    Args:
        claim: What the client says about the file.
        max_bytes: The largest size accepted.

    Returns:
        The content type to store the file with.

    Raises:
        FileTooLargeError: If the file is too large.
        UnsupportedUploadError: If the extension is not supported, or the content
            type does not belong to it.
    """
    if claim.size_bytes > max_bytes:
        raise FileTooLargeError(claim.size_bytes, max_bytes)
    accepted = _CONTENT_TYPES.get(claim.extension)
    if accepted is None:
        raise UnsupportedUploadError(claim.filename, claim.content_type)
    if claim.content_type not in (*accepted, *_UNKNOWN_CONTENT_TYPES):
        raise UnsupportedUploadError(claim.filename, claim.content_type)
    return accepted[0]


def check_content(claim: FileClaim, data: bytes) -> None:
    """Checks that a file's content is what the client said, by reading all of it.

    Args:
        claim: What the client says about the file.
        data: The file's content.

    Raises:
        FileContentMismatchError: If the size or the hash differs, or the content
            cannot be read as the format that the filename's extension names.
    """
    if len(data) != claim.size_bytes:
        raise FileContentMismatchError(
            f"file is {len(data)} bytes, not {claim.size_bytes}"
        )
    content_hash = sha256(data).hexdigest()
    if content_hash != claim.content_hash:
        raise FileContentMismatchError(
            f"file has SHA-256 {content_hash}, not {claim.content_hash}"
        )
    try:
        if claim.extension in {".csv", ".tsv"}:
            _check_text(data)
        scan_file(UploadFile(BytesIO(data), filename=claim.filename)).collect()
    except (Exception, PanicException) as exc:
        logger.info("upload unreadable", extension=claim.extension, reason=str(exc))
        raise FileContentMismatchError(
            f"content is not a readable {claim.extension} file"
        ) from exc


def new_upload_key(project_id: uuid.UUID, claim: FileClaim) -> str:
    """Returns a new, unused key for a project's upload.

    It ends in the current UTC time, such as ``<uuid>_20260131T235959Z.csv``.
    """
    now = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"uploads/{project_id}/{uuid.uuid4()}_{now}{claim.extension}"


def stored_key(project_id: uuid.UUID, claim: FileClaim, upload_key: str) -> str:
    """Returns the key an upload is kept under once it is checked.

    Raises:
        InvalidUploadKeyError: If ``upload_key`` was not issued for this project
            and kind of file.
    """
    prefix, extension = re.escape(f"uploads/{project_id}/"), re.escape(claim.extension)
    name = r"[0-9a-f-]{36}_[0-9]{8}T[0-9]{6}Z"
    if not re.fullmatch(prefix + name + extension, upload_key):
        raise InvalidUploadKeyError(upload_key)
    return upload_key.replace("uploads/", "files/", 1)


def _check_text(data: bytes) -> None:
    """Raises ``ValueError`` for binary data, which can pass as a one-column CSV."""
    if b"\0" in data:
        raise ValueError("text file contains null bytes")
    data.decode("utf-8")
