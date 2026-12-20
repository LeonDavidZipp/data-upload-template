"""Database access for projects, their stored files and prediction jobs.

Each interactor (:class:`UsersDB`, :class:`OrganizationsDB`,
:class:`ProjectsDB`, :class:`FilesDB` and :class:`JobsDB` for jobs and the rest)
wraps an already configured SQLAlchemy engine. Creating and configuring that
engine is the caller's job; the interactors can share one.

Example:
    ```python
    from sqlalchemy import create_engine

    engine = create_engine("postgresql+psycopg://user:pass@host/backend")
    project = ProjectsDB(engine).create_project(organization_id, "Hall A")
    ```
"""

import uuid

from sqlalchemy import func, select

from .base import BaseDB, given
from .models import Project


class ProjectsDB(BaseDB):
    """Create, read, update and delete operations on projects."""

    def create(
        self, organization_id: uuid.UUID, name: str, description: str | None = None
    ) -> Project:
        """Creates a project in an organization.

        Args:
            organization_id: The organization the project belongs to.
            name: A short, human-readable name.
            description: An optional longer description.

        Returns:
            The new project.
        """
        with self._sessions.begin() as session:
            project = Project(
                organization_id=organization_id, name=name, description=description
            )
            session.add(project)
            return project

    def get(self, project_id: uuid.UUID) -> Project | None:
        """Returns one project.

        Args:
            project_id: The project's id.

        Returns:
            The project, or ``None`` if it does not exist.
        """
        with self._sessions() as session:
            return session.get(Project, project_id)

    def list(
        self,
        organization_id: uuid.UUID | None = None,
        *,
        limit: int | None = 50,
        offset: int = 0,
    ) -> list[Project]:
        """Lists projects, newest first.

        Args:
            organization_id: Only list projects in this organization.
            limit: The most projects to return.
            offset: How many projects to skip, for paging.

        Returns:
            The projects on the requested page.
        """
        query = (
            select(Project)
            .order_by(Project.created_at.desc(), Project.id)
            .limit(limit)
            .offset(offset)
        )
        if organization_id is not None:
            query = query.where(Project.organization_id == organization_id)
        with self._sessions() as session:
            return list(session.scalars(query))

    def update(
        self,
        project_id: uuid.UUID,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> Project | None:
        """Updates a project's name or description; ``None`` leaves a field unchanged.

        Args:
            project_id: The project's id.
            name: The new name.
            description: The new description.

        Returns:
            The updated project, or ``None`` if it does not exist.
        """
        values = given(name=name, description=description)
        return self._update(Project, [Project.id == project_id], values)

    def delete(self, project_id: uuid.UUID) -> bool:
        """Deletes a project together with its file records and their jobs.

        The files themselves stay in S3; delete them there separately.

        Args:
            project_id: The project's id.

        Returns:
            Whether the project existed.
        """
        return self._delete(Project, [Project.id == project_id])

    def count(self, organization_id: uuid.UUID | None = None) -> int:
        """Returns how many projects there are.

        Args:
            organization_id: Only count projects in this organization.
        """
        query = select(func.count()).select_from(Project)
        if organization_id is not None:
            query = query.where(Project.organization_id == organization_id)
        with self._sessions() as session:
            return session.scalar(query) or 0
