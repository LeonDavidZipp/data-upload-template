"""Authentication with Keycloak access tokens, and access checks on resources.

Every user may access what belongs to the organizations they are a member of:
the organizations themselves, their projects, those projects' files, and the
predictions on those files. Use the ``…AccessDep`` types as endpoint
dependencies; each reads its id from the endpoint's path parameter of the same
name.
"""

import uuid
from collections.abc import Callable
from functools import cache
from typing import Annotated, Any

import jwt
import structlog
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import PyJWTError
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from ...config import get_settings
from ...db import CurrentUser, OrganizationMembersDB, OrganizationRole, User
from ..exceptions import AccessDeniedError, EmailTakenError
from .db import OrganizationMembersDBDep, UsersDBDep

logger = structlog.stdlib.get_logger(__name__)

security = HTTPBearer(scheme_name="Keycloak", auto_error=True)


@cache
def get_jwks_client() -> jwt.PyJWKClient:
    """Returns the shared client for Keycloak's signing keys, created on first use."""
    return jwt.PyJWKClient(get_settings().keycloak_jwks_url)


def decode_token(token: str) -> dict[str, Any]:
    """Verifies an access token's signature, issuer, audience and expiry.

    Raises:
        HTTPException: 401, if the token is invalid.
    """
    try:
        settings = get_settings()
        public_key = get_jwks_client().get_signing_key_from_jwt(token).key
        return jwt.decode(
            token,
            public_key,
            algorithms=[settings.algorithm],
            issuer=settings.expected_issuer,
            audience=settings.expected_audience,
            options={"require": ["exp"]},
        )
    except PyJWTError as exc:
        logger.warning(
            "jwt validation failed", reason=str(exc), error=type(exc).__name__
        )
        raise _unauthorized("could not validate credentials") from exc


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
) -> CurrentUser:
    """Returns the user the request's bearer token was issued to.

    The email address must be verified. Users are added to organizations by it, so
    otherwise anyone could claim somebody else's access by registering with their
    address.

    Raises:
        HTTPException: 401, if the token is invalid or lacks a subject or a
            valid, verified email address.
    """
    payload = decode_token(credentials.credentials)

    sub: str | None = payload.get("sub")
    if not sub:
        logger.warning("jwt missing sub claim", claims=list(payload))
        raise _unauthorized("token has no 'sub' claim")

    email: str | None = payload.get("email")
    if not email:
        logger.warning("jwt missing email claim", sub=sub)
        raise _unauthorized("token has no email address")
    if payload.get("email_verified") is not True:
        logger.warning("jwt email is not verified", sub=sub)
        raise _unauthorized("email address is not verified")

    roles: list[str] = (
        payload.get("resource_access", {})
        .get(get_settings().expected_audience, {})
        .get("roles", [])
    )
    try:
        return CurrentUser(
            id=sub,
            email=email,
            name=payload.get("name"),
            preferred_username=payload.get("preferred_username"),
            groups=payload.get("groups", []),
            roles=roles,
        )
    except ValidationError as exc:
        invalid = [error["loc"] for error in exc.errors()]
        logger.warning("jwt has invalid claims", sub=sub, claims=invalid)
        raise _unauthorized("token has invalid claims") from exc


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def get_user(current: CurrentUserDep, users_db: UsersDBDep) -> User:
    """Returns the signed-in user's row, created on their first request.

    The profile is refreshed from the token on every request; FastAPI runs this
    once per request however many dependencies need it.

    Raises:
        EmailTakenError: If another user already has the token's email address.
    """
    try:
        return users_db.upsert(current)
    except IntegrityError as exc:
        logger.warning("email already taken", sub=current.id)
        raise EmailTakenError(current.email) from exc


async def bind_user(request: Request, user: Annotated[User, Depends(get_user)]) -> User:
    """Returns the signed-in user, and adds their id to the request's logs.

    The id is bound to the logging context, which the endpoint and its error
    handlers log with, and kept on ``request.state`` for the request log. This
    is async so the binding happens in the request's own context: a sync
    dependency would bind it in a worker thread's copy, and it would be lost.
    """
    request.state.user_id = user.id
    structlog.contextvars.bind_contextvars(user_id=str(user.id))
    return user


