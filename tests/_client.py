from collections.abc import Generator
from contextlib import contextmanager

from fastapi.testclient import TestClient

from data_upload_template.app import app
from data_upload_template.config import get_settings


@contextmanager
def run_client() -> Generator[TestClient]:
    """Starts the app with the primer images in ``primer_dir``."""
    try:
        with TestClient(app) as client:
            yield client
    finally:
        get_settings.cache_clear()
