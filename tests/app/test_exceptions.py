import uuid

import structlog
from fastapi import FastAPI, Request, status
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


def test_unexpected_error_log_names_route_and_user():
    app = FastAPI()
    add_exception_handlers(app)
    user_id = uuid.uuid4()

    @app.get("/items/{item_id}")
    def broken(item_id: int, request: Request) -> None:
        request.state.user_id = user_id
        raise RuntimeError("broken")

    with structlog.testing.capture_logs() as logs:
        TestClient(app, raise_server_exceptions=False).get("/items/1")

    [record] = [r for r in logs if r["event"] == "unhandled exception"]
    assert record["route"] == "/items/{item_id}"
    assert record["user_id"] == str(user_id)


def test_unexpected_error_log_leaves_out_unknown_user():
    app = FastAPI()
    add_exception_handlers(app)

    @app.get("/broken")
    def broken() -> None:
        raise RuntimeError("broken")

    with structlog.testing.capture_logs() as logs:
        TestClient(app, raise_server_exceptions=False).get("/broken")

    [record] = [r for r in logs if r["event"] == "unhandled exception"]
    assert "user_id" not in record
