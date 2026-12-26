import uuid
from typing import Any

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from data_upload_template.db import (
    Organization,
    OrganizationMembersDB,
    OrganizationRole,
    OrganizationsDB,
    User,
)

READ = OrganizationRole.READ
WRITE = OrganizationRole.WRITE
ADMIN = OrganizationRole.ADMIN


def _role(
    db: OrganizationMembersDB, user_id: uuid.UUID, organization_id: uuid.UUID
) -> OrganizationRole | None:
    """Returns the user's stored role, or ``None`` if they are not a member."""
    return db.get_organization_role(user_id=user_id, organization_id=organization_id)


# --- list_members ---------------------------------------------------------------------


@pytest.mark.usefixtures("read_role")
def test_list_returns_members_with_roles_by_email(
    api: TestClient, other_organization_id: uuid.UUID, user: User, other_user: User
):
    response = api.get(f"/organizations/{other_organization_id}/members")

    assert response.status_code == status.HTTP_200_OK
    assert [
        (member["user_id"], member["email"], member["role"])
        for member in response.json()
    ] == [
        (str(other_user.id), other_user.email, ADMIN),
        (str(user.id), user.email, READ),
    ]


@pytest.mark.usefixtures("read_role")
def test_list_does_not_reveal_keycloak_ids(
    api: TestClient, other_organization_id: uuid.UUID, other_user: User
):
    response = api.get(f"/organizations/{other_organization_id}/members")

    assert other_user.keycloak_id not in response.text


@pytest.mark.usefixtures("read_role")
def test_list_pages(api: TestClient, other_organization_id: uuid.UUID, user: User):
    response = api.get(
        f"/organizations/{other_organization_id}/members",
        params={"limit": 1, "offset": 1},
    )

    assert [member["email"] for member in response.json()] == [user.email]


def test_list_is_denied_to_non_member(
    api: TestClient, other_organization_id: uuid.UUID
):
    response = api.get(f"/organizations/{other_organization_id}/members")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- get_members_tree -----------------------------------------------------------------


def test_members_tree_nests_members_below_their_organization(
    api: TestClient,
    organizations_db: OrganizationsDB,
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
    other_user: User,
):
    suborganization = _suborganization(organizations_db, organization, user)
    organization_members_db.add_member(
        user_id=other_user.id, organization_id=suborganization.id, role=READ
    )
    department_members = sorted([user, other_user], key=lambda member: member.email)

    response = api.get(f"/organizations/{organization.id}/members/tree")

    assert response.status_code == status.HTTP_200_OK
    assert _member_shape(response.json()) == (
        organization.id,
        [user.id],
        [(suborganization.id, [member.id for member in department_members], [])],
    )


def test_members_tree_counts_each_user_once(
    api: TestClient,
    organizations_db: OrganizationsDB,
    organization_members_db: OrganizationMembersDB,
    organization: Organization,
    user: User,
    other_user: User,
):
    suborganization = _suborganization(organizations_db, organization, user)
    organization_members_db.add_member(
        user_id=other_user.id, organization_id=suborganization.id, role=READ
    )

    response = api.get(f"/organizations/{organization.id}/members/tree")

    top = response.json()
    assert (top["member_count"], top["total_member_count"]) == (1, 2)


def test_members_tree_stops_at_max_depth(
    api: TestClient,
    organizations_db: OrganizationsDB,
    organization: Organization,
    user: User,
):
    suborganization = _suborganization(organizations_db, organization, user)
    _suborganization(organizations_db, suborganization, user)

    response = api.get(
        f"/organizations/{organization.id}/members/tree", params={"max_depth": 1}
    )

    [child] = response.json()["children"]
    assert (child["id"], child["children"]) == (str(suborganization.id), [])


def test_members_tree_needs_membership(
    api: TestClient, other_organization_id: uuid.UUID
):
    response = api.get(f"/organizations/{other_organization_id}/members/tree")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- add_member -----------------------------------------------------------------------


@pytest.mark.parametrize("role", OrganizationRole)
def test_add_stores_role(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    organization_id: uuid.UUID,
    other_user: User,
    role: OrganizationRole,
):
    response = api.post(
        f"/organizations/{organization_id}/members",
        json={"email": other_user.email, "role": role},
    )

    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["user_id"] == str(other_user.id)
    assert response.json()["role"] == role
    assert _role(organization_members_db, other_user.id, organization_id) == role


def test_add_gives_read_role_by_default(
    api: TestClient, organization_id: uuid.UUID, other_user: User
):
    response = api.post(
        f"/organizations/{organization_id}/members", json={"email": other_user.email}
    )

    assert response.json()["role"] == READ


