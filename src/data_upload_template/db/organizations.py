import uuid
from typing import Any

from sqlalchemy import CTE, literal, select
from sqlalchemy.sql.base import ReadOnlyColumnCollection
from sqlalchemy.sql.elements import KeyedColumnElement

from .base import BaseDB, Page, given
from .models import Organization, OrganizationMember, OrganizationRole


class OrganizationsDB(BaseDB):
    """Create, read and update operations on organizations and their members."""

    def create(
        self,
        name: str,
        description: str | None = None,
        *,
        admin_id: uuid.UUID,
        parent_id: uuid.UUID | None = None,
        root_id: uuid.UUID | None = None,
    ) -> Organization:
        """Creates an organization with its first admin.

        The organization and the admin's membership are written in one
        transaction, so neither exists without the other.

        Args:
            name: A short, human-readable name.
            description: An optional longer description.
            admin_id: The user to make the organization's admin.
            parent_id: The organization this one sits directly below; ``None``
                for a top-level organization.
            root_id: The top-level organization of this one's hierarchy.

        Returns:
            The new organization.

        Raises:
            sqlalchemy.exc.IntegrityError: If the admin, the parent or the root
                does not exist.
        """
        organization = Organization(
            id=uuid.uuid4(),
            name=name,
            description=description,
            parent_id=parent_id,
            root_id=root_id,
        )
        with self._sessions.begin() as session:
            session.add(organization)
            session.add(
                OrganizationMember(
                    organization_id=organization.id,
                    user_id=admin_id,
                    role=OrganizationRole.ADMIN,
                )
            )
        return organization

    def update(
        self,
        id: uuid.UUID,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> Organization | None:
        """Updates an organization's name or description; ``None`` leaves a field
        unchanged.

        Args:
            id: The organization's id.
            name: The new name.
            description: The new description.

        Returns:
            The updated organization, or ``None`` if it does not exist.
        """
        values = given(name=name, description=description)
        return self._update(Organization, [Organization.id == id], values)

    def move(
        self,
        id: uuid.UUID,
        *,
        parent_id: uuid.UUID | None,
        root_id: uuid.UUID | None,
    ) -> Organization | None:
        """Moves an organization to another place in the hierarchy.

        Both fields are always written, so ``None`` really sets them to ``NULL``:
        a ``parent_id`` of ``None`` makes the organization a top-level one.
        Neither cycles nor the roots of the organizations below it are checked or
        updated here.

        Args:
            id: The organization's id.
            parent_id: The organization it is to sit directly below, or ``None``.
            root_id: The top-level organization of its new hierarchy.

        Returns:
            The moved organization, or ``None`` if it does not exist.
        """

        values = {"parent_id": parent_id, "root_id": root_id}
        self._update(Organization, [Organization.id == id], values)

    def get(self, id: uuid.UUID) -> Organization | None:
        """Returns one organization.

        Args:
            id: The organization's id.

        Returns:
            The organization, or ``None`` if it does not exist.
        """
        with self._sessions() as session:
            return session.get(Organization, id)

    def list_children(
        self, id: uuid.UUID, *, max_depth: int | None = None
    ) -> list[Organization]:
        """Lists the organizations below one, closest first.

        Args:
            id: The organization whose descendants to list. It is not included.
            max_depth: How many levels down to go: 1 lists only its children.
                ``None`` lists all levels.

        Returns:
            The organizations, level by level and oldest first within a level;
            empty if it has none or does not exist.
        """
        tree = _tree(id, max_depth)
        query = (
            select(Organization)
            .join(tree, Organization.id == tree.c.id)
            .order_by(tree.c.depth, Organization.created_at, Organization.id)
        )
        with self._sessions() as session:
            return list(session.scalars(query))

    def list_child_ids(
        self, id: uuid.UUID, *, max_depth: int | None = None
    ) -> list[uuid.UUID]:
        """Returns the ids of the organizations below one, closest first.

        Like :meth:`list_children`, but reads only the ids, for example to check
        access to all of them.

        Args:
            id: The organization whose descendants to find. It is not included.
            max_depth: How many levels down to go: 1 finds only its children.
                ``None`` finds all levels.

        Returns:
            The ids, in the same order as :meth:`list_children`; empty if it has
            none or does not exist.
        """
        tree = _tree(id, max_depth)
        query = (
            select(Organization.id)
            .join(tree, Organization.id == tree.c.id)
            .order_by(tree.c.depth, Organization.created_at, Organization.id)
        )
        with self._sessions() as session:
            return list(session.scalars(query))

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

    def delete(self, id: uuid.UUID) -> bool:
        """Deletes an organization with its memberships, projects and file
        records.

        The files themselves stay in S3; delete them there separately.

        Args:
            id: The organization's id.

        Returns:
            Whether the organization existed.
        """
        return self._delete(Organization, [Organization.id == id])


def _tree(
    id: uuid.UUID, max_depth: int | None
) -> CTE[ReadOnlyColumnCollection[str, KeyedColumnElement[Any]]]:
    """Builds a recursive query of the organizations below one.

    Args:
        id: The organization to start from. It is not included.
        max_depth: How many levels down to go; ``None`` for all.

    Returns:
        A common table expression with the columns ``id`` and ``depth``, where the
        organization's children have depth 1, their children 2, and so on.
    """
    tree = (
        select(Organization.id, literal(1).label("depth"))
        .where(Organization.parent_id == id)
        .cte("tree", recursive=True)
    )
    parent = tree.alias()
    step = select(Organization.id, parent.c.depth + 1).join(
        parent, Organization.parent_id == parent.c.id
    )
    if max_depth is not None:
        step = step.where(parent.c.depth < max_depth)
    return tree.union_all(step)
