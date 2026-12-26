import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import delete, or_, select

from .base import BaseDB, Page
from .models import File, Project
from .organizations import child_tree


class FilesDB(BaseDB):
    """Create, read and delete operations on stored files.

    A file's ``project`` is not loaded; read it separately if needed.
    """

    def create(
        self,
        project_id: uuid.UUID,
        *,
        key: str,
        size_bytes: int,
        content_hash: str,
        filename: str | None = None,
        content_type: str | None = None,
    ) -> File:
        """Records a file already stored in S3 for a project.

        Args:
            project_id: The project the file belongs to.
            key: The object's key within the bucket.
            size_bytes: The object's size in bytes.
            content_hash: The SHA-256 of the object's content, as 64 lowercase hex
                characters.
            filename: The file's original name, as uploaded.
            content_type: The file's media type, for example ``"text/csv"``.

        Returns:
            The new file record.

        Raises:
            sqlalchemy.exc.IntegrityError: If the project does not exist, or a
                file with the same key is already recorded.
        """
        stored = File(
            key=key,
            size_bytes=size_bytes,
            content_hash=content_hash,
            filename=filename,
            content_type=content_type,
        )
        return self.create_many(project_id, [stored])[0]

    def create_many(self, project_id: uuid.UUID, files: Iterable[File]) -> list[File]:
        """Records several files already stored in S3 for a project, in one
        transaction.

        Either every file is recorded or, on error, none is.

        Args:
            project_id: The project the files belong to.
            files: The new file records. Their ``project_id`` is set here.

        Returns:
            The new file records, in the order given.

        Raises:
            sqlalchemy.exc.IntegrityError: If the project does not exist, or a
                file with the same key is already recorded.
        """
        files = list(files)
        for stored in files:
            stored.project_id = project_id
        with self._sessions.begin() as session:
            session.add_all(files)
        return files

    def get(self, id: uuid.UUID) -> File | None:
        """Returns one stored file record.

        Args:
            file_id: The file's id.

        Returns:
            The file record, or ``None`` if it does not exist.
        """
        with self._sessions() as session:
            return session.get(File, id)

    def list_project(
        self,
        project_id: uuid.UUID,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[File]:
        """Lists a project's stored files, newest first.

        Args:
            project_id: The project's id.
            limit: The most files to return; ``None`` returns all.
            offset: How many files to skip, for paging.

        Returns:
            The file records on the requested page, and how many match in all;
            empty if the project has none or does not exist.
        """
        query = (
            select(File)
            .where(File.project_id == project_id)
            .order_by(File.created_at.desc(), File.id)
        )
        with self._sessions() as session:
            return self._page(session, query, limit=limit, offset=offset)

    def list_organization(
        self,
        organization_id: uuid.UUID,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[File]:
        """Lists the stored files of all projects of an organization, newest first.

        Args:
            organization_id: The organization's id.
            limit: The most files to return; ``None`` returns all.
            offset: How many files to skip, for paging.

        Returns:
            The file records on the requested page, and how many match in all;
            empty if the organization has none or does not exist.
        """
        query = (
            select(File)
            .select_from(File)
            .join(Project, File.project_id == Project.id)
            .where(Project.organization_id == organization_id)
            .order_by(File.created_at.desc(), File.id)
        )
        with self._sessions() as session:
            return self._page(session, query, limit=limit, offset=offset)

    def list_organization_keys(self, organization_id: uuid.UUID) -> list[str]:
        """Returns the S3 keys of all files of an organization and of every
        organization below it.

        Only the keys are read, not the file records, for example to delete the
        objects together with the organization: deleting it deletes those below
        it too.

        Args:
            organization_id: The organization's id.

        Returns:
            The keys, in no particular order; empty if neither it nor those below
            it have files, or it does not exist.
        """
        below = child_tree(organization_id, None)
        query = (
            select(File.key)
            .select_from(File)
            .join(Project, File.project_id == Project.id)
            .where(
                or_(
                    Project.organization_id == organization_id,
                    Project.organization_id.in_(select(below.c.id)),
                )
            )
        )
        with self._sessions() as session:
            return list(session.scalars(query))

    def delete(self, id: uuid.UUID) -> bool:
        """Deletes one stored file record.

        The file itself stays in S3; delete it there separately.

        Args:
            file_id: The file's id.

        Returns:
            Whether the file record existed.
        """
        return self._delete(File, [File.id == id])

    def delete_many(
        self, project_id: uuid.UUID, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        """Deletes several of a project's file records in one statement.

        The files themselves stay in S3; delete them there separately, using the
        returned keys.

        Args:
            project_id: The project the files belong to.
            ids: The files' ids. Ids that do not exist or belong to another
                project are ignored.

        Returns:
            The S3 key of each deleted file, by the file's id.
        """
        query = (
            delete(File)
            .where(File.project_id == project_id, File.id.in_(ids))
            .returning(File.id, File.key)
        )
        with self._sessions.begin() as session:
            return {id: key for id, key in session.execute(query)}
