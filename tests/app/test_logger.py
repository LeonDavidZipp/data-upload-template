import json
import logging
import uuid
from collections.abc import Generator
from importlib.metadata import version
from typing import Any

import pytest
import structlog
from fastapi import FastAPI, status
from fastapi.testclient import TestClient

from data_upload_template.app.exceptions import add_exception_handlers
from data_upload_template.app.logger import (
    REQUEST_ID_HEADER,
    SERVICE,
    add_request_logging,
    configure_logging,
    current_request_id,
)

REQUEST_ID = "client-chosen-id"
PATH = "/ping"


@pytest.fixture
def logged_app() -> FastAPI:
    """Returns an app with request logging and three endpoints: one that answers,
    one that returns the request id it sees, and one that fails."""
    app = FastAPI()
    add_request_logging(app)

    @app.get(PATH)
    def ping() -> str:
        return "pong"

    @app.get("/request-id")
    def request_id() -> str | None:
        return current_request_id()

    @app.get("/fail")
    def fail() -> None:
        raise RuntimeError("endpoint broke")

    return app


@pytest.fixture
def logged_api(logged_app: FastAPI) -> TestClient:
    return TestClient(logged_app)


@pytest.fixture
def restore_logging() -> Generator[None]:
    """Undoes :func:`configure_logging`, which changes process-wide settings."""
    structlog_config = structlog.get_config()
    root = logging.getLogger()
    root_state = (list(root.handlers), root.level)
    uvicorn = {
        name: (list(logger.handlers), logger.propagate, list(logger.filters))
        for name in ("uvicorn", "uvicorn.error")
        for logger in [logging.getLogger(name)]
    }
    access_disabled = logging.getLogger("uvicorn.access").disabled
    yield
    structlog.reset_defaults()
    structlog.configure(**structlog_config)
    root.handlers, root.level = root_state
    for name, (handlers, propagate, filters) in uvicorn.items():
        logger = logging.getLogger(name)
        logger.handlers, logger.propagate, logger.filters = handlers, propagate, filters
    logging.getLogger("uvicorn.access").disabled = access_disabled


# --- add_request_logging --------------------------------------------------------------


def test_request_id_from_the_client_is_returned(logged_api: TestClient):
    response = logged_api.get(PATH, headers={REQUEST_ID_HEADER: REQUEST_ID})

    assert response.headers[REQUEST_ID_HEADER] == REQUEST_ID


def test_request_id_is_generated_without_one_from_the_client(
    logged_api: TestClient,
):
    response = logged_api.get(PATH)

    assert len(response.headers[REQUEST_ID_HEADER]) == len(uuid.uuid4().hex)


def test_each_request_gets_its_own_id(logged_api: TestClient):
    first = logged_api.get(PATH)
    second = logged_api.get(PATH)

    assert first.headers[REQUEST_ID_HEADER] != second.headers[REQUEST_ID_HEADER]


def test_request_id_is_bound_while_handling_the_request(logged_api: TestClient):
    response = logged_api.get("/request-id", headers={REQUEST_ID_HEADER: REQUEST_ID})

    assert response.json() == REQUEST_ID


def test_completed_request_is_logged_once(logged_api: TestClient):
    with structlog.testing.capture_logs() as logs:
        logged_api.get(PATH)

    [record] = logs
    assert record["event"] == "request completed"
    assert record["log_level"] == "info"
    assert record["status_code"] == status.HTTP_200_OK
    assert record["duration_ms"] >= 0


def test_crashed_request_is_logged_as_completed_with_500(logged_api: TestClient):
    with structlog.testing.capture_logs() as logs:
        with pytest.raises(RuntimeError):
            logged_api.get("/fail")

    [record] = logs
    assert record["event"] == "request completed"
    assert record["log_level"] == "info"
    assert record["status_code"] == status.HTTP_500_INTERNAL_SERVER_ERROR


def test_crash_is_logged_at_error_level_once(logged_app: FastAPI):
    add_exception_handlers(logged_app)
    api = TestClient(logged_app, raise_server_exceptions=False)

    with structlog.testing.capture_logs() as logs:
        api.get("/fail")

    [error] = [record for record in logs if record["log_level"] == "error"]
    assert error["event"] == "unhandled exception"


def test_error_response_carries_the_request_id(logged_app: FastAPI):
    add_exception_handlers(logged_app)
    api = TestClient(logged_app, raise_server_exceptions=False)

    response = api.get("/fail", headers={REQUEST_ID_HEADER: REQUEST_ID})

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert response.headers[REQUEST_ID_HEADER] == REQUEST_ID


def test_no_request_id_outside_a_request():
    structlog.contextvars.clear_contextvars()

    assert current_request_id() is None


# --- configure_logging ----------------------------------------------------------------


@pytest.mark.usefixtures("restore_logging")
def test_logs_are_json_lines_with_the_shared_fields(capsys: pytest.CaptureFixture[str]):
    configure_logging()

    structlog.stdlib.get_logger("test.json").info("hello", answer=42)

    record = _last_json_line(capsys)
    assert record["event"] == "hello"
    assert record["answer"] == 42
    assert record["level"] == "info"
    assert record["logger"] == "test.json"
    assert "timestamp" in record
    assert record["service"] == SERVICE
    assert record["version"] == version(SERVICE)


@pytest.mark.usefixtures("restore_logging")
def test_standard_library_logs_get_the_same_fields(
    capsys: pytest.CaptureFixture[str],
):
    configure_logging()

    logging.getLogger("test.stdlib").warning("from a library")

    record = _last_json_line(capsys)
    assert record["event"] == "from a library"
    assert record["level"] == "warning"
    assert record["logger"] == "test.stdlib"


@pytest.mark.usefixtures("restore_logging")
def test_bound_request_context_is_in_every_record(
    capsys: pytest.CaptureFixture[str],
):
    configure_logging()
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=REQUEST_ID)

    logging.getLogger("test.context").info("inside a request")
    structlog.contextvars.clear_contextvars()

    assert _last_json_line(capsys)["request_id"] == REQUEST_ID


@pytest.mark.usefixtures("restore_logging")
def test_records_below_the_level_are_dropped(capsys: pytest.CaptureFixture[str]):
    configure_logging(level="WARNING")

    logging.getLogger("test.level").info("too detailed")

    assert capsys.readouterr().out == ""


@pytest.mark.usefixtures("restore_logging")
def test_configuring_twice_logs_each_record_once(capsys: pytest.CaptureFixture[str]):
    configure_logging()
    configure_logging()

    logging.getLogger("test.twice").info("once")

    assert len(capsys.readouterr().out.splitlines()) == 1


@pytest.mark.usefixtures("restore_logging")
def test_uvicorn_asgi_exception_record_is_dropped(capsys: pytest.CaptureFixture[str]):
    configure_logging()

    logging.getLogger("uvicorn.error").error("Exception in ASGI application")

    assert capsys.readouterr().out == ""


@pytest.mark.usefixtures("restore_logging")
def test_uvicorn_access_log_is_off(capsys: pytest.CaptureFixture[str]):
    configure_logging()

    logging.getLogger("uvicorn.access").info("GET / 200")

    assert capsys.readouterr().out == ""


def _last_json_line(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """Parses the last line written to stdout as a JSON record."""
    return json.loads(capsys.readouterr().out.splitlines()[-1])
