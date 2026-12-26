"""Errors the application turns into HTTP responses, and the handlers that do it.

Raise an :class:`AppError` subclass for anything the client should be told
about. Every other exception becomes a 500 with no details, and is logged.
"""

import uuid

import structlog
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from ..db import CircularHierarchyError
from .logger import REQUEST_ID_HEADER, current_request_id, request_fields

logger = structlog.stdlib.get_logger(__name__)


def add_exception_handlers(app: FastAPI) -> None:
    """Registers the handlers for :class:`AppError`, the database layer's own
    errors, and every other exception.

    Args:
        app: The application to register them on.
    """
    app.add_exception_handler(AppError, app_error_handler)  # pyright: ignore[reportArgumentType]
    app.add_exception_handler(CircularHierarchyError, circular_hierarchy_handler)  # pyright: ignore[reportArgumentType]
    app.add_exception_handler(Exception, general_exception_handler)


# Application errors


class AppError(Exception):
    """Base class for errors that map to an HTTP response.

    Subclasses set ``status_code``; the message becomes the response's
    ``detail``.

    Attributes:
        status_code: The HTTP status returned for this error.
        detail: The message returned to the client.
    """

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR

    def __init__(self, detail: str) -> None:
        """Initializes the error.

        Args:
            detail: The message returned to the client.
        """
        self.detail = detail
        super().__init__(detail)


class FileNotFoundError(AppError):
    """Raised when no file has the requested id.

    Attributes:
        file_id: The id that has no file.
    """

    status_code = status.HTTP_404_NOT_FOUND

    def __init__(self, file_id: uuid.UUID) -> None:
        """Initializes the error.

        Args:
            file_id: The id that has no file.
        """
        self.file_id = file_id
        super().__init__(f"file not found: {file_id}")


class ProjectNotFoundError(AppError):
    """Raised when no project exists with the requested id.

    Attributes:
        project_id: The id that has no project.
    """

    status_code = status.HTTP_404_NOT_FOUND

    def __init__(self, project_id: uuid.UUID) -> None:
        """Initializes the error.

        Args:
            project_id: The id that has no project.
        """
        self.project_id = project_id
        super().__init__(f"project not found: {project_id}")


class OrganizationNotFoundError(AppError):
    """Raised when no organization exists with the requested id.

    Attributes:
        organization_id: The id that has no organization.
    """

    status_code = status.HTTP_404_NOT_FOUND

    def __init__(self, organization_id: uuid.UUID) -> None:
        """Initializes the error.

        Args:
            organization_id: The id that has no organization.
        """
        self.organization_id = organization_id
        super().__init__(f"organization not found: {organization_id}")


class AccessDeniedError(AppError):
    """Raised when the signed-in user may not access the requested resource.

    Also raised when the resource does not exist, so the response does not
    reveal which ids exist to users outside the organization.

    Attributes:
        resource: What was requested, such as ``"project"``.
        resource_id: The requested id.
    """

    status_code = status.HTTP_403_FORBIDDEN

    def __init__(self, resource: str, resource_id: uuid.UUID) -> None:
        """Initializes the error.

        Args:
            resource: What was requested, such as ``"project"``.
            resource_id: The requested id.
        """
        self.resource = resource
        self.resource_id = resource_id
        super().__init__(f"no access to {resource} {resource_id}")


class UserNotFoundError(AppError):
    """Raised when nobody with the requested email address has signed in yet.

    Attributes:
        email: The address that has no user.
    """

    status_code = status.HTTP_404_NOT_FOUND

    def __init__(self, email: str) -> None:
        """Initializes the error.

        Args:
            email: The address that has no user.
        """
        self.email = email
        super().__init__(f"no user with email {email}; they must sign in once first")


class EmailTakenError(AppError):
    """Raised when a sign-in brings an email address another user already has.

    Attributes:
        email: The address that is taken.
    """

    status_code = status.HTTP_409_CONFLICT

    def __init__(self, email: str) -> None:
        """Initializes the error.

        Args:
            email: The address that is taken.
        """
        self.email = email
        super().__init__(f"email {email} already belongs to another user")


class MemberNotFoundError(AppError):
    """Raised when a user is not a member of the requested organization.

    Attributes:
        user_id: The id that is not a member.
    """

    status_code = status.HTTP_404_NOT_FOUND

    def __init__(self, user_id: uuid.UUID) -> None:
        """Initializes the error.

        Args:
            user_id: The id that is not a member.
        """
        self.user_id = user_id
        super().__init__(f"user is not a member: {user_id}")


class AlreadyMemberError(AppError):
    """Raised when adding a user who already is a member.

    Attributes:
        user_id: The id that already is a member.
    """

    status_code = status.HTTP_409_CONFLICT

    def __init__(self, user_id: uuid.UUID) -> None:
        """Initializes the error.

        Args:
            user_id: The id that already is a member.
        """
        self.user_id = user_id
        super().__init__(f"user already is a member: {user_id}")


class LastAdminError(AppError):
    """Raised when a change would leave an organization without an admin.

    Attributes:
        organization_id: The organization that would lose its last admin.
    """

    status_code = status.HTTP_409_CONFLICT

    def __init__(self, organization_id: uuid.UUID) -> None:
        """Initializes the error.

        Args:
            organization_id: The organization that would lose its last admin.
        """
        self.organization_id = organization_id
        super().__init__(f"organization {organization_id} needs another admin first")


