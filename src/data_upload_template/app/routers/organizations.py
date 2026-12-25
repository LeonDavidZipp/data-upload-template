"""Endpoints for organizations, such as the sorting plants using the tool.

Anyone signed in may create an organization and becomes its admin. Everyone can
list all organizations, to see which exist; only members see one in detail,
with its projects, and only admins may change or delete it.

Organizations form trees: one may be created below another, such as a department
below its company, and moved within its tree. The top of a tree is its root.
Roles are not inherited: an admin of a company is not an admin of its
departments, unless made one there too.
"""

from __future__ import annotations

import uuid
from functools import cached_property
from typing import Annotated, Any, Self, cast

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field, computed_field

from ...db import (
    Name,
    Organization,
    OrganizationMembersDB,
    OrganizationRead,
    OrganizationRole,
    OrganizationsDB,
    UserOrganization,
    VisibleOrganization,
)
from ..dependencies import (
    FilesDBDep,
    OrganizationAccessDep,
    OrganizationAdminDep,
    OrganizationMembersDBDep,
    OrganizationsDBDep,
    S3Dep,
    UserDep,
)
from ..exceptions import AccessDeniedError, InvalidMoveError, OrganizationNotFoundError
from ._shared import Limit, Offset

organizations_router = APIRouter(prefix="/organizations", tags=["organizations"])

_NO_ACCESS: dict[int | str, dict[str, Any]] = {
    status.HTTP_403_FORBIDDEN: {
        "description": "Not a member of the organization, or lacking the role"
    }
}

_NO_PARENT: dict[int | str, dict[str, Any]] = _NO_ACCESS | {
    status.HTTP_404_NOT_FOUND: {"description": "The parent organization does not exist"}
}


class OrganizationCreate(BaseModel):
    """Body of a create-organization request."""

    name: Name
    description: str | None = None
    parent_id: uuid.UUID | None = Field(
        default=None,
        description="The organization to create it below; needs the admin role there.",
    )


class OrganizationWithRole(OrganizationRead):
    """An organization, with the signed-in user's role in it.

    ``role`` is ``null`` only in ``GET /organizations/all``, for those the user
    is not a member of.
    """

    role: OrganizationRole | None

    @classmethod
    def from_role(
        cls, organization: Organization, role: OrganizationRole | None
    ) -> Self:
        """Builds the response from an organization and the user's role."""
        return cls(**OrganizationRead.from_db(organization).model_dump(), role=role)

    @classmethod
    def from_membership(
        cls, membership: UserOrganization | VisibleOrganization
    ) -> Self:
        """Builds the response from an organization as the user sees it."""
        return cls.from_role(membership.organization, membership.role)


MaxDepth = Annotated[
    int | None, Query(ge=1, description="How many levels to go; all if omitted.")
]


@organizations_router.post(
    "", status_code=status.HTTP_201_CREATED, responses=_NO_PARENT
)
def create_organization(
    request: OrganizationCreate,
    user: UserDep,
    organizations_db: OrganizationsDBDep,
    organization_members_db: OrganizationMembersDBDep,
) -> OrganizationWithRole:
    """Creates an organization with the signed-in user as its admin.

    Args:
        request: The organization's name and description, and optionally the
            organization to create it below.

    Returns:
        The new organization, with the user's admin role.

    Raises:
        OrganizationNotFoundError: If the parent does not exist.
        AccessDeniedError: If the user lacks the admin role in the parent.
    """
    root_id = None
    if request.parent_id is not None:
        parent = _admin_organization(
            request.parent_id, user.id, organizations_db, organization_members_db
        )
        root_id = _root_of(parent)
    organization = organizations_db.create(
        request.name,
        request.description,
        admin_id=user.id,
        parent_id=request.parent_id,
        root_id=root_id,
    )
    return OrganizationWithRole.from_role(organization, OrganizationRole.ADMIN)


