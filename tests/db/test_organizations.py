import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from data_upload_template.db import (
    File,
    Organization,
    OrganizationMember,
    OrganizationMembersDB,
    OrganizationRole,
    OrganizationsDB,
    Project,
    ProjectsDB,
    User,
    UsersDB,
)
from data_upload_template.db.organizations import (
    CircularHierarchyError,
    _lock_roots,  # pyright: ignore[reportPrivateUsage]
)
from tests._db import create_project, database_time


class Tree(NamedTuple):
    """A small hierarchy: ``root`` has ``child`` and then ``sibling`` below it, and
    ``grandchild`` sits below ``child``."""

    root: Organization
    child: Organization
    sibling: Organization
    grandchild: Organization


@pytest.fixture
def tree(organizations_db: OrganizationsDB, user_id: uuid.UUID) -> Tree:
    root = organizations_db.create("Root", admin_id=user_id)

    def below(parent: Organization, name: str) -> Organization:
        return organizations_db.create(
            name, admin_id=user_id, parent_id=parent.id, root_id=root.id
        )

    child = below(root, "Child")
    sibling = below(root, "Sibling")
    return Tree(root, child, sibling, below(child, "Grandchild"))


# --- create ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("Acme", None),
        ("Acme", "Makes everything"),
        ("Acme", ""),
        ("x" * 255, None),
        ("ß" * 255, None),
        ("  padded  ", "two\nlines"),
    ],
)
def test_create_stores_organization(
    organizations_db: OrganizationsDB,
    fresh_database: sa.Engine,
    user_id: uuid.UUID,
    name: str,
    description: str | None,
):
    before = database_time(fresh_database)
    created = organizations_db.create(name, description, admin_id=user_id)
    after = database_time(fresh_database)

    stored = organizations_db.get(created.id)

    assert stored is not None
    for organization in (created, stored):
        assert organization.id == created.id
        assert organization.name == name
        assert organization.description == description
        assert before <= organization.created_at <= after
        assert organization.updated_at == organization.created_at


def test_create_allows_duplicate_names(
    organizations_db: OrganizationsDB, user_id: uuid.UUID
):
    first = organizations_db.create("Acme", admin_id=user_id)
    second = organizations_db.create("Acme", admin_id=user_id)

    assert first.id != second.id
    all_organizations = organizations_db.list()
    assert all_organizations.total == 2
    assert all_organizations.items[0].name == all_organizations.items[1].name
    assert all_organizations.items[0].name == "Acme"


def test_create_with_too_long_name_raises(
    organizations_db: OrganizationsDB, user_id: uuid.UUID
):
    with pytest.raises(DataError):
        organizations_db.create("x" * 256, admin_id=user_id)

    assert organizations_db.list().total == 0


def test_create_adds_only_the_admin_as_member(
    organizations_db: OrganizationsDB,
    organization_members_db: OrganizationMembersDB,
    user: User,
    other_user: User,
):
    organization = organizations_db.create("Acme", admin_id=user.id)

    def role(member: User) -> OrganizationRole | None:
        return organization_members_db.get_organization_role(
            user_id=member.id, organization_id=organization.id
        )

    assert role(user) == OrganizationRole.ADMIN
    assert role(other_user) is None


def test_create_with_nonexistent_admin_creates_nothing(
    organizations_db: OrganizationsDB,
):
    with pytest.raises(IntegrityError):
        organizations_db.create("Acme", admin_id=uuid.uuid4())

    assert organizations_db.list().total == 0


def test_create_stores_parent_and_root(
    organizations_db: OrganizationsDB, user_id: uuid.UUID, tree: Tree
):
    created = organizations_db.create(
        "Team", admin_id=user_id, parent_id=tree.child.id, root_id=tree.root.id
    )

    stored = organizations_db.get(created.id)
    assert stored is not None
    assert stored.parent_id == tree.child.id
    assert stored.root_id == tree.root.id


