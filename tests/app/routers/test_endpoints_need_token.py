"""Tests which endpoints of the real app can be reached without signing in."""

import re
import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from data_upload_template.app import app
from data_upload_template.app.dependencies import auth

PUBLIC_PATHS = ["/health/checks", "/startup/checks", "/readiness/checks"]
PROTECTED = [
    (method, path)
    for path, methods in app.openapi()["paths"].items()
    for method in methods
    if path not in PUBLIC_PATHS
]


@pytest.fixture
def signed_out_api(api: TestClient) -> TestClient:
    """Returns a client that sends no token."""
    del app.dependency_overrides[auth.get_current_user]
    return api


@pytest.mark.parametrize("path", PUBLIC_PATHS)
def test_health_checks_need_no_token(signed_out_api: TestClient, path: str):
    assert signed_out_api.get(path).status_code == status.HTTP_200_OK


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_every_other_endpoint_needs_a_token(
    signed_out_api: TestClient, method: str, path: str
):
    url = re.sub(r"{\w+}", str(uuid.uuid4()), path)

    response = signed_out_api.request(method, url)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
