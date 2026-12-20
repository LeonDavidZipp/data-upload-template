import pytest
import sqlalchemy as sa

from data_upload_template.db import (
    FilesDB,
    Organization,
    OrganizationsDB,
    OrganizationUsersDB,
    UsersDB,
)


@pytest.fixture
def users_db(fresh_database: sa.Engine) -> UsersDB:
    """Returns the users interactor on a freshly migrated, empty database."""
    return UsersDB(fresh_database)


@pytest.fixture
def organizations_db(fresh_database: sa.Engine) -> OrganizationsDB:
    """Returns the organizations interactor on a freshly migrated, empty database."""
    return OrganizationsDB(fresh_database)


@pytest.fixture
def organization_users_db(fresh_database: sa.Engine) -> OrganizationUsersDB:
    """Returns the memberships interactor on a freshly migrated, empty database."""
    return OrganizationUsersDB(fresh_database)


@pytest.fixture
def files_db(fresh_database: sa.Engine) -> FilesDB:
    """Returns the files interactor on a freshly migrated, empty database."""
    return FilesDB(fresh_database)


@pytest.fixture
def organization(organizations_db: OrganizationsDB) -> Organization:
    """Returns an organization without members or projects."""
    return organizations_db.create("Acme")