@organizations_router.get("")
def list_organizations(
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[OrganizationWithRole]:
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
    return [OrganizationWithRole.from_membership(m) for m in memberships]


@organizations_router.get("/all")
def list_visible_organizations(
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[OrganizationWithRole]:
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
    return [OrganizationWithRole.from_membership(o) for o in visible]


@organizations_router.get("/{organization_id}", responses=_NO_ACCESS)
def get_organization(
    organization_id: uuid.UUID,
    user: UserDep,
    organization_members_db: OrganizationMembersDBDep,
) -> OrganizationWithRole:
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
    return OrganizationWithRole.from_membership(membership)


class OrganizationUpdate(BaseModel):
    """Body of an update-organization request; omitted fields are left unchanged."""

    name: Name | None = None
    description: str | None = None


@organizations_router.patch("/{organization_id}", responses=_NO_ACCESS)
def update_organization(
    organization_id: uuid.UUID,
    request: OrganizationUpdate,
    role: OrganizationAdminDep,
    organizations_db: OrganizationsDBDep,
) -> OrganizationWithRole:
    """Updates an organization's name or description; needs the admin role.

    Args:
        organization_id: The organization to update.
        request: The fields to change; omitted ones are left unchanged.

    Returns:
        The updated organization, with the user's role in it.

    Raises:
        AccessDeniedError: If the user lacks the admin role in the organization, or it
            does not exist.
        OrganizationNotFoundError: If it was deleted after the role was checked.
    """
    organization = organizations_db.update(
        organization_id, name=request.name, description=request.description
    )
    if organization is None:
        raise OrganizationNotFoundError(organization_id)
    return OrganizationWithRole.from_role(organization, role)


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
        OrganizationNotFoundError: If it was deleted after the role was checked.
    """
    keys = files_db.list_organization_keys(organization_id)
    if not organizations_db.delete(organization_id):
        raise OrganizationNotFoundError(organization_id)
    if keys:
        s3.delete_many(keys)


class OrganizationMove(BaseModel):
    """Body of a move-organization request."""

    parent_id: uuid.UUID = Field(
        description="The organization to move it below, in the same tree; needs "
        + "the admin role there."
    )


_MOVE_RESPONSES: dict[int | str, dict[str, Any]] = _NO_PARENT | {
    status.HTTP_409_CONFLICT: {
        "description": "The new parent is the organization itself or lies below it"
    },
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "description": "A top-level organization, or a parent in another tree"
    },
}


@organizations_router.post("/{organization_id}/move", responses=_MOVE_RESPONSES)
def move_organization(
    organization_id: uuid.UUID,
    request: OrganizationMove,
    role: OrganizationAdminDep,
    user: UserDep,
    organizations_db: OrganizationsDBDep,
    organization_members_db: OrganizationMembersDBDep,
) -> OrganizationWithRole:
    """Moves an organization, with everything below it, to another parent.

    Needs the admin role in the organization and in the new parent. Moves stay
    within one tree, so top-level organizations cannot be moved.

    Args:
        organization_id: The organization to move.
        request: Its new parent.

    Returns:
        The moved organization, with the user's role in it.

    Raises:
        AccessDeniedError: If the user lacks the admin role in either, or the
            organization does not exist.
        OrganizationNotFoundError: If the new parent does not exist.
        InvalidMoveError: If the organization is a top-level one, or the new
            parent belongs to another tree.
        CircularHierarchyError: If the new parent is the organization itself or
            lies below it.
    """
    parent = _admin_organization(
        request.parent_id, user.id, organizations_db, organization_members_db
    )
    organization = organizations_db.get(organization_id)
    if organization is None:
        raise OrganizationNotFoundError(organization_id)
    if organization.root_id is None:
        raise InvalidMoveError("a top-level organization cannot be moved")
    if _root_of(parent) != organization.root_id:
        raise InvalidMoveError("the new parent belongs to another tree")

    moved = organizations_db.move(organization_id, parent_id=parent.id)
    if moved is None:
        raise OrganizationNotFoundError(organization_id)
    return OrganizationWithRole.from_role(moved, role)


class OrganizationTree(OrganizationRead):
    """An organization with the organizations below it, nested level by level.

    Every node describes its own subtree, so a frontend can, for example, show
    a count next to a collapsed branch without walking it. The counts cover only
    what was returned: with a ``max_depth``, deeper organizations are left out.

    Attributes:
        depth: How far below the requested organization it is; 0 for that one.
        children: The organizations directly below it, oldest first.
    """

    depth: int
    children: list[OrganizationTree] = []

    @computed_field
    @cached_property
    def child_count(self) -> int:
        """How many organizations are directly below it."""
        return len(self.children)

    @computed_field
    @cached_property
    def descendant_count(self) -> int:
        """How many organizations are below it, on all levels."""
        return sum(1 + child.descendant_count for child in self.children)

    @computed_field
    @cached_property
    def height(self) -> int:
        """How many levels lie below it; 0 if nothing does."""
        return max((1 + child.height for child in self.children), default=0)


@organizations_router.get("/{organization_id}/tree", responses=_NO_ACCESS)
def get_tree(
    organization_id: uuid.UUID,
    _: OrganizationAccessDep,
    organizations_db: OrganizationsDBDep,
    max_depth: MaxDepth = None,
) -> OrganizationTree:
    """Returns an organization with everything below it, nested, for rendering
    the hierarchy; needs membership in it.

    The whole tree is read with one query and nested here.

    Args:
        organization_id: The organization at the top of the returned tree.
        max_depth: How many levels down to go: 1 includes only its children.

    Returns:
        The organization, whose ``children`` hold the organizations directly
        below it, oldest first, and so on down. Each node also gives its depth
        and how much lies below it.

    Raises:
        AccessDeniedError: If the user is not a member of the organization, or it
            does not exist.
        OrganizationNotFoundError: If it was deleted after access was checked.
    """
    top = organizations_db.get(organization_id)
    if top is None:
        raise OrganizationNotFoundError(organization_id)
    below = organizations_db.list_children(organization_id, max_depth=max_depth)

    nodes = {top.id: _tree_node(top, depth=0)}
    for organization in below:
        parent = nodes[cast(uuid.UUID, organization.parent_id)]
        node = _tree_node(organization, depth=parent.depth + 1)
        parent.children.append(node)
        nodes[organization.id] = node
    return nodes[top.id]


@organizations_router.get("/{organization_id}/children", responses=_NO_ACCESS)
def list_children(
    organization_id: uuid.UUID,
    _: OrganizationAccessDep,
    organizations_db: OrganizationsDBDep,
    max_depth: MaxDepth = None,
) -> list[OrganizationRead]:
    """Lists the organizations below one, level by level; needs membership in it.

    Args:
        organization_id: The organization whose descendants to list.
        max_depth: How many levels down to go: 1 lists only its children.

    Returns:
        The organizations below it, closest first.

    Raises:
        AccessDeniedError: If the user is not a member of the organization, or it
            does not exist.
    """
    children = organizations_db.list_children(organization_id, max_depth=max_depth)
    return [OrganizationRead.from_organization(child) for child in children]


@organizations_router.get("/{organization_id}/parents", responses=_NO_ACCESS)
def list_parents(
    organization_id: uuid.UUID,
    _: OrganizationAccessDep,
    organizations_db: OrganizationsDBDep,
    max_depth: MaxDepth = None,
) -> list[OrganizationRead]:
    """Lists the organizations above one, up to the top; needs membership in it.

    Args:
        organization_id: The organization whose ancestors to list.
        max_depth: How many levels up to go: 1 lists only its parent.

    Returns:
        The organizations above it, from its parent to the top.

    Raises:
        AccessDeniedError: If the user is not a member of the organization, or it
            does not exist.
    """
    parents = organizations_db.list_parents(organization_id, max_depth=max_depth)
    return [OrganizationRead.from_organization(parent) for parent in parents]


def _admin_organization(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    organizations_db: OrganizationsDB,
    organization_members_db: OrganizationMembersDB,
) -> Organization:
    """Returns an organization in which the user has the admin role.

    Raises:
        OrganizationNotFoundError: If the organization does not exist.
        AccessDeniedError: If the user lacks the admin role there.
    """
    organization = organizations_db.get(organization_id)
    if organization is None:
        raise OrganizationNotFoundError(organization_id)
    role = organization_members_db.get_organization_role(
        user_id=user_id, organization_id=organization_id
    )
    if role != OrganizationRole.ADMIN:
        raise AccessDeniedError("organization", organization_id)
    return organization


def _root_of(organization: Organization) -> uuid.UUID:
    """The id of the top of an organization's tree."""
    return organization.root_id or organization.id


def _tree_node(organization: Organization, *, depth: int) -> OrganizationTree:
    """Builds a tree node without children, which are added as they are found."""
    return OrganizationTree(
        **OrganizationRead.from_organization(organization).model_dump(), depth=depth
    )
