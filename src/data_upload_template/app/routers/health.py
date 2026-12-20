from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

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
