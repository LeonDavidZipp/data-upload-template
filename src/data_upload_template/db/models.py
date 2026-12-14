from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import dataframely as dy
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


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


def _utc_now() -> datetime:
    return datetime.now(UTC)


class TimestampMixin(BaseMixin):
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, default=_utc_now, server_default=sa.func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False,
        default=_utc_now,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
    )


class FileEntry(UuidMixin, TimestampMixin, BaseTable):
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

    __tablename__ = "stored_files"
    __table_args__ = (sa.UniqueConstraint("bucket", "key"),)

    bucket: Mapped[str] = mapped_column(sa.String(63))
    key: Mapped[str] = mapped_column(sa.String(1024))
    filename: Mapped[str | None] = mapped_column(sa.String(255))
    content_type: Mapped[str | None] = mapped_column(sa.String(255))
    size_bytes: Mapped[int]

    @property
    def s3_url(self) -> str:
        """The object's location as an ``s3://bucket/key`` URL."""
        return f"s3://{self.bucket}/{self.key}"


class BaseSchema(dy.Schema):
    """Base class for all schemas, so check_all_in_sync can find them."""


class TimestampSchema(BaseSchema):
    created_at = dy.Datetime(nullable=False)
    updated_at = dy.Datetime(nullable=False)
