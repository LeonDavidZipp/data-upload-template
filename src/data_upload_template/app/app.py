from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ..db.migrate import migrate
from .cors import add_cors
from .dependencies.db import get_engine
from .exceptions import add_exception_handlers
from .logger import add_request_logging
from .routers import file_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    engine = get_engine()
    migrate(engine)
    yield
    engine.dispose()


app = FastAPI(lifespan=lifespan)
app.include_router(file_router)
add_exception_handlers(app)
add_cors(app)
add_request_logging(app)
