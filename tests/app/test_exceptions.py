import uuid

from fastapi import FastAPI, status
from fastapi.testclient import TestClient

from data_upload_template.app.exceptions import add_exception_handlers
from data_upload_template.db import CircularHierarchyError


def test_circular_hierarchy_is_a_conflict():
    app = FastAPI()
    add_exception_handlers(app)
    error = CircularHierarchyError(uuid.uuid4(), uuid.uuid4())

    @app.post("/move")
    def move() -> None:
        raise error

    response = TestClient(app).post("/move")

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json() == {
        "detail": str(error),
        "error": "CircularHierarchyError",
        "path": "/move",
    }
