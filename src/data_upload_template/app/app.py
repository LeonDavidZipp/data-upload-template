from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .cors import add_cors
from .exceptions import add_exception_handlers
from .logger import add_request_logging


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    # Startup code goes here.
    yield
    # Shutdown code goes here.


app = FastAPI(lifespan=lifespan)
add_exception_handlers(app)
add_cors(app)
add_request_logging(app)
