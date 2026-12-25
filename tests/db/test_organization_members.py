import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from data_upload_template.db import (
    File,
    Organization,
    OrganizationMembersDB,
    OrganizationRole,
    OrganizationsDB,
    User,
    UsersDB,
)
from tests._db import create_organization, create_users, database_time
from tests.db._helpers import PAGES

READ = OrganizationRole.READ
WRITE = OrganizationRole.WRITE
ADMIN = OrganizationRole.ADMIN


@pytest.fixture
def new_user(users_db: UsersDB) -> User:
    """Returns a user who is in no organization."""
    return create_users(users_db, 2)[0]


@pytest.fixture
def other_new_user(users_db: UsersDB) -> User:
    """Returns another user who is in no organization."""
    return create_users(users_db, 2)[1]


def _add(
    db: OrganizationMembersDB,
    user: User,
    organization: Organization,
    role: OrganizationRole,
) -> None:
    db.add_member(user_id=user.id, organization_id=organization.id, role=role)


def _role(
    db: OrganizationMembersDB, user: User, organization: Organization
) -> OrganizationRole | None:
    """Returns the user's stored role, or ``None`` if they are not a member."""
    return db.get_organization_role(user_id=user.id, organization_id=organization.id)


# --- add_member -----------------------------------------------------------------------


@pytest.mark.parametrize("role", [READ, WRITE, ADMIN])
def test_add_member_stores_role(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
    role: OrganizationRole,
):
    membership = organization_members_db.add_member(
        user_id=user.id, organization_id=other_organization.id, role=role
    )

    assert membership.user_id == user.id
    assert membership.organization_id == other_organization.id
    assert membership.role == role
    assert _role(organization_members_db, user, other_organization) == role


def test_add_member_defaults_to_read(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
):
    organization_members_db.add_member(
        user_id=user.id, organization_id=other_organization.id
    )

    assert _role(organization_members_db, user, other_organization) == READ


def test_add_member_twice_raises_and_keeps_role(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
):
    _add(organization_members_db, user, other_organization, READ)

    with pytest.raises(IntegrityError):
        _add(organization_members_db, user, other_organization, ADMIN)

    assert _role(organization_members_db, user, other_organization) == READ


def test_add_member_with_nonexistent_user_raises(
    organization_members_db: OrganizationMembersDB, organization: Organization
):
    with pytest.raises(IntegrityError):
        organization_members_db.add_member(
            user_id=uuid.uuid4(), organization_id=organization.id
        )


def test_add_member_to_nonexistent_organization_raises(
    organization_members_db: OrganizationMembersDB, user: User
):
    with pytest.raises(IntegrityError):
        organization_members_db.add_member(
            user_id=user.id, organization_id=uuid.uuid4()
        )


# --- reading one membership -----------------------------------------------------------


def test_lookups_of_member(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
    fresh_database: sa.Engine,
):
    before = database_time(fresh_database)
    _add(organization_members_db, user, other_organization, WRITE)
    after = database_time(fresh_database)

    member = organization_members_db.get_member(
        user_id=user.id, organization_id=other_organization.id
    )
    assert member is not None
    assert member.user.id == user.id
    assert member.role == WRITE
    assert before <= member.joined_at <= after

    user_organization = organization_members_db.get_user_organization(
        user_id=user.id, organization_id=other_organization.id
    )
    assert user_organization is not None
    assert user_organization.organization.id == other_organization.id
    assert user_organization.role == WRITE
    assert user_organization.joined_at == member.joined_at

    assert organization_members_db.user_is_in_organization(
        user_id=user.id, organization_id=other_organization.id
    )


# Neither membership elsewhere nor the other organization's own admin may match.
@pytest.mark.usefixtures("organization")
def test_lookups_of_non_member(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
):
    db = organization_members_db
    user_id, organization_id = user.id, other_organization.id
    assert _role(db, user, other_organization) is None
    assert db.get_member(user_id=user_id, organization_id=organization_id) is None
    assert (
        db.get_user_organization(user_id=user_id, organization_id=organization_id)
        is None
    )
    assert not db.user_is_in_organization(
        user_id=user_id, organization_id=organization_id
    )


