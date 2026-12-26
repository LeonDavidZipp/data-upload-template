import uuid
from typing import Any

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from data_upload_template.db import (
    File,
    FilesDB,
    Organization,
    OrganizationMembersDB,
    OrganizationRole,
    OrganizationsDB,
    ProjectsDB,
    User,
)
from data_upload_template.s3 import S3, S3ObjectNotFoundError
from tests._db import create_file, create_project

CONTENT = b"name,size\nAda,1\n"
NEW_NAME = "New"


@pytest.fixture
def suborganization(
    organizations_db: OrganizationsDB, organization: Organization, user_id: uuid.UUID
) -> Organization:
    """Returns an organization below ``organization``; the user is its admin."""
    return _below(organizations_db, organization, user_id)


@pytest.fixture
def subsuborganization(
    organizations_db: OrganizationsDB, suborganization: Organization, user_id: uuid.UUID
) -> Organization:
    """Returns an organization below ``suborganization``; the user is its admin."""
    return _below(organizations_db, suborganization, user_id)


# --- create_organization --------------------------------------------------------------


def test_create_makes_user_admin(
    api: TestClient, organization_members_db: OrganizationMembersDB, user_id: uuid.UUID
):
    body = {"name": "Acme", "description": "Makes everything"}

    response = api.post("/organizations", json=body)

    assert response.status_code == status.HTTP_201_CREATED
    created = response.json()
    assert body.items() <= created.items()
    assert created["role"] == OrganizationRole.ADMIN
    role = organization_members_db.get_organization_role(
        user_id=user_id, organization_id=uuid.UUID(created["id"])
    )
    assert role == OrganizationRole.ADMIN


@pytest.mark.parametrize("name", ["", "x" * 256])
def test_create_rejects_invalid_name(
    api: TestClient, organizations_db: OrganizationsDB, name: str
):
    response = api.post("/organizations", json={"name": name})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert organizations_db.list().total == 0


def test_create_below_parent_sets_parent_and_root(
    api: TestClient, organizations_db: OrganizationsDB, suborganization: Organization
):
    response = api.post(
        "/organizations", json={"name": NEW_NAME, "parent_id": str(suborganization.id)}
    )

    assert response.status_code == status.HTTP_201_CREATED
    stored = organizations_db.get(uuid.UUID(response.json()["id"]))
    assert stored is not None
    assert stored.parent_id == suborganization.id
    assert stored.root_id == suborganization.root_id
    assert response.json()["root_id"] == str(suborganization.root_id)