def test_add_unknown_email_is_not_found(api: TestClient, organization_id: uuid.UUID):
    response = api.post(
        f"/organizations/{organization_id}/members",
        json={"email": "nobody@example.com"},
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["error"] == "UserNotFoundError"


def test_add_existing_member_keeps_role(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    organization_id: uuid.UUID,
    user: User,
):
    response = api.post(
        f"/organizations/{organization_id}/members",
        json={"email": user.email, "role": READ},
    )

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["error"] == "AlreadyMemberError"
    assert _role(organization_members_db, user.id, organization_id) == ADMIN


@pytest.mark.usefixtures("write_role")
def test_add_is_denied_without_admin_role(
    api: TestClient, other_organization_id: uuid.UUID, other_user: User
):
    response = api.post(
        f"/organizations/{other_organization_id}/members",
        json={"email": other_user.email},
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- update_member --------------------------------------------------------------------


@pytest.mark.parametrize("old", OrganizationRole)
@pytest.mark.parametrize("new", OrganizationRole)
def test_update_changes_role(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    organization_id: uuid.UUID,
    other_user_id: uuid.UUID,
    old: OrganizationRole,
    new: OrganizationRole,
):
    organization_members_db.add_member(
        user_id=other_user_id, organization_id=organization_id, role=old
    )

    response = api.patch(
        f"/organizations/{organization_id}/members/{other_user_id}", json={"role": new}
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["role"] == new
    assert _role(organization_members_db, other_user_id, organization_id) == new


def test_update_does_not_demote_last_admin(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
):
    response = api.patch(
        f"/organizations/{organization_id}/members/{user_id}", json={"role": READ}
    )

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["error"] == "LastAdminError"
    assert _role(organization_members_db, user_id, organization_id) == ADMIN


def test_update_non_member_is_not_found(
    api: TestClient, organization_id: uuid.UUID, other_user_id: uuid.UUID
):
    response = api.patch(
        f"/organizations/{organization_id}/members/{other_user_id}",
        json={"role": WRITE},
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["error"] == "MemberNotFoundError"


@pytest.mark.usefixtures("write_role")
def test_update_does_not_let_members_promote_themselves(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    other_organization_id: uuid.UUID,
    user_id: uuid.UUID,
):
    response = api.patch(
        f"/organizations/{other_organization_id}/members/{user_id}",
        json={"role": ADMIN},
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert _role(organization_members_db, user_id, other_organization_id) == WRITE


# --- leave_organization ---------------------------------------------------------------


@pytest.mark.parametrize("role", OrganizationRole)
def test_leave_ends_membership(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    other_organization_id: uuid.UUID,
    user_id: uuid.UUID,
    role: OrganizationRole,
):
    organization_members_db.add_member(
        user_id=user_id, organization_id=other_organization_id, role=role
    )

    response = api.delete(f"/organizations/{other_organization_id}/members/me")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert _role(organization_members_db, user_id, other_organization_id) is None


def test_last_admin_cannot_leave(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
):
    response = api.delete(f"/organizations/{organization_id}/members/me")

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["error"] == "LastAdminError"
    assert _role(organization_members_db, user_id, organization_id) == ADMIN


def test_leave_is_denied_to_non_member(
    api: TestClient, other_organization_id: uuid.UUID
):
    response = api.delete(f"/organizations/{other_organization_id}/members/me")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- remove_member --------------------------------------------------------------------


@pytest.mark.parametrize("role", OrganizationRole)
def test_remove_ends_membership(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    organization_id: uuid.UUID,
    other_user_id: uuid.UUID,
    role: OrganizationRole,
):
    organization_members_db.add_member(
        user_id=other_user_id, organization_id=organization_id, role=role
    )

    response = api.delete(f"/organizations/{organization_id}/members/{other_user_id}")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert _role(organization_members_db, other_user_id, organization_id) is None


def test_remove_keeps_last_admin(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
):
    response = api.delete(f"/organizations/{organization_id}/members/{user_id}")

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["error"] == "LastAdminError"
    assert _role(organization_members_db, user_id, organization_id) == ADMIN


def test_remove_non_member_is_not_found(
    api: TestClient, organization_id: uuid.UUID, other_user_id: uuid.UUID
):
    response = api.delete(f"/organizations/{organization_id}/members/{other_user_id}")

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["error"] == "MemberNotFoundError"


@pytest.mark.usefixtures("write_role")
def test_remove_is_denied_without_admin_role(
    api: TestClient,
    organization_members_db: OrganizationMembersDB,
    other_organization_id: uuid.UUID,
    other_user_id: uuid.UUID,
):
    response = api.delete(
        f"/organizations/{other_organization_id}/members/{other_user_id}"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert _role(organization_members_db, other_user_id, other_organization_id) == ADMIN


type _MemberShape = tuple[uuid.UUID, list[uuid.UUID], list[_MemberShape]]


def _member_shape(node: dict[str, Any]) -> _MemberShape:
    """Reduces a returned members tree to organization ids, member ids and nesting."""
    return (
        uuid.UUID(node["id"]),
        [uuid.UUID(member["user_id"]) for member in node["members"]],
        [_member_shape(child) for child in node["children"]],
    )


def _suborganization(
    organizations_db: OrganizationsDB, parent: Organization, admin: User
) -> Organization:
    """Creates an organization below ``parent``, in the same tree."""
    return organizations_db.create(
        "Below",
        admin_id=admin.id,
        parent_id=parent.id,
        root_id=parent.root_id or parent.id,
    )
