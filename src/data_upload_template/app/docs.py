"""Signing in with Keycloak on the interactive API documentation at ``/docs``."""

from typing import Any

from fastapi import FastAPI

from .dependencies.auth import security

_CLIENT_ID = "data-uploads-frontend"


def add_docs_login(app: FastAPI, issuer: str) -> None:
    """Makes the documentation's "Authorize" button sign in with Keycloak.

    The realm must allow the client to redirect to ``/docs/oauth2-redirect``.
    Call this when the app starts rather than on import, so that the schema can
    still be generated without any settings.

    Args:
        app: The app whose documentation to change.
        issuer: The realm's public URL, which the browser signs in at.
    """
    app.swagger_ui_init_oauth = {
        "clientId": _CLIENT_ID,
        "usePkceWithAuthorizationCodeGrant": True,
    }
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        schema = generate()
        endpoints = f"{issuer}/protocol/openid-connect"
        schema["components"]["securitySchemes"][security.scheme_name] = {
            "type": "oauth2",
            "flows": {
                "authorizationCode": {
                    "authorizationUrl": f"{endpoints}/auth",
                    "tokenUrl": f"{endpoints}/token",
                    "scopes": {},
                }
            },
        }
        return schema

    app.openapi = openapi
