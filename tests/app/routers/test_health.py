import sqlalchemy as sa
from fastapi import status
from fastapi.testclient import TestClient

from data_upload_template.app import app
from data_upload_template.app.dependencies import db


def test_not_ready_without_database(api: TestClient):
    unreachable = sa.create_engine("postgresql+psycopg://user:pass@localhost:1/test")
    app.dependency_overrides[db.get_engine] = lambda: unreachable

    response = api.get("/readiness/checks")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
