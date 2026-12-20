import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from data_upload_template.db import CurrentUser, UsersDB
from data_upload_template.db.models import User
from tests._db import database_time


def test_upsert_creates_new_user(users_db: UsersDB, fresh_database: sa.Engine):
    assert users_db.list().total == 0

    before = database_time(fresh_database)
    actual = _upsert(users_db, 1)[0]
    after = database_time(fresh_database)

    assert isinstance(actual.id, uuid.UUID)
    user = _DEFAULT_USER
    assert actual.keycloak_id == user.id
    assert actual.email == user.email
    assert actual.name == user.name
    assert actual.preferred_username == user.preferred_username
    assert before <= actual.created_at <= after
    assert actual.updated_at == actual.created_at

    table = users_db.list()
    assert table.total == 1
    assert table.items[0].id == actual.id


def test_upsert_updates_user(users_db: UsersDB):
    user = _DEFAULT_USER
    initial = _upsert(users_db, 1)[0]
    changed = user.model_copy(
        update={
            "email": "jane.smith@example.com",
            "name": "Jane Smith",
            "preferred_username": "jsmith",
        }
    )

    updated = users_db.upsert(changed)

    assert updated.id == initial.id
    assert updated.keycloak_id == user.id
    assert updated.email == changed.email
    assert updated.name == changed.name
    assert updated.preferred_username == changed.preferred_username
    assert updated.created_at == initial.created_at
    assert updated.updated_at > initial.updated_at

    table = users_db.list()
    assert table.total == 1
    assert table.items[0].email == changed.email


@pytest.mark.parametrize(
    "token_email",
    [
        "jane.doe@example.com",
        "Jane.Doe@Example.com",
        "JANE.DOE@EXAMPLE.COM",
        "  jane.doe@example.com  ",
        "\tJane.Doe@example.com\n",
    ],
)
def test_upsert_stores_normalized_email(users_db: UsersDB, token_email: str):
    user = CurrentUser.model_validate(
        _DEFAULT_USER.model_dump() | {"email": token_email}
    )

    actual = users_db.upsert(user)

    assert actual.email == "jane.doe@example.com"


def test_get_retrieves_user(users_db: UsersDB):
    created = _upsert(users_db, 3)[1]

    actual = users_db.get(created.id)

    assert actual is not None
    assert actual.id == created.id
    assert actual.keycloak_id == created.keycloak_id
    assert actual.email == created.email


def test_get_nonexistent_id_returns_none(users_db: UsersDB):
    _upsert(users_db, 1)

    assert users_db.get(uuid.uuid4()) is None


@pytest.mark.parametrize(
    "lookup",
    [
        "jane.doe@example.com",
        "Jane.Doe@Example.com",
        "JANE.DOE@EXAMPLE.COM",
        "  jane.doe@example.com",
        "jane.doe@example.com  ",
        "\tJane.Doe@EXAMPLE.com\n",
    ],
)
def test_get_by_email_retrieves_user(users_db: UsersDB, lookup: str):
    created = _upsert(users_db, 3)[0]

    actual = users_db.get_by_email(lookup)

    assert actual is not None
    assert actual.id == created.id


@pytest.mark.parametrize(
    "token_email",
    ["jane.doe@example.com", "JANE.DOE@example.com", "  Jane.Doe@Example.com "],
)
def test_upsert_new_user_with_taken_email_raises(users_db: UsersDB, token_email: str):
    existing = _upsert(users_db, 1)[0]
    other = CurrentUser.model_validate(
        _DEFAULT_USER.model_dump() | {"id": uuid.uuid4().hex, "email": token_email}
    )

    with pytest.raises(IntegrityError):
        users_db.upsert(other)

    table = users_db.list()
    assert table.total == 1
    assert table.items[0].id == existing.id
    assert table.items[0].keycloak_id == existing.keycloak_id


def test_upsert_existing_user_to_taken_email_raises(users_db: UsersDB):
    first, second = _upsert(users_db, 2)
    changed = _user(1).model_copy(
        update={"id": second.keycloak_id, "email": first.email}
    )

    with pytest.raises(IntegrityError):
        users_db.upsert(changed)

    unchanged = users_db.get(second.id)
    assert unchanged is not None
    assert unchanged.email == second.email


@pytest.mark.parametrize(
    "lookup",
    [
        "nobody@example.com",
        "",
        "   ",
        "jane.doe",
        "jane.doe@example",
        "jane.doe@example.co",
        "jane.doe@example.com.au",
        "ane.doe@example.com",
        "jane.doe @example.com",
        "jane%@example.com",
        "jane_doe@example.com",
        "%",
    ],
)
def test_get_by_email_nonexistent_returns_none(users_db: UsersDB, lookup: str):
    _upsert(users_db, 3)

    assert users_db.get_by_email(lookup) is None


@pytest.mark.parametrize(
    ("limit", "offset", "expected"),
    [
        (None, 0, slice(None)),
        (50, 0, slice(None)),
        (2, 0, slice(0, 2)),
        (2, 1, slice(1, 3)),
        (2, 4, slice(4, 5)),
        (5, 0, slice(0, 5)),
        (None, 3, slice(3, None)),
        (2, 5, slice(0, 0)),
        (2, 10, slice(0, 0)),
        (0, 0, slice(0, 0)),
    ],
)
def test_list(users_db: UsersDB, limit: int | None, offset: int, expected: slice):
    created = _upsert(users_db, 5)
    by_email = sorted(created, key=lambda u: u.email)

    page = users_db.list(limit=limit, offset=offset)

    assert page.total == 5
    assert [u.id for u in page.items] == [u.id for u in by_email[expected]]


def test_list_empty(users_db: UsersDB):
    page = users_db.list()

    assert page.total == 0
    assert page.items == []


_DEFAULT_USER = CurrentUser(
    id=uuid.uuid4().hex,
    email="jane.doe@example.com",
    name="Jane Doe",
    preferred_username="jdoe",
    groups=["uploaders"],
    roles=["user"],
)


def _user(i: int) -> CurrentUser:
    """Returns ``_DEFAULT_USER`` for 0, else a distinct user numbered ``i``."""
    if i == 0:
        return _DEFAULT_USER
    return _DEFAULT_USER.model_copy(
        update={
            "id": uuid.uuid4().hex,
            "email": f"user{i}@example.com",
            "name": f"User {i}",
            "preferred_username": f"user{i}",
        }
    )


def _upsert(users_db: UsersDB, n_users: int = 1) -> tuple[User, ...]:
    """Creates ``n_users`` distinct users, the first being ``_DEFAULT_USER``."""
    return tuple(users_db.upsert(_user(i)) for i in range(n_users))
