from fastapi import FastAPI

from .files import file_router
from .health import health_router
from .users import users_router


def include_routers(app: FastAPI):
    app.include_router(health_router)
    app.include_router(file_router)
    app.include_router(users_router)


__all__ = ["include_routers"]
