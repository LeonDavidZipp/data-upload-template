"""Application settings, loaded from environment variables.

This is the only module that reads the environment. Everything else gets its
configuration from :func:`get_settings`.
"""

from functools import cache

from pydantic import AnyHttpUrl, Field, PositiveInt, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url


class DatabaseSettings(BaseSettings):
    """The settings needed to reach the application database, and nothing more.

    Migrations load only these, so they run without the S3 and Keycloak settings.

    Attributes:
        database_dsn: The DSN of the application's Postgres database
            (``DATABASE_DSN``), for example
            ``postgresql://user:pass@host/backend``.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_dsn: PostgresDsn

    @property
    def database_url(self) -> URL:
        """The database DSN as a SQLAlchemy URL that always uses psycopg (v3).

        Plain ``postgresql://`` DSNs would otherwise map to psycopg2, which is
        not installed.
        """
        return make_url(str(self.database_dsn)).set(drivername="postgresql+psycopg")


class Settings(DatabaseSettings):
    """Typed application settings, including the :class:`DatabaseSettings`.

    Each field is read from the environment variable of the same name, in
    upper case, or from a ``.env`` file in the working directory.

    Attributes:
        host: The address the HTTP server listens on (``HOST``). Use
            ``0.0.0.0`` in a container.
        port: The port the HTTP server listens on (``PORT``).
        s3_bucket: The S3 bucket the application stores objects in
            (``S3_BUCKET``).
        s3_endpoint_url: The URL the application reaches the S3-compatible
            service at, such as RustFS (``S3_ENDPOINT_URL``).
        s3_public_endpoint_url: The URL browsers reach the same service at,
            used in upload and download links (``S3_PUBLIC_ENDPOINT_URL``). If
            unset, links use :attr:`s3_endpoint_url`.
        s3_region: The region links are signed for (``AWS_DEFAULT_REGION``,
            the variable boto3 reads too, so both always agree).
        max_upload_bytes: The largest data file accepted for upload, in bytes
            (``MAX_UPLOAD_BYTES``).
        cors_origins: The browser origins allowed to call the API
            (``CORS_ORIGINS``), as a JSON list such as
            ``["http://localhost:3000"]``.
        keycloak_jwks_url: Where to fetch the keys Keycloak signs access tokens
            with (``KEYCLOAK_JWKS_URL``). The application may reach Keycloak at
            an internal address here.
        expected_issuer: The ``iss`` claim every access token must have
            (``EXPECTED_ISSUER``): the realm's public URL, for example
            ``http://localhost:8080/realms/data-uploads``.
        expected_audience: The ``aud`` claim every access token must contain
            (``EXPECTED_AUDIENCE``), the API's client id in Keycloak.
        algorithm: The algorithm access tokens must be signed with
            (``ALGORITHM``).
    """

    host: str = "127.0.0.1"
    port: int = 8000

    s3_bucket: str
    s3_endpoint_url: AnyHttpUrl
    s3_public_endpoint_url: AnyHttpUrl | None = None
    s3_region: str = Field(default="us-east-1", validation_alias="AWS_DEFAULT_REGION")

    max_upload_bytes: PositiveInt = 50 * 1024 * 1024
    cors_origins: list[str] = []

    keycloak_jwks_url: str
    expected_issuer: str
    expected_audience: str = "data-uploads-api"
    algorithm: str = "RS256"


@cache
def get_settings() -> Settings:
    """Returns the application settings, loaded once on first use.

    Raises:
        pydantic.ValidationError: If a required setting is missing or invalid.
    """
    return Settings()  # pyright: ignore[reportCallIssue]


@cache
def get_database_settings() -> DatabaseSettings:
    """Returns only the database settings, loaded once on first use.

    Raises:
        pydantic.ValidationError: If ``DATABASE_DSN`` is missing or invalid.
    """
    return DatabaseSettings()  # pyright: ignore[reportCallIssue]
