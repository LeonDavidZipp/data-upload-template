import uuid

import structlog
from fastapi import FastAPI, Request, status
from fastapi.testclient import TestClient

from data_upload_template.app.exceptions import (
    FileContentMismatchError,
    add_exception_handlers,
)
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


def test_unexpected_error_hides_its_type_from_the_client():
    app = FastAPI()
    add_exception_handlers(app)

    @app.get("/broken")
    def broken() -> None:
        raise ValueError("secret internal detail")

    response = TestClient(app, raise_server_exceptions=False).get("/broken")

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert response.json()["error"] == "InternalServerError"
    assert "secret internal detail" not in response.text


def test_unexpected_error_is_logged_with_the_original_exception():
    app = FastAPI()
    add_exception_handlers(app)
    error = ValueError("secret internal detail")

    @app.get("/broken")
    def broken() -> None:
        raise error

    with structlog.testing.capture_logs() as logs:
        TestClient(app, raise_server_exceptions=False).get("/broken")

    [record] = [r for r in logs if r["event"] == "unhandled exception"]
    assert record["exc_info"] is error


def test_rejection_is_logged_with_its_cause():
    app = FastAPI()
    add_exception_handlers(app)

    @app.get("/upload")
    def upload() -> None:
        raise FileContentMismatchError("content is not readable") from ValueError(
            "bad digit in row 3"
        )

    with structlog.testing.capture_logs() as logs:
        response = TestClient(app).get("/upload")

    [record] = [r for r in logs if r["event"] == "request rejected"]
    assert record["cause"] == "ValueError: bad digit in row 3"
    assert "bad digit" not in response.text


def test_rejection_without_cause_logs_none():
    app = FastAPI()
    add_exception_handlers(app)

    @app.get("/upload")
    def upload() -> None:
        raise FileContentMismatchError("content is not readable")

    with structlog.testing.capture_logs() as logs:
        TestClient(app).get("/upload")

    [record] = [r for r in logs if r["event"] == "request rejected"]
    assert "cause" not in record
