import uuid
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from typing import Any

import polars as pl
import pytest
from pydantic import ValidationError

from data_upload_template.app.exceptions import (
    FileContentMismatchError,
    FileTooLargeError,
    InvalidUploadKeyError,
    UnsupportedUploadError,
)
from data_upload_template.app.uploads import (
    FileClaim,
    check_claim,
    check_content,
    new_upload_key,
    stored_key,
)

CSV = b"name,size\nAda,1\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
MAX_BYTES = 1000
PROJECT_ID = uuid.uuid4()


def _claim(data: bytes, filename: str = "data.csv", **changes: Any) -> FileClaim:
    """Describes a file truthfully, apart from ``changes``."""
    fields = {
        "filename": filename,
        "size_bytes": len(data),
        "content_hash": sha256(data).hexdigest(),
    }
    return FileClaim(**fields | changes)  # pyright: ignore


def _parquet() -> bytes:
    buffer = BytesIO()
    pl.DataFrame({"size": [1]}).write_parquet(buffer)
    return buffer.getvalue()


# --- FileClaim ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"size_bytes": 0},
        {"size_bytes": -1},
        {"filename": ""},
        {"filename": "../data.csv"},
        {"filename": "da\0ta.csv"},
        {"filename": "x" * 252 + ".csv"},
        {"content_hash": None},
        {"content_hash": "a" * 63},
        {"content_hash": "a" * 65},
        {"content_hash": "A" * 64},
        {"content_hash": "g" * 64},
    ],
    ids=str,
)
def test_claim_rejects_invalid_fields(changes: dict[str, Any]):
    with pytest.raises(ValidationError):
        _claim(CSV, **changes)


# --- check_claim ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "content_type", "stored_type"),
    [
        ("data.csv", "text/csv", "text/csv"),
        ("DATA.CSV", "text/csv", "text/csv"),
        ("data.csv", None, "text/csv"),
        ("data.csv", "application/vnd.ms-excel", "text/csv"),
        ("data.json", "application/octet-stream", "application/json"),
    ],
)
def test_check_claim_returns_stored_type(
    filename: str, content_type: str | None, stored_type: str
):
    claim = _claim(CSV, filename, content_type=content_type)

    assert check_claim(claim, max_bytes=MAX_BYTES) == stored_type


def test_check_claim_accepts_largest_size():
    claim = _claim(CSV, size_bytes=MAX_BYTES)

    check_claim(claim, max_bytes=MAX_BYTES)


def test_check_claim_rejects_larger_size():
    claim = _claim(CSV, size_bytes=MAX_BYTES + 1)

    with pytest.raises(FileTooLargeError):
        check_claim(claim, max_bytes=MAX_BYTES)


@pytest.mark.parametrize(
    ("filename", "content_type"),
    [("data.exe", None), ("data", None), ("data.csv", "image/png")],
)
def test_check_claim_rejects_unsupported_file(filename: str, content_type: str | None):
    claim = _claim(CSV, filename, content_type=content_type)

    with pytest.raises(UnsupportedUploadError):
        check_claim(claim, max_bytes=MAX_BYTES)


# --- check_content --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "data"), [("data.csv", CSV), ("data.parquet", _parquet())]
)
def test_check_content_accepts_claimed_content(filename: str, data: bytes):
    check_content(_claim(data, filename), data)


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("data.csv", PNG),
        ("data.csv", b"name\n\xff\xfe\n"),
        ("data.csv", b"a,b\n1,2,3\n"),
        ("data.parquet", CSV),
        ("data.xlsx", PNG),
        ("data.json", CSV),
        ("data.ndjson", CSV),
        ("data.arrow", CSV),
    ],
)
def test_check_content_rejects_other_format(filename: str, data: bytes):
    with pytest.raises(FileContentMismatchError):
        check_content(_claim(data, filename), data)


def test_check_content_rejects_another_size():
    with pytest.raises(FileContentMismatchError):
        check_content(_claim(CSV), CSV + b"Bob,2\n")


def test_check_content_rejects_another_hash():
    same_size = CSV.replace(b"Ada", b"Eve")

    with pytest.raises(FileContentMismatchError):
        check_content(_claim(CSV), same_size)


# --- new_upload_key and stored_key ----------------------------------------------------


def test_upload_key_ends_in_current_time():
    key = new_upload_key(PROJECT_ID, _claim(CSV))

    assert key.startswith(f"uploads/{PROJECT_ID}/")
    _, _, time = key.removesuffix(".csv").rpartition("_")
    created_at = datetime.strptime(time, "%Y%m%dT%H%M%S%z")
    assert abs(datetime.now(UTC) - created_at) < timedelta(seconds=5)


def test_stored_key_moves_upload_to_files():
    claim = _claim(CSV)
    upload_key = new_upload_key(PROJECT_ID, claim)

    key = stored_key(PROJECT_ID, claim, upload_key)

    assert key == upload_key.replace("uploads/", "files/", 1)


ISSUED = new_upload_key(PROJECT_ID, _claim(CSV))


@pytest.mark.parametrize(
    "upload_key",
    [
        "data.csv",
        ISSUED.replace(str(PROJECT_ID), str(uuid.uuid4())),
        ISSUED.replace("uploads/", "files/"),
        ISSUED.replace(".csv", ".json"),
        f"uploads/{PROJECT_ID}/{uuid.uuid4()}.csv",
    ],
)
def test_stored_key_rejects_keys_not_issued_for_the_file(upload_key: str):
    with pytest.raises(InvalidUploadKeyError):
        stored_key(PROJECT_ID, _claim(CSV), upload_key)
