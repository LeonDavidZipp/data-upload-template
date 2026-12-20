import base64
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from fastapi import status
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from mypy_boto3_s3 import S3Client

from data_upload_template.s3 import PresignedUpload, S3Signer
from tests._s3 import TEST_BUCKET as BUCKET

# The fixtures s3_client and s3_signer come from tests/conftest.py.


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


def sign_upload(
    s3_signer: S3Signer, key: str = "a.csv", data: bytes = b"x", **options: Any
) -> PresignedUpload:
    """Creates a form for uploading exactly ``data``."""
    return s3_signer.presign_upload_url(
        key,
        size_bytes=len(data),
        content_hash=sha256(data).hexdigest(),
        **options,
    )


def post(form: PresignedUpload, data: bytes) -> requests.Response:
    """Uploads data with a form, as a browser would."""
    return requests.post(form.url, data=form.fields, files={"file": ("f", data)})


# --- presign_upload_url ---------------------------------------------------------------


def test_upload_form_targets_the_bucket_and_key(s3_signer: S3Signer) -> None:
    form = sign_upload(s3_signer, "uploads/a.csv")

    assert BUCKET in form.url
    assert form.fields["key"] == "uploads/a.csv"
    assert {"bucket": BUCKET} in policy(form)["conditions"]
    assert {"key": "uploads/a.csv"} in policy(form)["conditions"]


def test_upload_form_uses_signature_v4(s3_signer: S3Signer) -> None:
    form = sign_upload(s3_signer)
    assert form.fields["x-amz-algorithm"] == "AWS4-HMAC-SHA256"
    assert "AWSAccessKeyId" not in form.fields


def test_upload_form_without_content_type(s3_signer: S3Signer) -> None:
    form = sign_upload(s3_signer)
    conditions = policy(form)["conditions"]

    assert "Content-Type" not in form.fields
    assert not any("Content-Type" in c for c in conditions if isinstance(c, dict))


def test_upload_form_limits_content_type(s3_signer: S3Signer) -> None:
    form = sign_upload(s3_signer, content_type="text/csv")
    assert form.fields["Content-Type"] == "text/csv"
    assert {"Content-Type": "text/csv"} in policy(form)["conditions"]


def test_upload_form_requires_exact_size(s3_signer: S3Signer) -> None:
    form = sign_upload(s3_signer, data=b"abc")
    assert ["content-length-range", 3, 3] in policy(form)["conditions"]


def test_upload_form_requires_content_hash(s3_signer: S3Signer) -> None:
    data = b"abc"

    form = sign_upload(s3_signer, data=data)

    digest = base64.b64encode(sha256(data).digest()).decode()
    checksum = {"x-amz-checksum-sha256": digest}
    algorithm = {"x-amz-checksum-algorithm": "SHA256"}
    assert form.fields.items() >= (checksum | algorithm).items()
    assert checksum in policy(form)["conditions"]
    assert algorithm in policy(form)["conditions"]


@pytest.mark.parametrize("seconds", [60, 3600])
def test_upload_form_expires(s3_signer: S3Signer, seconds: int) -> None:
    form = sign_upload(s3_signer, expiration_seconds=seconds)
    expiration = datetime.fromisoformat(policy(form)["expiration"])
    expected = datetime.now(UTC) + timedelta(seconds=seconds)
    assert abs(expiration - expected) < timedelta(seconds=5)


def test_upload_form_uploads(s3_signer: S3Signer, s3_client: S3Client) -> None:
    data = b"x,y\n1,2\n"
    form = sign_upload(s3_signer, data=data, content_type="text/csv")

    assert post(form, data).status_code == status.HTTP_204_NO_CONTENT
    stored = s3_client.get_object(Bucket=BUCKET, Key="a.csv")
    assert stored["Body"].read() == data
    assert stored["ContentType"] == "text/csv"


@shared_bucket
@with_examples(TRICKY_KEYS + DOT_SEGMENT_KEYS)
@given(key=keys, data=st.binary(max_size=1000))
def test_any_key_uploads(
    s3_signer: S3Signer, s3_client: S3Client, key: str, data: bytes
) -> None:
    form = sign_upload(s3_signer, key, data)
    assert form.fields["key"] == key
    assert {"key": key} in policy(form)["conditions"]

    assert post(form, data).status_code == status.HTTP_204_NO_CONTENT
    assert s3_client.get_object(Bucket=BUCKET, Key=key)["Body"].read() == data


