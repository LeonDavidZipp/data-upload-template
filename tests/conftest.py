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
    with PostgresContainer("postgres:17-alpine") as postgres:
        os.environ["DATABASE_DSN"] = postgres.get_connection_url(driver=None)
        yield postgres


@pytest.fixture(scope="session")
def db(postgres_container: PostgresContainer) -> Generator[DB, Any, None]:
    url = postgres_container.get_connection_url(driver="psycopg")
    engine = sa.create_engine(url)
    yield DB(engine)
    engine.dispose()


@pytest.fixture(scope="session")
def initialized_db(db: DB) -> Generator[DB, Any, None]:
    db.migrate()
    yield db


@pytest.fixture(autouse=True)
def cleanup_db(initialized_db: DB) -> Generator[None, Any, None]:
    yield
    truncate_all(initialized_db)


@pytest.fixture(scope="session")
def s3_container() -> Generator[None]:
    with mock_aws():
        os.environ["S3_BUCKET"] = TEST_BUCKET
        os.environ["AWS_ACCESS_KEY_ID"] = "testing"
        os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
        os.environ["AWS_DEFAULT_REGION"] = "us-east-1"

        s3_client: S3Client = boto3.client("s3", region_name="us-east-1")  # type: ignore
        s3_client.create_bucket(Bucket=TEST_BUCKET)
        yield


@pytest.fixture(autouse=True)
def cleanup_s3(s3_container: None) -> Generator[None, Any, None]:
    yield
    s3 = boto3.resource("s3", region_name="us-east-1")  # type: ignore
    bucket = s3.Bucket(TEST_BUCKET)
    bucket.objects.all().delete()


@contextmanager
def _run_client() -> Generator[TestClient]:
    """Starts the app with the primer images in ``primer_dir``."""
    try:
        with TestClient(app) as client:
            yield client
    finally:
        get_settings.cache_clear()


@pytest.fixture(scope="function")
def client():
    with _run_client() as client:
        yield client
