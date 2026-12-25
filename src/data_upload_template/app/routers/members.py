"""Endpoints for the members of an organization and their roles.

Members may list each other and leave; only admins may add, change or remove
members. Users are added by email address and must have signed in once before.
An organization always keeps at least one admin.
"""

import uuid
from datetime import datetime
from typing import Any, Self

from fastapi import APIRouter, status
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from ...db import Email, Member, OrganizationMembersDB, OrganizationRole, User
from ..dependencies import (
    OrganizationAccessDep,
    OrganizationAdminDep,
    OrganizationMembersDBDep,
    UserDep,
    UsersDBDep,
)
from ..exceptions import (
    AlreadyMemberError,
    LastAdminError,
    MemberNotFoundError,
    UserNotFoundError,
)
from ._shared import Limit, Offset

members_router = APIRouter(
    prefix="/organizations/{organization_id}/members", tags=["members"]
)

_NO_ACCESS: dict[int | str, dict[str, Any]] = {
    status.HTTP_403_FORBIDDEN: {
        "description": "Not a member of the organization, or lacking the role"
    }
}
_NOT_A_MEMBER: dict[int | str, dict[str, Any]] = {
    **_NO_ACCESS,
    status.HTTP_404_NOT_FOUND: {"description": "The user is not a member"},
}


class MemberProfile(BaseModel):
    """A member of an organization."""

    user_id: uuid.UUID
    email: Email
    name: str | None
    preferred_username: str | None
    role: OrganizationRole
    joined_at: datetime

    @classmethod
    def from_user(cls, user: User, role: OrganizationRole, joined_at: datetime) -> Self:
        """Builds the response from a user and their membership."""
        return cls(
            user_id=user.id,
            email=user.email,
            name=user.name,
            preferred_username=user.preferred_username,
            role=role,
            joined_at=joined_at,
        )

    @classmethod
    def from_member(cls, member: Member) -> Self:
        """Builds the response from a listed member."""
        return cls.from_user(member.user, member.role, member.joined_at)


@members_router.get("", responses=_NO_ACCESS)
def list_members(
    organization_id: uuid.UUID,
    _: OrganizationAccessDep,
    organization_members_db: OrganizationMembersDBDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[MemberProfile]:
    """Lists an organization's members, by email address.

    Args:
        organization_id: The organization whose members to list.
        limit: The most members to return.
        offset: How many members to skip, for paging.

    Returns:
        The members on the requested page, with their roles.

    Raises:
        AccessDeniedError: If the user is not a member of the organization, or it does
            not exist.
    """
    members = organization_members_db.list_members(
        organization_id, limit=limit, offset=offset
    )
    return [MemberProfile.from_member(m) for m in members]


class MemberAdd(BaseModel):
    """Body of an add-member request."""

    email: Email
    role: OrganizationRole = OrganizationRole.READ


@members_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={
        **_NO_ACCESS,
        status.HTTP_404_NOT_FOUND: {"description": "Nobody with this email"},
        status.HTTP_409_CONFLICT: {"description": "The user already is a member"},
    },
)
def add_member(
    organization_id: uuid.UUID,
    request: MemberAdd,
    _: OrganizationAdminDep,
    users_db: UsersDBDep,
    organization_members_db: OrganizationMembersDBDep,
) -> MemberProfile:
    """Adds a user to an organization by email address.

    Needs the admin role. Users can only be added once they have signed in.

    Args:
        organization_id: The organization to add the user to.
        request: The user's email address and their role, read by default.

    Returns:
        The new member.

    Raises:
        AccessDeniedError: If the user lacks the admin role in the organization, or it
            does not exist.
        UserNotFoundError: If nobody with this email address has signed in.
        AlreadyMemberError: If the user is already a member.
    """
    user = users_db.get_by_email(request.email)
    if user is None:
        raise UserNotFoundError(request.email)
    try:
        membership = organization_members_db.add_member(
            user_id=user.id, organization_id=organization_id, role=request.role
        )
    except IntegrityError as error:
        raise AlreadyMemberError(user.id) from error
    return MemberProfile.from_user(user, membership.role, membership.created_at)


