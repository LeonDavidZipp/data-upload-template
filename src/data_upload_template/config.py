"""Application settings, loaded from environment variables.

This is the only module that reads the environment. Everything else gets its
configuration from :func:`get_settings`.
"""

from functools import cache

from pydantic import AnyHttpUrl, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url


class Settings(BaseSettings):
    """Typed application settings.

    Each field is read from the environment variable of the same name, in
    upper case, or from a ``.env`` file in the working directory.

    Attributes:
        host: The address the HTTP server listens on (``HOST``). Use
            ``0.0.0.0`` in a container.
        port: The port the HTTP server listens on (``PORT``).
        s3_bucket: The S3 bucket the application stores objects in
            (``S3_BUCKET``).
        s3_endpoint_url: The URL of an S3-compatible service such as RustFS
            (``S3_ENDPOINT_URL``); unset for AWS S3.
        database_dsn: The DSN of the application's Postgres database
            (``DATABASE_DSN``), for example
            ``postgresql+psycopg://user:pass@host/backend``.
        llm_provider: Which LLM provider rates images (``LLM_PROVIDER``):
            ``"anthropic"`` for Claude or ``"google_genai"`` for Gemini.
        llm_model: The model that rates images (``LLM_MODEL``).
        llm_api_key: The API key for the LLM provider (``LLM_API_KEY``).
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8000
    s3_bucket: str
    s3_endpoint_url: AnyHttpUrl | None = None
    database_dsn: PostgresDsn

    @property
    def database_url(self) -> URL:
        """The database DSN as a SQLAlchemy URL that always uses psycopg (v3).

        Plain ``postgresql://`` DSNs would otherwise map to psycopg2, which is
        not installed.
        """
        return make_url(str(self.database_dsn)).set(drivername="postgresql+psycopg")


@cache
def get_settings() -> Settings:
    """Returns the application settings, loaded once on first use.

    Raises:
        pydantic.ValidationError: If a required setting is missing or invalid.
    """
    return Settings()  # pyright: ignore[reportCallIssue]
