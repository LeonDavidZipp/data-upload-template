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

import contextvars
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog
from botocore.exceptions import ClientError

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import ObjectIdentifierTypeDef, PutObjectRequestTypeDef

logger = structlog.stdlib.get_logger(__name__)

_DELETE_BATCH_SIZE = 1000


class S3ObjectNotFoundError(Exception):
    """Raised when a requested object does not exist in the bucket.

    Attributes:
        key: The object key that was not found.
    """

    def __init__(self, key: str) -> None:
        """Initializes the error.

        Args:
            key: The object key that was not found.
        """
        self.key = key
        super().__init__(f"object not found: {key}")


class S3ObjectChangedError(Exception):
    """Raised when an object no longer has the content the caller expects.

    Attributes:
        key: The key of the object that changed.
    """

    def __init__(self, key: str) -> None:
        """Initializes the error.

        Args:
            key: The key of the object that changed.
        """
        self.key = key
        super().__init__(f"object changed: {key}")


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    """What S3 knows about an object without downloading it.

    Attributes:
        size_bytes: The object's size in bytes.
        etag: Identifies the object's current content; it changes with it.
    """

    size_bytes: int
    etag: str


@dataclass(frozen=True, slots=True)
class DeleteError:
    """A single key that S3 failed to delete.

    Attributes:
        key: The object key that was not deleted.
        code: The S3 error code, for example ``"AccessDenied"``.
        message: The human-readable error message returned by S3.
    """

    key: str
    code: str
    message: str


class S3DeleteError(Exception):
    """Raised when a bulk delete leaves one or more objects undeleted.

    Attributes:
        errors: One entry for every key that S3 failed to delete.
    """

    def __init__(self, errors: Sequence[DeleteError]) -> None:
        """Initializes the error.

        Args:
            errors: The keys that failed, with S3's reason for each.
        """
        self.errors = list(errors)
        super().__init__(f"failed to delete {len(self.errors)} object(s)")