class MemberUpdate(BaseModel):
    """Body of an update-member request."""

    role: OrganizationRole


_LAST_ADMIN: dict[int | str, dict[str, Any]] = {
    status.HTTP_409_CONFLICT: {
        "description": "The change would leave the organization without an admin"
    }
}


@members_router.patch("/{user_id}", responses={**_NOT_A_MEMBER, **_LAST_ADMIN})
def update_member(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    request: MemberUpdate,
    _: OrganizationAdminDep,
    organization_members_db: OrganizationMembersDBDep,
) -> MemberProfile:
    """Changes a member's role.

    Needs the admin role. An admin can only be given a lesser role while
    another admin remains.

    Args:
        organization_id: The member's organization.
        user_id: The member to change.
        request: The new role.

    Returns:
        The member with their new role.

    Raises:
        AccessDeniedError: If the user lacks the admin role in the organization, or it
            does not exist.
        MemberNotFoundError: If the user is not a member.
        LastAdminError: If the member is the organization's only admin.
    """
    member = organization_members_db.get_member(
        user_id=user_id, organization_id=organization_id
    )
    if member is None:
        raise MemberNotFoundError(user_id)
    if member.role == request.role:
        return MemberProfile.from_member(member)
    if member.role == OrganizationRole.ADMIN:
        membership = organization_members_db.demote(
            user_id=user_id, organization_id=organization_id, role=request.role
        )
        if membership is None:
            raise LastAdminError(organization_id)
    else:
        membership = organization_members_db.update_member(
            user_id=user_id, organization_id=organization_id, role=request.role
        )
        if membership is None:
            raise MemberNotFoundError(user_id)
    return MemberProfile.from_user(member.user, membership.role, membership.created_at)


@members_router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_NO_ACCESS, **_LAST_ADMIN},
)
def leave_organization(
    organization_id: uuid.UUID,
    _: OrganizationAccessDep,
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
) -> None:
    """Removes the signed-in user from an organization.

    An admin can only leave while another admin remains.

    Args:
        organization_id: The organization to leave.

    Raises:
        AccessDeniedError: If the user is not a member of the organization, or it does
            not exist.
        MemberNotFoundError: If the user left while the request ran.
        LastAdminError: If the user is the organization's only admin.
    """
    _remove(organization_members_db, user_id=user.id, organization_id=organization_id)


@members_router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_NOT_A_MEMBER, **_LAST_ADMIN},
)
def remove_member(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    _: OrganizationAdminDep,
    organization_members_db: OrganizationMembersDBDep,
) -> None:
    """Removes a member from an organization.

    Needs the admin role. An admin can only be removed while another admin
    remains.

    Args:
        organization_id: The member's organization.
        user_id: The member to remove.

    Raises:
        AccessDeniedError: If the user lacks the admin role in the organization, or it
            does not exist.
        MemberNotFoundError: If the user is not a member.
        LastAdminError: If the member is the organization's only admin.
    """
    _remove(organization_members_db, user_id=user_id, organization_id=organization_id)


def _remove(
    organization_members_db: OrganizationMembersDB,
    *,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
) -> None:
    """Removes a member, or an admin if another one remains.

    Raises:
        MemberNotFoundError: If the user is not a member.
        LastAdminError: If the user is the organization's only admin.
    """
    if organization_members_db.delete_member(
        user_id=user_id, organization_id=organization_id
    ):
        return
    role = organization_members_db.get_organization_role(
        user_id=user_id, organization_id=organization_id
    )
    if role is None:
        raise MemberNotFoundError(user_id)
    if not organization_members_db.delete_admin(
        user_id=user_id, organization_id=organization_id
    ):
        raise LastAdminError(organization_id)
