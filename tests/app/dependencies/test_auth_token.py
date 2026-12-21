"""Tests which access tokens are accepted, and which user they lead to.

The tokens are really signed; only the download of Keycloak's keys is replaced.
"""

import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Generator
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from jwt.algorithms import RSAAlgorithm
from jwt.exceptions import PyJWKClientConnectionError

from data_upload_template.app.dependencies.auth import (
    get_current_user,
    get_jwks_client,
    get_user,
)
from data_upload_template.app.exceptions import EmailTakenError
from data_upload_template.config import get_settings
from data_upload_template.db import CurrentUser, UsersDB

ISSUER = "http://keycloak.invalid/realms/test"
AUDIENCE = "test-api"
ALGORITHM = "RS256"
KEY_ID = "current-key"
SUBJECT = "keycloak-id"
EMAIL = "user@example.com"
HOUR = 3600

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def published_keys() -> dict[str, rsa.RSAPrivateKey]:
    """Returns the keys Keycloak publishes, by key id; tests may change them."""
    return {KEY_ID: KEY}


@pytest.fixture(autouse=True)
def keycloak(
    monkeypatch: pytest.MonkeyPatch, published_keys: dict[str, rsa.RSAPrivateKey]
) -> Generator[None]:
    """Configures the app for a Keycloak that publishes ``published_keys``."""
    monkeypatch.setenv("DATABASE_DSN", "postgresql://user:pass@db.invalid/test")
    monkeypatch.setenv("S3_BUCKET", "test-bucket")
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://s3.invalid")
    monkeypatch.setenv("KEYCLOAK_JWKS_URL", "http://keycloak.invalid/certs")
    monkeypatch.setenv("EXPECTED_ISSUER", ISSUER)
    monkeypatch.setenv("EXPECTED_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("ALGORITHM", ALGORITHM)
    monkeypatch.setattr(
        jwt.PyJWKClient,
        "fetch_data",
        lambda _: _key_set(published_keys),  # pyright: ignore
    )
    get_settings.cache_clear()
    get_jwks_client.cache_clear()
    yield
    get_settings.cache_clear()
    get_jwks_client.cache_clear()


def _key_set(keys: dict[str, rsa.RSAPrivateKey]) -> dict[str, Any]:
    """Describes the public keys as Keycloak's certificate endpoint does."""
    return {
        "keys": [
            RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
            | {"kid": key_id, "use": "sig", "alg": ALGORITHM}
            for key_id, key in keys.items()
        ]
    }


def _claims(**changes: Any) -> dict[str, Any]:
    """Returns the claims of a valid token, with some replaced or added."""
    now = int(time.time())
    return {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": SUBJECT,
        "email": EMAIL,
        "email_verified": True,
        "iat": now,
        "exp": now + HOUR,
    } | changes


def _claims_without(claim: str) -> dict[str, Any]:
    claims = _claims()
    del claims[claim]
    return claims


def _sign(
    claims: dict[str, Any],
    key: rsa.RSAPrivateKey = KEY,
    key_id: str = KEY_ID,
    algorithm: str = ALGORITHM,
) -> str:
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": key_id})


def _encode(data: bytes) -> str:
    """Encodes one part of a token."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _authenticate(token: str) -> CurrentUser:
    return get_current_user(
        HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    )


def _assert_rejected(token: str) -> None:
    with pytest.raises(HTTPException) as excinfo:
        _authenticate(token)

    assert excinfo.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert excinfo.value.headers == {"WWW-Authenticate": "Bearer"}


# --- signature ------------------------------------------------------------------------


def test_valid_token_is_accepted():
    assert _authenticate(_sign(_claims())).id == SUBJECT


@pytest.mark.parametrize("token", ["", "garbage", "a.b.c"])
def test_malformed_token_is_rejected(token: str):
    _assert_rejected(token)


def test_token_signed_with_another_key_is_rejected():
    _assert_rejected(_sign(_claims(), key=OTHER_KEY))


def test_token_with_unknown_key_id_is_rejected():
    _assert_rejected(_sign(_claims(), key=OTHER_KEY, key_id="unknown-key"))


def test_token_without_key_id_is_rejected():
    _assert_rejected(jwt.encode(_claims(), KEY, algorithm=ALGORITHM))


def test_token_with_changed_claims_is_rejected():
    header, _, signature = _sign(_claims()).split(".")
    changed = _encode(json.dumps(_claims(sub="someone-else")).encode())

    _assert_rejected(f"{header}.{changed}.{signature}")


def test_unsigned_token_is_rejected():
    _assert_rejected(
        jwt.encode(_claims(), None, algorithm="none", headers={"kid": KEY_ID})  # pyright: ignore
    )


def test_token_signed_with_another_algorithm_is_rejected():
    _assert_rejected(_sign(_claims(), algorithm="RS512"))


def test_token_using_the_public_key_as_shared_secret_is_rejected():
    public_key = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    header = _encode(json.dumps({"alg": "HS256", "kid": KEY_ID}).encode())
    signed = f"{header}.{_encode(json.dumps(_claims()).encode())}"
    signature = hmac.new(public_key, signed.encode(), hashlib.sha256).digest()

    _assert_rejected(f"{signed}.{_encode(signature)}")


def test_new_signing_key_is_accepted(published_keys: dict[str, rsa.RSAPrivateKey]):
    new_key_id = "new-key"
    _authenticate(_sign(_claims()))
    published_keys[new_key_id] = OTHER_KEY

    user = _authenticate(_sign(_claims(), key=OTHER_KEY, key_id=new_key_id))

    assert user.id == SUBJECT


def test_token_is_rejected_while_keycloak_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
):
    def fail(_: jwt.PyJWKClient) -> None:
        raise PyJWKClientConnectionError("keycloak is down")

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fail)

    _assert_rejected(_sign(_claims()))


# --- registered claims ----------------------------------------------------------------


def test_expired_token_is_rejected():
    _assert_rejected(_sign(_claims(exp=int(time.time()) - HOUR)))


def test_token_that_is_not_valid_yet_is_rejected():
    _assert_rejected(_sign(_claims(nbf=int(time.time()) + HOUR)))


def test_token_from_another_issuer_is_rejected():
    _assert_rejected(_sign(_claims(iss="http://keycloak.invalid/realms/other")))


@pytest.mark.parametrize("audience", ["other-api", ["other-api", "account"], []])
def test_token_for_another_audience_is_rejected(audience: str | list[str]):
    _assert_rejected(_sign(_claims(aud=audience)))


def test_token_for_several_audiences_is_accepted():
    assert _authenticate(_sign(_claims(aud=["account", AUDIENCE]))).id == SUBJECT


@pytest.mark.parametrize("claim", ["iss", "aud", "exp", "sub", "email"])
def test_token_without_required_claim_is_rejected(claim: str):
    _assert_rejected(_sign(_claims_without(claim)))


@pytest.mark.parametrize("claim", ["sub", "email"])
def test_token_with_empty_claim_is_rejected(claim: str):
    _assert_rejected(_sign(_claims(**{claim: ""})))


# --- user profile ---------------------------------------------------------------------


def test_profile_is_read_from_the_token():
    name, username, groups = "Jane Doe", "jane", ["/staff"]
    claims = _claims(name=name, preferred_username=username, groups=groups)

    user = _authenticate(_sign(claims))

    assert user == CurrentUser(
        id=SUBJECT, email=EMAIL, name=name, preferred_username=username, groups=groups
    )


def test_username_does_not_replace_missing_email():
    _assert_rejected(_sign(_claims_without("email") | {"preferred_username": EMAIL}))


@pytest.mark.skip(reason="email verification is not enforced yet")
def test_token_without_email_verification_is_rejected():
    _assert_rejected(_sign(_claims_without("email_verified")))


@pytest.mark.skip(reason="email verification is not enforced yet")
@pytest.mark.parametrize("email_verified", [False, None, "true"])
def test_unverified_email_is_rejected(email_verified: bool | str | None):
    _assert_rejected(_sign(_claims(email_verified=email_verified)))


def test_invalid_email_is_rejected():
    _assert_rejected(_sign(_claims(email="user@localhost")))


def test_only_roles_for_this_api_are_read():
    role = "uploader"
    access = {AUDIENCE: {"roles": [role]}, "other-api": {"roles": ["admin"]}}
    claims = _claims(resource_access=access, realm_access={"roles": ["admin"]})

    assert _authenticate(_sign(claims)).roles == [role]


# --- stored user ----------------------------------------------------------------------


def _current_user(email: str) -> CurrentUser:
    return CurrentUser(id=uuid.uuid4().hex, email=email)


def test_get_user_creates_user(users_db: UsersDB):
    current = _current_user("jane.doe@example.com")

    user = get_user(current, users_db)

    assert user.keycloak_id == current.id
    assert users_db.get(user.id) is not None


def test_get_user_with_taken_email_raises_conflict(users_db: UsersDB):
    get_user(_current_user("jane.doe@example.com"), users_db)

    with pytest.raises(EmailTakenError) as excinfo:
        get_user(_current_user("Jane.Doe@example.com"), users_db)

    assert excinfo.value.status_code == status.HTTP_409_CONFLICT
    assert excinfo.value.email == "jane.doe@example.com"


def test_get_user_refreshes_profile_of_known_user(users_db: UsersDB):
    current = _current_user("jane.doe@example.com")
    new_email = "jane.smith@example.com"
    first = get_user(current, users_db)

    second = get_user(current.model_copy(update={"email": new_email}), users_db)

    assert second.id == first.id
    assert second.email == new_email