@shared_bucket
@given(
    content_type=st.from_regex(r"[a-z]+/[a-z0-9.+-]+", fullmatch=True),
    size_bytes=st.integers(0, 5 * 1024**3),
    content_hash=st.binary(min_size=32, max_size=32).map(bytes.hex),
    seconds=st.integers(1, 7 * 24 * 3600),
)
def test_any_limits_are_signed_unchanged(
    s3_signer: S3Signer,
    content_type: str,
    size_bytes: int,
    content_hash: str,
    seconds: int,
) -> None:
    form = s3_signer.presign_upload_url(
        "a.csv",
        content_type=content_type,
        size_bytes=size_bytes,
        content_hash=content_hash,
        expiration_seconds=seconds,
    )
    signed = policy(form)
    expiration = datetime.fromisoformat(signed["expiration"])
    expected = datetime.now(UTC) + timedelta(seconds=seconds)

    assert form.fields["Content-Type"] == content_type
    assert {"Content-Type": content_type} in signed["conditions"]
    assert ["content-length-range", size_bytes, size_bytes] in signed["conditions"]
    checksum = base64.b64encode(bytes.fromhex(content_hash)).decode()
    assert {"x-amz-checksum-sha256": checksum} in signed["conditions"]
    assert abs(expiration - expected) < timedelta(seconds=5)


# --- presign_download_url -------------------------------------------------------------


def test_download_link_targets_the_object(s3_signer: S3Signer) -> None:
    url = urlparse(s3_signer.presign_download_url("uploads/a.csv"))
    assert BUCKET in url.netloc + url.path
    assert url.path.endswith("/uploads/a.csv")


@pytest.mark.parametrize("seconds", [60, 3600])
def test_download_link_expires(s3_signer: S3Signer, seconds: int) -> None:
    url = s3_signer.presign_download_url("a.csv", expiration_seconds=seconds)
    query = parse_qs(urlparse(url).query)

    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Expires"] == [str(seconds)]


def test_download_link_downloads(s3_signer: S3Signer, s3_client: S3Client) -> None:
    s3_client.put_object(Bucket=BUCKET, Key="a.csv", Body=b"x,y\n1,2\n")
    response = requests.get(s3_signer.presign_download_url("a.csv"))

    assert response.status_code == status.HTTP_200_OK
    assert response.content == b"x,y\n1,2\n"


def test_download_link_for_missing_object(s3_signer: S3Signer) -> None:
    url = s3_signer.presign_download_url("missing.csv")
    assert requests.get(url).status_code == status.HTTP_404_NOT_FOUND


@shared_bucket
@with_examples(TRICKY_KEYS)
@given(key=keys.filter(lambda key: not has_dot_segment(key)), data=st.binary())
def test_any_key_downloads(
    s3_signer: S3Signer, s3_client: S3Client, key: str, data: bytes
) -> None:
    s3_client.put_object(Bucket=BUCKET, Key=key, Body=data)
    response = requests.get(s3_signer.presign_download_url(key))

    assert response.status_code == status.HTTP_200_OK
    assert response.content == data


@shared_bucket
@given(seconds=st.integers(1, 7 * 24 * 3600))
def test_any_expiration_is_signed_unchanged(s3_signer: S3Signer, seconds: int) -> None:
    url = s3_signer.presign_download_url("a.csv", expiration_seconds=seconds)
    assert parse_qs(urlparse(url).query)["X-Amz-Expires"] == [str(seconds)]


@pytest.mark.xfail(
    reason="HTTP clients rewrite '.' and '..' segments in the link's path",
    strict=True,
)
@pytest.mark.parametrize("key", DOT_SEGMENT_KEYS)
def test_dot_segment_keys_download(
    s3_signer: S3Signer, s3_client: S3Client, key: str
) -> None:
    s3_client.put_object(Bucket=BUCKET, Key=key, Body=b"x")
    response = requests.get(s3_signer.presign_download_url(key))
    assert response.status_code == status.HTTP_200_OK
    assert response.content == b"x"