def test_create_with_nonexistent_parent_raises(
    organizations_db: OrganizationsDB, user_id: uuid.UUID
):
    with pytest.raises(IntegrityError):
        organizations_db.create("Team", admin_id=user_id, parent_id=uuid.uuid4())

    assert organizations_db.list().total == 0


# --- update ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"name": "New"},
        {"description": "New"},
        {"name": "New", "description": "New"},
        {"description": ""},
    ],
    ids=str,
)
def test_update_changes_only_given_fields(
    organizations_db: OrganizationsDB,
    organization: Organization,
    values: dict[str, str],
):
    initial = {"name": organization.name, "description": organization.description}

    updated = organizations_db.update(organization.id, **values)
    stored = organizations_db.get(organization.id)

    for changed in (updated, stored):
        assert changed is not None
        assert changed.id == organization.id
        assert {
            "name": changed.name,
            "description": changed.description,
        } == initial | values
        assert changed.created_at == organization.created_at
        assert changed.updated_at > organization.updated_at


@pytest.mark.parametrize("values", [{}, {"name": None, "description": None}], ids=str)
def test_update_without_values_changes_nothing(
    organizations_db: OrganizationsDB,
    organization: Organization,
    values: dict[str, None],
):
    updated = organizations_db.update(organization.id, **values)
    stored = organizations_db.get(organization.id)

    for unchanged in (updated, stored):
        assert unchanged is not None
        assert unchanged.id == organization.id
        assert unchanged.name == organization.name
        assert unchanged.description == organization.description
        assert unchanged.created_at == organization.created_at
        assert unchanged.updated_at == organization.updated_at


def test_update_leaves_other_organizations_alone(
    organizations_db: OrganizationsDB,
    organization_id: uuid.UUID,
    other_organization: Organization,
):
    organizations_db.update(organization_id, name="New", description="New")

    unchanged = organizations_db.get(other_organization.id)
    assert unchanged is not None
    assert unchanged.name == other_organization.name
    assert unchanged.description == other_organization.description
    assert unchanged.updated_at == other_organization.updated_at


@pytest.mark.usefixtures("organization")
@pytest.mark.parametrize(
    "values", [{}, {"name": "New"}, {"description": "New"}], ids=str
)
def test_update_nonexistent_returns_none(
    organizations_db: OrganizationsDB, values: dict[str, str]
):
    assert organizations_db.update(uuid.uuid4(), **values) is None


def test_update_to_too_long_name_raises(
    organizations_db: OrganizationsDB, organization: Organization
):
    with pytest.raises(DataError):
        organizations_db.update(organization.id, name="x" * 256)

    unchanged = organizations_db.get(organization.id)
    assert unchanged is not None
    assert unchanged.name == organization.name


# --- move -----------------------------------------------------------------------------


def test_move_places_organization_under_another(
    organizations_db: OrganizationsDB, tree: Tree
):
    moved = organizations_db.move(tree.grandchild.id, parent_id=tree.sibling.id)

    stored = organizations_db.get(tree.grandchild.id)
    for organization in (moved, stored):
        assert organization is not None
        assert organization.parent_id == tree.sibling.id
        assert organization.root_id == tree.root.id


def test_move_to_the_top_clears_the_parent(
    organizations_db: OrganizationsDB, tree: Tree
):
    moved = organizations_db.move(tree.child.id, parent_id=None)

    assert moved is not None
    assert moved.parent_id is None
    assert organizations_db.list_parents(tree.child.id) == []


def test_move_takes_the_organizations_below_along(
    organizations_db: OrganizationsDB, tree: Tree
):
    organizations_db.move(tree.child.id, parent_id=tree.sibling.id)

    assert organizations_db.list_parent_ids(tree.grandchild.id) == [
        tree.child.id,
        tree.sibling.id,
        tree.root.id,
    ]


