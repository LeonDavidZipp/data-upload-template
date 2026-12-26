import uuid
from typing import Any

from sqlalchemy import (
    CTE,
    ColumnElement,
    ScalarSelect,
    Select,
    false,
    func,
    literal,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.sql.base import ReadOnlyColumnCollection
from sqlalchemy.sql.elements import KeyedColumnElement

from .base import BaseDB, Page, given
from .models import Organization, OrganizationMember, OrganizationRole


class CircularHierarchyError(Exception):
    """Raised when a move would make an organization its own ancestor.

    Attributes:
        id: The organization that was to be moved.
        parent_id: The parent it was to be moved under.
    """

    def __init__(self, id: uuid.UUID, parent_id: uuid.UUID) -> None:
        self.id = id
        self.parent_id = parent_id
        super().__init__(f"organization {id} cannot be placed under {parent_id}")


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
    ) -> Organization | None:
        """Moves an organization to another place in the hierarchy.

        Its new root follows from the new parent: the parent's root, or the parent
        itself if that is a top-level organization. The organizations below it
        move along, but their ``root_id`` is not updated, so keep moves within one
        hierarchy.

        The cycle check, finding the root and the move are one statement. Only if
        it changes nothing does a second one find out why. Before it, the move
        locks the roots of both trees involved, so moves in the same tree run one
        after the other: two moves at once could otherwise each pass the cycle
        check and form a cycle together, such as A below B and B below A.

        Args:
            id: The organization to move.
            parent_id: The organization it is to sit directly below, or ``None`` to
                make it a top-level organization.

        Returns:
            The moved organization, or ``None`` if it does not exist.

        Raises:
            CircularHierarchyError: If the new parent is the organization itself or
                lies below it.
            sqlalchemy.exc.IntegrityError: If the new parent does not exist.
        """
        root_id = None if parent_id is None else _root_of(parent_id)
        statement = (
            update(Organization)
            .where(Organization.id == id, ~_is_circular(id, parent_id))
            .values(parent_id=parent_id, root_id=root_id)
            .returning(Organization)
        )
        with self._sessions.begin() as session:
            session.execute(_lock_roots(id, parent_id))
            moved = session.scalar(statement)
            if (
                moved is None
                and session.get(Organization, id) is not None
                and parent_id is not None
            ):
                raise CircularHierarchyError(id, parent_id)
            return moved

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
        tree = child_tree(id, max_depth)
        query = (
            select(Organization)
            .select_from(Organization)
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
        tree = child_tree(id, max_depth)
        query = (
            select(Organization.id)
            .select_from(Organization)
            .join(tree, Organization.id == tree.c.id)
            .order_by(tree.c.depth, Organization.created_at, Organization.id)
        )
        with self._sessions() as session:
            return list(session.scalars(query))

    def list_parents(
        self, id: uuid.UUID, *, max_depth: int | None = None
    ) -> list[Organization]:
        """Lists the organizations above one, closest first.

        Args:
            id: The organization whose ancestors to list. It is not included.
            max_depth: How many levels up to go: 1 lists only its parent. ``None``
                lists all levels, up to the top-level organization.

        Returns:
            The organizations, from its parent to the top; empty if it is a
            top-level organization or does not exist.
        """
        tree = _parent_tree(id, max_depth)
        query = (
            select(Organization)
            .select_from(Organization)
            .join(tree, Organization.id == tree.c.id)
            .order_by(tree.c.depth)
        )
        with self._sessions() as session:
            return list(session.scalars(query))

    def list_parent_ids(
        self, id: uuid.UUID, *, max_depth: int | None = None
    ) -> list[uuid.UUID]:
        """Returns the ids of the organizations above one, closest first.

        Like :meth:`list_parents`, but reads only the ids, for example to check
        whether a user has a role in any of them.

        Args:
            id: The organization whose ancestors to find. It is not included.
            max_depth: How many levels up to go: 1 finds only its parent. ``None``
                finds all levels, up to the top-level organization.

        Returns:
            The ids, in the same order as :meth:`list_parents`; empty if it is a
            top-level organization or does not exist.
        """
        tree = _parent_tree(id, max_depth)
        query = select(tree.c.id).order_by(tree.c.depth)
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
        """Deletes an organization with everything below it: its
        suborganizations, and the memberships, projects and file records of all
        of them.

        The files themselves stay in S3; delete them there separately, with the
        keys from :meth:`FilesDB.list_organization_keys`.

        Args:
            id: The organization's id.

        Returns:
            Whether the organization existed.
        """
        return self._delete(Organization, [Organization.id == id])


def _is_circular(id: uuid.UUID, parent_id: uuid.UUID | None) -> ColumnElement[bool]:
    """Builds a condition that is true if a parent would make a cycle.

    That is the case if the new parent is the organization itself or lies below
    it: the organization would then be its own ancestor. The check walks up from
    the new parent, which reads one row per level, rather than the whole subtree.

    Being an expression, it can be part of the statement that sets the parent:

    ```python
    update(Organization).where(Organization.id == id, ~_is_circular(id, parent_id))
    ```

    Args:
        id: The organization to move.
        parent_id: Its new parent; ``None`` makes it a top-level organization.
    """
    if parent_id is None:
        return false()
    if parent_id == id:
        return true()
    ancestors = _parent_tree(parent_id, None)
    return select(ancestors.c.id).where(ancestors.c.id == id).exists()


def child_tree(
    id: uuid.UUID, max_depth: int | None
) -> CTE[ReadOnlyColumnCollection[str, KeyedColumnElement[Any]]]:
    """Builds a recursive query of the organizations below one.

    It starts with the organization's children, then repeatedly adds the children
    of what it found so far. In plain SQL:

    ```sql
    WITH RECURSIVE tree(id, depth) AS (
        SELECT id, 1 FROM organizations WHERE parent_id = :id
      UNION ALL
        SELECT o.id, t.depth + 1
        FROM organizations o JOIN tree t ON o.parent_id = t.id
        WHERE t.depth < :max_depth  -- only with a max_depth
    )
    ```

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
    step = (
        select(Organization.id, parent.c.depth + 1)
        .select_from(Organization)
        .join(parent, Organization.parent_id == parent.c.id)
    )
    if max_depth is not None:
        step = step.where(parent.c.depth < max_depth)
    return tree.union_all(step)


def _parent_tree(
    id: uuid.UUID, max_depth: int | None
) -> CTE[ReadOnlyColumnCollection[str, KeyedColumnElement[Any]]]:
    """Builds a recursive query of the organizations above one.

    It starts with the organization's parent, then repeatedly adds the parent of
    the last one found, until it reaches the top. In plain SQL:

    ```sql
    WITH RECURSIVE parent_tree(id, depth) AS (
        SELECT parent_id, 1 FROM organizations
        WHERE id = :id AND parent_id IS NOT NULL
      UNION ALL
        SELECT o.parent_id, t.depth + 1
        FROM organizations o JOIN parent_tree t ON o.id = t.id
        WHERE o.parent_id IS NOT NULL
          AND t.depth < :max_depth  -- only with a max_depth
    )
    ```

    Args:
        id: The organization to start from. It is not included.
        max_depth: How many levels up to go; ``None`` for all.

    Returns:
        A common table expression with the columns ``id`` and ``depth``, where the
        organization's parent has depth 1, its parent 2, and so on.
    """
    tree = (
        select(Organization.parent_id.label("id"), literal(1).label("depth"))
        .where(Organization.id == id, Organization.parent_id.is_not(None))
        .cte("parent_tree", recursive=True)
    )
    child = tree.alias()
    step = (
        select(Organization.parent_id, child.c.depth + 1)
        .select_from(Organization)
        .join(child, Organization.id == child.c.id)
        .where(Organization.parent_id.is_not(None))
    )
    if max_depth is not None:
        step = step.where(child.c.depth < max_depth)
    return tree.union_all(step)


def _lock_roots(id: uuid.UUID, parent_id: uuid.UUID | None) -> Select[uuid.UUID]:
    """Builds a query that locks the roots of an organization's tree and of the
    tree of its new parent, until the transaction ends.

    The roots are locked in the order of their ids, so two moves between the
    same two trees cannot each hold one lock and wait for the other. Each
    statement after it sees the changes of moves that held the locks before.

    The lock is ``FOR NO KEY UPDATE``, the one Postgres takes for an ``UPDATE``
    that leaves the key alone. Two moves still wait for each other, but rows that
    only refer to a root, such as its projects, members and suborganizations, can
    be added meanwhile: their foreign key check takes ``FOR KEY SHARE``, which
    only ``FOR UPDATE`` would block. In plain SQL:

    ```sql
    SELECT id FROM organizations
    WHERE id = (SELECT coalesce(root_id, id) FROM organizations WHERE id = :id)
       OR id = (SELECT coalesce(root_id, id) FROM organizations WHERE id = :parent_id)
    ORDER BY id
    FOR NO KEY UPDATE
    ```

    Args:
        id: The organization to move.
        parent_id: Its new parent, or ``None`` if it is to become top-level.
    """
    roots = [Organization.id == _root_of(id)]
    if parent_id is not None:
        roots.append(Organization.id == _root_of(parent_id))
    return (
        select(Organization.id)
        .where(or_(*roots))
        .order_by(Organization.id)
        .with_for_update(key_share=True)
    )


def _root_of(id: uuid.UUID) -> ScalarSelect[uuid.UUID]:
    """Builds a subquery for the top-level organization of an organization's tree.

    That is its ``root_id``, or its own id if it is a top-level organization
    itself, so no recursion is needed. In plain SQL:

    ```sql
    SELECT coalesce(root_id, id) FROM organizations WHERE id = :id
    ```

    Args:
        id: The organization whose root to find.

    Returns:
        A scalar subquery; ``NULL`` if the organization does not exist.
    """
    return (
        select(func.coalesce(Organization.root_id, Organization.id))
        .where(Organization.id == id)
        .scalar_subquery()
    )
