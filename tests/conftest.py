import os
from collections.abc import Generator

import boto3
import pytest
import sqlalchemy as sa
from moto import mock_aws
from mypy_boto3_s3 import S3Client
from testcontainers.community.postgres import PostgresContainer

from data_upload_template.db import migrate
from tests._db import engine as db_engine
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
def engine(postgres_container: PostgresContainer) -> Generator[sa.Engine]:
    with db_engine(postgres_container) as eng:
        yield eng


@pytest.fixture(scope="function")
def fresh_database(engine: sa.Engine) -> Generator[sa.Engine]:
    migrate.migrate(engine)
    yield engine
    truncate_all(engine)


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