@pytest.mark.parametrize("new_parent", ["root", "child", "grandchild"])
def test_move_below_itself_raises(
    organizations_db: OrganizationsDB, tree: Tree, new_parent: str
):
    parent: Organization = getattr(tree, new_parent)

    with pytest.raises(CircularHierarchyError) as excinfo:
        organizations_db.move(tree.root.id, parent_id=parent.id)

    assert excinfo.value.id == tree.root.id
    assert excinfo.value.parent_id == parent.id
    unchanged = organizations_db.get(tree.root.id)
    assert unchanged is not None
    assert unchanged.parent_id is None


@pytest.mark.parametrize("new_parent", ["root", "sibling"])
def test_move_takes_the_root_of_the_new_parent(
    organizations_db: OrganizationsDB, tree: Tree, new_parent: str
):
    parent: Organization = getattr(tree, new_parent)

    moved = organizations_db.move(tree.grandchild.id, parent_id=parent.id)

    assert moved is not None
    assert moved.root_id == tree.root.id


def test_move_to_the_top_clears_the_root(organizations_db: OrganizationsDB, tree: Tree):
    moved = organizations_db.move(tree.child.id, parent_id=None)

    assert moved is not None
    assert moved.root_id is None


def test_move_nonexistent_returns_none(organizations_db: OrganizationsDB, tree: Tree):
    moved = organizations_db.move(uuid.uuid4(), parent_id=tree.root.id)

    assert moved is None


def test_move_under_nonexistent_parent_raises(
    organizations_db: OrganizationsDB, tree: Tree
):
    with pytest.raises(IntegrityError):
        organizations_db.move(tree.child.id, parent_id=uuid.uuid4())

    unchanged = organizations_db.get(tree.child.id)
    assert unchanged is not None
    assert unchanged.parent_id == tree.root.id


def test_move_waits_for_a_move_in_the_same_tree(
    organizations_db: OrganizationsDB, fresh_database: sa.Engine, tree: Tree
):
    root, child, sibling = tree.root, tree.child, tree.sibling
    with Session(fresh_database) as session, ThreadPoolExecutor(1) as executor:
        # A move in progress: it holds the root, and has put sibling below child.
        session.execute(
            sa.select(Organization).where(Organization.id == root.id).with_for_update()
        )
        session.execute(
            sa.update(Organization)
            .where(Organization.id == sibling.id)
            .values(parent_id=child.id)
        )
        second_move = executor.submit(
            organizations_db.move, child.id, parent_id=sibling.id
        )
        time.sleep(0.5)  # give the second move time to reach the lock
        session.commit()

        with pytest.raises(CircularHierarchyError):
            second_move.result()

    unchanged = organizations_db.get(child.id)
    assert unchanged is not None
    assert unchanged.parent_id == root.id


def test_move_lets_projects_be_added_to_the_root_meanwhile(
    organizations_db: OrganizationsDB,
    projects_db: ProjectsDB,
    fresh_database: sa.Engine,
    tree: Tree,
):
    # The session closes first, so a blocked insert is released if the test fails.
    with ThreadPoolExecutor(1) as executor, Session(fresh_database) as session:
        session.execute(_lock_roots(tree.child.id, tree.sibling.id))
        adding = executor.submit(create_project, projects_db, tree.root)

        project = adding.result(timeout=5)
        session.commit()

    assert project.organization_id == tree.root.id


# --- list_children and list_child_ids -------------------------------------------------


def test_list_children_lists_all_levels_closest_first(
    organizations_db: OrganizationsDB, tree: Tree
):
    children = organizations_db.list_children(tree.root.id)

    assert _ids(children) == [tree.child.id, tree.sibling.id, tree.grandchild.id]


@pytest.mark.parametrize(
    ("max_depth", "expected"),
    [(1, ["child", "sibling"]), (2, ["child", "sibling", "grandchild"])],
)
def test_list_children_stops_at_max_depth(
    organizations_db: OrganizationsDB, tree: Tree, max_depth: int, expected: list[str]
):
    children = organizations_db.list_children(tree.root.id, max_depth=max_depth)

    assert _ids(children) == [getattr(tree, name).id for name in expected]