# --- update_member --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"), [(READ, WRITE), (READ, ADMIN), (WRITE, READ), (WRITE, ADMIN)]
)
def test_update_member_changes_role(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
    old: OrganizationRole,
    new: OrganizationRole,
):
    _add(organization_members_db, user, other_organization, old)

    updated = organization_members_db.update_member(
        user_id=user.id, organization_id=other_organization.id, role=new
    )

    assert updated is not None
    assert updated.role == new
    assert updated.updated_at > updated.created_at
    assert _role(organization_members_db, user, other_organization) == new


def test_update_member_leaves_other_memberships_alone(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    other_organization: Organization,
    new_user: User,
    other_new_user: User,
):
    _add(organization_members_db, new_user, organization, READ)
    _add(organization_members_db, new_user, other_organization, READ)
    _add(organization_members_db, other_new_user, organization, READ)

    organization_members_db.update_member(
        user_id=new_user.id, organization_id=organization.id, role=WRITE
    )

    assert _role(organization_members_db, new_user, other_organization) == READ
    assert _role(organization_members_db, other_new_user, organization) == READ


def test_update_member_does_not_change_admin(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
):
    updated = organization_members_db.update_member(
        user_id=user.id, organization_id=organization.id, role=READ
    )

    assert updated is None
    assert _role(organization_members_db, user, organization) == ADMIN


def test_update_member_does_not_add_non_member(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
):
    updated = organization_members_db.update_member(
        user_id=user.id, organization_id=other_organization.id, role=READ
    )

    assert updated is None
    assert _role(organization_members_db, user, other_organization) is None


# --- delete_member --------------------------------------------------------------------


@pytest.mark.parametrize("role", [READ, WRITE])
def test_delete_member_ends_only_that_membership(
    organization_members_db: OrganizationMembersDB,
    users_db: UsersDB,
    organization: Organization,
    other_organization: Organization,
    new_user: User,
    other_new_user: User,
    role: OrganizationRole,
):
    _add(organization_members_db, new_user, organization, role)
    _add(organization_members_db, new_user, other_organization, role)
    _add(organization_members_db, other_new_user, organization, role)

    deleted = organization_members_db.delete_member(
        user_id=new_user.id, organization_id=organization.id
    )

    assert deleted is True
    assert _role(organization_members_db, new_user, organization) is None
    assert _role(organization_members_db, new_user, other_organization) == role
    assert _role(organization_members_db, other_new_user, organization) == role
    assert users_db.get(new_user.id) is not None


def test_delete_member_does_not_delete_admin(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
):
    deleted = organization_members_db.delete_member(
        user_id=user.id, organization_id=organization.id
    )

    assert deleted is False
    assert _role(organization_members_db, user, organization) == ADMIN


def test_delete_member_of_non_member_returns_false(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
):
    deleted = organization_members_db.delete_member(
        user_id=user.id, organization_id=other_organization.id
    )

    assert deleted is False


# --- demote ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [READ, WRITE])
def test_demote_admin_while_another_remains(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
    other_user: User,
    role: OrganizationRole,
):
    _add(organization_members_db, other_user, organization, ADMIN)

    demoted = organization_members_db.demote(
        user_id=user.id, organization_id=organization.id, role=role
    )

    assert demoted is not None
    assert demoted.role == role
    assert _role(organization_members_db, user, organization) == role
    assert _role(organization_members_db, other_user, organization) == ADMIN


@pytest.mark.usefixtures("other_organization")  # Has ``other_user`` as admin.
def test_demote_keeps_last_admin(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
    other_user: User,
):
    # Neither a lesser member nor an admin of another organization counts.
    _add(organization_members_db, other_user, organization, WRITE)

    demoted = organization_members_db.demote(
        user_id=user.id, organization_id=organization.id, role=READ
    )

    assert demoted is None
    assert _role(organization_members_db, user, organization) == ADMIN


def test_demote_does_not_change_non_admin(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
):
    _add(organization_members_db, user, other_organization, WRITE)

    demoted = organization_members_db.demote(
        user_id=user.id, organization_id=other_organization.id, role=READ
    )

    assert demoted is None
    assert _role(organization_members_db, user, other_organization) == WRITE


def test_demote_to_admin_raises(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
):
    with pytest.raises(ValueError, match="below admin"):
        organization_members_db.demote(
            user_id=user.id, organization_id=organization.id, role=ADMIN
        )


