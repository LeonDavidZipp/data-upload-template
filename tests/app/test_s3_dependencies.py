from collections.abc import Generator

import pytest

from data_upload_template.app.dependencies.s3 import get_s3_signer
from data_upload_template.config import get_settings

BUCKET = "my-bucket"
REGION = "eu-central-1"
PUBLIC_URL = "http://localhost:9000"


@pytest.fixture
def s3_settings(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    """Configures S3 with different addresses for the app and for browsers."""
    for name, value in {
        "DATABASE_DSN": "postgresql://user@localhost/db",
        "KEYCLOAK_JWKS_URL": "http://keycloak.invalid/certs",
        "EXPECTED_ISSUER": "http://keycloak.invalid",
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": REGION,
        "S3_BUCKET": BUCKET,
        "S3_ENDPOINT_URL": "http://rustfs:9000",
        "S3_PUBLIC_ENDPOINT_URL": PUBLIC_URL,
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    get_s3_signer.cache_clear()
    yield
    get_settings.cache_clear()
    get_s3_signer.cache_clear()


def test_links_use_public_address_and_configured_region(s3_settings: None):
    key = "a.csv"

    url = get_s3_signer().presign_download_url(key)

    assert url.startswith(f"{PUBLIC_URL}/{BUCKET}/{key}?")
    assert f"%2F{REGION}%2Fs3%2F" in url
