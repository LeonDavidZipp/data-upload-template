"""Helpers shared by the tests of the database interactors."""

import uuid
from hashlib import sha256

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from data_upload_template.db import CurrentUser, Organization, Project, User, UsersDB

CONTENT = b"name,size\nAda,1\n"
SIZE_BYTES = len(CONTENT)
CONTENT_HASH = sha256(CONTENT).hexdigest()

PAGES = pytest.mark.parametrize(
    ("limit", "offset", "expected"),
    [
        (None, 0, slice(None)),
        (50, 0, slice(None)),
        (5, 0, slice(0, 5)),
        (2, 0, slice(0, 2)),
        (2, 1, slice(1, 3)),
        (2, 4, slice(4, 5)),
        (None, 3, slice(3, None)),
        (2, 5, slice(0, 0)),
        (2, 10, slice(0, 0)),
        (0, 0, slice(0, 0)),
    ],
)
"""Pages of a list of 5 items; ``expected`` slices the whole list in its order."""


def create_user(users_db: UsersDB, i: int) -> User:
    """Creates a user with the email address ``user{i}@example.com``."""
    return users_db.upsert(
        CurrentUser(id=uuid.uuid4().hex, email=f"user{i}@example.com")
    )


def create_project(engine: sa.Engine, organization: Organization) -> uuid.UUID:
    """Creates an empty project in an organization and returns its id."""
    project_id = uuid.uuid4()
    with Session(engine) as session, session.begin():
        session.add(
            Project(id=project_id, name="Project", organization_id=organization.id)
        )
    return project_id
