import uuid

from sqlalchemy import select

from .base import BaseDB, Page, given
from .models import Organization, OrganizationRole, OrganizationUser


class OrganizationsDB(BaseDB):
    """Create, read and update operations on organizations and their members."""

    def create(
        self,
        name: str,
        description: str | None = None,
        *,
        admin_id: uuid.UUID | None = None,
    ) -> Organization:
        """Creates an organization, optionally with a first admin.

        The organization and the admin's membership are written in one
        transaction, so neither exists without the other.

        Args:
            name: A short, human-readable name.
            description: An optional longer description.
            admin_id: A user to make the organization's admin.

        Returns:
            The new organization.

        Raises:
            sqlalchemy.exc.IntegrityError: If the admin does not exist.
        """
        organization = Organization(id=uuid.uuid4(), name=name, description=description)
        with self._sessions.begin() as session:
            session.add(organization)
            if admin_id is not None:
                session.add(
                    OrganizationUser(
                        organization_id=organization.id,
                        user_id=admin_id,
                        role=OrganizationRole.ADMIN,
                    )
                )
        return organization

    def update(
        self,
        organization_id: uuid.UUID,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> Organization | None:
        """Updates an organization's name or description; ``None`` leaves a field
        unchanged.

        Args:
            organization_id: The organization's id.
            name: The new name.
            description: The new description.

        Returns:
            The updated organization, or ``None`` if it does not exist.
        """
        values = given(name=name, description=description)
        return self._update(Organization, [Organization.id == organization_id], values)

    def get(self, organization_id: uuid.UUID) -> Organization | None:
        """Returns one organization.

        Args:
            organization_id: The organization's id.

        Returns:
            The organization, or ``None`` if it does not exist.
        """
        with self._sessions() as session:
            return session.get(Organization, organization_id)

    def list(self, *, limit: int | None = 50, offset: int = 0) -> Page[Organization]:
        """Lists organizations, newest first.

        Args:
            limit: The most organizations to return; ``None`` returns all.
            offset: How many organizations to skip, for paging.

        Returns:
            The organizations on the requested page, and how many there are in
            all.
        """
        query = select(Organization).order_by(
            Organization.created_at.desc(), Organization.id
        )
        with self._sessions() as session:
            return self._page(session, query, limit=limit, offset=offset)

    def delete(self, organization_id: uuid.UUID) -> bool:
        """Deletes an organization with its memberships, projects and file
        records.

        The files themselves stay in S3; delete them there separately.

        Args:
            organization_id: The organization's id.

        Returns:
            Whether the organization existed.
        """
        return self._delete(Organization, [Organization.id == organization_id])
