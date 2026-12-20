from fastapi import FastAPI

from .file_router import file_router
from .health import health_router


def include_routers(app: FastAPI):
    app.include_router(health_router)
    app.include_router(file_router)


__all__ = ["include_routers"]