def test_list_children_of_organization_without_any(
    organizations_db: OrganizationsDB, tree: Tree
):
    assert organizations_db.list_children(tree.grandchild.id) == []


def test_list_children_of_nonexistent_organization(
    organizations_db: OrganizationsDB,
):
    assert organizations_db.list_children(uuid.uuid4()) == []


@pytest.mark.parametrize("max_depth", [1, None])
def test_list_child_ids_matches_list_children(
    organizations_db: OrganizationsDB, tree: Tree, max_depth: int | None
):
    children = organizations_db.list_children(tree.root.id, max_depth=max_depth)

    ids = organizations_db.list_child_ids(tree.root.id, max_depth=max_depth)

    assert ids == _ids(children)


# --- list_parents and list_parent_ids -------------------------------------------------


def test_list_parents_lists_up_to_the_top(
    organizations_db: OrganizationsDB, tree: Tree
):
    parents = organizations_db.list_parents(tree.grandchild.id)

    assert _ids(parents) == [tree.child.id, tree.root.id]


def test_list_parents_stops_at_max_depth(organizations_db: OrganizationsDB, tree: Tree):
    parents = organizations_db.list_parents(tree.grandchild.id, max_depth=1)

    assert _ids(parents) == [tree.child.id]


def test_list_parents_of_top_level_organization(
    organizations_db: OrganizationsDB, tree: Tree
):
    assert organizations_db.list_parents(tree.root.id) == []


def test_list_parents_of_nonexistent_organization(
    organizations_db: OrganizationsDB,
):
    assert organizations_db.list_parents(uuid.uuid4()) == []


@pytest.mark.parametrize("max_depth", [1, None])
def test_list_parent_ids_matches_list_parents(
    organizations_db: OrganizationsDB, tree: Tree, max_depth: int | None
):
    parents = organizations_db.list_parents(tree.grandchild.id, max_depth=max_depth)

    ids = organizations_db.list_parent_ids(tree.grandchild.id, max_depth=max_depth)

    assert ids == _ids(parents)


# --- list -----------------------------------------------------------------------------


def test_list_returns_at_most_50_by_default(
    organizations_db: OrganizationsDB, user_id: uuid.UUID
):
    total = 51
    for i in range(total):
        organizations_db.create(f"Organization {i}", admin_id=user_id)

    page = organizations_db.list()

    assert page.total == total
    assert len(page.items) == 50


# --- delete ---------------------------------------------------------------------------


def test_delete_removes_everything_in_the_organization(
    organizations_db: OrganizationsDB,
    users_db: UsersDB,
    fresh_database: sa.Engine,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    other_organization_id: uuid.UUID,
    file: File,
    other_file: File,
):
    for model in (OrganizationMember, Project, File):
        assert _count(fresh_database, model) == 2, model.__name__

    organizations_db.delete(organization_id)

    # What belongs to the other organization stays, and so does the admin.
    for model in (OrganizationMember, Project, File):
        assert _count(fresh_database, model) == 1, model.__name__
    with Session(fresh_database) as session:
        assert (
            session.scalar(sa.select(OrganizationMember.organization_id))
            == other_organization_id
        )
        assert (
            session.scalar(sa.select(Project.organization_id)) == other_organization_id
        )
        assert session.scalar(sa.select(File.id)) == other_file.id
    assert users_db.get(user_id) is not None


# --- helpers --------------------------------------------------------------------------


def _ids(organizations: list[Organization]) -> list[uuid.UUID]:
    return [organization.id for organization in organizations]


def _count(
    engine: sa.Engine, model: type[OrganizationMember] | type[Project] | type[File]
) -> int:
    with Session(engine) as session:
        return session.scalar(sa.select(sa.func.count()).select_from(model)) or 0
