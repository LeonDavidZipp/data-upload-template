"""Cross-origin access for clients that do not reach the API through the web
frontend's proxy, such as the mobile apps.

The browser app calls the API through its own origin and needs none of this;
the mobile apps' web views run on ``capacitor://localhost`` (iOS) and
``https://localhost`` (Android) and do. Allowed origins come from the
``CORS_ORIGINS`` setting; with none, every cross-origin request is refused.
"""

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp

from ..config import get_settings
from .logger import REQUEST_ID_HEADER


class _SettingsCORSMiddleware(CORSMiddleware):
    """CORS for the origins in the settings.

    Starlette builds its middleware on the first request, so the settings are
    read then rather than on import, which works without them (for example
    when writing the OpenAPI schema).
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(
            app,
            allow_origins=get_settings().cors_origins,
            allow_methods=["*"],
            allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
            expose_headers=[REQUEST_ID_HEADER],
            max_age=600,
        )


def add_cors(app: FastAPI) -> None:
    """Lets the origins in the ``CORS_ORIGINS`` setting call the API.

    Add it last, so it wraps every other middleware and error responses carry
    its headers too.
    """
    app.add_middleware(_SettingsCORSMiddleware)
