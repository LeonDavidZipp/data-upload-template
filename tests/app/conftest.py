from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient

from data_upload_template.app import app
from data_upload_template.config import get_settings
from data_upload_template.db import DB


@pytest.fixture(scope="function")
def client(initialized_db: DB, s3_container: None) -> Generator[TestClient, Any, None]:
    """Runs the app against the test database and the mocked S3.

    Yields:
        A client that sends requests to the running app.
    """
    with _run_client() as client:
        yield client


@contextmanager
def _run_client() -> Generator[TestClient]:
    """Starts the app and stops it again on exit.

    The cached settings are cleared afterwards, so the next start reads the
    environment again.

    Yields:
        A client that sends requests to the running app.
    """
    try:
        with TestClient(app) as client:
            yield client
    finally:
        get_settings.cache_clear()
