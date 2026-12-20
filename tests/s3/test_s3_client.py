import pytest
from botocore.stub import Stubber
from mypy_boto3_s3 import S3Client

from data_upload_template.s3 import S3, S3ObjectChangedError, S3ObjectNotFoundError

# The fixtures s3_client and s3 come from tests/conftest.py.

SOURCE = "uploads/a.csv"
TARGET = "files/a.csv"
DATA = b"x,y\n1,2\n"


def test_get_info_changes_with_content(s3: S3):
    s3.upload(SOURCE, DATA)
    before = s3.get_info(SOURCE)

    s3.upload(SOURCE, DATA[::-1])
    after = s3.get_info(SOURCE)

    assert before.size_bytes == after.size_bytes == len(DATA)
    assert before.etag != after.etag


def test_get_info_of_missing_object_raises(s3: S3):
    with pytest.raises(S3ObjectNotFoundError):
        s3.get_info(SOURCE)


def test_download_with_etag(s3: S3):
    s3.upload(SOURCE, DATA)
    etag = s3.get_info(SOURCE).etag

    assert s3.download(SOURCE, etag=etag) == DATA

    s3.upload(SOURCE, b"changed")
    with pytest.raises(S3ObjectChangedError):
        s3.download(SOURCE, etag=etag)


def test_copy_keeps_content_and_type(s3: S3, s3_client: S3Client):
    content_type = "text/csv"
    s3.upload(SOURCE, DATA, content_type=content_type)

    s3.copy(SOURCE, TARGET, etag=s3.get_info(SOURCE).etag)

    stored = s3_client.get_object(Bucket=s3.bucket, Key=TARGET)
    assert stored["Body"].read() == DATA
    assert stored["ContentType"] == content_type
    assert s3.download(SOURCE) == DATA


def test_copy_of_missing_object_raises(s3: S3):
    with pytest.raises(S3ObjectNotFoundError):
        s3.copy(SOURCE, TARGET, etag="any")


def test_copy_of_changed_object_raises(s3: S3, s3_client: S3Client):
    etag = "old"
    request = {
        "Bucket": s3.bucket,
        "Key": TARGET,
        "CopySource": {"Bucket": s3.bucket, "Key": SOURCE},
        "CopySourceIfMatch": etag,
    }

    # moto ignores the etag when copying, so answer as S3 does.
    with Stubber(s3_client) as stubber:
        stubber.add_client_error(
            "copy_object", "PreconditionFailed", expected_params=request
        )
        with pytest.raises(S3ObjectChangedError):
            s3.copy(SOURCE, TARGET, etag=etag)
