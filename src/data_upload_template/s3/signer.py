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
        content_type: str | None = None,
        size_bytes: int | None = None,
        max_size_bytes: int | None = None,
        expiration_seconds: int = 3600,
    ) -> PresignedUpload:
        """Creates a form that lets a browser upload one object directly to S3.

        S3 rejects uploads that break the limits set here, so the client cannot
        upload something else or something larger.

        Args:
            key: The object key the upload is stored under.
            content_type: The only ``Content-Type`` the upload may have. If
                omitted, any type is accepted.
            size_bytes: The exact size the upload must have, in bytes. Takes
                precedence over ``max_size_bytes``.
            max_size_bytes: The largest upload accepted, in bytes. If both sizes
                are omitted, only S3's own limit of 5 GB applies.
            expiration_seconds: How long the form can be used.

        Returns:
            Where to post the upload and the form fields to send with it.
        """
        fields: dict[str, str] = {}
        conditions: list[dict[str, str] | list[str | int]] = []
        if content_type is not None:
            fields["Content-Type"] = content_type
            conditions.append({"Content-Type": content_type})
        if size_bytes is not None:
            conditions.append(["content-length-range", size_bytes, size_bytes])
        elif max_size_bytes is not None:
            conditions.append(["content-length-range", 0, max_size_bytes])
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
            max_size_bytes=max_size_bytes,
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
