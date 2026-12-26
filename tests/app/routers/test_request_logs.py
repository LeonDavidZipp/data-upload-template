"""What the running app logs about requests, as a monitoring dashboard sees it."""

import uuid
from collections.abc import Generator

import pytest
import structlog
from fastapi import status
from fastapi.testclient import TestClient
from structlog.typing import EventDict

from data_upload_template.app.logger import REQUEST_ID_HEADER
from data_upload_template.db import User

REQUEST_ID = "dashboard-request"
NAME = "Acme"


@pytest.fixture
def logs() -> Generator[list[EventDict]]:
    """Collects every record, with the request context merged in as in production."""
    with structlog.testing.capture_logs(
        processors=[structlog.contextvars.merge_contextvars]
    ) as records:
        yield records


def _record(logs: list[EventDict], event: str) -> EventDict:
    [record] = [record for record in logs if record["event"] == event]
    return record


def test_request_log_names_the_route_and_user(
    api: TestClient,
    logs: list[EventDict],
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
):
    api.get(f"/organizations/{organization_id}")

    record = _record(logs, "request completed")
    assert record["route"] == "/organizations/{organization_id}"
    assert record["user_id"] == str(user_id)
    assert record["status_code"] == status.HTTP_200_OK


def test_change_is_logged_with_its_request_and_user(
    api: TestClient, logs: list[EventDict], user_id: uuid.UUID
):
    response = api.post(
        "/organizations", json={"name": NAME}, headers={REQUEST_ID_HEADER: REQUEST_ID}
    )

    record = _record(logs, "organization created")
    assert record["organization_id"] == response.json()["id"]
    assert record["request_id"] == REQUEST_ID
    assert record["user_id"] == str(user_id)


def test_rejected_request_is_logged_with_its_reason(
    api: TestClient, logs: list[EventDict], other_organization_id: uuid.UUID
):
    api.get(f"/organizations/{other_organization_id}")

    record = _record(logs, "request rejected")
    assert record["error"] == "AccessDeniedError"
    assert record["status_code"] == status.HTTP_403_FORBIDDEN
    assert str(other_organization_id) in record["detail"]


def test_health_probes_are_logged_at_debug_level(
    api: TestClient, logs: list[EventDict]
):
    api.get("/health/checks")

    assert _record(logs, "request completed")["log_level"] == "debug"


def test_removed_member_is_logged(
    api: TestClient,
    logs: list[EventDict],
    organization_id: uuid.UUID,
    other_user: User,
):
    api.post(
        f"/organizations/{organization_id}/members", json={"email": other_user.email}
    )

    api.delete(f"/organizations/{organization_id}/members/{other_user.id}")

    record = _record(logs, "member removed")
    assert record["organization_id"] == str(organization_id)
    assert record["member_id"] == str(other_user.id)
