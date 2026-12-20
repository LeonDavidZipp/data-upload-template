import base64
import json
from collections.abc import Callable, Generator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
import requests
from botocore.config import Config
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from moto import mock_aws
from mypy_boto3_s3 import S3Client

from data_upload_template.s3 import PresignedUpload, S3Signer

BUCKET = "signer-test"
CLIENT_ARGS: dict[str, Any] = {
    "service_name": "s3",
    "region_name": "us-east-1",
    "aws_access_key_id": "testing",
    "aws_secret_access_key": "testing",
    "config": Config(signature_version="s3v4"),
}


@pytest.fixture
def client() -> Generator[S3Client]:
    """A client for a mocked S3 that contains an empty test bucket."""
    with mock_aws():
        # Pylance gives up on boto3.client's many overloads, so cast instead.
        client = cast(
            S3Client,
            boto3.client(**CLIENT_ARGS),  # pyright: ignore[reportUnknownMemberType, reportCallIssue]
        )
        client.create_bucket(Bucket=BUCKET)
        yield client


@pytest.fixture
def signer(client: S3Client) -> S3Signer:
    return S3Signer(client, BUCKET)


def policy(form: PresignedUpload) -> dict[str, Any]:
    """Decodes the rules S3 checks an upload against."""
    return json.loads(base64.b64decode(form.fields["policy"]))


# Any valid object key: up to 1024 bytes of UTF-8 text. Control characters are
# left out, as S3 advises against them and HTTP cannot carry all of them.
# Characters with a special meaning in URLs are drawn as often as all others
# together, as random Unicode would rarely contain them.
keys = st.text(
    st.one_of(
        st.sampled_from(" +%/?#&=;:@!$'()*,[]~^`{}|<>\\\""),
        st.characters(exclude_categories=["Cc", "Cs"]),
    ),
    min_size=1,
    max_size=100,
).filter(lambda key: len(key.encode()) <= 1024)

TRICKY_KEYS = [
    "a+b",
    "a b",
    "a%2Bb",
    "/leading/slash",
    "trailing/",
    "a//b",
    " padded ",
    "?query=1#fragment",
    "Größe/äöü ß.csv",
]

DOT_SEGMENT_KEYS = ["../up", "a/./b", "a/../b", "..", "x/.."]


def has_dot_segment(key: str) -> bool:
    return any(segment in {".", ".."} for segment in key.split("/"))


def with_examples(
    keys: list[str],
) -> Callable[[Callable[..., None]], Callable[..., None]]:
    """Adds each key to a test as an explicit example, tried on every run."""

    def decorate(test: Callable[..., None]) -> Callable[..., None]:
        for key in keys:
            test = example(key=key, data=b"x")(test)
        return test

    return decorate


# The fixtures hold a mocked bucket that every generated example may share.
shared_bucket = settings(suppress_health_check=[HealthCheck.function_scoped_fixture])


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


@shared_bucket
@with_examples(TRICKY_KEYS + DOT_SEGMENT_KEYS)
@given(key=keys, data=st.binary(max_size=1000))
def test_any_key_uploads(
    signer: S3Signer, client: S3Client, key: str, data: bytes
) -> None:
    form = signer.presign_upload_url(key)
    assert form.fields["key"] == key
    assert {"key": key} in policy(form)["conditions"]

    assert post(form, data).status_code == 204
    assert client.get_object(Bucket=BUCKET, Key=key)["Body"].read() == data


@shared_bucket
@given(
    content_type=st.from_regex(r"[a-z]+/[a-z0-9.+-]+", fullmatch=True),
    max_size_bytes=st.integers(0, 5 * 1024**3),
    seconds=st.integers(1, 7 * 24 * 3600),
)
def test_any_limits_are_signed_unchanged(
    signer: S3Signer, content_type: str, max_size_bytes: int, seconds: int
) -> None:
    form = signer.presign_upload_url(
        "a.csv",
        content_type=content_type,
        max_size_bytes=max_size_bytes,
        expiration_seconds=seconds,
    )
    signed = policy(form)
    expiration = datetime.fromisoformat(signed["expiration"])
    expected = datetime.now(UTC) + timedelta(seconds=seconds)

    assert form.fields["Content-Type"] == content_type
    assert {"Content-Type": content_type} in signed["conditions"]
    assert ["content-length-range", 0, max_size_bytes] in signed["conditions"]
    assert abs(expiration - expected) < timedelta(seconds=5)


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


@shared_bucket
@with_examples(TRICKY_KEYS)
@given(key=keys.filter(lambda key: not has_dot_segment(key)), data=st.binary())
def test_any_key_downloads(
    signer: S3Signer, client: S3Client, key: str, data: bytes
) -> None:
    client.put_object(Bucket=BUCKET, Key=key, Body=data)
    response = requests.get(signer.presign_download_url(key))

    assert response.status_code == 200
    assert response.content == data


@shared_bucket
@given(seconds=st.integers(1, 7 * 24 * 3600))
def test_any_expiration_is_signed_unchanged(signer: S3Signer, seconds: int) -> None:
    url = signer.presign_download_url("a.csv", expiration_seconds=seconds)
    assert parse_qs(urlparse(url).query)["X-Amz-Expires"] == [str(seconds)]


@pytest.mark.xfail(
    reason="HTTP clients rewrite '.' and '..' segments in the link's path",
    strict=True,
)
@pytest.mark.parametrize("key", DOT_SEGMENT_KEYS)
def test_dot_segment_keys_download(
    signer: S3Signer, client: S3Client, key: str
) -> None:
    client.put_object(Bucket=BUCKET, Key=key, Body=b"x")
    response = requests.get(signer.presign_download_url(key))
    assert response.status_code == 200
    assert response.content == b"x"
