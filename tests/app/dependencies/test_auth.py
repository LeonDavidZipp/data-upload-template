import uuid

import pytest
from fastapi import status

from data_upload_template.app.dependencies.auth import get_user
from data_upload_template.app.exceptions import EmailTakenError
from data_upload_template.db import CurrentUser, UsersDB


def _current_user(email: str) -> CurrentUser:
    return CurrentUser(id=uuid.uuid4().hex, email=email)


def test_get_user_creates_user(users_db: UsersDB):
    current = _current_user("jane.doe@example.com")

    user = get_user(current, users_db)

    assert user.keycloak_id == current.id
    assert users_db.get(user.id) is not None


def test_get_user_with_taken_email_raises_conflict(users_db: UsersDB):
    get_user(_current_user("jane.doe@example.com"), users_db)

    with pytest.raises(EmailTakenError) as excinfo:
        get_user(_current_user("Jane.Doe@example.com"), users_db)

    assert excinfo.value.status_code == status.HTTP_409_CONFLICT
    assert excinfo.value.email == "jane.doe@example.com"
