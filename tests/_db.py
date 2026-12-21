from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session
from testcontainers.community.postgres import PostgresContainer

from data_upload_template.db import (
    BaseTable,
    CurrentUser,
    File,
    FilesDB,
    Organization,
    OrganizationsDB,
    Project,
    ProjectsDB,
    User,
    UsersDB,
)


@contextmanager
def engine(postgres_container: PostgresContainer) -> Generator[sa.Engine]:
    url = postgres_container.get_connection_url(driver="psycopg")
    engine = sa.create_engine(url)
    try:
        yield engine
    finally:
        engine.dispose()


def database_time(engine: sa.Engine) -> datetime:
    """Returns the time on the database's clock, which timestamp columns use."""
    with engine.connect() as connection:
        return connection.execute(sa.select(sa.func.clock_timestamp())).scalar_one()


def truncate_all(engine: sa.Engine) -> None:
    """Deletes every row from every table."""
    tables = ", ".join(
        f'"{table.name}"' for table in reversed(BaseTable.metadata.sorted_tables)
    )
    with Session(engine) as session, session.begin():
        session.execute(sa.text(f"TRUNCATE TABLE {tables} CASCADE"))


CURRENT_USER = CurrentUser(id="keycloak-id", email="user@example.com")
OTHER_USER = CurrentUser(id="other-keycloak-id", email="other@example.com")


def create_user(users_db: UsersDB) -> User:
    """Creates the signed-in user, ``CURRENT_USER``."""
    return users_db.upsert(CURRENT_USER)


def create_users(users_db: UsersDB, n: int) -> list[User]:
    """Creates ``n`` more users, ordered by email address."""
    return [
        users_db.upsert(CurrentUser(id=f"user-{i}", email=f"user{i}@example.com"))
        for i in range(n)
    ]


def create_organization(organizations_db: OrganizationsDB, admin: User) -> Organization:
    """Creates an organization with the given user as its admin."""
    return organizations_db.create("test", "test", admin_id=admin.id)


def create_project(projects_db: ProjectsDB, organization: Organization) -> Project:
    """Creates an empty project in an organization."""
    return projects_db.create(organization.id, "Project")


def create_file(files_db: FilesDB, project: Project) -> File:
    """Records a file in a project, without storing its content."""
    return files_db.create(
        project.id,
        key=f"files/{project.id}/data.csv",
        size_bytes=1,
        content_hash="0" * 64,
    )
