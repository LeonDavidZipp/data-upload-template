from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from ..config import get_settings
from ..db.migrate import migrate
from .cors import add_cors
from .dependencies.db import get_engine
from .docs import add_docs_login
from .exceptions import add_exception_handlers
from .logger import SERVICE, add_request_logging
from .routers import include_routers

logger = structlog.stdlib.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    engine = get_engine()
    migrate(engine)
    add_docs_login(app, get_settings().expected_issuer)
    logger.info("application started", service=SERVICE)
    try:
        yield
    finally:
        engine.dispose()
        logger.info("application stopped", service=SERVICE)


app = FastAPI(lifespan=lifespan)
include_routers(app)
add_exception_handlers(app)
add_cors(app)
add_request_logging(app)
