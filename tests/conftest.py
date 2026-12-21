import os
import uuid
from collections.abc import Generator

import pytest
import sqlalchemy as sa
from moto import mock_aws
from mypy_boto3_s3 import S3Client
from testcontainers.community.postgres import PostgresContainer

from data_upload_template.db import (
    File,
    FilesDB,
    Organization,
    OrganizationMembersDB,
    OrganizationsDB,
    ProjectsDB,
    User,
    UsersDB,
    migrate,
)
from data_upload_template.db.models import Project
from data_upload_template.s3 import S3, S3Signer
from tests._db import (
    OTHER_USER,
    create_file,
    create_organization,
    create_project,
    create_user,
    truncate_all,
)
from tests._db import engine as db_engine
from tests._s3 import TEST_BUCKET, TEST_ENV, make_s3_client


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


@pytest.fixture
def mocked_aws(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    """Replaces AWS with moto's in-memory mock for one test.

    Each test gets a new, empty mock, so nothing needs cleaning up. Sets fake
    credentials and the test bucket in the environment, restored afterwards,
    so clients created elsewhere, such as by the app, use the mock too.

    Yields:
        Nothing; every boto3 client created meanwhile talks to the mock.
    """
    for name, value in TEST_ENV.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        yield


@pytest.fixture
def s3_client(mocked_aws: None) -> S3Client:
    """Returns a client for the mocked S3, in which the empty test bucket exists."""
    client = make_s3_client()
    client.create_bucket(Bucket=TEST_BUCKET)
    return client


@pytest.fixture
def s3(s3_client: S3Client) -> S3:
    """Returns the S3 connector for the mocked test bucket."""
    return S3(s3_client, TEST_BUCKET)


@pytest.fixture
def s3_signer(s3_client: S3Client) -> S3Signer:
    """Returns the signer for the mocked test bucket."""
    return S3Signer(s3_client, TEST_BUCKET)


@pytest.fixture
def users_db(fresh_database: sa.Engine) -> UsersDB:
    """Returns the users interactor on a freshly migrated, empty database."""
    return UsersDB(fresh_database)


@pytest.fixture
def organizations_db(fresh_database: sa.Engine) -> OrganizationsDB:
    """Returns the organizations interactor on a freshly migrated, empty database."""
    return OrganizationsDB(fresh_database)


@pytest.fixture
def organization_members_db(fresh_database: sa.Engine) -> OrganizationMembersDB:
    """Returns the memberships interactor on a freshly migrated, empty database."""
    return OrganizationMembersDB(fresh_database)


@pytest.fixture
def projects_db(fresh_database: sa.Engine) -> ProjectsDB:
    """Returns the projects interactor on a freshly migrated, empty database."""
    return ProjectsDB(fresh_database)


@pytest.fixture
def files_db(fresh_database: sa.Engine) -> FilesDB:
    """Returns the files interactor on a freshly migrated, empty database."""
    return FilesDB(fresh_database)


@pytest.fixture
def user(users_db: UsersDB) -> User:
    """Returns the signed-in user."""
    return create_user(users_db)


@pytest.fixture
def other_user(users_db: UsersDB) -> User:
    """Returns a user besides ``user``."""
    return users_db.upsert(OTHER_USER)


@pytest.fixture
def user_id(user: User) -> uuid.UUID:
    """Returns the id of ``user``."""
    return user.id


@pytest.fixture
def other_user_id(other_user: User) -> uuid.UUID:
    """Returns the id of ``other_user``."""
    return other_user.id


@pytest.fixture
def organization(organizations_db: OrganizationsDB, users_db: UsersDB) -> Organization:
    """Returns an organization whose only member, an admin, is the signed-in user."""
    admin = create_user(users_db)
    return create_organization(organizations_db, admin)


@pytest.fixture
def other_organization(
    organizations_db: OrganizationsDB, other_user: User
) -> Organization:
    """Returns an organization whose only member, an admin, is ``other_user``."""
    return create_organization(organizations_db, other_user)


@pytest.fixture
def organization_id(organization: Organization) -> uuid.UUID:
    """Returns the id of ``organization``."""
    return organization.id


@pytest.fixture
def other_organization_id(other_organization: Organization) -> uuid.UUID:
    """Returns the id of ``other_organization``."""
    return other_organization.id


@pytest.fixture
def project(projects_db: ProjectsDB, organization: Organization) -> Project:
    """Returns an empty project in ``organization``."""
    return create_project(projects_db, organization)


@pytest.fixture
def other_project(projects_db: ProjectsDB, other_organization: Organization) -> Project:
    """Returns an empty project in ``other_organization``."""
    return create_project(projects_db, other_organization)


@pytest.fixture
def project_id(project: Project) -> uuid.UUID:
    """Returns the id of ``project``."""
    return project.id


@pytest.fixture
def other_project_id(other_project: Project) -> uuid.UUID:
    """Returns the id of ``other_project``."""
    return other_project.id


@pytest.fixture
def file(files_db: FilesDB, project: Project) -> File:
    """Returns the record of a file in ``project``; its content is not stored."""
    return create_file(files_db, project)


@pytest.fixture
def other_file(files_db: FilesDB, other_project: Project) -> File:
    """Returns the record of a file in ``other_project``; its content is not stored."""
    return create_file(files_db, other_project)
