import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import ColumnElement, CursorResult, Select, and_, delete, select, update
from sqlalchemy.orm import Session, aliased

from .base import BaseDB
from .models import (
    File,
    Organization,
    OrganizationMember,
    OrganizationRole,
    Project,
    User,
)


@dataclass(frozen=True)
class Member:
    """A user as a member of one organization.

    Attributes:
        user: The member.
        role: What the member may do in the organization.
        joined_at: When the user was added.
    """

    user: User
    role: OrganizationRole
    joined_at: datetime


@dataclass(frozen=True)
class UserOrganization:
    """An organization as seen by one of its members.

    Attributes:
        organization: The organization.
        role: What the member may do in it.
        joined_at: When the member was added.
    """

    organization: Organization
    role: OrganizationRole
    joined_at: datetime


@dataclass(frozen=True)
class VisibleOrganization:
    """An organization as seen by any user, member or not.

    Attributes:
        organization: The organization.
        role: What the user may do in it, or ``None`` if they are not a member.
        joined_at: When the user was added, or ``None`` if they are not a member.
    """

    organization: Organization
    role: OrganizationRole | None
    joined_at: datetime | None


class OrganizationMembersDB(BaseDB):
    """Create, read, update and delete operations on organization memberships.

    An organization always keeps at least one admin: :meth:`update_member` and
    :meth:`delete_member` leave admins alone, and :meth:`demote` and
    :meth:`delete_admin` only succeed while another admin remains.
    """

    def add_member(
        self,
        *,
        user_id: uuid.UUID,
        organization_id: uuid.UUID,
        role: OrganizationRole = OrganizationRole.READ,
    ) -> OrganizationMember:
        """Makes a user a member of an organization.

        Args:
            user_id: The user's id.
            organization_id: The organization's id.
            role: What the user may do in the organization.

        Returns:
            The new membership.

        Raises:
            sqlalchemy.exc.IntegrityError: If the user is already a member, or
                the user or organization does not exist.
        """
        with self._sessions.begin() as session:
            membership = OrganizationMember(
                user_id=user_id, organization_id=organization_id, role=role
            )
            session.add(membership)
            return membership

    def get_organization_role(
        self, *, user_id: uuid.UUID, organization_id: uuid.UUID
    ) -> OrganizationRole | None:
        """Returns a user's role in an organization.

        Args:
            user_id: The user's id.
            organization_id: The organization's id.

        Returns:
            The role, or ``None`` if the user is not a member.
        """
        with self._sessions() as session:
            membership = session.get(OrganizationMember, (organization_id, user_id))
            return None if membership is None else membership.role

    def get_member(
        self, *, user_id: uuid.UUID, organization_id: uuid.UUID
    ) -> Member | None:
        """Returns one member of an organization.

        Args:
            user_id: The user's id.
            organization_id: The organization's id.

        Returns:
            The member, or ``None`` if the user is not a member.
        """
        query = (
            select(User, OrganizationMember.role, OrganizationMember.created_at)
            .select_from(User)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(*_membership(user_id=user_id, organization_id=organization_id))
        )
        with self._sessions() as session:
            row = session.execute(query).one_or_none()
        if row is None:
            return None
        user, role, joined_at = row
        return Member(user=user, role=role, joined_at=joined_at)

    def update_member(
        self, *, user_id: uuid.UUID, organization_id: uuid.UUID, role: OrganizationRole
    ) -> OrganizationMember | None:
        """Changes the role of a member who is not an admin, possibly to admin.

        Use :meth:`demote` for admins.

        Args:
            user_id: The user's id.
            organization_id: The organization's id.
            role: The new role.

        Returns:
            The updated membership, or ``None`` if the user is not a member or
            is an admin.
        """
        return self._update(
            OrganizationMember,
            [
                *_membership(user_id=user_id, organization_id=organization_id),
                OrganizationMember.role != OrganizationRole.ADMIN,
            ],
            {"role": role},
        )

    def demote(
        self, *, user_id: uuid.UUID, organization_id: uuid.UUID, role: OrganizationRole
    ) -> OrganizationMember | None:
        """Gives an admin a lesser role, unless they are the last admin.

        Args:
            user_id: The admin's id.
            organization_id: The organization's id.
            role: The new role; not admin.

        Returns:
            The updated membership, or ``None`` if the user is not an admin of
            the organization or is its only one.

        Raises:
            ValueError: If ``role`` is admin.
        """
        if role == OrganizationRole.ADMIN:
            raise ValueError("demote needs a role below admin")
        statement = (
            update(OrganizationMember)
            .where(
                *_admin_with_another(user_id=user_id, organization_id=organization_id)
            )
            .values(role=role)
            .returning(OrganizationMember)
        )
        with self._sessions.begin() as session:
            _lock_organization(session, organization_id)
            return session.scalar(statement)

    def list_members(
        self, organization_id: uuid.UUID, *, limit: int | None = 50, offset: int = 0
    ) -> list[Member]:
        """Lists an organization's members, ordered by email address.

        Args:
            organization_id: The organization's id.
            limit: The most members to return.
            offset: How many members to skip, for paging.

        Returns:
            The members on the requested page; none if the organization does
            not exist.
        """
        query = (
            select(User, OrganizationMember.role, OrganizationMember.created_at)
            .select_from(User)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == organization_id)
            .order_by(User.email, User.id)
            .limit(limit)
            .offset(offset)
        )
        with self._sessions() as session:
            return [
                Member(user=user, role=role, joined_at=joined_at)
                for user, role, joined_at in session.execute(query)
            ]

    def list_members_by_organization(
        self, organization_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, list[Member]]:
        """Lists the members of several organizations with one query.

        Meant for a part of the hierarchy, such as an organization and those below
        it, so every member list is returned whole, without paging.

        Args:
            organization_ids: The organizations whose members to list.

        Returns:
            Each requested organization's members, ordered by email address; an
            empty list for one without members or that does not exist.
        """
        members: dict[uuid.UUID, list[Member]] = {id: [] for id in organization_ids}
        query = (
            select(
                OrganizationMember.organization_id,
                User,
                OrganizationMember.role,
                OrganizationMember.created_at,
            )
            .select_from(User)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id.in_(organization_ids))
            .order_by(User.email, User.id)
        )
        with self._sessions() as session:
            for organization_id, user, role, joined_at in session.execute(query):
                members[organization_id].append(
                    Member(user=user, role=role, joined_at=joined_at)
                )
        return members

    def delete_member(self, *, user_id: uuid.UUID, organization_id: uuid.UUID) -> bool:
        """Removes a member who is not an admin; the user itself is kept.

        Use :meth:`delete_admin` for admins.

        Args:
            user_id: The user's id.
            organization_id: The organization's id.

        Returns:
            Whether a member was deleted: ``False`` if the user is not a member
            or is an admin.
        """
        return self._delete(
            OrganizationMember,
            [
                *_membership(user_id=user_id, organization_id=organization_id),
                OrganizationMember.role != OrganizationRole.ADMIN,
            ],
        )

    def delete_admin(self, *, user_id: uuid.UUID, organization_id: uuid.UUID) -> bool:
        """Removes an admin from an organization, unless they are the last admin.

        Args:
            user_id: The admin's id.
            organization_id: The organization's id.

        Returns:
            Whether the admin was deleted: ``False`` if the user is not an
            admin of the organization or is its only one.
        """
        statement = delete(OrganizationMember).where(
            *_admin_with_another(user_id=user_id, organization_id=organization_id)
        )
        with self._sessions.begin() as session:
            _lock_organization(session, organization_id)
            result = session.execute(statement)
            return cast(CursorResult[Any], result).rowcount > 0

    def list_user_organizations(
        self, user_id: uuid.UUID, *, limit: int | None = 50, offset: int = 0
    ) -> list[UserOrganization]:
        """Lists the organizations a user is a member of, ordered by name.

        Args:
            user_id: The user's id.
            limit: The most organizations to return.
            offset: How many organizations to skip, for paging.

        Returns:
            The organizations on the requested page, with the user's role.
        """
        query = (
            _user_organizations()
            .where(OrganizationMember.user_id == user_id)
            .order_by(Organization.name, Organization.id)
            .limit(limit)
            .offset(offset)
        )
        with self._sessions() as session:
            return [
                UserOrganization(organization=org, role=role, joined_at=joined_at)
                for org, role, joined_at in session.execute(query)
            ]

    def list_visible_organizations(
        self, user_id: uuid.UUID, *, limit: int | None = 50, offset: int = 0
    ) -> list[VisibleOrganization]:
        """Lists all organizations, ordered by name, with a user's role in each.

        One query: the user's own membership is joined in where it exists.

        Args:
            user_id: The user's id.
            limit: The most organizations to return.
            offset: How many organizations to skip, for paging.

        Returns:
            The organizations on the requested page, with the user's role, or
            ``None`` where they are not a member.
        """
        query = (
            select(Organization, OrganizationMember.role, OrganizationMember.created_at)
            .outerjoin(
                OrganizationMember,
                and_(
                    OrganizationMember.organization_id == Organization.id,
                    OrganizationMember.user_id == user_id,
                ),
            )
            .order_by(Organization.name, Organization.id)
            .limit(limit)
            .offset(offset)
        )
        with self._sessions() as session:
            return [
                VisibleOrganization(organization=org, role=role, joined_at=joined_at)
                for org, role, joined_at in session.execute(query)
            ]

    def get_user_organization(
        self, *, user_id: uuid.UUID, organization_id: uuid.UUID
    ) -> UserOrganization | None:
        """Returns an organization together with a member's role in it.

        Args:
            user_id: The user's id.
            organization_id: The organization's id.

        Returns:
            The organization and role, or ``None`` if the user is not a member
            or the organization does not exist.
        """
        query = _user_organizations().where(
            *_membership(user_id=user_id, organization_id=organization_id)
        )
        with self._sessions() as session:
            row = session.execute(query).one_or_none()
        if row is None:
            return None
        organization, role, joined_at = row
        return UserOrganization(
            organization=organization, role=role, joined_at=joined_at
        )

    def get_project_role(
        self, *, user_id: uuid.UUID, project_id: uuid.UUID
    ) -> OrganizationRole | None:
        """Returns a user's role in the organization owning a project.

        Args:
            user_id: The user's id.
            project_id: The project's id.

        Returns:
            The role, or ``None`` if the user is not a member or the project
            does not exist.
        """
        query = (
            select(OrganizationMember.role)
            .select_from(OrganizationMember)
            .join(
                Project, Project.organization_id == OrganizationMember.organization_id
            )
            .where(OrganizationMember.user_id == user_id, Project.id == project_id)
        )
        with self._sessions() as session:
            return session.scalar(query)

    def get_file_role(
        self, *, user_id: uuid.UUID, file_id: uuid.UUID
    ) -> OrganizationRole | None:
        """Returns a user's role in the organization owning a file.

        Args:
            user_id: The user's id.
            file_id: The stored file's id.

        Returns:
            The role, or ``None`` if the user is not a member or the file does
            not exist.
        """
        query = (
            select(OrganizationMember.role)
            .select_from(OrganizationMember)
            .join(
                Project, Project.organization_id == OrganizationMember.organization_id
            )
            .join(File, File.project_id == Project.id)
            .where(OrganizationMember.user_id == user_id, File.id == file_id)
        )
        with self._sessions() as session:
            return session.scalar(query)

    def user_is_in_organization(
        self, *, user_id: uuid.UUID, organization_id: uuid.UUID
    ) -> bool:
        """Returns whether a user is a member of an organization, in any role.

        Args:
            user_id: The user's id.
            organization_id: The organization's id.
        """
        query = select(
            select(OrganizationMember)
            .where(
                OrganizationMember.user_id == user_id,
                OrganizationMember.organization_id == organization_id,
            )
            .exists()
        )
        with self._sessions() as session:
            return bool(session.scalar(query))

    def user_is_in_project(self, *, user_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        """Returns whether a user is a member of the organization owning a project.

        Args:
            user_id: The user's id.
            project_id: The project's id.

        Returns:
            Whether the user belongs to the project's organization, in any role;
            ``False`` if the project does not exist.
        """
        query = select(
            select(OrganizationMember)
            .select_from(OrganizationMember)
            .join(
                Project, Project.organization_id == OrganizationMember.organization_id
            )
            .where(OrganizationMember.user_id == user_id, Project.id == project_id)
            .exists()
        )
        with self._sessions() as session:
            return bool(session.scalar(query))

    def user_can_access_file(self, *, user_id: uuid.UUID, file_id: uuid.UUID) -> bool:
        """Returns whether a user is a member of the organization owning a file.

        Args:
            user_id: The user's id.
            file_id: The stored file's id.

        Returns:
            Whether the user belongs to the organization of the file's project,
            in any role; ``False`` if the file does not exist.
        """
        query = select(
            select(OrganizationMember)
            .select_from(OrganizationMember)
            .join(
                Project, Project.organization_id == OrganizationMember.organization_id
            )
            .join(File, File.project_id == Project.id)
            .where(OrganizationMember.user_id == user_id, File.id == file_id)
            .exists()
        )
        with self._sessions() as session:
            return bool(session.scalar(query))


def _user_organizations() -> Select[Organization, OrganizationRole, datetime]:
    """Organizations joined with their memberships, before filtering."""
    return (
        select(Organization, OrganizationMember.role, OrganizationMember.created_at)
        .select_from(Organization)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
    )


def _admin_with_another(
    *, user_id: uuid.UUID, organization_id: uuid.UUID
) -> list[ColumnElement[bool]]:
    """Conditions matching an admin's membership while another admin remains."""
    other = aliased(OrganizationMember)
    another_admin = (
        select(other)
        .where(
            other.organization_id == organization_id,
            other.role == OrganizationRole.ADMIN,
            other.user_id != user_id,
        )
        .exists()
    )
    return [
        *_membership(user_id=user_id, organization_id=organization_id),
        OrganizationMember.role == OrganizationRole.ADMIN,
        another_admin,
    ]


def _lock_organization(session: Session, organization_id: uuid.UUID) -> None:
    """Locks an organization's row until the transaction ends.

    Admin changes take this lock first. Otherwise two admins demoting each
    other at once would each still see the other as admin, under Postgres'
    default isolation, and leave the organization without one.
    """
    session.execute(
        select(Organization.id)
        .where(Organization.id == organization_id)
        .with_for_update()
    )


def _membership(
    *, user_id: uuid.UUID, organization_id: uuid.UUID
) -> list[ColumnElement[bool]]:
    """Conditions matching one user's membership of one organization."""
    return [
        OrganizationMember.user_id == user_id,
        OrganizationMember.organization_id == organization_id,
    ]
