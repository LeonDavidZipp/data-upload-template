from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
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
            members through :class:`OrganizationUser`.
    """

    __tablename__ = "users"

    keycloak_id: Mapped[str] = mapped_column(String(255), unique=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(255))
    preferred_username: Mapped[str | None] = mapped_column(String(255))

    organizations: Mapped[list[Organization]] = relationship(
        secondary="organization_users", viewonly=True, order_by="Organization.name"
    )


class Organization(UuidMixin, TimestampMixin, BaseTable):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)

    projects: Mapped[list[Project]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    users: Mapped[list[User]] = relationship(
        secondary="organization_users", viewonly=True, order_by="User.email"
    )


def _enum_values(enum: type[StrEnum]) -> list[str]:
    """Makes enum columns store member values ("pending"), not names ("PENDING")."""
    return [member.value for member in enum]


class OrganizationRole(StrEnum):
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"


class OrganizationUser(TimestampMixin, BaseTable):
    """Makes a user a member of an organization, one row per user and organization.

    Deleting the user or the organization deletes the row, and so ends the
    membership.

    Attributes:
        organization_id: The organization the user belongs to.
        user_id: The member.
        created_at: When the user joined.
    """

    __tablename__ = "organization_users"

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


class Project(UuidMixin, TimestampMixin, BaseTable):
    """A named collection of uploaded images and the jobs that rate them.

    Attributes:
        id: The project's unique identifier.
        name: A short, human-readable name.
        description: An optional longer description.
        files: The files uploaded to this project. Deleting the project
            deletes them, and with them their jobs.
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


class File(UuidMixin, TimestampMixin, BaseTable):
    """A file uploaded to a project and stored in S3, such as an image of bales.

    The object's location is kept as bucket and key; :attr:`s3_url` combines
    them.

    Attributes:
        id: The file's unique identifier.
        project_id: The project this file belongs to.
        bucket: The S3 bucket holding the object.
        key: The object's key within the bucket.
        filename: The file's original name, as uploaded.
        content_type: The file's media type, for example ``"image/jpeg"``.
        size_bytes: The object's size in bytes.
        project: The project this file belongs to.
        jobs: The prediction jobs run on this file. Deleting the file deletes
            them.
    """

    __tablename__ = "files"
    __table_args__ = (sa.UniqueConstraint("bucket", "key"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    bucket: Mapped[str] = mapped_column(String(63))
    key: Mapped[str] = mapped_column(String(1024))
    filename: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str | None] = mapped_column(String(255))
    size_bytes: Mapped[int]

    project: Mapped[Project] = relationship(back_populates="files")

    @property
    def s3_url(self) -> str:
        """The object's location as an ``s3://bucket/key`` URL."""
        return f"s3://{self.bucket}/{self.key}"
