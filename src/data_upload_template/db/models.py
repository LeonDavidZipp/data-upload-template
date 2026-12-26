from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Self
from uuid import UUID, uuid4

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Enum, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class BaseTable(DeclarativeBase):
    """Base class for all ORM models.

    The naming convention gives every constraint and index a predictable name,
    so migrations can refer to them reliably.
    """

    metadata = sa.MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        datetime: sa.DateTime(timezone=True),
        dict[str, Any]: JSONB,
    }


class BaseMixin:
    """Base class for all mixins, so the tests can find them."""


class UuidMixin(BaseMixin):
    id: Mapped[UUID] = mapped_column(
        sa.UUID,
        primary_key=True,
        default=uuid4,
        server_default=sa.func.gen_random_uuid(),
    )


class TimestampMixin(BaseMixin):
    """Records when a row was created and last updated.

    Both times come from the database's clock, so that they can be compared.
    They are when the transaction started: rows created in one transaction share
    the same time.
    """

    created_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=sa.func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False, server_default=sa.func.now(), onupdate=sa.func.now()
    )


Name = Annotated[str, Field(min_length=1, max_length=255)]
"""A short, human-readable name, as stored in a ``String(255)`` column."""

Filename = Annotated[str, Field(min_length=1, max_length=255)]
"""A file's name, as stored in :attr:`File.filename`."""

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
"""A SHA-256 digest as 64 lowercase hex characters, as in :attr:`File.content_hash`."""

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=255,
        pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$",
    ),
]
"""An email address, stored in lower case as in :attr:`User.email`."""


class BaseRead[T: BaseTable](BaseModel):
    """Base class for the API's view of a table.

    Each table has one, named after it, with all of its columns but none of its
    relationships. Create it from a row with :meth:`from_db`, or the
    subclass's own ``from_<table>``, such as :meth:`FileRead.from_file`.
    """

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_db(cls, row: T) -> Self:
        """Builds the view of a row."""
        return cls.model_validate(row)


class User(UuidMixin, TimestampMixin, BaseTable):
    """A person who signs in through Keycloak.

    Keycloak owns the account; this row links it to the application's data. Its
    profile fields are copied from the access token, so they are only as recent
    as the user's last sign-in. Groups and roles are not stored: they are read
    from each token, so changes in Keycloak apply at once.

    Attributes:
        id: The user's identifier within the application.
        keycloak_id: The ``sub`` claim of the user's tokens, which never
            changes, unlike the email address.
        email: The user's email address, as of the last sign-in; unique.
        name: The user's full name, if Keycloak has one.
        preferred_username: The user's Keycloak username, if set.
        organizations: The organizations the user belongs to; add and remove
            members through :class:`OrganizationMember`.
    """

    __tablename__ = "users"

    keycloak_id: Mapped[str] = mapped_column(String(255), unique=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(255))
    preferred_username: Mapped[str | None] = mapped_column(String(255))

    organizations: Mapped[list[Organization]] = relationship(
        secondary="organization_members", viewonly=True, order_by="Organization.name"
    )


class UserRead(BaseRead[User]):
    """Every column of :class:`User`."""

    id: uuid.UUID
    keycloak_id: str
    email: Email
    name: str | None
    preferred_username: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_user(cls, user: User) -> Self:
        """Builds the view of a user."""
        return cls.from_db(user)


class Organization(UuidMixin, TimestampMixin, BaseTable):
    __tablename__ = "organizations"

    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    root_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)

    projects: Mapped[list[Project]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    users: Mapped[list[User]] = relationship(
        secondary="organization_members", viewonly=True, order_by="User.email"
    )


class OrganizationRead(BaseRead[Organization]):
    """Every column of :class:`Organization`."""

    id: uuid.UUID
    parent_id: uuid.UUID | None
    root_id: uuid.UUID | None
    name: Name
    description: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_organization(cls, organization: Organization) -> Self:
        """Builds the view of a organization."""
        return cls.from_db(organization)


def _enum_values(enum: type[StrEnum]) -> list[str]:
    """Makes enum columns store member values ("pending"), not names ("PENDING")."""
    return [member.value for member in enum]


class OrganizationRole(StrEnum):
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"


class OrganizationMember(TimestampMixin, BaseTable):
    """Makes a user a member of an organization, one row per user and organization.

    Deleting the user or the organization deletes the row, and so ends the
    membership.

    Attributes:
        organization_id: The organization the user belongs to.
        user_id: The member.
        created_at: When the user joined.
    """

    __tablename__ = "organization_members"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[OrganizationRole] = mapped_column(
        Enum(
            OrganizationRole,
            native_enum=False,
            length=32,
            values_callable=_enum_values,
        ),
        default=OrganizationRole.READ,
    )


class OrganizationMemberRead(BaseRead[OrganizationMember]):
    """Every column of :class:`OrganizationMember`."""

    organization_id: uuid.UUID
    user_id: uuid.UUID
    role: OrganizationRole
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_organization_member(cls, organization_member: OrganizationMember) -> Self:
        """Builds the view of a membership."""
        return cls.from_db(organization_member)


class Project(UuidMixin, TimestampMixin, BaseTable):
    """A named collection of uploaded files.

    Attributes:
        id: The project's unique identifier.
        name: A short, human-readable name.
        description: An optional longer description.
        files: The files uploaded to this project. Deleting the project
            deletes them.
    """

    __tablename__ = "projects"

    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )

    organization: Mapped[Organization] = relationship(back_populates="projects")
    files: Mapped[list[File]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )


class ProjectRead(BaseRead[Project]):
    """Every column of :class:`Project`."""

    id: uuid.UUID
    organization_id: uuid.UUID
    name: Name
    description: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_project(cls, project: Project) -> Self:
        """Builds the view of a project."""
        return cls.from_db(project)


class File(UuidMixin, TimestampMixin, BaseTable):
    """A file uploaded to a project and stored in S3.

    Only the object's key is kept: all files are in the application's one bucket.

    Attributes:
        id: The file's unique identifier.
        project_id: The project this file belongs to.
        key: The object's key within the bucket; unique.
        filename: The file's original name, as uploaded.
        content_type: The file's media type, for example ``"image/jpeg"``.
        content_hash: The SHA-256 of the object's content, as 64 lowercase hex
            characters. Not unique: the same content may be uploaded repeatedly.
        size_bytes: The object's size in bytes.
        project: The project this file belongs to.
    """

    __tablename__ = "files"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    key: Mapped[str] = mapped_column(String(1024), unique=True)
    filename: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str | None] = mapped_column(String(255))
    content_hash: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int]

    project: Mapped[Project] = relationship(back_populates="files")


class FileRead(BaseRead[File]):
    """Every column of :class:`File`."""

    id: uuid.UUID
    project_id: uuid.UUID
    key: str
    filename: Filename | None
    content_type: str | None
    content_hash: Sha256
    size_bytes: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_file(cls, file: File) -> Self:
        """Builds the view of a file."""
        return cls.from_db(file)