class FileTooLargeError(AppError):
    """Raised when an uploaded file is larger than ``MAX_UPLOAD_BYTES``.

    Attributes:
        size_bytes: The uploaded file's size.
        max_bytes: The largest size accepted.
    """

    status_code = status.HTTP_413_CONTENT_TOO_LARGE

    def __init__(self, size_bytes: int, max_bytes: int) -> None:
        """Initializes the error.

        Args:
            size_bytes: The uploaded file's size.
            max_bytes: The largest size accepted.
        """
        self.size_bytes = size_bytes
        self.max_bytes = max_bytes
        super().__init__(f"file is {size_bytes} bytes; the limit is {max_bytes} bytes")


class UnsupportedUploadError(AppError):
    """Raised when a file's extension is not accepted, or contradicts its type.

    Attributes:
        filename: The file's name.
        content_type: The content type the client sent, if any.
    """

    status_code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE

    def __init__(self, filename: str, content_type: str | None) -> None:
        """Initializes the error.

        Args:
            filename: The file's name.
            content_type: The content type the client sent, if any.
        """
        self.filename = filename
        self.content_type = content_type
        super().__init__(f"unsupported file: {filename} with type {content_type}")


class FileContentMismatchError(AppError):
    """Raised when an uploaded file is not what the client said it is."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT


class InvalidMoveError(AppError):
    """Raised when an organization cannot be moved to the requested place.

    Moves stay within one hierarchy: a top-level organization cannot be moved,
    and no organization can be moved into another hierarchy.
    """

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT


class InvalidUploadKeyError(AppError):
    """Raised when a file is registered under a key not issued for its project.

    Attributes:
        key: The key the client sent.
    """

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT

    def __init__(self, key: str) -> None:
        """Initializes the error.

        Args:
            key: The key the client sent.
        """
        self.key = key
        super().__init__(f"not an upload key of this project: {key}")


class UploadNotFoundError(AppError):
    """Raised when a file is registered before its upload to storage finished.

    Attributes:
        key: The key nothing was uploaded to.
    """

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT

    def __init__(self, key: str) -> None:
        """Initializes the error.

        Args:
            key: The key nothing was uploaded to.
        """
        self.key = key
        super().__init__(f"nothing was uploaded to {key}; upload the file first")


class FileAlreadyRegisteredError(AppError):
    """Raised when an upload is registered as a file a second time."""

    status_code = status.HTTP_409_CONFLICT

    def __init__(self) -> None:
        """Initializes the error."""
        super().__init__("one of these uploads is already registered as a file")


class DatabaseUnavailableError(AppError):
    """Raised by the readiness check when the database cannot be reached."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    def __init__(self) -> None:
        """Initializes the error."""
        super().__init__("database is unavailable")


# Handlers


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    """Answers with the error's status and message, logged at info level.

    If the error was raised from another one, such as a parsing error turned into
    a 422, the log names that cause too; the client only sees the error itself.

    Args:
        request: The request that failed.
        exc: The error raised while handling it.

    Returns:
        The error response, see :func:`_error_response`.
    """
    logger.info(
        "request rejected",
        error=type(exc).__name__,
        status_code=exc.status_code,
        detail=exc.detail,
        **_cause(exc),
    )
    return _error_response(request, exc.status_code, exc.detail, type(exc).__name__)


async def circular_hierarchy_handler(
    request: Request, exc: CircularHierarchyError
) -> JSONResponse:
    """Answers a move that would make an organization its own ancestor with 409.

    The error comes from the database layer, which knows nothing of HTTP, so it
    is not an :class:`AppError`.

    Args:
        request: The request that failed.
        exc: The error raised while handling it.

    Returns:
        The error response, see :func:`_error_response`.
    """
    logger.info("request rejected", error=type(exc).__name__)
    return _error_response(
        request, status.HTTP_409_CONFLICT, str(exc), type(exc).__name__
    )


async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Answers any other exception with a bare 500, and logs its traceback.

    The log has the exception's type, message and traceback. The response has
    none of them, since they may reveal internal details: its ``error`` is
    always ``InternalServerError``.

    Args:
        request: The request that failed.
        exc: The exception raised while handling it.

    Returns:
        The error response, see :func:`_error_response`.
    """
    logger.error("unhandled exception", exc_info=exc, **request_fields(request))
    return _error_response(
        request,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "Internal server error",
        "InternalServerError",
    )


def _cause(exc: BaseException) -> dict[str, str]:
    """Returns the error an exception was raised from, for its log record.

    Returns:
        ``cause``, such as ``"InvalidOperationError: conversion from `str` to
        `i64` failed"``, or nothing if it was not raised from another error.
    """
    if exc.__cause__ is None:
        return {}
    return {"cause": f"{type(exc.__cause__).__name__}: {exc.__cause__}"}


def _error_response(
    request: Request, status_code: int, detail: str, error: str
) -> JSONResponse:
    """Builds the JSON body every error response shares.

    Args:
        request: The request that failed.
        status_code: The HTTP status to answer with.
        detail: The message for the client.
        error: The error's class name, for clients to tell errors apart.

    Returns:
        A response with ``detail``, ``error`` and ``path``, and the request's id
        in the ``x-request-id`` header when there is one.
    """
    content = {"detail": detail, "error": error, "path": request.url.path}
    request_id = current_request_id()
    return JSONResponse(
        status_code=status_code,
        content=content,
        headers={REQUEST_ID_HEADER: request_id} if request_id else None,
    )