def test_admins_demoted_at_once_leave_one(
    organization_members_db: OrganizationMembersDB,
    users_db: UsersDB,
    organization: Organization,
    user: User,
):
    new_admins = create_users(users_db, 3)
    for admin in new_admins:
        _add(organization_members_db, admin, organization, ADMIN)

    admins = [user, *new_admins]

    def demote(admin: User) -> None:
        organization_members_db.demote(
            user_id=admin.id, organization_id=organization.id, role=READ
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(demote, admins))

    roles = [_role(organization_members_db, admin, organization) for admin in admins]
    assert all(e is not None for e in roles)
    assert roles.count(ADMIN) == 1
    assert roles.count(READ) == 3


# --- delete_admin ---------------------------------------------------------------------


def test_delete_admin_while_another_remains(
    organization_members_db: OrganizationMembersDB,
    users_db: UsersDB,
    organization: Organization,
    user: User,
    other_user: User,
):
    _add(organization_members_db, other_user, organization, ADMIN)

    deleted = organization_members_db.delete_admin(
        user_id=user.id, organization_id=organization.id
    )

    assert deleted is True
    assert _role(organization_members_db, user, organization) is None
    assert _role(organization_members_db, other_user, organization) == ADMIN
    assert users_db.get(user.id) is not None


@pytest.mark.usefixtures("other_organization")  # Has ``other_user`` as admin.
def test_delete_admin_keeps_last_admin(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
    other_user: User,
):
    # Neither a lesser member nor an admin of another organization counts.
    _add(organization_members_db, other_user, organization, WRITE)

    deleted = organization_members_db.delete_admin(
        user_id=user.id, organization_id=organization.id
    )

    assert deleted is False
    assert _role(organization_members_db, user, organization) == ADMIN


def test_delete_admin_does_not_delete_non_admin(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
):
    _add(organization_members_db, user, other_organization, WRITE)

    deleted = organization_members_db.delete_admin(
        user_id=user.id, organization_id=other_organization.id
    )

    assert deleted is False
    assert _role(organization_members_db, user, other_organization) == WRITE


def test_admins_deleted_at_once_leave_one(
    organization_members_db: OrganizationMembersDB,
    users_db: UsersDB,
    organization: Organization,
    user: User,
):
    new_admins = create_users(users_db, 3)
    for admin in new_admins:
        _add(organization_members_db, admin, organization, ADMIN)

    admins = [user, *new_admins]

    def delete(admin: User) -> None:
        organization_members_db.delete_admin(
            user_id=admin.id, organization_id=organization.id
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(delete, admins))

    [remaining] = organization_members_db.list_members(organization.id)
    assert remaining.role == ADMIN


# --- list_members ---------------------------------------------------------------------


@PAGES
def test_list_members_pages_by_email(
    organization_members_db: OrganizationMembersDB,
    users_db: UsersDB,
    organizations_db: OrganizationsDB,
    limit: int | None,
    offset: int,
    expected: slice,
):
    by_email = create_users(users_db, 5)
    *others, admin = by_email
    organization = create_organization(organizations_db, admin)
    for user in reversed(others):
        _add(organization_members_db, user, organization, READ)

    members = organization_members_db.list_members(
        organization.id, limit=limit, offset=offset
    )

    assert [m.user.id for m in members] == [u.id for u in by_email[expected]]


def test_list_members_returns_only_own_members_with_roles(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    other_organization: Organization,
    user: User,
    other_user: User,
    new_user: User,
):
    _add(organization_members_db, user, other_organization, WRITE)
    _add(organization_members_db, new_user, organization, READ)

    members = organization_members_db.list_members(other_organization.id)

    assert [(m.user.id, m.role) for m in members] == [
        (other_user.id, ADMIN),
        (user.id, WRITE),
    ]


# --- list_members_by_organization -----------------------------------------------------


def test_list_members_by_organization_groups_them_by_email(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    other_organization: Organization,
    user: User,
    other_user: User,
):
    _add(organization_members_db, other_user, organization, READ)
    expected = sorted([(user, ADMIN), (other_user, READ)], key=lambda m: m[0].email)

    members = organization_members_db.list_members_by_organization(
        [organization.id, other_organization.id]
    )

    assert {
        organization_id: [(m.user.id, m.role) for m in listed]
        for organization_id, listed in members.items()
    } == {
        organization.id: [(member.id, role) for member, role in expected],
        other_organization.id: [(other_user.id, ADMIN)],
    }


def test_list_members_by_organization_gives_empty_list_for_unknown(
    organization_members_db: OrganizationMembersDB,
):
    unknown = uuid.uuid4()

    members = organization_members_db.list_members_by_organization([unknown])

    assert members == {unknown: []}


