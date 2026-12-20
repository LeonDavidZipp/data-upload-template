from functools import cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import create_engine

from ...config import get_settings
from ...db import DB


@cache
def get_db() -> DB:
    """Returns the application's shared database interactor, created on first use.

    The engine connects to the Postgres database at the ``database_dsn``
    setting, checking pooled connections before use so restarts of the
    database don't surface as request errors.

    Raises:
        pydantic.ValidationError: If the settings are missing or invalid.
    """
    engine = create_engine(str(get_settings().database_dsn), pool_pre_ping=True)
    return DB(engine)


DBDep = Annotated[DB, Depends(get_db)]
