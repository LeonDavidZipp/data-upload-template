"""Endpoints for creating, listing, updating and deleting projects.

A project groups the uploaded images of one set of bales and belongs to an
organization: projects are created and listed under it, and addressed by id
on their own. See the files router for uploading and listing images.
"""

import uuid
from typing import Any

import structlog
from fastapi import APIRouter, status
from pydantic import BaseModel

from ...db import Name, ProjectRead
from ..dependencies import (
    FilesDBDep,
    OrganizationAccessDep,
    OrganizationWriteDep,
    ProjectAccessDep,
    ProjectsDBDep,
    ProjectWriteDep,
    S3Dep,
)
from ..exceptions import ProjectNotFoundError
from ._shared import Limit, Offset

projects_router = APIRouter(tags=["projects"])
logger = structlog.stdlib.get_logger(__name__)

_NO_ACCESS: dict[int | str, dict[str, Any]] = {
    status.HTTP_403_FORBIDDEN: {
        "description": "Not a member of the organization, or lacking the role"
    }
}


class ProjectCreate(BaseModel):
    """Body of a create-project request."""

    name: Name
    description: str | None = None


@projects_router.post(
    "/organizations/{organization_id}/projects",
    status_code=status.HTTP_201_CREATED,
    responses=_NO_ACCESS,
)
def create_project(
    organization_id: uuid.UUID,
    request: ProjectCreate,
    _: OrganizationWriteDep,
    projects_db: ProjectsDBDep,
) -> ProjectRead:
    """Creates a project in an organization; needs the write or admin role.

    Args:
        organization_id: The organization to create the project in.
        request: The project's name and description.

    Returns:
        The new project.

    Raises:
        AccessDeniedError: If the user lacks the write or admin role in the
            organization, or it does not exist.
    """
    project = projects_db.create(organization_id, request.name, request.description)
    logger.info(
        "project created",
        organization_id=str(organization_id),
        project_id=str(project.id),
    )
    return ProjectRead.model_validate(project)


@projects_router.get("/organizations/{organization_id}/projects", responses=_NO_ACCESS)
def list_projects(
    organization_id: uuid.UUID,
    _: OrganizationAccessDep,
    projects_db: ProjectsDBDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[ProjectRead]:
    """Lists an organization's projects, newest first.

    Args:
        organization_id: The organization whose projects to list.
        limit: The most projects to return.
        offset: How many projects to skip, for paging.

    Returns:
        The projects on the requested page.

    Raises:
        AccessDeniedError: If the user is not a member of the organization, or it does
            not exist.
    """
    projects = projects_db.list(
        organization_id=organization_id, limit=limit, offset=offset
    )
    return [ProjectRead.model_validate(p) for p in projects]


_NO_PROJECT_ACCESS: dict[int | str, dict[str, Any]] = {
    status.HTTP_403_FORBIDDEN: {
        "description": "No such project, or not a member of its organization, "
        + "or lacking the role"
    },
    status.HTTP_404_NOT_FOUND: {"description": "The project was just deleted"},
}


@projects_router.get("/projects/{project_id}", responses=_NO_PROJECT_ACCESS)
def get_project(
    project_id: uuid.UUID, _: ProjectAccessDep, projects_db: ProjectsDBDep
) -> ProjectRead:
    """Returns one project.

    Args:
        project_id: The project to return.

    Returns:
        The project.

    Raises:
        AccessDeniedError: If the user is not a member of the project's organization, or
            the project does not exist.
        ProjectNotFoundError: If the project was deleted while the request ran.
    """
    project = projects_db.get(project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)
    return ProjectRead.model_validate(project)


class ProjectUpdate(BaseModel):
    """Body of an update-project request; omitted fields are left unchanged."""

    name: Name | None = None
    description: str | None = None


@projects_router.patch("/projects/{project_id}", responses=_NO_PROJECT_ACCESS)
def update_project(
    project_id: uuid.UUID,
    request: ProjectUpdate,
    _: ProjectWriteDep,
    projects_db: ProjectsDBDep,
) -> ProjectRead:
    """Updates a project's name or description; needs the write or admin role.

    Args:
        project_id: The project to update.
        request: The fields to change; omitted ones are left unchanged.

    Returns:
        The updated project.

    Raises:
        AccessDeniedError: If the user lacks the write or admin role in the project's
            organization, or the project does not exist.
        ProjectNotFoundError: If the project was deleted while the request ran.
    """
    project = projects_db.update(
        project_id, name=request.name, description=request.description
    )
    if project is None:
        raise ProjectNotFoundError(project_id)
    return ProjectRead.model_validate(project)


@projects_router.delete(
    "/projects/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_NO_PROJECT_ACCESS,
)
def delete_project(
    project_id: uuid.UUID,
    _: ProjectWriteDep,
    projects_db: ProjectsDBDep,
    files_db: FilesDBDep,
    s3: S3Dep,
) -> None:
    """Deletes a project together with its stored files and their jobs.

    Needs the write or admin role. The database rows go first: if removing
    the files from S3 then fails, the request errors but leaves only
    unreferenced objects behind, never records pointing at missing files.

    Args:
        project_id: The project to delete.

    Raises:
        AccessDeniedError: If the user lacks the write or admin role in the project's
            organization, or the project does not exist.
        ProjectNotFoundError: If the project was deleted while the request ran.
    """
    keys = [file.key for file in files_db.list_project(project_id).items]
    if not projects_db.delete(project_id):
        raise ProjectNotFoundError(project_id)
    if keys:
        s3.delete_many(keys)
    logger.info("project deleted", project_id=str(project_id), files=len(keys))