class S3:
    """Upload, download and delete operations on a single S3 bucket.

    The client is injected and owned by the caller: this class never creates
    or configures it. boto3 clients are thread-safe, so one instance can be
    shared by the whole application.

    Every method blocks while it waits for S3. In FastAPI, call it from plain
    ``def`` endpoints, which run in a thread pool, not from ``async def`` ones,
    where it would block the event loop.

    Bulk methods run their requests in parallel threads, with at most
    ``max_concurrency`` in flight. If one request fails, requests that have not
    started yet are cancelled and that error is raised; work that already
    finished (such as uploads that completed) is not rolled back.

    A missing object raises :class:`S3ObjectNotFoundError`. Other errors from
    S3 are raised as botocore's ``ClientError``.
    """

    def __init__(
        self,
        client: S3Client,
        bucket: str,
        *,
        max_concurrency: int = 10,
    ) -> None:
        """Initializes the connector.

        Args:
            client: A boto3 S3 client.
            bucket: The name of the bucket every operation acts on.
            max_concurrency: The most requests a bulk method runs at once.
        """
        self._client = client
        self._bucket = bucket
        self._max_concurrency = max_concurrency

    @property
    def bucket(self) -> str:
        """The name of the bucket this connector acts on."""
        return self._bucket

    # Upload

    def upload(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
        metadata: Mapping[str, str] | None = None,
    ) -> None:
        """Uploads one object, replacing any existing object with the same key.

        Args:
            key: The object key to write.
            data: The object's full contents.
            content_type: The ``Content-Type`` to store with the object. If
                omitted, S3 uses ``binary/octet-stream``.
            metadata: User metadata to store with the object, sent as
                ``x-amz-meta-*`` headers.

        Raises:
            botocore.exceptions.ClientError: If S3 rejects the request.
        """
        request: PutObjectRequestTypeDef = {
            "Bucket": self._bucket,
            "Key": key,
            "Body": data,
        }
        if content_type is not None:
            request["ContentType"] = content_type
        if metadata is not None:
            request["Metadata"] = dict(metadata)
        self._client.put_object(**request)
        logger.debug("s3 object uploaded", bucket=self._bucket, key=key, size=len(data))

    def upload_many(
        self, objects: Mapping[str, bytes], *, content_type: str | None = None
    ) -> None:
        """Uploads several objects in parallel.

        Args:
            objects: A mapping from object key to that object's contents.
            content_type: The ``Content-Type`` to store with every object.

        Raises:
            botocore.exceptions.ClientError: If S3 rejects any upload. Uploads
                that had already completed stay in the bucket.
        """
        self._run_parallel(
            lambda item: self.upload(item[0], item[1], content_type=content_type),
            list(objects.items()),
        )

    # Download

    def get_info(self, key: str) -> ObjectInfo:
        """Returns an object's size and etag, without downloading it.

        Args:
            key: The object key to look up.

        Raises:
            S3ObjectNotFoundError: If the object does not exist.
            botocore.exceptions.ClientError: If S3 rejects the request for any
                other reason.
        """
        try:
            response = self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") == "404":
                raise S3ObjectNotFoundError(key) from error
            raise
        return ObjectInfo(response["ContentLength"], response["ETag"])

    def download(self, key: str, *, etag: str | None = None) -> bytes:
        """Downloads one object into memory.

        Args:
            key: The object key to read.
            etag: If given, only download the object if it still has this etag.

        Returns:
            The object's full contents.

        Raises:
            S3ObjectNotFoundError: If the object does not exist.
            S3ObjectChangedError: If the object has another etag.
            botocore.exceptions.ClientError: If S3 rejects the request for any
                other reason.
        """
        try:
            if etag is None:
                response = self._client.get_object(Bucket=self._bucket, Key=key)
            else:
                response = self._client.get_object(
                    Bucket=self._bucket, Key=key, IfMatch=etag
                )
        except ClientError as error:
            _raise_if_missing_or_changed(key, error)
            raise
        with response["Body"] as stream:
            data = stream.read()
        logger.debug(
            "s3 object downloaded", bucket=self._bucket, key=key, size=len(data)
        )
        return data

    def download_many(self, keys: Iterable[str]) -> dict[str, bytes]:
        """Downloads several objects in parallel into memory.

        Duplicate keys are downloaded only once.

        Args:
            keys: The object keys to read.

        Returns:
            A mapping from each key to its object's contents, in the order the
            keys were first given.

        Raises:
            S3ObjectNotFoundError: If one of the objects does not exist.
            botocore.exceptions.ClientError: If any other download fails.
        """
        unique_keys = list(dict.fromkeys(keys))
        results = self._run_parallel(self.download, unique_keys)
        return dict(zip(unique_keys, results, strict=True))

    # Copy

    def copy(self, source_key: str, target_key: str, *, etag: str) -> None:
        """Copies one object within the bucket, replacing any object at the target.

        S3 copies the content and its ``Content-Type`` itself; nothing passes
        through the application.

        Args:
            source_key: The object key to copy from.
            target_key: The object key to copy to.
            etag: Only copy the source if it still has this etag.

        Raises:
            S3ObjectNotFoundError: If the source does not exist.
            S3ObjectChangedError: If the source has another etag.
            botocore.exceptions.ClientError: If S3 rejects the request for any
                other reason.
        """
        try:
            self._client.copy_object(
                Bucket=self._bucket,
                Key=target_key,
                CopySource={"Bucket": self._bucket, "Key": source_key},
                CopySourceIfMatch=etag,
            )
        except ClientError as error:
            _raise_if_missing_or_changed(source_key, error)
            raise
        logger.debug(
            "s3 object copied",
            bucket=self._bucket,
            source_key=source_key,
            target_key=target_key,
        )

    # Delete

    def delete(self, key: str) -> None:
        """Deletes one object.

        S3 treats deleting a key that does not exist as a success.

        Args:
            key: The object key to delete.

        Raises:
            botocore.exceptions.ClientError: If S3 rejects the request.
        """
        self._client.delete_object(Bucket=self._bucket, Key=key)
        logger.debug("s3 object deleted", bucket=self._bucket, key=key)

    def delete_many(self, keys: Iterable[str]) -> None:
        """Deletes several objects, in parallel batches of up to 1000 keys.

        Duplicate keys are sent only once. Keys that do not exist count as
        deleted.

        Args:
            keys: The object keys to delete.

        Raises:
            S3DeleteError: If S3 could not delete some of the keys. Every other
                key has still been deleted.
            botocore.exceptions.ClientError: If S3 rejects a whole batch
                request.
        """
        unique_keys = list(dict.fromkeys(keys))
        batches = [
            unique_keys[i : i + _DELETE_BATCH_SIZE]
            for i in range(0, len(unique_keys), _DELETE_BATCH_SIZE)
        ]
        results = self._run_parallel(self._delete_batch, batches)
        errors = [error for batch_errors in results for error in batch_errors]
        if errors:
            raise S3DeleteError(errors)
        logger.debug("s3 objects deleted", bucket=self._bucket, count=len(unique_keys))

    def _delete_batch(self, keys: Sequence[str]) -> list[DeleteError]:
        """Deletes up to 1000 keys with a single DeleteObjects request.

        Args:
            keys: The object keys to delete; at most 1000.

        Returns:
            The keys S3 failed to delete; empty if all succeeded.
        """
        objects: list[ObjectIdentifierTypeDef] = [{"Key": key} for key in keys]
        response = self._client.delete_objects(
            Bucket=self._bucket, Delete={"Objects": objects, "Quiet": True}
        )
        return [
            DeleteError(
                key=error.get("Key", ""),
                code=error.get("Code", ""),
                message=error.get("Message", ""),
            )
            for error in response.get("Errors", [])
        ]

    # Helpers

    def _run_parallel[T, R](
        self, func: Callable[[T], R], items: Sequence[T]
    ) -> list[R]:
        """Calls ``func`` on every item in a thread pool of ``max_concurrency`` threads.

        Args:
            func: The function to call once per item.
            items: The arguments to call it with.

        Returns:
            The results, in the same order as ``items``.

        Raises:
            Exception: The first error raised by any call, in item order.
                Calls that have not started yet are cancelled; calls already
                running are allowed to finish first.
        """
        if len(items) <= 1:
            return [func(item) for item in items]
        with ThreadPoolExecutor(max_workers=self._max_concurrency) as executor:
            futures = [
                executor.submit(contextvars.copy_context().run, func, item)
                for item in items
            ]
            try:
                return [future.result() for future in futures]
            except BaseException:
                executor.shutdown(wait=True, cancel_futures=True)
                raise


def _raise_if_missing_or_changed(key: str, error: ClientError) -> None:
    """Raises this module's own error for a missing or changed object."""
    match error.response.get("Error", {}).get("Code"):
        case "NoSuchKey":
            raise S3ObjectNotFoundError(key) from error
        case "PreconditionFailed":
            raise S3ObjectChangedError(key) from error
        case _:
            return