# --- list_user_organizations ----------------------------------------------------------


@PAGES
def test_list_user_organizations_pages_by_name(
    organization_members_db: OrganizationMembersDB,
    organizations_db: OrganizationsDB,
    user: User,
    limit: int | None,
    offset: int,
    expected: slice,
):
    for name in "CAEBD":
        organizations_db.create(name, admin_id=user.id)

    organizations = organization_members_db.list_user_organizations(
        user.id, limit=limit, offset=offset
    )

    assert [o.organization.name for o in organizations] == list("ABCDE"[expected])


@pytest.mark.usefixtures("other_organization")
def test_list_user_organizations_returns_only_own_with_role(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
    other_user: User,
):
    _add(organization_members_db, other_user, organization, WRITE)

    [actual] = organization_members_db.list_user_organizations(user.id)

    assert actual.organization.id == organization.id
    assert actual.role == ADMIN


# --- list_visible_organizations -------------------------------------------------------


@PAGES
def test_list_visible_organizations_pages_by_name(
    organization_members_db: OrganizationMembersDB,
    organizations_db: OrganizationsDB,
    user: User,
    other_user: User,
    limit: int | None,
    offset: int,
    expected: slice,
):
    for name in "CAEBD":
        organizations_db.create(name, admin_id=other_user.id)

    organizations = organization_members_db.list_visible_organizations(
        user.id, limit=limit, offset=offset
    )

    assert [o.organization.name for o in organizations] == list("ABCDE"[expected])


def test_list_visible_organizations_includes_those_without_membership(
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    other_organization: Organization,
    user: User,
    other_user: User,
):
    _add(organization_members_db, other_user, organization, WRITE)

    visible = organization_members_db.list_visible_organizations(user.id)

    assert len(visible) == 2
    by_id = {v.organization.id: v for v in visible}
    joined, not_joined = by_id[organization.id], by_id[other_organization.id]
    assert joined.role == ADMIN
    assert joined.joined_at is not None
    assert not_joined.role is None
    assert not_joined.joined_at is None


# --- access to projects and files -----------------------------------------------------


def test_project_access_of_member(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
    other_project_id: uuid.UUID,
):
    _add(organization_members_db, user, other_organization, WRITE)

    db = organization_members_db
    assert db.get_project_role(user_id=user.id, project_id=other_project_id) == WRITE
    assert db.user_is_in_project(user_id=user.id, project_id=other_project_id)


@pytest.mark.usefixtures("organization")  # Has ``user`` as admin.
def test_project_access_of_non_member(
    organization_members_db: OrganizationMembersDB,
    user_id: uuid.UUID,
    other_project_id: uuid.UUID,
):
    db = organization_members_db
    assert db.get_project_role(user_id=user_id, project_id=other_project_id) is None
    assert not db.user_is_in_project(user_id=user_id, project_id=other_project_id)


def test_file_access_of_member(
    organization_members_db: OrganizationMembersDB,
    other_organization: Organization,
    user: User,
    other_file: File,
):
    _add(organization_members_db, user, other_organization, WRITE)

    db = organization_members_db
    assert db.get_file_role(user_id=user.id, file_id=other_file.id) == WRITE
    assert db.user_can_access_file(user_id=user.id, file_id=other_file.id)


@pytest.mark.usefixtures("organization")  # Has ``user`` as admin.
def test_file_access_of_non_member(
    organization_members_db: OrganizationMembersDB,
    user_id: uuid.UUID,
    other_file: File,
):
    db = organization_members_db
    assert db.get_file_role(user_id=user_id, file_id=other_file.id) is None
    assert not db.user_can_access_file(user_id=user_id, file_id=other_file.id)


@pytest.mark.usefixtures("file")  # In a project of which ``user`` is an admin.
def test_access_to_nonexistent_project_or_file_is_denied(
    organization_members_db: OrganizationMembersDB, user_id: uuid.UUID
):
    unknown_id = uuid.uuid4()

    db = organization_members_db
    assert db.get_project_role(user_id=user_id, project_id=unknown_id) is None
    assert not db.user_is_in_project(user_id=user_id, project_id=unknown_id)
    assert db.get_file_role(user_id=user_id, file_id=unknown_id) is None
    assert not db.user_can_access_file(user_id=user_id, file_id=unknown_id)