@pytest.mark.usefixtures("write_role")
def test_create_below_parent_needs_admin_role(
    api: TestClient, organizations_db: OrganizationsDB, other_organization_id: uuid.UUID
):
    response = api.post(
        "/organizations",
        json={"name": NEW_NAME, "parent_id": str(other_organization_id)},
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert organizations_db.list().total == 1


def test_create_below_nonexistent_parent_is_not_found(
    api: TestClient, organizations_db: OrganizationsDB
):
    response = api.post(
        "/organizations", json={"name": NEW_NAME, "parent_id": str(uuid.uuid4())}
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["error"] == "OrganizationNotFoundError"
    assert organizations_db.list().total == 0


# --- list_organizations ---------------------------------------------------------------


@pytest.mark.usefixtures("other_organization")
def test_list_returns_only_own(api: TestClient, organization_id: uuid.UUID):
    response = api.get("/organizations")

    assert response.status_code == status.HTTP_200_OK
    [listed] = response.json()
    assert listed["id"] == str(organization_id)
    assert listed["role"] == OrganizationRole.ADMIN


@pytest.mark.parametrize("path", ["/organizations", "/organizations/all"])
def test_list_pages_by_name(
    api: TestClient, organizations_db: OrganizationsDB, user_id: uuid.UUID, path: str
):
    for name in "CAB":
        organizations_db.create(name, admin_id=user_id)

    response = api.get(path, params={"limit": 1, "offset": 1})

    assert [listed["name"] for listed in response.json()] == ["B"]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_list_rejects_invalid_page(api: TestClient, params: dict[str, int]):
    response = api.get("/organizations", params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


# --- list_visible_organizations -------------------------------------------------------


def test_list_all_includes_those_without_membership(
    api: TestClient, organization_id: uuid.UUID, other_organization_id: uuid.UUID
):
    response = api.get("/organizations/all")

    assert response.status_code == status.HTTP_200_OK
    assert {listed["id"]: listed["role"] for listed in response.json()} == {
        str(organization_id): OrganizationRole.ADMIN,
        str(other_organization_id): None,
    }


# --- get_organization -----------------------------------------------------------------


@pytest.mark.usefixtures("read_role")
def test_get_returns_organization_with_role(
    api: TestClient, other_organization: Organization
):
    response = api.get(f"/organizations/{other_organization.id}")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["name"] == other_organization.name
    assert response.json()["role"] == OrganizationRole.READ


def test_get_is_denied_to_non_member(api: TestClient, other_organization_id: uuid.UUID):
    response = api.get(f"/organizations/{other_organization_id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN


# --- update_organization --------------------------------------------------------------


def test_update_changes_only_given_fields(
    api: TestClient, organizations_db: OrganizationsDB, organization: Organization
):
    response = api.patch(f"/organizations/{organization.id}", json={"name": NEW_NAME})

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["name"] == NEW_NAME
    assert response.json()["role"] == OrganizationRole.ADMIN
    stored = organizations_db.get(organization.id)
    assert stored is not None
    assert stored.name == NEW_NAME
    assert stored.description == organization.description


@pytest.mark.usefixtures("write_role")
def test_update_is_denied_without_admin_role(
    api: TestClient, organizations_db: OrganizationsDB, other_organization: Organization
):
    response = api.patch(
        f"/organizations/{other_organization.id}", json={"name": NEW_NAME}
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    stored = organizations_db.get(other_organization.id)
    assert stored is not None
    assert stored.name == other_organization.name


# --- delete_organization --------------------------------------------------------------


def test_delete_also_removes_the_stored_files_below(
    api: TestClient,
    organizations_db: OrganizationsDB,
    projects_db: ProjectsDB,
    files_db: FilesDB,
    s3: S3,
    organization: Organization,
    suborganization: Organization,
):
    file = create_file(files_db, create_project(projects_db, suborganization))
    s3.upload(file.key, CONTENT)

    response = api.delete(f"/organizations/{organization.id}")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert organizations_db.get(suborganization.id) is None
    with pytest.raises(S3ObjectNotFoundError):
        s3.download(file.key)


def test_delete_removes_organization_and_only_its_stored_files(
    api: TestClient,
    organizations_db: OrganizationsDB,
    s3: S3,
    organization_id: uuid.UUID,
    file: File,
    other_file: File,
):
    s3.upload(file.key, CONTENT)
    s3.upload(other_file.key, CONTENT)

    response = api.delete(f"/organizations/{organization_id}")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert organizations_db.get(organization_id) is None
    with pytest.raises(S3ObjectNotFoundError):
        s3.download(file.key)
    assert s3.download(other_file.key) == CONTENT


def test_delete_without_files(
    api: TestClient, organizations_db: OrganizationsDB, organization_id: uuid.UUID
):
    response = api.delete(f"/organizations/{organization_id}")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert organizations_db.get(organization_id) is None


@pytest.mark.usefixtures("file")
def test_delete_leaves_no_records_if_storage_fails(
    api: TestClient,
    organizations_db: OrganizationsDB,
    s3: S3,
    organization_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
):
    def fail(keys: list[str]) -> None:
        raise ConnectionError("storage is down")

    monkeypatch.setattr(s3, "delete_many", fail)

    with pytest.raises(ConnectionError):
        api.delete(f"/organizations/{organization_id}")

    assert organizations_db.get(organization_id) is None


@pytest.mark.usefixtures("write_role")
def test_delete_is_denied_without_admin_role(
    api: TestClient, organizations_db: OrganizationsDB, other_organization_id: uuid.UUID
):
    response = api.delete(f"/organizations/{other_organization_id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert organizations_db.get(other_organization_id) is not None


# --- move_organization ----------------------------------------------------------------


def test_move_places_organization_below_new_parent(
    api: TestClient,
    organizations_db: OrganizationsDB,
    organization: Organization,
    user_id: uuid.UUID,
    subsuborganization: Organization,
):
    new_parent = _below(organizations_db, organization, user_id)

    response = api.post(
        f"/organizations/{subsuborganization.id}/move",
        json={"parent_id": str(new_parent.id)},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["parent_id"] == str(new_parent.id)
    assert response.json()["role"] == OrganizationRole.ADMIN
    moved = organizations_db.get(subsuborganization.id)
    assert moved is not None
    assert moved.parent_id == new_parent.id
    assert moved.root_id == organization.id


def test_move_below_its_own_descendant_conflicts(
    api: TestClient,
    organizations_db: OrganizationsDB,
    suborganization: Organization,
    subsuborganization: Organization,
):
    response = api.post(
        f"/organizations/{suborganization.id}/move",
        json={"parent_id": str(subsuborganization.id)},
    )

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["error"] == "CircularHierarchyError"
    unchanged = organizations_db.get(suborganization.id)
    assert unchanged is not None
    assert unchanged.parent_id == suborganization.parent_id


def test_move_of_top_level_organization_is_rejected(
    api: TestClient, organization: Organization, suborganization: Organization
):
    response = api.post(
        f"/organizations/{organization.id}/move",
        json={"parent_id": str(suborganization.id)},
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"] == "InvalidMoveError"


def test_move_into_another_tree_is_rejected(
    api: TestClient,
    organizations_db: OrganizationsDB,
    user_id: uuid.UUID,
    suborganization: Organization,
):
    other_tree = organizations_db.create(NEW_NAME, admin_id=user_id)

    response = api.post(
        f"/organizations/{suborganization.id}/move",
        json={"parent_id": str(other_tree.id)},
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"] == "InvalidMoveError"


def test_move_needs_admin_role_in_new_parent(
    api: TestClient,
    organizations_db: OrganizationsDB,
    organization: Organization,
    other_user: User,
    subsuborganization: Organization,
):
    new_parent = _below(organizations_db, organization, other_user.id)

    response = api.post(
        f"/organizations/{subsuborganization.id}/move",
        json={"parent_id": str(new_parent.id)},
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.usefixtures("write_role")
def test_move_needs_admin_role_in_organization(
    api: TestClient,
    organizations_db: OrganizationsDB,
    other_organization: Organization,
    other_user: User,
):
    child = _below(organizations_db, other_organization, other_user.id)

    response = api.post(
        f"/organizations/{child.id}/move",
        json={"parent_id": str(other_organization.id)},
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_move_below_nonexistent_parent_is_not_found(
    api: TestClient, organizations_db: OrganizationsDB, subsuborganization: Organization
):
    response = api.post(
        f"/organizations/{subsuborganization.id}/move",
        json={"parent_id": str(uuid.uuid4())},
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["error"] == "OrganizationNotFoundError"
    unchanged = organizations_db.get(subsuborganization.id)
    assert unchanged is not None
    assert unchanged.parent_id == subsuborganization.parent_id


# --- list_children and list_parents ---------------------------------------------------


def test_children_lists_all_levels_closest_first(
    api: TestClient,
    organization: Organization,
    suborganization: Organization,
    subsuborganization: Organization,
):
    response = api.get(f"/organizations/{organization.id}/children")

    assert response.status_code == status.HTTP_200_OK
    assert _listed_ids(response.json()) == [suborganization.id, subsuborganization.id]


@pytest.mark.usefixtures("subsuborganization")
def test_children_stops_at_max_depth(
    api: TestClient, organization: Organization, suborganization: Organization
):
    response = api.get(
        f"/organizations/{organization.id}/children", params={"max_depth": 1}
    )

    assert _listed_ids(response.json()) == [suborganization.id]


def test_parents_lists_up_to_the_top(
    api: TestClient,
    organization: Organization,
    suborganization: Organization,
    subsuborganization: Organization,
):
    response = api.get(f"/organizations/{subsuborganization.id}/parents")

    assert response.status_code == status.HTTP_200_OK
    assert _listed_ids(response.json()) == [suborganization.id, organization.id]


@pytest.mark.parametrize("direction", ["children", "parents", "tree"])
def test_tree_needs_membership(
    api: TestClient, other_organization_id: uuid.UUID, direction: str
):
    response = api.get(f"/organizations/{other_organization_id}/{direction}")

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.parametrize("direction", ["children", "parents", "tree"])
def test_tree_rejects_invalid_max_depth(
    api: TestClient, organization_id: uuid.UUID, direction: str
):
    response = api.get(
        f"/organizations/{organization_id}/{direction}", params={"max_depth": 0}
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


# --- get_tree -------------------------------------------------------------------------


def test_tree_nests_each_level_below_its_parent(
    api: TestClient,
    organization: Organization,
    suborganization: Organization,
    subsuborganization: Organization,
):
    response = api.get(f"/organizations/{organization.id}/tree")

    assert response.status_code == status.HTTP_200_OK
    assert _shape(response.json()) == (
        organization.id,
        [(suborganization.id, [(subsuborganization.id, [])])],
    )


def test_tree_keeps_siblings_oldest_first(
    api: TestClient,
    organizations_db: OrganizationsDB,
    organization: Organization,
    user_id: uuid.UUID,
    suborganization: Organization,
):
    sibling = _below(organizations_db, organization, user_id)

    response = api.get(f"/organizations/{organization.id}/tree")

    assert _shape(response.json()) == (
        organization.id,
        [(suborganization.id, []), (sibling.id, [])],
    )


@pytest.mark.usefixtures("subsuborganization")
def test_tree_stops_at_max_depth(
    api: TestClient, organization: Organization, suborganization: Organization
):
    response = api.get(
        f"/organizations/{organization.id}/tree", params={"max_depth": 1}
    )

    assert _shape(response.json()) == (organization.id, [(suborganization.id, [])])


def test_tree_starts_at_the_requested_organization(
    api: TestClient, suborganization: Organization, subsuborganization: Organization
):
    response = api.get(f"/organizations/{suborganization.id}/tree")

    assert _shape(response.json()) == (
        suborganization.id,
        [(subsuborganization.id, [])],
    )


def test_tree_describes_what_lies_below_the_top(
    api: TestClient,
    organizations_db: OrganizationsDB,
    organization: Organization,
    user_id: uuid.UUID,
    subsuborganization: Organization,
):
    _below(organizations_db, organization, user_id)

    response = api.get(f"/organizations/{organization.id}/tree")

    assert _stats(response.json()) == {
        "depth": 0,
        "child_count": 2,
        "descendant_count": 3,
        "height": 2,
    }


def test_tree_describes_each_node_below(
    api: TestClient, organization: Organization, subsuborganization: Organization
):
    response = api.get(f"/organizations/{organization.id}/tree")

    [suborganization] = response.json()["children"]
    [leaf] = suborganization["children"]
    assert _stats(suborganization) == {
        "depth": 1,
        "child_count": 1,
        "descendant_count": 1,
        "height": 1,
    }
    assert _stats(leaf) == {
        "depth": 2,
        "child_count": 0,
        "descendant_count": 0,
        "height": 0,
    }
    assert leaf["id"] == str(subsuborganization.id)


def test_tree_counts_depth_from_the_requested_organization(
    api: TestClient, suborganization: Organization, subsuborganization: Organization
):
    response = api.get(f"/organizations/{suborganization.id}/tree")

    [child] = response.json()["children"]
    assert (response.json()["depth"], child["depth"]) == (0, 1)


# --- helpers --------------------------------------------------------------------------


def _below(
    organizations_db: OrganizationsDB, parent: Organization, admin_id: uuid.UUID
) -> Organization:
    """Creates an organization below ``parent``, in the same tree."""
    return organizations_db.create(
        "Below",
        admin_id=admin_id,
        parent_id=parent.id,
        root_id=parent.root_id or parent.id,
    )


type _Shape = tuple[uuid.UUID, list[_Shape]]


def _shape(node: dict[str, Any]) -> _Shape:
    """Reduces a returned tree to its ids and nesting."""
    return uuid.UUID(node["id"]), [_shape(child) for child in node["children"]]


def _stats(node: dict[str, Any]) -> dict[str, int]:
    """Picks the descriptive numbers from a returned tree node."""
    return {
        name: node[name]
        for name in ("depth", "child_count", "descendant_count", "height")
    }


def _listed_ids(listed: list[dict[str, str]]) -> list[uuid.UUID]:
    return [uuid.UUID(organization["id"]) for organization in listed]
