"""Endpoints for organizations, such as the sorting plants using the tool.

Anyone signed in may create an organization and becomes its admin. Everyone can
list all organizations, to see which exist; only members see one in detail,
with its projects, and only admins may change or delete it.
"""

import uuid
from datetime import datetime
from typing import Any, Self

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from ...db import Organization, OrganizationRole, UserOrganization, VisibleOrganization
from ..dependencies import (
    FilesDBDep,
    OrganizationAdminDep,
    OrganizationMembersDBDep,
    OrganizationsDBDep,
    S3Dep,
    UserDep,
)
from ..exceptions import AccessDeniedError
from ._shared import Limit, Offset

organizations_router = APIRouter(prefix="/organizations", tags=["organizations"])

_NO_ACCESS: dict[int | str, dict[str, Any]] = {
    status.HTTP_403_FORBIDDEN: {
        "description": "Not a member of the organization, or lacking the role"
    }
}


class OrganizationCreate(BaseModel):
    """Body of a create-organization request."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None


class OrganizationRead(BaseModel):
    """An organization, with the signed-in user's role in it.

    ``role`` is ``null`` only in ``GET /organizations/all``, for those the user
    is not a member of.
    """

    id: uuid.UUID
    name: str
    description: str | None
    role: OrganizationRole | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_db(cls, organization: Organization, role: OrganizationRole | None) -> Self:
        """Builds the response from an organization and the user's role."""
        return cls(
            id=organization.id,
            name=organization.name,
            description=organization.description,
            role=role,
            created_at=organization.created_at,
            updated_at=organization.updated_at,
        )

    @classmethod
    def from_membership(
        cls, membership: UserOrganization | VisibleOrganization
    ) -> Self:
        """Builds the response from an organization as the user sees it."""
        return cls.from_db(membership.organization, membership.role)


@organizations_router.post("", status_code=status.HTTP_201_CREATED)
def create_organization(
    request: OrganizationCreate, user: UserDep, organizations_db: OrganizationsDBDep
) -> OrganizationRead:
    """Creates an organization with the signed-in user as its admin.

    Args:
        request: The organization's name and description.

    Returns:
        The new organization, with the user's admin role.
    """
    organization = organizations_db.create(
        request.name, request.description, admin_id=user.id
    )
    return OrganizationRead.from_db(organization, OrganizationRole.ADMIN)


@organizations_router.get("")
def list_organizations(
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[OrganizationRead]:
    """Lists the organizations the signed-in user is a member of, by name.

    Args:
        limit: The most organizations to return.
        offset: How many organizations to skip, for paging.

    Returns:
        The organizations on the requested page, with the user's role in each.
    """
    memberships = organization_members_db.list_user_organizations(
        user.id, limit=limit, offset=offset
    )
    return [OrganizationRead.from_membership(m) for m in memberships]


@organizations_router.get("/all")
def list_visible_organizations(
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[OrganizationRead]:
    """Lists every organization by name, so users can see which exist.

    Those the user is not a member of come with ``role`` set to ``null``, and
    only their name and description are visible: their projects, members and
    stats stay closed.

    Args:
        limit: The most organizations to return.
        offset: How many organizations to skip, for paging.

    Returns:
        The organizations on the requested page, with the user's role in each,
        or ``null`` where they are not a member.
    """
    visible = organization_members_db.list_visible_organizations(
        user.id, limit=limit, offset=offset
    )
    return [OrganizationRead.from_membership(o) for o in visible]


@organizations_router.get("/{organization_id}", responses=_NO_ACCESS)
def get_organization(
    organization_id: uuid.UUID,
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
) -> OrganizationRead:
    """Returns one of the signed-in user's organizations.

    Args:
        organization_id: The organization to return.

    Returns:
        The organization, with the user's role in it.

    Raises:
        AccessDeniedError: If the user is not a member of the organization, or it does
            not exist.
    """
    membership = organization_members_db.get_user_organization(
        user_id=user.id, organization_id=organization_id
    )
    if membership is None:
        raise AccessDeniedError("organization", organization_id)
    return OrganizationRead.from_membership(membership)


class OrganizationUpdate(BaseModel):
    """Body of an update-organization request; omitted fields are left unchanged."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None


@organizations_router.patch("/{organization_id}", responses=_NO_ACCESS)
def update_organization(
    organization_id: uuid.UUID,
    request: OrganizationUpdate,
    role: OrganizationAdminDep,
    organizations_db: OrganizationsDBDep,
) -> OrganizationRead:
    """Updates an organization's name or description; needs the admin role.

    Args:
        organization_id: The organization to update.
        request: The fields to change; omitted ones are left unchanged.

    Returns:
        The updated organization, with the user's role in it.

    Raises:
        AccessDeniedError: If the user lacks the admin role in the organization, or it
            does not exist.
    """
    organization = organizations_db.update(
        organization_id, name=request.name, description=request.description
    )
    if organization is None:
        raise AccessDeniedError("organization", organization_id)
    return OrganizationRead.from_db(organization, role)


@organizations_router.delete(
    "/{organization_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_NO_ACCESS
)
def delete_organization(
    organization_id: uuid.UUID,
    _: OrganizationAdminDep,
    organizations_db: OrganizationsDBDep,
    files_db: FilesDBDep,
    s3: S3Dep,
) -> None:
    """Deletes an organization with its projects, files and predictions.

    Needs the admin role. The database rows go first: if removing the files
    from S3 then fails, the request errors but leaves only unreferenced
    objects behind.

    Args:
        organization_id: The organization to delete.

    Raises:
        AccessDeniedError: If the user lacks the admin role in the organization, or it
            does not exist.
    """
    keys = files_db.list_organization_keys(organization_id)
    if not organizations_db.delete(organization_id):
        raise AccessDeniedError("organization", organization_id)
    if keys:
        s3.delete_many(keys)