UserDep = Annotated[User, Depends(bind_user)]


def require_organization_access(
    organization_id: uuid.UUID,
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
) -> None:
    """Lets the request through only if the user is in the organization.

    Raises:
        AccessDeniedError: If not, or if the organization does not exist.
    """
    if not organization_members_db.user_is_in_organization(
        user_id=user.id, organization_id=organization_id
    ):
        raise _denied(user, "organization", organization_id)


def require_project_access(
    project_id: uuid.UUID,
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
) -> None:
    """Lets the request through only if the user is in the project's organization.

    Raises:
        AccessDeniedError: If not, or if the project does not exist.
    """
    if not organization_members_db.user_is_in_project(
        user_id=user.id, project_id=project_id
    ):
        raise _denied(user, "project", project_id)


def require_file_access(
    file_id: uuid.UUID,
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
) -> None:
    """Lets the request through only if the user is in the file's organization.

    Raises:
        AccessDeniedError: If not, or if the file does not exist.
    """
    if not organization_members_db.user_can_access_file(
        user_id=user.id, file_id=file_id
    ):
        raise _denied(user, "file", file_id)


_RANK = {OrganizationRole.READ: 0, OrganizationRole.WRITE: 1, OrganizationRole.ADMIN: 2}


def _require_organization_role(
    minimum: OrganizationRole,
) -> Callable[[uuid.UUID, User, OrganizationMembersDB], OrganizationRole]:
    """Builds a dependency that requires at least ``minimum`` in the organization."""

    def require_role(
        organization_id: uuid.UUID,
        user: UserDep,
        organization_members_db: OrganizationMembersDBDep,
    ) -> OrganizationRole:
        role = organization_members_db.get_organization_role(
            user_id=user.id, organization_id=organization_id
        )
        if role is None or _RANK[role] < _RANK[minimum]:
            raise _denied(user, "organization", organization_id)
        return role

    return require_role


OrganizationAccessDep = Annotated[None, Depends(require_organization_access)]
OrganizationWriteDep = Annotated[
    OrganizationRole, Depends(_require_organization_role(OrganizationRole.WRITE))
]
"""Requires the write or admin role; gives the user's role."""
OrganizationAdminDep = Annotated[
    OrganizationRole, Depends(_require_organization_role(OrganizationRole.ADMIN))
]
"""Requires the admin role."""
ProjectAccessDep = Annotated[None, Depends(require_project_access)]
FileAccessDep = Annotated[None, Depends(require_file_access)]


def require_project_write(
    project_id: uuid.UUID,
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
) -> None:
    """Lets the request through only with the write or admin role in the
    project's organization.

    Raises:
        AccessDeniedError: If not, or if the project does not exist.
    """
    role = organization_members_db.get_project_role(
        user_id=user.id, project_id=project_id
    )
    if not can_write(role):
        raise _denied(user, "project", project_id)


def require_file_write(
    file_id: uuid.UUID,
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
) -> None:
    """Lets the request through only with the write or admin role in the file's
    organization.

    Also usable directly, for a file id that is not a path parameter.

    Raises:
        AccessDeniedError: If not, or if the file does not exist.
    """
    role = organization_members_db.get_file_role(user_id=user.id, file_id=file_id)
    if not can_write(role):
        raise _denied(user, "file", file_id)


def can_write(role: OrganizationRole | None) -> bool:
    """Whether a role allows changes: write or admin."""
    return role is not None and _RANK[role] >= _RANK[OrganizationRole.WRITE]


ProjectWriteDep = Annotated[None, Depends(require_project_write)]
FileWriteDep = Annotated[None, Depends(require_file_write)]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _denied(user: User, resource: str, resource_id: uuid.UUID) -> AccessDeniedError:
    logger.warning(
        "access denied", user_id=str(user.id), resource=resource, id=str(resource_id)
    )
    return AccessDeniedError(resource, resource_id)
