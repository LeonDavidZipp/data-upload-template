from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .exceptions import add_exception_handlers


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    # Startup code goes here.
    yield
    # Shutdown code goes here.


app = FastAPI(lifespan=lifespan)
add_exception_handlers(app)
