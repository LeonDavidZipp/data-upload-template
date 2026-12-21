from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..dependencies.db import EngineDep
from ..exceptions import DatabaseUnavailableError

health_router = APIRouter(tags=["Health Checks"])


@health_router.get("/health/checks", status_code=status.HTTP_200_OK)
def liveness() -> JSONResponse:
    """Reports that the server is running.

    Returns:
        200 OK with a short message.
    """

    return JSONResponse(content="Service healthy.")


@health_router.get("/startup/checks", status_code=status.HTTP_200_OK)
def startup() -> JSONResponse:
    """Reports that the server has started.

    Returns:
        200 OK with a short message.
    """

    return JSONResponse(content="Service available.")


@health_router.get("/readiness/checks", status_code=status.HTTP_200_OK)
def readiness(engine: EngineDep) -> JSONResponse:
    """Reports whether the server can answer requests, by querying the database.

    Unlike :func:`liveness`, a failure here does not mean that restarting the
    server would help.

    Returns:
        200 OK with a short message.

    Raises:
        DatabaseUnavailableError: If the database cannot be reached.
    """
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise DatabaseUnavailableError from exc
    return JSONResponse(content="Service ready.")
