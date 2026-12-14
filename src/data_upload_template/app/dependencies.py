from functools import cache
from typing import Annotated

import boto3
from botocore.config import Config
from fastapi import Depends
from sqlalchemy import create_engine

from ..config import get_settings
from ..db import DB
from ..s3 import S3


@cache
def get_s3() -> S3:
    """Returns the application's shared S3 connector, created on first use.

    The boto3 client finds credentials and region through boto3's standard
    lookup (environment, ~/.aws, instance role). The bucket and, for
    S3-compatible services such as RustFS, the endpoint come from the
    application settings.

    Raises:
        pydantic.ValidationError: If the settings are missing or invalid.
    """
    settings = get_settings()
    if settings.s3_endpoint_url is None:
        client = boto3.client("s3")  # pyright: ignore[reportUnknownMemberType]
    else:
        client = boto3.client(  # pyright: ignore[reportUnknownMemberType]
            "s3",
            endpoint_url=str(settings.s3_endpoint_url),
            config=Config(s3={"addressing_style": "path"}),
        )
    return S3(client, bucket=settings.s3_bucket)


S3Dep = Annotated[S3, Depends(get_s3)]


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
