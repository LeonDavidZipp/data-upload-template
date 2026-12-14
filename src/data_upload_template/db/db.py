import uuid
from collections.abc import Iterable
from typing import TypedDict, Unpack

import sqlalchemy as sa
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from .models import FileEntry


class FileChanges(TypedDict, total=False):
    """The fields of a file that can be updated.

    Attributes:
        bucket: The S3 bucket holding the object.
        key: The object's key within the bucket.
        filename: The file's original name, as uploaded.
        content_type: The file's media type, for example ``"image/jpeg"``.
        size_bytes: The object's size in bytes.
    """

    bucket: str
    key: str
    filename: str | None
    content_type: str | None
    size_bytes: int


class DB:
    """Reads and writes file records in the database.

    Only the records are affected, never the objects stored in S3. Each method
    runs in its own transaction.
    """

    def __init__(self, engine: Engine):
        """Creates a database client.

        Args:
            engine: The engine to connect with. The caller must dispose of it.
        """
        self._engine = engine
        self._sessions = sessionmaker(engine, autoflush=False, expire_on_commit=False)

    def migrate(self):
        """Brings the database schema up to date. Not implemented yet."""
        ...

    def create_file(self, file: FileEntry) -> FileEntry:
        """Records a file already stored in S3.

        Args:
            file: The new file record.

        Returns:
            The same record, with its generated fields set.

        Raises:
            sqlalchemy.exc.IntegrityError: If a file with the same bucket and
                key is already recorded.
        """
        with self._sessions.begin() as session:
            session.add(file)
        return file

    def create_files(self, files: Iterable[FileEntry]) -> list[FileEntry]:
        """Records several files already stored in S3, in one transaction.

        Either every file is recorded or, on error, none is.

        Args:
            files: The new file records.

        Returns:
            The same records, in the order given, with their generated fields
            set.

        Raises:
            sqlalchemy.exc.IntegrityError: If a file with the same bucket and
                key is already recorded.
        """
        files = list(files)
        with self._sessions.begin() as session:
            session.add_all(files)
        return files

    def get_file(self, id: uuid.UUID) -> FileEntry | None:
        """Looks up a file by its id.

        Args:
            id: The file's unique identifier.

        Returns:
            The file record, or ``None`` if it does not exist.
        """
        with self._sessions() as session:
            return session.get(FileEntry, id)

    def list_files(self, *, limit: int | None = 50, offset: int = 0) -> list[FileEntry]:
        """Lists files, newest first.

        Args:
            limit: The most files to return, or ``None`` for no limit.
            offset: How many files to skip before the first one returned.

        Returns:
            The file records, which may be empty.
        """
        query = (
            sa.select(FileEntry)
            .order_by(FileEntry.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        with self._sessions() as session:
            return list(session.scalars(query))

    def update_file(
        self, id: uuid.UUID, **changes: Unpack[FileChanges]
    ) -> FileEntry | None:
        """Changes the given fields of a file.

        Args:
            id: The file's unique identifier.
            **changes: The fields to change and their new values.

        Returns:
            The updated file record, or ``None`` if it does not exist.

        Raises:
            sqlalchemy.exc.IntegrityError: If another file already has the new
                bucket and key.
        """
        files = self.update_files([id], **changes)
        return files[0] if files else None

    def update_files(
        self, ids: Iterable[uuid.UUID], **changes: Unpack[FileChanges]
    ) -> list[FileEntry]:
        """Applies the same changes to several files.

        Either every file is updated or, on error, none is.

        Args:
            ids: The files' unique identifiers. Unknown ones are skipped.
            **changes: The fields to change and their new values.

        Returns:
            The updated file records, in no particular order.

        Raises:
            sqlalchemy.exc.IntegrityError: If two files would end up with the
                same bucket and key.
        """
        query = (
            sa.update(FileEntry)
            .where(FileEntry.id.in_(list(ids)))
            .values(**changes)
            .returning(FileEntry)
        )
        with self._sessions.begin() as session:
            return list(session.scalars(query))

    def delete_file(self, id: uuid.UUID) -> bool:
        """Deletes a file's record.

        Args:
            id: The file's unique identifier.

        Returns:
            Whether the record existed and was deleted.
        """
        query = sa.delete(FileEntry).where(FileEntry.id == id).returning(FileEntry.id)
        with self._sessions.begin() as session:
            return session.scalar(query) is not None

    def delete_files(self, ids: Iterable[uuid.UUID]) -> list[uuid.UUID]:
        """Deletes several files' records.

        Args:
            ids: The files' unique identifiers. Unknown ones are skipped.

        Returns:
            The ids of the deleted records, in no particular order.
        """
        query = (
            sa.delete(FileEntry)
            .where(FileEntry.id.in_(list(ids)))
            .returning(FileEntry.id)
        )
        with self._sessions.begin() as session:
            return list(session.scalars(query))
