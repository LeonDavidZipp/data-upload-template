import os
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import boto3
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from moto import mock_aws
from mypy_boto3_s3 import S3Client
from testcontainers.community.postgres import PostgresContainer

from data_upload_template.app import app
from data_upload_template.config import get_settings
from data_upload_template.db import DB
from tests._db import truncate_all

TEST_BUCKET = "bale-evaluation-test"


@pytest.fixture(scope="session")
def postgres_container() -> Generator[PostgresContainer]:
    """Starts a Postgres container for the test session.

    Also points ``DATABASE_DSN`` at it, so the application settings use it.

    Yields:
        The running container.
    """
    with PostgresContainer("postgres:17-alpine") as postgres:
        os.environ["DATABASE_DSN"] = postgres.get_connection_url(driver=None)
        yield postgres


@pytest.fixture(scope="session")
def db(postgres_container: PostgresContainer) -> Generator[DB, Any, None]:
    """Connects to the Postgres container.

    Yields:
        A database client without any tables yet.
    """
    url = postgres_container.get_connection_url(driver="psycopg")
    engine = sa.create_engine(url)
    yield DB(engine)
    engine.dispose()


@pytest.fixture(scope="session")
def migrated_db(db: DB) -> DB:
    """Creates the tables, once per test session.

    Tests should use :func:`initialized_db` instead, which cleans up after them.

    Returns:
        The migrated database.
    """
    db.migrate()
    return db


@pytest.fixture
def initialized_db(migrated_db: DB) -> Generator[DB]:
    """Provides the migrated database and empties its tables after each test.

    Yields:
        The migrated database, without any rows.
    """
    yield migrated_db
    truncate_all(migrated_db)


@pytest.fixture(scope="session")
def mocked_s3() -> Generator[None]:
    """Replaces AWS with an in-memory mock and creates the test bucket.

    Also sets the bucket name and fake AWS credentials in the environment.
    Tests should use :func:`s3_container` instead, which cleans up after them.

    Yields:
        Nothing; the mock is active until the test session ends.
    """
    with mock_aws():
        os.environ["S3_BUCKET"] = TEST_BUCKET
        os.environ["AWS_ACCESS_KEY_ID"] = "testing"
        os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
        os.environ["AWS_DEFAULT_REGION"] = "us-east-1"

        s3_client: S3Client = boto3.client("s3", region_name="us-east-1")  # type: ignore
        s3_client.create_bucket(Bucket=TEST_BUCKET)
        yield


@pytest.fixture
def s3_container(mocked_s3: None) -> Generator[None]:
    """Provides the mocked S3 and empties the test bucket after each test.

    Yields:
        Nothing; use boto3 as usual to reach the mock.
    """
    yield
    s3 = boto3.resource("s3", region_name="us-east-1")  # type: ignore
    bucket = s3.Bucket(TEST_BUCKET)
    bucket.objects.all().delete()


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


@pytest.fixture(scope="function")
def client(initialized_db: DB, s3_container: None) -> Generator[TestClient, Any, None]:
    """Runs the app against the test database and the mocked S3.

    Yields:
        A client that sends requests to the running app.
    """
    with _run_client() as client:
        yield client
