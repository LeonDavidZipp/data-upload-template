from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ..config import get_settings
from ..db.migrate import migrate
from .cors import add_cors
from .dependencies.db import get_engine
from .docs import add_docs_login
from .exceptions import add_exception_handlers
from .logger import add_request_logging
from .routers import include_routers


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    engine = get_engine()
    migrate(engine)
    add_docs_login(app, get_settings().expected_issuer)
    yield
    engine.dispose()


app = FastAPI(lifespan=lifespan)
include_routers(app)
add_exception_handlers(app)
add_cors(app)
add_request_logging(app)
