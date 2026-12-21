import uuid
from collections.abc import Generator

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from data_upload_template.app import app
from data_upload_template.app.dependencies import auth, db
from data_upload_template.app.dependencies import s3 as s3_dependencies
from data_upload_template.config import get_settings
from data_upload_template.db import (
    FilesDB,
    OrganizationMembersDB,
    OrganizationRole,
    OrganizationsDB,
    ProjectsDB,
    UsersDB,
)
from data_upload_template.s3 import S3, S3Signer
from tests._db import CURRENT_USER

CSV = b"name,size\nAda,1\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
MAX_BYTES = 1000


@pytest.fixture
def api(
    fresh_database: sa.Engine,
    users_db: UsersDB,
    files_db: FilesDB,
    organizations_db: OrganizationsDB,
    projects_db: ProjectsDB,
    organization_members_db: OrganizationMembersDB,
    s3: S3,
    s3_signer: S3Signer,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient]:
    """Runs the app for the signed-in user, with the mocked S3."""
    monkeypatch.setenv("MAX_UPLOAD_BYTES", str(MAX_BYTES))
    monkeypatch.setenv("KEYCLOAK_JWKS_URL", "http://keycloak.invalid/certs")
    monkeypatch.setenv("EXPECTED_ISSUER", "http://keycloak.invalid")
    get_settings.cache_clear()

    app.dependency_overrides = {
        auth.get_current_user: lambda: CURRENT_USER,
        db.get_engine: lambda: fresh_database,
        db.get_users_db: lambda: users_db,
        db.get_organization_members_db: lambda: organization_members_db,
        db.get_files_db: lambda: files_db,
        db.get_organizations_db: lambda: organizations_db,
        db.get_projects_db: lambda: projects_db,
        s3_dependencies.get_s3: lambda: s3,
        s3_dependencies.get_s3_signer: lambda: s3_signer,
    }
    yield TestClient(app)
    app.dependency_overrides = {}
    get_settings.cache_clear()


@pytest.fixture
def read_role(
    organization_members_db: OrganizationMembersDB,
    user_id: uuid.UUID,
    other_organization_id: uuid.UUID,
) -> None:
    """Gives the signed-in user the read role in ``other_organization``."""
    organization_members_db.add_member(
        user_id=user_id,
        organization_id=other_organization_id,
        role=OrganizationRole.READ,
    )


@pytest.fixture
def write_role(
    organization_members_db: OrganizationMembersDB,
    user_id: uuid.UUID,
    other_organization_id: uuid.UUID,
) -> None:
    """Gives the signed-in user the write role in ``other_organization``."""
    organization_members_db.add_member(
        user_id=user_id,
        organization_id=other_organization_id,
        role=OrganizationRole.WRITE,
    )
