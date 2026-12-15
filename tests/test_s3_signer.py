import base64
import json
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
import requests
from botocore.config import Config
from moto import mock_aws
from mypy_boto3_s3 import S3Client

from data_upload_template.s3 import PresignedUpload, S3Signer

BUCKET = "signer-test"


@pytest.fixture
def client() -> Generator[S3Client]:
    """A client for a mocked S3 that contains an empty test bucket."""
    with mock_aws():
        client: S3Client = boto3.client(  # pyright: ignore[reportUnknownMemberType]
            "s3",
            region_name="us-east-1",
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
            config=Config(signature_version="s3v4"),
        )
        client.create_bucket(Bucket=BUCKET)
        yield client


@pytest.fixture
def signer(client: S3Client) -> S3Signer:
    return S3Signer(client, BUCKET)


def policy(form: PresignedUpload) -> dict[str, Any]:
    """Decodes the rules S3 checks an upload against."""
    return json.loads(base64.b64decode(form.fields["policy"]))


def post(form: PresignedUpload, data: bytes) -> requests.Response:
    """Uploads data with a form, as a browser would."""
    return requests.post(form.url, data=form.fields, files={"file": ("f", data)})


# --- presign_upload_url ---------------------------------------------------------------


def test_upload_form_targets_the_bucket_and_key(signer: S3Signer) -> None:
    form = signer.presign_upload_url("uploads/a.csv")

    assert BUCKET in form.url
    assert form.fields["key"] == "uploads/a.csv"
    assert {"bucket": BUCKET} in policy(form)["conditions"]
    assert {"key": "uploads/a.csv"} in policy(form)["conditions"]


def test_upload_form_uses_signature_v4(signer: S3Signer) -> None:
    form = signer.presign_upload_url("a.csv")
    assert form.fields["x-amz-algorithm"] == "AWS4-HMAC-SHA256"
    assert "AWSAccessKeyId" not in form.fields


def test_upload_form_without_limits(signer: S3Signer) -> None:
    form = signer.presign_upload_url("a.csv")
    conditions = policy(form)["conditions"]

    assert "Content-Type" not in form.fields
    assert not any("Content-Type" in c for c in conditions if isinstance(c, dict))
    assert not any(isinstance(c, list) for c in conditions)


def test_upload_form_limits_content_type(signer: S3Signer) -> None:
    form = signer.presign_upload_url("a.csv", content_type="text/csv")
    assert form.fields["Content-Type"] == "text/csv"
    assert {"Content-Type": "text/csv"} in policy(form)["conditions"]


def test_upload_form_limits_size(signer: S3Signer) -> None:
    form = signer.presign_upload_url("a.csv", max_size_bytes=1024)
    assert ["content-length-range", 0, 1024] in policy(form)["conditions"]


@pytest.mark.parametrize("seconds", [60, 3600])
def test_upload_form_expires(signer: S3Signer, seconds: int) -> None:
    form = signer.presign_upload_url("a.csv", expiration_seconds=seconds)
    expiration = datetime.fromisoformat(policy(form)["expiration"])
    expected = datetime.now(UTC) + timedelta(seconds=seconds)
    assert abs(expiration - expected) < timedelta(seconds=5)


def test_upload_form_uploads(signer: S3Signer, client: S3Client) -> None:
    form = signer.presign_upload_url("a.csv", content_type="text/csv")

    assert post(form, b"x,y\n1,2\n").status_code == 204
    stored = client.get_object(Bucket=BUCKET, Key="a.csv")
    assert stored["Body"].read() == b"x,y\n1,2\n"
    assert stored["ContentType"] == "text/csv"


# --- presign_download_url -------------------------------------------------------------


def test_download_link_targets_the_object(signer: S3Signer) -> None:
    url = urlparse(signer.presign_download_url("uploads/a.csv"))
    assert BUCKET in url.netloc + url.path
    assert url.path.endswith("/uploads/a.csv")


@pytest.mark.parametrize("seconds", [60, 3600])
def test_download_link_expires(signer: S3Signer, seconds: int) -> None:
    url = signer.presign_download_url("a.csv", expiration_seconds=seconds)
    query = parse_qs(urlparse(url).query)

    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Expires"] == [str(seconds)]


def test_download_link_downloads(signer: S3Signer, client: S3Client) -> None:
    client.put_object(Bucket=BUCKET, Key="a.csv", Body=b"x,y\n1,2\n")
    response = requests.get(signer.presign_download_url("a.csv"))

    assert response.status_code == 200
    assert response.content == b"x,y\n1,2\n"


def test_download_link_for_missing_object(signer: S3Signer) -> None:
    url = signer.presign_download_url("missing.csv")
    assert requests.get(url).status_code == 404
