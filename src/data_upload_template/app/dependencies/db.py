from functools import cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, create_engine

from ...config import get_database_settings
from ...db import FilesDB, OrganizationMembersDB, OrganizationsDB, ProjectsDB, UsersDB


@cache
def get_engine() -> Engine:
    """Returns the engine all database interactors share, created on first use.

    It connects to the Postgres database at the ``database_dsn`` setting,
    checking pooled connections before use so restarts of the database don't
    surface as request errors.

    Raises:
        pydantic.ValidationError: If ``DATABASE_DSN`` is missing or invalid.
    """
    return create_engine(get_database_settings().database_url, pool_pre_ping=True)


@cache
def get_files_db() -> FilesDB:
    """Returns the shared interactor for file records."""
    return FilesDB(get_engine())


@cache
def get_users_db() -> UsersDB:
    """Returns the shared interactor for users."""
    return UsersDB(get_engine())


@cache
def get_organizations_db() -> OrganizationsDB:
    """Returns the shared interactor for organizations and their members."""
    return OrganizationsDB(get_engine())


@cache
def get_projects_db() -> ProjectsDB:
    """Returns the shared interactor for projects."""
    return ProjectsDB(get_engine())


@cache
def get_organization_members_db() -> OrganizationMembersDB:
    """Returns the shared interactor for memberships and access checks."""
    return OrganizationMembersDB(get_engine())


EngineDep = Annotated[Engine, Depends(get_engine)]
FilesDBDep = Annotated[FilesDB, Depends(get_files_db)]
UsersDBDep = Annotated[UsersDB, Depends(get_users_db)]
OrganizationsDBDep = Annotated[OrganizationsDB, Depends(get_organizations_db)]
ProjectsDBDep = Annotated[ProjectsDB, Depends(get_projects_db)]
OrganizationMembersDBDep = Annotated[
    OrganizationMembersDB, Depends(get_organization_members_db)
]
