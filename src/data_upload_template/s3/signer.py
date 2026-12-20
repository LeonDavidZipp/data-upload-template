"""Connector for reading, writing and deleting objects in an S3 bucket.

The connector wraps an already configured boto3 S3 client. Creating and
configuring that client is the caller's job.

Example:
    ```python
    import boto3

    s3 = S3(boto3.client("s3"), bucket="my-bucket")
    s3.upload("reports/2026.csv", data, content_type="text/csv")
    ```
"""

from __future__ import annotations

from base64 import b64encode
from typing import TYPE_CHECKING

import structlog
from pydantic import BaseModel

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

# Never log the signed URL or form fields: they grant access to whoever reads
# the logs until they expire.
logger = structlog.stdlib.get_logger(__name__)


class PresignedUpload(BaseModel):
    """A form for uploading one object directly to S3.

    Send a ``multipart/form-data`` POST to :attr:`url` with every entry of
    :attr:`fields`, followed by the file as a field named ``file``.

    Attributes:
        url: Where to post the form.
        fields: The form fields to send before the file.
    """

    url: str
    fields: dict[str, str]


class S3Signer:
    """Creates links and forms that let others access a single S3 bucket.

    Nothing is sent to S3: the links are signed locally with the client's
    credentials, and work for anyone holding them until they expire. This makes
    it cheap to create them, but they are not checked against the bucket either.

    It is separate from :class:`S3` because the links are opened from outside,
    such as by a browser, so its client must use the address the bucket is
    reachable at from there, which can differ from the one the app uses.
    """

    def __init__(
        self,
        client: S3Client,
        bucket: str,
    ) -> None:
        """Initializes the signer.

        Args:
            client: A boto3 S3 client whose endpoint is reachable by whoever uses
                the links, configured with ``signature_version="s3v4"``.
            bucket: The name of the bucket every link points to.
        """
        self._client = client
        self._bucket = bucket

    @property
    def bucket(self) -> str:
        """The name of the bucket this connector acts on."""
        return self._bucket

    def presign_upload_url(
        self,
        key: str,
        *,
        size_bytes: int,
        content_hash: str,
        content_type: str | None = None,
        expiration_seconds: int = 3600,
    ) -> PresignedUpload:
        """Creates a form that lets a browser upload one object directly to S3.

        The form is signed for one exact file. S3 rejects uploads of another size
        or type, but not every S3-compatible service compares the hash with the
        content (RustFS 1.0.5 does not), so check the uploaded object too.

        Args:
            key: The object key the upload is stored under.
            size_bytes: The exact size the upload must have, in bytes.
            content_hash: The SHA-256 the upload's content must have, as 64 hex
                characters.
            content_type: The only ``Content-Type`` the upload may have. If
                omitted, any type is accepted.
            expiration_seconds: How long the form can be used.

        Returns:
            Where to post the upload and the form fields to send with it.
        """
        fields = {
            "x-amz-checksum-algorithm": "SHA256",
            "x-amz-checksum-sha256": b64encode(bytes.fromhex(content_hash)).decode(),
        }
        if content_type is not None:
            fields["Content-Type"] = content_type
        conditions: list[dict[str, str] | list[str | int]] = [
            ["content-length-range", size_bytes, size_bytes],
            *({name: value} for name, value in fields.items()),
        ]
        post = self._client.generate_presigned_post(
            self._bucket,
            key,
            Fields=fields,
            Conditions=conditions,
            ExpiresIn=expiration_seconds,
        )
        logger.debug(
            "s3 upload form signed",
            bucket=self._bucket,
            key=key,
            content_type=content_type,
            size_bytes=size_bytes,
            content_hash=content_hash,
            expiration_seconds=expiration_seconds,
        )
        return PresignedUpload(url=post["url"], fields=post["fields"])

    def presign_download_url(self, key: str, *, expiration_seconds: int = 3600) -> str:
        """Creates a link that lets anyone holding it download one object.

        No request is sent to S3, so the link is created even if the object does
        not exist; following it then fails with 404 Not Found.

        Args:
            key: The object key to download.
            expiration_seconds: How long the link works. AWS accepts at most
                seven days. With temporary credentials, such as those of an IAM
                role, the link also stops working when they expire.

        Returns:
            The download link.
        """
        url = self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._bucket, "Key": key},
            ExpiresIn=expiration_seconds,
        )
        logger.debug(
            "s3 download link signed",
            bucket=self._bucket,
            key=key,
            expiration_seconds=expiration_seconds,
        )
        return url
