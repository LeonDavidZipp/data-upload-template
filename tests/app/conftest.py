from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from mypy_boto3_s3 import S3Client

from data_upload_template.app import app
from data_upload_template.config import get_settings
from data_upload_template.db import UsersDB


@pytest.fixture(scope="function")
def client(
    fresh_database: sa.Engine, s3_client: S3Client
) -> Generator[TestClient, Any, None]:
    """Runs the app against the test database and the mocked S3.

    Yields:
        A client that sends requests to the running app.
    """
    with _run_client() as client:
        yield client


@pytest.fixture
def users_db(fresh_database: sa.Engine) -> UsersDB:
    """Returns the users interactor on a freshly migrated, empty database."""
    return UsersDB(fresh_database)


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
