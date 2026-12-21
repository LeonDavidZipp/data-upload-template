import uuid

from fastapi import status
from fastapi.testclient import TestClient

from data_upload_template.db import UsersDB
from tests._db import CURRENT_USER


def test_first_request_creates_user(api: TestClient, users_db: UsersDB):
    response = api.get("/me")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["email"] == CURRENT_USER.email
    assert users_db.get(uuid.UUID(response.json()["id"])) is not None


def test_later_requests_return_the_same_user(api: TestClient, user_id: uuid.UUID):
    assert api.get("/me").json()["id"] == str(user_id)
