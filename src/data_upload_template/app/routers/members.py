"""Endpoints for the members of an organization and their roles.

Members may list each other and leave; only admins may add, change or remove
members. Users are added by email address and must have signed in once before.
An organization always keeps at least one admin.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from functools import cached_property
from typing import Any, Self

import structlog
from fastapi import APIRouter, status
from pydantic import BaseModel, computed_field
from sqlalchemy.exc import IntegrityError

from ...db import (
    Email,
    Member,
    Organization,
    OrganizationMembersDB,
    OrganizationRead,
    OrganizationRole,
    User,
)
from ..dependencies import (
    OrganizationAccessDep,
    OrganizationAdminDep,
    OrganizationMembersDBDep,
    OrganizationsDBDep,
    UserDep,
    UsersDBDep,
)
from ..exceptions import (
    AlreadyMemberError,
    LastAdminError,
    MemberNotFoundError,
    OrganizationNotFoundError,
    UserNotFoundError,
)
from ._shared import Limit, MaxDepth, Offset, OrganizationTree, build_organization_tree

members_router = APIRouter(
    prefix="/organizations/{organization_id}/members", tags=["members"]
)
logger = structlog.stdlib.get_logger(__name__)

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


class MembersTree(OrganizationTree):
    """An organization with its own members, and those of the organizations
    below it, nested level by level.

    Each node lists only the users assigned to that organization itself, so a
    user who belongs to several appears in each of them.

    Attributes:
        members: The users assigned directly to this organization, by email.
        children: The organizations directly below it, oldest first.
    """

    members: list[MemberProfile]
    children: list[MembersTree] = []  # pyright: ignore[reportIncompatibleVariableOverride]

    @computed_field
    @cached_property
    def member_count(self) -> int:
        """How many users are assigned directly to this organization."""
        return len(self.members)

    @computed_field
    @cached_property
    def total_member_count(self) -> int:
        """How many different users belong to it or any organization below it."""
        return len(self._member_ids)

    @cached_property
    def _member_ids(self) -> frozenset[uuid.UUID]:
        own = frozenset(member.user_id for member in self.members)
        return own.union(*(child._member_ids for child in self.children))


@members_router.get("/tree", responses=_NO_ACCESS)
def get_members_tree(
    organization_id: uuid.UUID,
    _: OrganizationAccessDep,
    organizations_db: OrganizationsDBDep,
    organization_members_db: OrganizationMembersDBDep,
    max_depth: MaxDepth = None,
) -> MembersTree:
    """Returns an organization's members and those of the organizations below
    it, nested like the hierarchy; needs membership in the organization.

    Use ``GET /organizations/{organization_id}/members`` for one organization's
    members, page by page. This returns every member list whole, read with one
    query for the organizations and one for their members.

    Args:
        organization_id: The organization at the top of the returned tree.
        max_depth: How many levels down to go: 1 includes only its children.

    Returns:
        The organization with its direct members, whose ``children`` hold the
        organizations below it with theirs, and so on down.

    Raises:
        AccessDeniedError: If the user is not a member of the organization, or it
            does not exist.
        OrganizationNotFoundError: If it was deleted after access was checked.
    """
    top = organizations_db.get(organization_id)
    if top is None:
        raise OrganizationNotFoundError(organization_id)
    below = organizations_db.list_children(organization_id, max_depth=max_depth)
    members = organization_members_db.list_members_by_organization(
        [top.id, *(organization.id for organization in below)]
    )

    def make_node(organization: Organization, depth: int) -> MembersTree:
        return MembersTree(
            **OrganizationRead.from_organization(organization).model_dump(),
            depth=depth,
            members=[MemberProfile.from_member(m) for m in members[organization.id]],
        )

    return build_organization_tree(top, below, make_node)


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
    logger.info(
        "member added",
        organization_id=str(organization_id),
        member_id=str(user.id),
        role=membership.role,
    )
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
    logger.info(
        "member role changed",
        organization_id=str(organization_id),
        member_id=str(user_id),
        old_role=member.role,
        new_role=membership.role,
    )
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
    if not organization_members_db.delete_member(
        user_id=user_id, organization_id=organization_id
    ):
        role = organization_members_db.get_organization_role(
            user_id=user_id, organization_id=organization_id
        )
        if role is None:
            raise MemberNotFoundError(user_id)
        if not organization_members_db.delete_admin(
            user_id=user_id, organization_id=organization_id
        ):
            raise LastAdminError(organization_id)
    logger.info(
        "member removed",
        organization_id=str(organization_id),
        member_id=str(user_id),
    )
