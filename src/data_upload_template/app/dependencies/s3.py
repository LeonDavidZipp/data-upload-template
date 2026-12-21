from functools import cache
from typing import TYPE_CHECKING, Annotated

import boto3
from botocore.config import Config
from fastapi import Depends
from pydantic import AnyHttpUrl

from ...config import get_settings
from ...s3 import S3, S3Signer

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


@cache
def get_s3() -> S3:
    """Returns the application's shared S3 connector, created on first use.

    Raises:
        pydantic.ValidationError: If the settings are missing or invalid.
    """
    settings = get_settings()
    return S3(_create_client(settings.s3_endpoint_url), bucket=settings.s3_bucket)


@cache
def get_s3_signer() -> S3Signer:
    """Returns the application's shared S3 signer, created on first use.

    Its links point to the address browsers reach S3 at, which can differ from
    the one the application uses.

    Raises:
        pydantic.ValidationError: If the settings are missing or invalid.
    """
    settings = get_settings()
    endpoint_url = settings.s3_public_endpoint_url or settings.s3_endpoint_url
    return S3Signer(_create_client(endpoint_url), bucket=settings.s3_bucket)


def _create_client(endpoint_url: AnyHttpUrl) -> "S3Client":
    """Creates a client for the S3-compatible service at ``endpoint_url``.

    The region comes from the application settings, the credentials from boto3's
    standard lookup (environment, ~/.aws, instance role).
    """
    return boto3.client(  # pyright: ignore[reportUnknownMemberType]
        "s3",  # pyright: ignore[reportUnknownMemberType]
        endpoint_url=str(endpoint_url),
        region_name=get_settings().s3_region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


S3Dep = Annotated[S3, Depends(get_s3)]
S3SignerDep = Annotated[S3Signer, Depends(get_s3_signer)]
